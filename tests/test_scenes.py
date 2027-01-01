"""The 3D websites and their A/B test (creator_audit/scenes.py): off = nothing changes; on = a steady half, same words and price, the
picture in both halves, counts only; the design a business saw is the one it buys; every design passes the accessibility check.
     python tests/test_scenes.py [--fast]      (--fast: no browser)"""
from __future__ import annotations

import functools
import http.server
import io
import json
import os
import re
import sys
import tempfile
import threading
from collections import Counter
from pathlib import Path
from unittest import mock

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="scenes_test_"), "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "SMTP_HOST": "",
                   "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver", "WORDING_GATE": "false", "EMAIL_DOMAIN_CHECK": "false", "CHECK_SERVER": "false",
                   "SCENE_TEST": "false", "SCENE_TEST_FROM": "2000-01-01", "PRICE_WEBSITE_CENTS": "29900", "EMAIL_OFFER_CENTS": "5000"})
os.environ.pop("DATABASE_URL", None)
if os.environ.get("TEST_DATABASE_URL"):  # tests/run_pg.py
    os.environ.update({"DATABASE_URL": os.environ["TEST_DATABASE_URL"], "ALLOW_DEV_CHECKOUT": "true", "ALLOW_OUTBOX": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

from creator_audit import access as A, assistant, config, copycheck, copywriter, db, emailshots, local, scenes, sitepub  # noqa: E402
from creator_audit.app import app  # noqa: E402
from creator_audit.report import env  # noqa: E402

HOURS = [f"{d}: 8:00 AM – 5:00 PM" for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")] + ["Saturday: Closed", "Sunday: Closed"]
CATS = {"plumb": "plumber", "roof": "roofing contractor", "electric": "electrician", "landscap": "landscaper", "auto": "auto repair"}
TPL = Path(scenes.__file__).parent / "templates"
seq = iter(range(1, 10_000))


def details(b, **k):
    return {"name": f"Blue Fox {b['category'].title()}", "phone": "(555) 555-0142", "address": "12 Main St, Springfield, IL 62701", "postal": {"city": "Springfield", "state": "IL"},
            "maps_uri": "https://maps.google.com/?cid=1", "hours": HOURS, "rating": 4.7, "reviews": 128, "type": "", "type_label": "", "photos": 0,
            "photo_refs": [], "review_quotes": [], "website": None, "status": "OPERATIONAL", **k}


def biz(cat="plumber", half="scene", **k):
    """A business whose id falls in the wanted half."""
    n = next(i for i in seq if scenes.arm({"id": i}) == half)
    now = db.iso()
    db.insert("businesses", {"id": n, "place_id": f"p{n}", "category": cat, "city": "Tampa FL", "token": f"scene_token_{n:08d}", "stage": "approved", "approved_at": now,
                             "emails_sent": 0, "contact_email": f"owner{n}@shop{n}.test", "checks_json": "[]", "created_at": now, "updated_at": now, "copy_reviewed": 1,
                             "expires_at": "2099-01-01T00:00:00+00:00", **k})
    return db.q1("SELECT * FROM businesses WHERE id=?", (n,))


def build(t, name="Blue Fox & Sons Family Services", color=None, **k):
    base = {"theme_key": "auto" if t == "auto" else "trades", "category": CATS[t], "city": "Springfield", "state": "IL", "phone": "(555) 555-0142", "email": "hello@example.com",
            "address": "12 Main St, Springfield, IL 62701", "maps_uri": "https://maps.google.com/?q=1", "hours": HOURS, "rating": 4.7, "reviews": 1234}
    return scenes.apply(copywriter.build(name=name, **{**base, **k}), t, own_color=color)


def test_which_trades():
    for want, cats in {"plumb": ("plumber",), "roof": ("roofing contractor", "roofer"), "electric": ("electrician",), "landscap": ("landscaper", "landscaping"), "auto": ("auto repair", "car repair")}.items():
        for c in cats:
            assert scenes.trade(c) == want, c
    for c in ("nail salon", "restaurant", "dentist", "tire shop", "auto body shop", "car wash", "auto glass", "towing service", "car dealer", "pest control", "general contractor", "", None):
        assert scenes.trade(c) is None, c
    # Google's word for the business wins over our search word
    for label, typ in (("Hardware store", "hardware_store"), ("Tire shop", "tire_shop"), ("Auto parts store", "auto_parts_store")):
        assert scenes.trade("auto repair", label, typ) is None, label
    assert scenes.trade("auto repair", "Car repair and maintenance service", "car_repair") == "auto"


def test_off_changes_nothing():
    assert config.SCENE_TEST is False  # set above; the default is on since Nikko's yes (2026-12-31)
    b = biz()
    d = details(b)
    assert scenes.design(b) is None and scenes.at_send(b, d) is None and not scenes.in_test(b, d)
    assert not local.site_content(b, d).get("scene") and emailshots._key(b) == emailshots.key_for(b["token"], "|" + emailshots.DESIGN)
    assert "sceneShow" not in emailshots.instant_html(b, d)


def test_first_day():
    with mock.patch.object(config, "SCENE_TEST", True), mock.patch.object(config, "SCENE_TEST_FROM", "2099-01-01"):
        assert not scenes.on() and scenes.design(biz()) is None  # switched on, but not before its first day
    with mock.patch.object(config, "SCENE_TEST", True):
        assert scenes.on() and scenes.design(biz()) == "scene"


def test_picture_host_check():
    """The check puts the 3D pictures up ahead of the first email and counts the ones that load."""
    db.ex("DELETE FROM shot_files WHERE business_id IS NULL AND ad_brand_id IS NULL")
    n = len(scenes.files())
    with mock.patch.object(config, "CLOUDFLARE_API_TOKEN", "x"), mock.patch.object(config, "CLOUDFLARE_ACCOUNT_ID", "x"), mock.patch.object(emailshots, "deploy") as dep, \
            mock.patch.object(emailshots, "file_hash", return_value="abc"), mock.patch.object(emailshots, "served", return_value=True), mock.patch.object(emailshots.time, "sleep"), \
            mock.patch.object(emailshots.requests, "get", return_value=mock.Mock(status_code=200, text="ok")), mock.patch.object(emailshots, "_loads", return_value=True):
        assert emailshots.check() == {"ok": True, "pages_dev": True, "reelkix_i": True} and not dep.call_args[0][0]  # off: only the probe
        with mock.patch.object(config, "SCENE_TEST", True):
            r = emailshots.check()
            assert r["ok"] and r["scene_new"] == r["scene_ok"] == r["scene_all"] == n == len(dep.call_args[0][0])
            assert emailshots.check()["scene_new"] == 0 and len([p for p in emailshots.live_manifest() if p.startswith("/i/3d1/")]) == n
            with mock.patch.object(emailshots, "_loads", return_value=False):
                assert not emailshots.check()["ok"]
    db.ex("DELETE FROM shot_files WHERE business_id IS NULL AND ad_brand_id IS NULL")


def test_split():
    with mock.patch.object(config, "SCENE_TEST", True):
        for i in range(64):
            assert scenes.design({"id": i, "category": "plumber", "token": f"t{i}"}) == scenes.arm({"id": i})
        assert scenes.design({"id": 8, "category": "nail salon"}) is None
        # businesses found together have numbers in a row (2027-01-01: a whole morning went to one half): the draw must not follow the numbers,
        # nor the two wording tests (id % 2 and id // 4)
        half = {i: scenes.arm({"id": i}) == "scene" for i in range(1, 8001)}
        assert 0.47 < sum(half.values()) / 8000 < 0.53
        assert sum(len({half[i + k] for k in range(8)}) == 1 for i in range(1, 7993)) < 200  # 8 in a row all alike: about 1 in 128
        for other in (lambda i: i % 2, lambda i: i // 4 % 2):
            assert 0.47 < sum(half[i] for i in half if other(i)) / 4000 < 0.53
        for already in ({"emails_sent": 1}, {"first_visit_at": "x"}, {"email_round": 2}, {"source": "self_serve"}, {"source": "social"}):
            assert scenes.design({"id": 8, "category": "plumber", **already}) is None, already
        b = biz()
        assert scenes.at_send(b, details(b, type_label="Hardware store", type="hardware_store")) == "other"
        assert scenes.scene_of(dict(b, design="other"), details(b)) is None
        f = biz(half="flat")
        assert scenes.at_send(f, details(f, type_label="Hardware store", type="hardware_store")) == "other"  # the same rule in both halves
        assert scenes.at_send(f, details(f)) == scenes.at_send(b, details(b)) == "other"  # no picture could be made
        assert scenes.at_send(dict(f, shot_key="k"), details(f)) == "flat" and scenes.at_send(dict(b, shot_key="k"), details(b)) == "scene"
        with mock.patch.object(config, "EMAIL_SHOTS", True):
            assert local._picture_first(b) and local._picture_first(f) and not local._picture_first(biz("nail salon"))
            old = dict(b, shot_key=emailshots.key_for(b["token"], "|" + emailshots.DESIGN), shots_at="x")  # made before the test: today's design
            assert local._picture_first(old) and not local._picture_first(dict(old, id=f["id"])) and not local._picture_first(dict(b, shots_at="x"))
    assert not local._picture_first(b)
    assert scenes.scene_of(dict(b, design="scene", emails_sent=1), details(b, type_label="Hardware store", type="hardware_store")) == "plumb"  # Google's word changed later
    assert scenes.scene_of(dict(b, design="scene", emails_sent=1), details(b)) == "plumb"  # test switched off later: the design they were shown stays


def test_send_and_count():
    """The first email stores the half; both halves get the long email with the picture; the words are the same."""
    a, z = biz(), biz(half="flat")
    n = biz("nail salon")
    lost, wait = biz(), biz()  # no picture could be made / not made yet
    seen = {}
    real = local._business_email

    def spy(b, d, ctx, step, offer, full=True, pic=None, thread=None):
        out = real(b, d, ctx, step, offer, full, pic, thread)
        seen[b["id"]] = (out, pic)
        return out
    with mock.patch.object(config, "SCENE_TEST", True), mock.patch.object(config, "PITCH_AB", False), mock.patch.object(config, "PITCH_SHORT_TEST", True), \
            mock.patch.object(config, "PITCH_SHORT_FROM", "2000-01-01"), mock.patch.object(config, "EMAIL_SHOTS", True), \
            mock.patch.object(local, "short_first", return_value=True), mock.patch.object(local, "_business_email", side_effect=spy), \
            mock.patch.object(local, "_email_details", side_effect=lambda b, must_look=False: (details(b), True)), \
            mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000), mock.patch.object(config, "PITCH_RESEND_DAILY", 10_000), \
            mock.patch.object(config, "PITCH_MAX_PER_PASS", 0), mock.patch.object(config, "PITCH_PAUSE_S", (0, 0)), mock.patch.object(local, "is_expired", return_value=False), \
            mock.patch.object(local, "queue_order", side_effect=lambda rows: [r for r in rows if r["id"] in (a["id"], z["id"], n["id"], lost["id"], wait["id"])]):
        for b in (a, z, n):
            db.update("businesses", b["id"], {"shot_key": emailshots._key(b), "shots_at": db.iso()})
        db.update("businesses", lost["id"], {"shots_at": db.iso()})
        res = local.send_due(ignore_hours=True)
    row = lambda b: db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert row(a)["emails_sent"] == 1, (res, dict(row(a)))
    assert (row(a)["design"], row(z)["design"], row(n)["design"]) == ("scene", "flat", None)
    assert row(wait)["emails_sent"] == 0 and row(wait)["design"] is None and row(wait)["stage"] == "approved"
    assert row(lost)["emails_sent"] == 1 and row(lost)["design"] == "other" and row(lost)["shots_at"] is None and not seen[lost["id"]][1]
    for b in (a, z):
        (subj, html, text), pic = seen[b["id"]]
        assert pic and pic in html and subj != f"{details(b)['name']} website", subj
    words = [re.sub(r"scene_token_\d+|/i/\w+|https?://\S+|\S+@\S+", "", seen[b["id"]][0][2]) for b in (a, z)]
    assert words[0] == words[1]
    assert seen[n["id"]][0][0].endswith(" website") and "<img" not in seen[n["id"]][0][1]  # the short-email test goes on for every other trade
    # after the first email its key still fits its picture, so email 2 has one too
    assert local.shot_url(row(a), 1) and local.shot_url(row(z), 1)
    db.update("businesses", a["id"], {"first_visit_at": db.iso(), "stage": "visited"})
    r = {x["design"]: x for x in scenes.results()}
    assert set(r) == {"scene", "flat"} and r["scene"]["emailed"] == 1 and r["scene"]["visited"] == 1 and r["flat"]["visited"] == 0
    assert all(k == "design" or isinstance(v, int) for x in r.values() for k, v in x.items())  # numbers only: this goes in a public log


def test_first_morning_price():
    """Jan 1, 2027, 10 AM in New York: the holiday price is over, so a first email and the page it opens both say $299, in both designs."""
    from datetime import datetime, timezone
    day = datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)
    a, z = biz(), biz(half="flat")
    mails, real = {}, local._business_email

    def spy(b, *x, **k):
        out = real(b, *x, **k)
        mails[b["id"]] = out
        return out
    with mock.patch.object(db, "now", return_value=day), mock.patch.object(config, "SCENE_TEST", True), mock.patch.object(config, "SCENE_TEST_FROM", "2027-01-01"), \
            mock.patch.object(config, "EMAIL_SHOTS", True), mock.patch.object(local, "_business_email", side_effect=spy), \
            mock.patch.object(local, "_email_details", side_effect=lambda b, must_look=False: (details(b), True)), mock.patch.object(local, "live_details", side_effect=lambda b, view=False: details(b)), \
            mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000), mock.patch.object(config, "PITCH_RESEND_DAILY", 10_000), mock.patch.object(config, "PITCH_MAX_PER_PASS", 0), \
            mock.patch.object(config, "PITCH_PAUSE_S", (0, 0)), mock.patch.object(local, "is_expired", return_value=False), \
            mock.patch.object(local, "queue_order", side_effect=lambda rows: [r for r in rows if r["id"] in (a["id"], z["id"])]):
        for b in (a, z):
            db.update("businesses", b["id"], {"shot_key": emailshots._key(b), "shots_at": db.iso()})
        sent = local.send_due(ignore_hours=True)["emails"]
        assert sent["sent"] == 2, sent
        for b, want in ((a, "scene"), (z, "flat")):
            r = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
            assert r["design"] == want and r["emails_sent"] == 1 and local.email_offer(r) is None and local.website_price(r) == 29900, {k: r[k] for k in ("design", "emails_sent", "price_cents", "offer_ends_at", "hold_reason", "stage")}
            page = TestClient(app).get(f"/b/{b['token']}?staff=1").text
            for said in (" ".join(mails[b["id"]]), page):
                assert "$249" not in said, (want, said[max(0, said.find("$249") - 200):][:400])
            assert "$299" in page, want


def test_what_the_owner_sees_and_buys():
    b = biz(design="scene", emails_sent=1)
    c = TestClient(app)
    with mock.patch.object(local, "live_details", side_effect=lambda b, view=False: details(b)):
        for path in ("?staff=1", "?staff=1&embed=1"):
            page = c.get(f"/m/{b['token']}{path}").text
            assert "sceneShow" in page and "Blue Fox Plumber" in page and "tel:" in page and "/m/_scene/plumb/" in page
        flat = biz("electrician", half="flat")
        assert "sceneShow" not in c.get(f"/m/{flat['token']}?staff=1").text
        assert "sceneShow" in c.get(f"/m/{flat['token']}?staff=1&look=3d").text  # how Nikko looks at examples while the test is off
        assert "sceneShow" not in c.get(f"/m/{flat['token']}?look=3d").text
        assert local.preview_pictures(b, details(b)) == ""  # no stock photos on it, so none are mentioned
    pic = c.get("/m/_scene/plumb/wide_before.webp")
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/webp"
    assert c.get("/m/_scene/plumb/..%2Fgeo.json").status_code == 404 and c.get("/m/_scene/plumb/nope.webp").status_code == 404
    assert c.get("/admin/local", auth=("admin", "pw")).status_code == 200
    # paid: the same design, its pictures next to the page, their own words on top
    s = {"name": "Blue Fox Plumbing", "tagline": "Our own headline.", "blurb": "", "services": ["Drain cleaning"], "phone": "(555) 555-0142", "email": None, "address": "",
         "city": "Tampa", "maps_uri": "", "hours": HOURS, "type": "plumber", "theme": "trades", "category": "plumber", "scene": "plumb"}
    site = {"id": 1, "slug": "blue-fox", "content_json": json.dumps(s), "assistant": 1}
    files = {}
    live = sitepub.site_html(site)
    assert f'"base": "{scenes.hosted()}/plumb"' in live and '"backup": "http://testserver/m/_scene/plumb"' in live  # never waits for our sleeping server
    html = sitepub.site_html(site, sitepub._localize(sitepub.site_content(site), "blue-fox", files))
    assert "Our own headline." in html and "img/plumb/" in html and "Drain cleaning" in html and "noindex" not in html
    assert set(re.findall(r"img/plumb/\w+\.webp", html)) <= {k.removeprefix("/s/blue-fox/") for k in files} and len(files) == 18
    assert "sceneShow" not in sitepub.site_html(dict(site, content_json=json.dumps({**s, "scene": None})))


def test_instant_copy():
    b = biz("roofing contractor", design="scene", emails_sent=1)
    html = emailshots.instant_html(b, details(b))
    assert "sceneShow" in html and b["token"] not in html and "4.7" not in html and "8:00 AM" not in html and "12 Main St" not in html
    assert f'{config.SHOTS_PAGES_PROJECT}.pages.dev/i/3d1/roof/house_o.webp' in html
    sent = emailshots._scene_files()
    assert len(sent) == 65 and all(p.startswith("/i/3d1/") for p in sent)
    db.ex("INSERT INTO shot_files (path, hash, created_at) VALUES (?,?,?)", ("/i/3d1/roof/house_o.webp", "abc", db.iso()))
    assert emailshots.live_manifest()["/i/3d1/roof/house_o.webp"] == "abc" and len(emailshots._scene_files()) == 64
    with mock.patch.object(config, "CLOUDFLARE_API_TOKEN", "x"), mock.patch.object(config, "CLOUDFLARE_ACCOUNT_ID", "x"), mock.patch.object(emailshots, "deploy") as dep:
        emailshots.take_down()
        assert "/i/3d1/roof/house_o.webp" in emailshots.live_manifest(), dep.call_args


def words(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<style.*?</style>|<script.*?</script>|<[^>]+>", " ", html, flags=re.S)).strip()


def test_words():
    """General trade facts only: nothing promised in the business's name, and the shared sentences are the approved ones."""
    base, own = (TPL / "site2.html").read_text("utf-8"), (TPL / "site3d.html").read_text("utf-8")
    for start, end in (("Trouble using this site?", "</p>"), ("{% if assist %}If you leave a message in the chat", "</p>"), ("Short 4- and 5-star reviews", "{% if")):
        cut = lambda s: s[s.index(start):s.index(end, s.index(start) + 1)]
        assert cut(base) == cut(own), start
    for t in scenes.TRADES:
        s = scenes.SCENES[t]
        page = env.get_template(f"scene_{t}.html").render(c=build(t), mock=True, preview_link=None, assist=None)
        script = re.findall(r"'([A-Z][^'<>{}]+)'|<b>([^<$]+)</b>([^'`<]*)", (TPL / f"scene_{t}.html").read_text("utf-8").split("{% block js %}")[1])
        said = [*_strings(s), words(page[page.index('id="scene3d"'):page.index('<div class="strip">')]), *(x for m in script for x in m if x)]
        for x in said:
            assert "—" not in x and "!" not in x.replace("!important", ""), x
            assert not copycheck.PROMISES.search(x) and not copywriter.HYPE.search(x), x
            assert not re.search(r"\b(we|our)\b", x, re.I) and not re.search(r"\b(free|24/7|emergency|guarantee\w*|licensed|insured|same.day|certified)\b", x, re.I), x
        for i in range(12):
            c = build(t, name=f"Shop number {i}")
            assert copycheck.check(c) == [], (t, copycheck.check(c))
            assert c["headline"] in s["heads"] and c["services_sample"]
        heads = {(build(t, name=f"Shop {i}")["headline"], str(build(t, name=f"Shop {i}")["scene"]["look"])) for i in range(60)}
        assert len(heads) == 9, (t, len(heads))  # two plumbers rarely get the same page
        assert "Sample list, you set the real one." in page and "not affiliated with" in page and "3D model" in page
        for btn, ink, bg, deep in scenes.LOOKS[t]:
            assert copywriter._contrast(btn, ink) >= 4.5 and copywriter._contrast(deep, "#ffffff") >= 7, (t, btn)


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, (list, tuple)):
        for y in x:
            yield from _strings(y)
    elif isinstance(x, dict):
        for y in x.values():
            yield from _strings(y)


class Files:
    """The scene pictures on a local address, as the app serves them."""
    def __enter__(self):
        h = type("H", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None})
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(h, directory=str(scenes.DIR)))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.srv.server_port}"

    def __exit__(self, *a):
        self.srv.shutdown()


def at(c, host):
    c["scene"]["base"] = c["scene"]["backup"] = f"{host}/{c['scene']['trade']}"
    return c


def html_of(c, mode="preview", chat=True):
    a = assistant.knowledge(c, mode=mode, post="http://testserver/none") if chat else None
    return env.get_template(scenes.template(c)).render(c=c, mock=mode == "preview", preview_link="https://example.com", assist=a)


USED = {"plumb": "time('day')", "roof": "state('n');glide(100)", "electric": "sceneShow()", "landscap": "glide(3)", "auto": "pick(2)"}


def test_accessibility(br, host):
    bad = Counter()
    for t in scenes.TRADES:
        cases = [("preview", html_of(at(build(t), host)), None),
                 ("scene used", html_of(at(build(t, name="Shop 2"), host), "live"), lambda pg, t=t: (pg.evaluate(USED[t]), pg.wait_for_timeout(2500))),
                 ("their own yellow, no phone, no hours, a photo", html_of(at(build(t, name="Shop 7", color="#ffd400", phone=None, hours=None, rating=None, reviews=0,
                                                                              site={"photos": ["data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="], "color": "#ffd400"}), host), "live", False), None)]
        if t == "plumb":
            cases.append(("a room open", html_of(at(build(t), host), "live"), lambda pg: (pg.evaluate("open(2)"), pg.wait_for_timeout(3500))))
        for name, html, before in cases:
            got = A.check(br, html=html, before=before)
            print(f"  {'OK  ' if not got else 'FAIL'} {t}: {name}", flush=True)
            for g, n in Counter(got).items():
                print("      ", g, f"x{n}" if n > 1 else ""); bad[g] += n
    assert not bad, f"{len(bad)} kinds of problems"


def test_pages_work(br, host):
    """No script errors, nothing sideways, every picture loads, also from the second address when the first is down."""
    for t in scenes.TRADES:
        for w, h in ((1440, 860), (820, 1180), (390, 844), (360, 640)):
            c = at(build(t, name="Sample & Daughters Home Services and Exteriors of Springfield LLC"), host)
            if w == 390:
                c["scene"]["base"] = f"http://127.0.0.1:9/{t}"
            pg = br.new_page(viewport={"width": w, "height": h}); err = []
            pg.on("pageerror", lambda e: err.append(str(e)))
            pg.set_content(html_of(c), wait_until="networkidle"); pg.evaluate(USED[t]); pg.wait_for_timeout(2600)
            for y in range(0, 9000, 700):
                pg.evaluate(f"scrollTo(0,{y})"); pg.wait_for_timeout(30)
            pg.wait_for_timeout(500)
            broken = pg.evaluate("[...document.images].filter(i=>i.src&&!i.naturalWidth).map(i=>i.src)")
            side = pg.evaluate("document.documentElement.scrollWidth-innerWidth")
            assert not err and not broken and side <= 0, (t, w, err, broken, side)
            pg.close()


def test_email_picture(br, host):
    from PIL import Image
    for t in scenes.TRADES:
        b = biz(CATS[t], design="scene", emails_sent=0)
        html, c = emailshots.site_html(b, details(b))
        top, second, frames = emailshots._capture(br, html)
        assert top != second, t  # the scene moved
        jpg, gif = emailshots.make_jpg(top, second, "Blue Fox", scenes.mail_bg(c)), emailshots.make_gif(frames)
        assert len(jpg) <= emailshots.MAX_JPG and len(gif) <= emailshots.MAX_GIF, (t, len(jpg), len(gif))
        im = Image.open(io.BytesIO(top)).convert("RGB").resize((60, 60)).crop((0, 25, 60, 55))
        assert len(set(im.getdata())) > 200, t  # the pictures were in it, not an empty frame
        out = os.environ.get("SCENE_SHOTS")
        if out:
            Path(out, f"{t}.jpg").write_bytes(jpg); Path(out, f"{t}.gif").write_bytes(gif)
        print(f"  {t}: picture {len(jpg) // 1000} KB, moving one {len(gif) // 1000} KB")


if __name__ == "__main__":
    db.init()
    todo = [(k, f) for k, f in list(globals().items()) if k.startswith("test_") and callable(f)]
    for k, f in todo:
        if "br" not in f.__code__.co_varnames[:f.__code__.co_argcount]:
            f(); print(k, "OK", flush=True)
    if "--fast" not in sys.argv:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p, Files() as host:
            browser = p.chromium.launch()
            for k, f in todo:
                if "br" in f.__code__.co_varnames[:f.__code__.co_argcount]:
                    f(browser, host); print(k, "OK", flush=True)
            browser.close()
    print("SCENES PASSED")
