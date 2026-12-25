"""Every website design we sell, checked against WCAG 2.2 A + AA as far as a machine can (see creator_audit/access.py). Offline
apart from the fonts.      python tests/test_accessibility.py [--quick]"""
from __future__ import annotations

import base64
import io
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="a11y_test_"), "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "SMTP_HOST": "",
                   "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver", "WORDING_GATE": "false"})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from creator_audit import access as A  # noqa: E402
from creator_audit import assistant, copywriter, local  # noqa: E402
from creator_audit.report import env  # noqa: E402

HOURS = [f"{d}: 8:00 AM – 5:00 PM" for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")] + ["Saturday: Closed", "Sunday: Closed"]


def flat(color: str) -> str:
    """A photo of one colour: pure white is the hardest thing to put white words on."""
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (64, 48), color).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def stock(theme: str, cat: str) -> list[str]:
    return ["data:image/jpeg;base64," + base64.b64encode((local.STOCK_DIR / p.rsplit("/", 1)[1]).read_bytes()).decode()
            for p in local.stock_photos(theme, cat, "")]


QUOTES = [{"text": "Friendly, on time and they cleaned up after. We will call them again.", "rating": 5, "name": "Pat Lee", "uri": "https://example.com", "when": "2 months ago"},
          {"text": "Friendly crew and fair price, explained everything first.", "rating": 4, "name": "Sam Roe", "uri": "", "when": "a year ago"}]
CASES = [  # (name, theme, category, extra)
    ("plumber, stock photos", "trades", "plumber", {"photos": "stock", "text": "We do drain cleaning, water heater repair, leak repair and toilet repair. Family owned, licensed and insured since 1998."}),
    ("roofer, white photos of their own", "trades", "roofing contractor", {"photos": [flat("#ffffff")] * 7, "own": True}),
    ("barber, no photos, yellow brand colour", "barber", "barber shop", {"color": "#ffd400"}),
    ("nail salon, Google photos and reviews", "beauty", "nail salon", {"photos": [flat("#f4f0ea")] * 6, "source": "google"}),
    ("restaurant, stock photos, bright red", "food", "restaurant", {"photos": "stock", "color": "#ff3b30"}),
    ("auto repair, mid-grey photos", "auto", "auto repair", {"photos": [flat("#9a9a9a")] * 3, "own": True}),
    ("car wash, no phone", "carwash", "car wash", {"photos": "stock", "phone": None, "video": True}),
    ("dentist, light blue brand", "health", "dentist", {"photos": "stock", "color": "#5ac8fa"}),
    ("other shop, nothing known", "default", "store", {"phone": None, "bare": True}),
]


def page(theme, cat, x, mock=False, chat=True) -> str:
    ph = x.get("photos"); src = x.get("source") or ("stock" if ph == "stock" else None); ph = stock(theme, cat) if ph == "stock" else ph
    bare = x.get("bare")
    c = copywriter.build(name="Blue Fox & Sons Family Services", theme_key=theme, category=cat, city="Springfield", state="IL",
                         phone=x.get("phone", "(555) 555-0142"), email=None if bare else "hello@example.com", address="" if bare else "12 Main St, Springfield, IL 62701",
                         maps_uri=None if bare else "https://maps.google.com/?q=1", hours=None if bare else HOURS, rating=None if bare else 4.7, reviews=0 if bare else 1234,
                         site={"paragraphs": [x["text"]]} if x.get("text") else None, owner={"color": x.get("color"), **({"photos": ph} if x.get("own") else {}), "socials": {} if bare else {"facebook": "https://facebook.com/x", "instagram": "https://instagram.com/x"}},
                         photos=None if x.get("own") else ph, photo_source=src, photo_credits=[[{"name": "Pat Lee", "uri": "https://example.com"}]] * 7 if src == "google" else None,
                         review_quotes=QUOTES if src == "google" else None)
    if x.get("video"):
        c["video"] = {"url": "https://reelkix.com/media/none.mp4", "poster": "", "title": "How a car wash works"}
    a = assistant.knowledge(c, mode="preview" if mock else "live", post="http://testserver/none") if chat else None
    return env.get_template("site2.html").render(c=c, mock=mock, preview_link="https://example.com" if mock else None, assist=a)


def open_chat(pg):
    pg.click("#rka-launch"); pg.wait_for_timeout(500)
    b = pg.query_selector("#rka-chips button")
    if b:
        b.click(); pg.wait_for_timeout(500)
    f = pg.query_selector(".rka-msg button.rka-link")
    if not f:
        pg.fill("#rka-q", "zzz qqq"); pg.keyboard.press("Enter"); pg.wait_for_timeout(600); f = pg.query_selector(".rka-msg button.rka-link")
    if f:
        f.click(); pg.wait_for_timeout(200)


def run() -> Counter:
    from playwright.sync_api import sync_playwright
    bad = Counter()
    with sync_playwright() as p:
        br = p.chromium.launch()
        todo = [(n, page(t, c, x), None) for n, t, c, x in CASES] + [("preview with the top strip", page(CASES[0][1], CASES[0][2], CASES[0][3], mock=True), None),
                                                                      ("chat window open", page(CASES[0][1], CASES[0][2], CASES[0][3]), open_chat)]
        for name, html, before in todo[:3] if "--quick" in sys.argv else todo:
            got = A.check(br, html=html, before=before)
            print(f"{'OK  ' if not got else 'FAIL'} {name}")
            for g, n in Counter(got).items():
                print("      ", g, f"x{n}" if n > 1 else ""); bad[g] += n
        br.close()
    return bad


def units():
    """The parts around the check: picture descriptions, licence number, and the dated record of a finished site."""
    import json, os, tempfile
    from types import SimpleNamespace as NS
    from creator_audit import config, copywriter, db, emailer, sitecheck, sitepub
    pics = ["a.jpg", "b.jpg", "c.jpg"]
    pg = NS(imgs=[{"src": "a.jpg", "alt": "New shingle roof on a brick house"}, {"src": "b.jpg", "alt": "IMG_2041.jpg"},
                  {"src": "c.jpg", "alt": "roof"}, {"src": "z.jpg", "alt": "Not one of the pictures we use"}])
    assert sitecheck._photo_alts([pg], pics) == {"a.jpg": "New shingle roof on a brick house"}
    c = copywriter.build(name="Blue Fox", theme_key="other", site={"photos": pics, "photo_alts": {"a.jpg": "New shingle roof on a brick house"}},
                         owner={"license_no": "CCC123"})
    page_html = env.get_template("site2.html").render(c=c, mock=False, preview_link=None, assist=None)
    assert "License CCC123" in page_html and 'alt="New shingle roof on a brick house"' in page_html
    db.init()
    sid = db.insert("sites", {"slug": "blue-fox", "status": "live", "live_at": db.iso(), "created_at": db.iso(), "content_json": "{}"})
    assert [s["id"] for s in sitepub.access_due()] == [sid]
    sent, answer = [], [["[phone] contrast 2.0"]]
    old = A.check, emailer.alert
    A.check, emailer.alert = (lambda br, url: answer[0]), (lambda *a, **k: sent.append(a))
    try:
        assert sitepub.check_access()["with_problems"] == 1 and len(sent) == 1
        row = db.q1("SELECT * FROM sites WHERE id=?", (sid,))
        assert row["access_at"] and json.loads(row["access_json"])["problems"] == ["[phone] contrast 2.0"]
        assert not sitepub.access_due()
        db.update("sites", sid, {"live_at": "2999-01-01T00:00:00+00:00"})  # a new version is checked again
        answer[0] = []
        assert sitepub.check_access() == {"due": 1, "checked": 1, "with_problems": 0} and len(sent) == 1
        old_design, sitepub._design = sitepub._design, lambda: "new design"  # so is every site after a design change
        assert len(sitepub.access_due()) == 1
        sitepub._design = old_design
        def broken(br, url):
            raise RuntimeError("page answered 500")
        A.check = broken  # a page that won't open: kept, no pass recorded, one alert after 6 hours, the next site still runs
        db.insert("sites", {"slug": "b2", "status": "live", "live_at": db.iso(), "created_at": db.iso(), "content_json": "{}"})
        assert sitepub.check_access()["checked"] == 0 and len(sent) == 1
        two = db.q1("SELECT * FROM sites WHERE slug='b2'")
        assert not two["access_at"]
        db.update("sites", two["id"], {"access_json": json.dumps({"failing_since": "2020-01-01T00:00:00+00:00"})})
        sitepub.check_access(); sitepub.check_access()
        assert len(sent) == 2, sent
        db.insert("emails", {"token": "t1", "kind": "site_lead", "to_email": "o@example.com", "subject": "New message from your website: Pat",
                             "created_at": "2020-01-01T00:00:00+00:00"})
        assistant.remind_owners()
        assert db.q1("SELECT subject FROM emails WHERE token='t1'")["subject"] == "Website message"
    finally:
        A.check, emailer.alert = old
    with __import__("playwright.sync_api", fromlist=["x"]).sync_playwright() as p:  # an error page never counts as a pass
        br = p.chromium.launch()
        import http.server, threading
        srv = http.server.HTTPServer(("127.0.0.1", 0), type("H", (http.server.BaseHTTPRequestHandler,), {
            "do_GET": lambda s: s.send_error(404), "log_message": lambda *a: None}))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            A.check(br, url=f"http://127.0.0.1:{srv.server_port}/")
            raise AssertionError("an error page passed")
        except RuntimeError:
            pass
        finally:
            srv.shutdown(); br.close()
    print("OK   records, picture descriptions, licence number")


if __name__ == "__main__":
    units()
    b = run()
    print("ALL OK" if not b else f"{len(b)} kinds of problems")
    sys.exit(1 if b else 0)
