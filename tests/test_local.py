"""Offline end-to-end test of the Local Business Scanner: fake Places, self-serve preview,
dev checkout for the $249 DIY and $749 done-for-you websites,
check-up PDF + 30-day plan, static publish to Netlify (mocked), outbox email. Online only: no postcards.

    python tests/test_local.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="local_test_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "WORDING_GATE": "false", "OLD_DATA_CLEANUP": "true", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "PREMIUM_ENABLED": "true", "GOOGLE_PLACES_API_KEY": "fake", "YOUTUBE_API_KEY": "fake", "ANTHROPIC_API_KEY": "",
                   "STRIPE_SECRET_KEY": "", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw",
                   "BASE_URL": "http://testserver", "SELF_SERVE_PER_IP_PER_DAY": "3",
                   "LOCAL_CATEGORIES": "nail salon,auto repair", "LOCAL_CITIES": "Tampa FL", "ADMIN_EMAIL": "o@example.com",
                   "CONTACT_REQUIRED": "false",  # the older flow tests build every preview; test_contact_finding turns it on
                   "LOCAL_VISITOR_FOLLOWUP": "false", "DOMAIN_SETUP_ENABLED": "false",  # switched on per test
                   # the older tests use the $249 price and the checkout add-on; test_price_with_web_address switches
                   # on the $299-with-web-address price and the $50 email offer
                   "PRICE_WEBSITE_CENTS": "24900", "DOMAIN_INCLUDED": "false", "EMAIL_OFFER_CENTS": "0",
                   "LOCAL_MIN_REVIEWS": "0",  # test_reach_2026_12_09 turns the review floor on
                   # dates: the 3D test (from 2027-01-01) has its own file, test_scenes.py; the holiday price ends on the coming Dec 31
                   "SCENE_TEST": "false", "HOLIDAY_ENDS": f"{__import__('datetime').date.today().year + 1}-01-01T07:59:00+00:00"})
# Same tests against Postgres: set TEST_DATABASE_URL to an empty database (tests/run_pg.py does this).
if os.environ.get("TEST_DATABASE_URL"):
    os.environ.update({"DATABASE_URL": os.environ["TEST_DATABASE_URL"], "ALLOW_DEV_CHECKOUT": "true", "ALLOW_OUTBOX": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

os.environ["ROBOT_CLICK_S"] = "0"  # emails and visits follow each other at once here; the mail-filter rule is tested in test_stripe.py
from creator_audit import config, db, local, tasks  # noqa: E402
config.PITCH_SHORT_TEST = False  # on only in test_short_first_2026_12_15
from creator_audit.app import app  # noqa: E402


def _plain(raw: str) -> str:
    """Headers + the decoded text part of an outbox email (quoted-printable splits words otherwise)."""
    import email as _email
    from email import policy as _policy
    m = _email.message_from_string(raw, policy=_policy.default)
    body = m.get_body(preferencelist=("plain",))
    return f"Subject: {m['Subject']}\nFrom: {m['From']}\n\n" + (body.get_content() if body else "")

AUTH = ("admin", "pw")
config.PITCH_AB = False  # the older tests check the approved control wording; test_plain_terms turns the A/B on


def test_local_flow():
    db.init()
    c = TestClient(app)

    # scan: keeps only businesses without a website, stores only place IDs + our own audit
    config.REDESIGN_ENABLED = False  # the redesign path has its own test below
    stats = local.daily_scan(2)
    config.REDESIGN_ENABLED = True
    assert stats["searches"] == 2 and stats["kept"] > 0 and stats["kept"] == stats["no_website"], stats
    cols = set(dict(db.q1("SELECT * FROM businesses LIMIT 1")).keys())
    assert not cols & {"name", "address", "phone", "rating", "lat", "lng"}, "only place IDs may be stored"
    b = db.q1("SELECT * FROM businesses ORDER BY id LIMIT 1")
    assert json.loads(b["checks_json"])[0]["key"] == "website"

    # preview + mock site
    r = c.get(f"/b/{b['token']}")
    # 2026-12-11 page: their site first in a phone, one buy button, the change box, no score
    assert r.status_code == 200 and "ready to go live" in r.text and f"/m/{b['token']}" in r.text
    assert "Want a change first?" in r.text and "Delete this preview" in r.text and "/100" not in r.text
    assert r.headers["x-robots-tag"].startswith("noindex")
    m = c.get(f"/m/{b['token']}")
    assert "not affiliated with" in m.text and "noindex" in m.text and "<form" not in m.text, "mock must not take orders"
    assert "tel:" in m.text
    assert db.q1("SELECT stage, visits FROM businesses WHERE id=?", (b["id"],))["visits"] == 1

    # online only: no postcard code paths left
    assert not hasattr(local, "send_postcards") and not hasattr(config, "LOB_API_KEY")
    assert "postcards" not in local.send_due(ignore_hours=True)

    # email channel: person-found email -> automatic send with CAN-SPAM footer
    b2 = db.q1("SELECT * FROM businesses WHERE id!=? ORDER BY id LIMIT 1", (b["id"],))
    r = c.post(f"/admin/local/{b2['id']}/contact", auth=AUTH, follow_redirects=False,
               data={"email": "owner@salon.com", "source": "https://facebook.com/salon", "approve": "1"})
    assert r.status_code == 303
    old_hours = config.LOCAL_SEND_HOURS
    config.LOCAL_SEND_HOURS = (local.local_hour(b2["city"]) + 1, local.local_hour(b2["city"]) + 2)
    assert local.send_emails()["sent"] == 0  # outside business hours where the business is
    config.LOCAL_SEND_HOURS = (0, 24)
    config.CHECK_SERVER, real = True, local.server_answers  # the server behind the links is down: nothing goes out
    local.server_answers = lambda: False
    assert local.send_emails()["sent"] == 0
    local.server_answers = lambda: True
    res = local.send_emails()
    config.CHECK_SERVER, local.server_answers = False, real
    config.LOCAL_SEND_HOURS = old_hours
    assert res["sent"] == 1, res
    # social profiles kept for later (no email needed), via admin and CSV import
    r = c.post(f"/admin/local/{b['id']}/social", auth=AUTH, follow_redirects=False,
               data={"facebook": "facebook.com/GlamNailsTampa?ref=x", "instagram": "@glamnails"})
    assert r.status_code == 303
    row = db.q1("SELECT facebook_url, instagram_url FROM businesses WHERE id=?", (b["id"],))
    assert row["facebook_url"] == "https://www.facebook.com/GlamNailsTampa" and row["instagram_url"] == "https://www.instagram.com/glamnails"
    assert c.post(f"/admin/local/{b['id']}/social", auth=AUTH, data={"facebook": "https://evil.com/x"}).status_code == 400
    b4 = db.q1("SELECT * FROM businesses WHERE id NOT IN (?,?) ORDER BY id LIMIT 1", (b["id"], b2["id"]))
    res = local.import_leads(f"place_id,instagram,source\n{b4['place_id']},instagram.com/shop4,their google post\n".encode(), "csv")
    assert res["updated"] == 1 and db.q1("SELECT instagram_url FROM businesses WHERE id=?", (b4["id"],))["instagram_url"].endswith("/shop4")
    assert db.q1("SELECT contact_email FROM businesses WHERE id=?", (b4["id"],))["contact_email"] is None
    assert "Save socials" in c.get("/admin/local", auth=AUTH).text
    # "Needs you": a held preview with an email shows with one-click approve; approving clears the hold
    db.ex("UPDATE businesses SET contact_email='held@shop4.com', contact_source='site', stage='contact_found', "
          "hold_reason='Quote reads oddly', emails_sent=0 WHERE id=?", (b4["id"],))
    pg = c.get("/admin/local", auth=AUTH).text
    assert "Needs you" in pg and "Held for wording (1)" in pg and "Quote reads oddly" in pg and "Approve and send" in pg
    r = c.post(f"/admin/local/{b4['id']}/contact", auth=AUTH, follow_redirects=False,
               data={"email": "held@shop4.com", "source": "site", "approve": "1"})
    assert r.status_code == 303
    row = db.q1("SELECT stage, hold_reason, approved_at FROM businesses WHERE id=?", (b4["id"],))
    assert row["stage"] == "approved" and row["hold_reason"] is None and row["approved_at"]
    assert "Held for wording" not in c.get("/admin/local", auth=AUTH).text
    from unittest import mock
    # held previews are re-checked: still broken -> new reason; clean after the auto-fixes -> released and approved
    db.ex("UPDATE businesses SET stage='contact_found', hold_reason='old jargon', approved_at=NULL, emails_sent=0 WHERE id=?", (b4["id"],))
    with mock.patch.object(local, "copy_problems", return_value=["The About section ends mid-sentence"]):
        assert local.recheck_held()["still_held"] >= 1
    assert db.q1("SELECT hold_reason FROM businesses WHERE id=?", (b4["id"],))["hold_reason"] == "The About section ends mid-sentence"
    # same rules -> not re-checked again (each check costs a Google details call)
    assert local.recheck_held()["checked"] == 0
    with mock.patch.object(local, "copy_problems", return_value=[]),             mock.patch.object(local, "rules_version", return_value="newrules"):
        assert local.recheck_held()["released"] >= 1
    row = db.q1("SELECT stage, hold_reason, approved_at FROM businesses WHERE id=?", (b4["id"],))
    assert row["stage"] == "approved" and row["hold_reason"] is None and row["approved_at"], dict(row)
    # nationwide list + time zones
    from creator_audit import us_cities
    assert len(us_cities.US) > 300 and "Fort Walton Beach FL" in us_cities.US and "Anchorage AK" in us_cities.US
    states = {c.rsplit(" ", 1)[1] for c in us_cities.US}
    assert len(states) == 51 and states <= set(us_cities.STATE_UTC), states - set(us_cities.STATE_UTC)
    assert (local.local_hour("Los Angeles CA") - local.local_hour("New York NY")) % 24 == 21
    mail = sorted(config.OUTBOX_DIR.glob("*outreach*"))[-1].read_text()
    assert f"Reply-To: {config.SUPPORT_EMAIL}" in mail  # notify.reelkix.com has no inbox: replies must land somewhere
    text = _plain(mail)
    assert "List-Unsubscribe" in mail and "s new website" in text and "no monthly fee" in text and "/o/" not in mail, text
    e = db.q1("SELECT * FROM emails WHERE business_id=?", (b2["id"],))
    assert e

    # preview offers both tiers at the new prices
    r = c.get(f"/b/{b['token']}")
    assert "$249" in r.text and "$749" in r.text and 'value="website_pro"' in r.text

    # purchase the $249 website from the preview -> setup form -> live site
    r = c.post("/checkout", data={"tier": "website", "ref": b["token"], "email": "owner@nails.com"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/site-setup/"), r.text
    setup = c.get(r.headers["location"])
    assert setup.status_code == 200 and "Publish my website" in setup.text and "30-day plan" not in setup.text
    assert "1-page plan" in setup.text and "stay on Google" in setup.text and "This is exactly" not in setup.text
    assert db.q1("SELECT price_cents FROM orders WHERE tier='website'")["price_cents"] == 24900
    setup_url = r.headers["location"]
    r = c.post(r.headers["location"], follow_redirects=False, data={
        "name": "Glam Nails Tampa", "tagline": "Nails done right.", "blurb": "Friendly studio.",
        "services": "Manicure\nPedicure\nGel", "phone": "(813) 555-1234", "email": "", "address": "1 Main St",
        "city": "Tampa", "maps_uri": "https://maps.google.com/?cid=1", "hours": "Monday: 9 AM – 6 PM",
        "owner_email": "owner@nails.com"})
    assert r.headers["location"] == "/s/glam-nails-tampa"
    live = c.get("/s/glam-nails-tampa")
    assert live.status_code == 200 and "Manicure" in live.text and "not affiliated" not in live.text and "noindex" not in live.text
    bb = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert bb["stage"] == "paid" and bb["expires_at"] is None
    delivery = sorted(config.OUTBOX_DIR.glob("*delivery*"))[-1].read_text()
    assert "plan for getting seen online (PDF)" in delivery and "/bp/" in delivery and "online for a full year" in delivery
    assert c.post("/checkout", data={"tier": "website", "ref": b["token"]}).status_code == 400  # can't buy twice
    assert c.post("/checkout", data={"tier": "website_pro", "ref": b["token"]}).status_code == 400

    # check-up PDF + 30-day plan for the buyer
    pdf = c.get("/bp/" + setup_url.rsplit("/", 1)[1] + ".pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and "getting-seen-plan.pdf" in pdf.headers["content-disposition"]
    assert c.get("/bp/nope.pdf").status_code == 404
    plan = local.plan_30([{"label": "Photos", "passed": False}, {"label": "Website", "passed": True}])
    assert [w["week"] for w in plan] == [1, 2, 3, 4] and any("photos" in t for t in plan[1]["tasks"])
    assert not any("as the 'Website'" in t for t in plan[0]["tasks"])

    # done-for-you ($749): admin alert on sale, setup asks for domain + notes, alert with the owner's notes
    bp = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('paid','optout') ORDER BY id DESC LIMIT 1")
    r = c.post("/checkout", data={"tier": "website_pro", "ref": bp["token"], "email": "pro@shop.com"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/site-setup/"), r.text
    assert db.q1("SELECT price_cents FROM orders WHERE tier='website_pro'")["price_cents"] == 74900
    assert "Done-for-you website sold" in sorted(config.OUTBOX_DIR.glob("*alert*"))[-1].read_text()
    setup = c.get(r.headers["location"])
    assert "Done-for-you website" in setup.text and 'name="notes"' in setup.text and 'name="domain"' in setup.text
    bad = c.post(r.headers["location"], data={"name": "Pro Shop", "tagline": "t", "blurb": "b", "services": "x",
                                              "owner_email": "pro@shop.com", "domain": "not a domain"})
    assert bad.status_code == 400
    r = c.post(r.headers["location"], follow_redirects=False, data={
        "name": "Pro Shop", "tagline": "Fixed fast.", "blurb": "Family garage.", "services": "Brakes\nTires",
        "owner_email": "pro@shop.com", "domain": "https://www.proshop.com/", "notes": "Logo: dropbox link"})
    assert r.headers["location"] == "/s/pro-shop"
    alert = sorted(config.OUTBOX_DIR.glob("*alert*"))[-1].read_text()
    assert "proshop.com" in alert and "Logo: dropbox link" in alert
    site = db.q1("SELECT * FROM sites WHERE slug='pro-shop'")
    assert site["plan"] == "pro" and site["domain"] is None  # domain is set by admin once DNS points at Netlify

    # admin edits the site and sets the domain -> static publish (Netlify API mocked)
    from creator_audit import sitepub
    calls = []

    class _R:
        def __init__(self, data=None):
            self._d, self.ok, self.status_code = data or {}, True, 200

        def json(self):
            return self._d

        def raise_for_status(self):
            pass

    def fake_post(url, **kw):
        calls.append(("post", url, kw.get("json")))
        return _R({"id": "dep1", "required": list(kw["json"]["files"].values())})

    def fake_put(url, **kw):
        calls.append(("put", url, None))
        return _R()

    def fake_patch(url, **kw):
        calls.append(("patch", url, kw.get("json")))
        return _R()

    import requests
    saved = (requests.post, requests.put, requests.patch, config.NETLIFY_AUTH_TOKEN, config.NETLIFY_SITES_ID)
    requests.post, requests.put, requests.patch = fake_post, fake_put, fake_patch
    config.NETLIFY_AUTH_TOKEN, config.NETLIFY_SITES_ID = "tok", "site1"
    try:
        assert c.get(f"/admin/site/{site['id']}", auth=AUTH).status_code == 200
        assert c.get(f"/admin/site/{site['id']}").status_code == 401
        r = c.post(f"/admin/site/{site['id']}", auth=AUTH, data={
            "name": "Pro Shop", "tagline": "Fixed fast, priced fair.", "blurb": "Family garage.",
            "services": "Brakes\nTires\nOil", "domain": "www.ProShop.com"})
        assert r.status_code == 200 and "Published to the fast static host" in r.text, r.text
        files = [x for x in calls if x[0] == "post"][-1][2]["files"]
        assert "/s/pro-shop/index.html" in files and "/s/glam-nails-tampa/index.html" in files and "/_redirects" in files
        redirects = sitepub.build_files()["/_redirects"].decode()
        assert "https://proshop.com/*  /s/pro-shop/:splat  200!" in redirects and "https://www.proshop.com/*" in redirects
        assert [x for x in calls if x[0] == "patch"][-1][2] == {"domain_aliases": ["proshop.com", "www.proshop.com"]}
        assert "Oil" in sitepub.build_files()["/s/pro-shop/index.html"].decode()
        assert sitepub.publish_pending() == {"pending": 0}
        # a how-to video on their site (2026-12-22): only our own hosted files, off again when the field is emptied
        assert "<video" not in sitepub.build_files()["/s/pro-shop/index.html"].decode()
        save = {"name": "Pro Shop", "tagline": "Fixed fast, priced fair.", "blurb": "Family garage.",
                "services": "Brakes\nTires\nOil", "domain": "www.ProShop.com"}
        vid = "https://reelkix.com/media/clients/pro-shop.mp4"
        assert c.post(f"/admin/site/{site['id']}", auth=AUTH, data={**save, "video_url": "https://evil.test/x.mp4", "video_title": "X"}).status_code == 400
        assert c.post(f"/admin/site/{site['id']}", auth=AUTH, data={**save, "video_url": vid, "video_title": "How a brake works"}).status_code == 200
        html = sitepub.build_files()["/s/pro-shop/index.html"].decode()
        assert vid in html and vid[:-4] + ".jpg" in html and "How a brake works" in html
        assert vid in c.get(f"/admin/site/{site['id']}", auth=AUTH).text
        assert c.post(f"/admin/site/{site['id']}", auth=AUTH, data=save).status_code == 200
        assert "<video" not in sitepub.build_files()["/s/pro-shop/index.html"].decode()
    finally:
        requests.post, requests.put, requests.patch, config.NETLIFY_AUTH_TOKEN, config.NETLIFY_SITES_ID = saved
    assert sitepub.publish_pending() == {"skipped": "not configured"}

    # opt-out -> DNC -> no more mail; preview gone
    b3 = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('paid') AND id!=? ORDER BY id LIMIT 1", (b2["id"],))
    c.post(f"/optout/{b3['token']}")
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (b3["id"],))["stage"] == "optout"
    assert db.q1("SELECT 1 FROM dnc WHERE channel_id=?", ("place:" + b3["place_id"],))
    assert c.get(f"/b/{b3['token']}").status_code == 410
    assert local.daily_scan(1)["kept"] >= 0  # rescans skip DNC + known places

    # email unsubscribe for a business
    # opening the link (a mail filter does that) stops nothing; the button and the mail program's own Unsubscribe do
    asked = c.get(f"/u/{e['token']}")
    assert asked.status_code == 200 and '<form method="post">' in asked.text and c.get("/u/no-such-token").status_code == 404
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (b2["id"],))["stage"] != "optout"
    assert not db.q1("SELECT 1 FROM dnc WHERE channel_id=?", ("place:" + b2["place_id"],))
    c.post(f"/u/{e['token']}", data={"List-Unsubscribe": "One-Click"})
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (b2["id"],))["stage"] == "optout"

    # expiry
    db.ex("UPDATE businesses SET expires_at='2000-01-01T00:00:00+00:00' WHERE stage IN ('built','contacted','visited')")
    local.expire_and_purge()
    assert db.q1("SELECT COUNT(*) n FROM businesses WHERE stage='expired'")["n"] > 0

    # admin + funnel + weekly summary
    assert c.get("/admin/local", auth=AUTH).status_code == 200
    f = local.funnel()
    assert f and f[0]["scanned"] > 0
    assert sum(x["paid"] for x in f) == 2
    tasks.weekly_summary()
    assert "Local businesses" in sorted(config.OUTBOX_DIR.glob("*weekly*"))[-1].read_text()


def test_redesign_flow():
    """Businesses WITH a weak website: their site is read, a premium redesign is built from their own content,
    the email they publish is approved automatically and the redesign pitch goes out on its own."""
    c = TestClient(app)
    from creator_audit import copywriter, sitecheck, sitepub
    db.ex("DELETE FROM local_scan_log")
    config.LOCAL_SEARCHES_PER_DAY, old = 40, config.LOCAL_SEARCHES_PER_DAY
    stats = local.daily_scan(1)
    config.LOCAL_SEARCHES_PER_DAY = old
    assert stats["redesigns"] > 0 and stats["emails_found"] == stats["redesigns"], stats
    r = db.q1("SELECT * FROM businesses WHERE kind='redesign' ORDER BY id LIMIT 1")
    assert r["stage"] == "approved" and r["contact_email"] == "owner@fakenails.test" and "their website" in r["contact_source"]
    assert r["facebook_url"] == "https://www.facebook.com/examplebiz" and r["site_score"] < config.REDESIGN_MAX_SCORE
    # automatic pitch, in the business's own hours
    config.LOCAL_SEND_HOURS, old_h = (0, 24), config.LOCAL_SEND_HOURS
    real_weekday, local.local_weekday = local.local_weekday, lambda city: 5
    assert local.send_due()["emails"]["sent"] == 0  # Saturday where the business is: nothing goes out
    local.local_weekday = real_weekday
    # 5 waiting, cap 3: three sends; one business that opts out during a pause is skipped
    from unittest import mock
    rows = [{"id": i, "city": "Tampa FL", "stage": "approved", "emails_sent": 0, "copy_reviewed": 1, "first_visit_at": None, "contact_email": f"p{i}@x.test",
             "place_id": f"pace{i}", "category": "x"} for i in range(5)]
    naps = []
    with mock.patch.object(local.db, "q", side_effect=lambda sql, *a: rows if "emails_sent=0" in sql else []),             mock.patch.object(local.db, "q1", side_effect=lambda sql, a=(): None if "FROM emails" in sql else dict(rows[a[0]], stage="optout" if a[0] == 1 else "approved")),             mock.patch.object(local.db, "update"), mock.patch.object(local.db, "ex"), mock.patch.object(local, "_mark_contacted"),             mock.patch.object(local, "is_expired", return_value=False), mock.patch.object(local, "live_details", return_value={"x": 1}), mock.patch.object(local, "details_left", return_value=10_000),             mock.patch.object(local, "preview_context"), mock.patch.object(local, "_business_email", return_value=("s", "h", "t")),             mock.patch.object(local.emailer, "is_dnc", return_value=False), mock.patch.object(local.emailer, "send", return_value=1) as snd,             mock.patch("creator_audit.outreach._sent_today", return_value=0), mock.patch.object(local.time, "sleep", side_effect=naps.append),             mock.patch.object(config, "PITCH_PAUSE_S", (45, 120)), mock.patch.object(config, "PITCH_MAX_PER_PASS", 3):
        paced = local.send_emails()
    assert paced["sent"] == 3 and [c.args[1] for c in snd.call_args_list] == ["p0@x.test", "p2@x.test", "p3@x.test"], (paced, snd.call_args_list)
    assert len(naps) == 2 and all(45 <= x <= 120 for x in naps), naps  # one pause between two emails, none extra for the opt-out
    res = local.send_emails()
    config.LOCAL_SEND_HOURS = old_h
    assert res["sent"] >= 1, res
    mail = sorted(config.OUTBOX_DIR.glob("*outreach*"))[-1].read_text()
    text = _plain(mail)
    assert "s new website" in text and "unsubscribe" in text and "no monthly fee" in text and "/o/" not in mail, text
    assert "Google reviews at" in text or "came up on Google Maps" in text, text  # kind and true, never a grade
    assert "/100" not in text and "fix" not in text.split("Nikko")[0].lower(), text
    # preview: their new site first (2026-12-11), mock = premium template with THEIR logo + photos
    page = c.get(f"/b/{r['token']}").text
    assert "built from your current site and Google listing" in page and "I already have a website" in page
    m = c.get(f"/m/{r['token']}").text
    assert "https://example.com/logo.png" in m and "https://example.com/a.jpg" in m and "Concept by" in m and "tel:" in m
    assert 'class="bar"' in m and "noindex" in m and "Family-owned" in m  # proof taken from their own site text
    # buying a redesign: setup is prefilled from their site; the paid site keeps their images on the static host
    resp = c.post("/checkout", data={"tier": "website", "ref": r["token"], "email": "owner@example.com"}, follow_redirects=False)
    setup = c.get(resp.headers["location"]).text
    assert "owner@example.com" in setup
    import re as _re
    form = {k: v for k, v in _re.findall(r'name="(\w+)"[^>]*value="([^"]*)"', setup)}
    form.update({k: v for k, v in _re.findall(r'<textarea[^>]*name="(\w+)"[^>]*>([^<]*)</textarea>', setup)})
    form["owner_email"] = "owner@example.com"
    done = c.post(resp.headers["location"], data=form, follow_redirects=False)
    slug = done.headers["location"].rsplit("/", 1)[1]
    live = c.get(f"/s/{slug}").text
    assert "Concept by" not in live and "Site by" in live and "application/ld+json" in live
    files = sitepub.build_files()
    assert any(k.startswith(f"/s/{slug}/img/") for k in files), list(files)[:6]
    html = files[f"/s/{slug}/index.html"].decode()
    assert 'src="img/' in html and "example.com/logo.png" not in html
    # chains / already-pitched sites are skipped
    assert local._chain_site("https://salonrepublic.com/locations/sunnyvale-ca/")
    assert local._chain_site(r["site_url"]) and not local._chain_site("https://brand-new-shop.com/")
    # copy rules: no hype words, whole sentences, readable brand colour
    cc = copywriter.build(name="Test", theme_key="trades", site={"paragraphs": ["We are the best #1 plumbers in town. Honest work for fair prices every single day."]})
    assert "best" not in cc["sub"].lower() and cc["sub"].endswith(".")
    assert copywriter.readable_accent("#ffeb3b", "#c2410c")[0] == "#c2410c"
    assert sitecheck.score([{"key": "https", "passed": True}, {"key": "mobile", "passed": False}]) < 50


def test_self_serve_preview():
    import re
    c = TestClient(app)
    assert "Build my free preview" in c.get("/website-preview").text
    r = c.post("/website-preview/search", data={"name": "Glam Nails", "city": "Tampa FL"})
    assert r.status_code == 200 and "Which one is you?" in r.text, r.text[:500]
    pid = re.search(r'name="place_id" value="([^"]+)"', r.text).group(1)
    r = c.post("/website-preview/pick", data={"place_id": pid}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/b/"), r.text
    b = db.q1("SELECT * FROM businesses WHERE place_id=?", (pid,))
    assert b["source"] == "self_serve" and r.headers["location"] == f"/b/{b['token']}"
    page = c.get(r.headers["location"])
    assert page.status_code == 200 and "Get my website" in page.text and "Do it for me" in page.text
    # same place again: reuses the preview, no new Places call logged
    n = db.q1("SELECT COUNT(*) n FROM lookups")["n"]
    assert c.post("/website-preview/pick", data={"place_id": pid}, follow_redirects=False).headers["location"] == f"/b/{b['token']}"
    assert db.q1("SELECT COUNT(*) n FROM lookups")["n"] == n
    # rate limit per visitor (3/day in this test): search + details already used 2
    assert c.post("/website-preview/search", data={"name": "Pink Tips", "city": "Tampa FL"}).status_code == 200
    blocked = c.post("/website-preview/search", data={"name": "Nail Studio", "city": "Tampa FL"})
    assert blocked.status_code == 429 and "limit" in blocked.text
    assert c.post("/website-preview/search", data={"name": "x", "city": ""}).status_code == 400
    assert c.post("/website-preview/pick", data={"place_id": "bad id!"}).status_code == 400

    # monthly cap on paid Google calls: refused once used up, so the bill stays $0
    from creator_audit import places
    old = config.PLACES_MONTHLY_CAP_DETAILS
    config.PLACES_MONTHLY_CAP_DETAILS = 2
    try:
        places._count_call("details")
        places._count_call("details")
        try:
            places._count_call("details")
            raise AssertionError("cap not enforced")
        except places.PlacesCapReached:
            pass
    finally:
        config.PLACES_MONTHLY_CAP_DETAILS = old


def test_public_logs_hide_prospects():
    import logging
    from unittest import mock
    from creator_audit import safelog, sitecheck
    f = safelog.SafeFormatter("%(message)s")
    try:
        raise ValueError("https://acme-shop.com bob@acme-shop.com")
    except ValueError as e:
        rec = logging.LogRecord("t", logging.ERROR, "x", 1, "failed %s www.acme-shop.com bob@acme-shop.com /b/tok123", (e,),
                                (type(e), e, e.__traceback__))
    out = f.format(rec)
    assert "acme" not in out and "tok123" not in out and "ValueError" in out, out
    with mock.patch.object(sitecheck, "analyze", side_effect=RuntimeError("https://acme-shop.com 403")),             mock.patch.object(sitecheck.log, "info") as info:
        assert sitecheck.safe_analyze("https://acme-shop.com") is None
    assert "acme" not in str(info.call_args)


def test_wording_check():
    from creator_audit import copycheck, copywriter
    wash = copywriter.build(name="Pinnacle Car Wash", theme_key="carwash", city="", address="1 Main St, OR 97501, USA",
                            scan_city="Medford OR", rating=4.4, reviews=12, phone="(541) 555-0100", type_label="Car Wash",
                            category="car wash", site={"paragraphs": ["Simply fill out this short form and submit. We will contact you."]})
    assert copycheck.check(wash) == [], copycheck.check(wash)
    assert wash["city"] == "Medford" and "repair" not in str(wash["services"]).lower() and "fill out" not in wash["about"]
    bad = dict(wash, services=[{"name": "Brakes", "blurb": "Pads and rotors.", "icon": "x"}], sub="Same-day service in Medford")
    probs = copycheck.check(bad)
    assert any("doesn't do" in p for p in probs) and any("same-day" in p.lower() for p in probs) and any("mid-sentence" in p for p in probs), probs
    # auto-fixes: stray name punctuation, a dangling last word, an About quote with no whole sentence that fits
    from creator_audit import places, sitecheck
    assert all(sitecheck.bad_email(e) for e in ("info@mysite.com", "vnguyen@ci.sunnyvale.ca.us", "a@dot.state.tx.us",
                                                 "x@agency.gov", "info@yoursite.com"))
    assert not any(sitecheck.bad_email(e) for e in ("info@ezflowplumber.com", "bob@cityofgreenplumbing.com",
                                                     "luckysevennailspa@gmail.com", "dean@mecinc.biz"))
    assert places.clean_name("Bronx Auto Service .") == "Bronx Auto Service" and places.clean_name("Smith Co.") == "Smith Co."
    assert copywriter.tidy("we keep your home fresh a.") == "We keep your home fresh."
    assert copywriter.tidy("Bronx Auto Service . is a local shop.") == "Bronx Auto Service is a local shop."
    clean = copywriter.build(name="Family Cleaning Services", theme_key="default", city="Arlington", category="cleaning service",
                             site={"paragraphs": ["We offer " + "deep and regular cleaning plus move-out jobs " * 6 + "that keep it fresh a"]})
    assert "fresh a" not in clean["about"] and copycheck.check(clean) == [], (clean["about"], copycheck.check(clean))
    lock = copywriter.build(name="Ace Locks", theme_key="trades", city="Naples", category="locksmith", type_label="Locksmith",
                            site={"paragraphs": ["We are a family-owned locksmith serving Naples and Bonita Springs since 2009, and we answer our own phone."]})
    assert copycheck.check(lock) == [], copycheck.check(lock)
    assert "clean" not in lock["sub"].lower() and lock["eyebrow"] == "Locksmith in Naples" and lock["headline"] == "Locksmith since 2009."  # 2026-12-13: their year leads
    assert copywriter._label("Car Repair And Maintenance Service", "auto repair", "x") == "Car repair and maintenance service"
    assert copywriter._label("Services", "painter", "x") == "Painter" and copywriter._place("OR 97501", "Hilo HI") == "Hilo"
    for junk in ("Check our location pages for the details on specific numbers to call or fill out our form.",
                 "We are not Portlandia. Hiding in plain sight. Follow us on", "Drywall Installation : Once the space is cleared, our team installs."):
        assert not copywriter.usable_own(junk), junk


def test_contact_finding():
    """No public email anywhere = no preview built; hidden emails on their own site are found; a web listing only
    counts when it shows THEIR phone number, and only the address printed next to it."""
    from unittest import mock
    from creator_audit import contactfind as cf
    # Cloudflare-hidden, structured-data and mailto emails; a web designer's address is never picked
    raw = ('<a href="/cdn-cgi/l/email-protection#' + "2a" + "".join(f"{ord(ch) ^ 0x2a:02x}" for ch in "office@millerpaint.com")
           + '">[email&#160;protected]</a><script type="application/ld+json">{"email":"jobs@millerpaint.com"}</script>'
           '<footer>Site by <a href="mailto:hi@webdesignpros.com">Web Design Pros</a></footer>')
    found = cf.emails_in_html(raw)
    assert "office@millerpaint.com" in found and "jobs@millerpaint.com" in found, found
    assert cf._rank(found, "millerpaint.com")[0] == "office@millerpaint.com"
    assert "hi@webdesignpros.com" not in cf._rank(found, "millerpaint.com")
    assert cf._rank(["mikespaint@gmail.com", "x@other.com"], "millerpaint.com") == ["mikespaint@gmail.com"]
    # a chamber listing of many businesses: only the email beside THEIR number, never the chamber's own
    listing = ("Acme Roofing (813) 555-0100 acme@gmail.com ..." + " filler" * 400 +
               " Miller Painting 806-441-9617 millerpainting@yahoo.com ... questions? info@lubbockchamber.org")
    assert cf._near_phone(listing, "8064419617") == ["millerpainting@yahoo.com", "info@lubbockchamber.org"]
    assert cf._near_phone(listing, "8065550000") == []
    hits = [{"url": "https://www.lubbockchamber.org/list/plumbers", "title": "Members", "content": listing},
            {"url": "https://www.facebook.com/MillerPaintingLBK/", "title": "Miller Painting | Lubbock TX", "content": ""}]
    with mock.patch.object(cf, "search_ready", return_value=True), mock.patch.object(cf, "_search", return_value=hits),             mock.patch.object(cf.sitecheck, "allowed", return_value=False):
        w = cf.web_lookup("Miller Painting", "Lubbock", "TX", "(806) 441-9617")
    assert w["email"] == "millerpainting@yahoo.com" and "lubbockchamber.org" in w["source"], w
    assert w["facebook"] == "https://www.facebook.com/MillerPaintingLBK"
    # the scan: no email found = nothing built; email found = built, approved, source recorded
    db.ex("DELETE FROM local_scan_log")
    before = db.q1("SELECT COUNT(*) n FROM businesses")["n"]
    with mock.patch.object(config, "CONTACT_REQUIRED", True), mock.patch.object(config, "REDESIGN_ENABLED", False), mock.patch.object(config, "LOCAL_CITIES", ["Austin TX"]),             mock.patch.object(local.contactfind, "find", return_value={"email": None, "source": None, "facebook": None,
                                                                      "instagram": None, "method": "web"}):
        stats = local.daily_scan(1)
    assert stats["kept"] == 0 and stats["no_contact"] > 0 and db.q1("SELECT COUNT(*) n FROM businesses")["n"] == before, stats
    assert db.q1("SELECT COUNT(*) n FROM no_contact WHERE method='web'")["n"] == stats["no_contact"]
    db.ex("DELETE FROM local_scan_log")
    db.ex("DELETE FROM no_contact")
    with mock.patch.object(config, "CONTACT_REQUIRED", True), mock.patch.object(config, "REDESIGN_ENABLED", False), mock.patch.object(config, "LOCAL_CITIES", ["Boise ID"]),             mock.patch.object(local.contactfind, "find", return_value={"email": "owner@shopmail.test", "source": "listed with their phone number on https://chamber.test/x",
                                                                      "facebook": None, "instagram": None, "method": "web"}):
        stats = local.daily_scan(1)
    assert stats["kept"] > 0 and stats["emails_found_deep"] == stats["kept"], stats
    r = db.q1("SELECT * FROM businesses WHERE contact_email='owner@shopmail.test' ORDER BY id DESC LIMIT 1")
    assert r["stage"] == "approved" and r["contact_checked"] == "web" and "chamber.test" in r["contact_source"]
    # backfill: old previews with no email: found -> approved; nothing anywhere -> skipped
    db.ex("DELETE FROM local_scan_log")
    with mock.patch.object(config, "REDESIGN_ENABLED", False), mock.patch.object(config, "LOCAL_CITIES", ["Reno NV"]):
        local.daily_scan(1)  # CONTACT_REQUIRED off: previews built with no email, like the 525 before this change
    a = db.q1("SELECT id FROM businesses WHERE stage='built' AND contact_email IS NULL ORDER BY id LIMIT 1")
    assert a, "need a waiting preview"
    db.ex("UPDATE businesses SET contact_checked=NULL WHERE stage='built'")
    nothing = {"email": None, "source": None, "facebook": None, "instagram": None}
    with mock.patch.object(config, "CONTACT_REQUIRED", True), mock.patch.object(local.contactfind, "search_ready", return_value=True),             mock.patch.object(local.contactfind, "searches_left", return_value=900),             mock.patch.object(local.contactfind, "site_emails", return_value=dict(nothing, pages=1)),             mock.patch.object(local.contactfind, "web_lookup", side_effect=lambda name, *_a, **_k: dict(nothing, email="found@shop.test", source="listed with their phone number on https://dir.test")
                              if name == local.live_details(db.q1("SELECT * FROM businesses WHERE id=?", (a["id"],)))["name"] else nothing):
        res = local.contact_backfill(500)
    assert res["found"] >= 1 and res["skipped"] >= 1 and res["checked"] == res["found"] + res["skipped"], res
    assert res["batch_searches"] == 1 and res["from_batch"] == res["checked"], res  # one search covers the group
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (a["id"],))["stage"] == "approved"
    assert db.q1("SELECT COUNT(*) n FROM businesses WHERE stage='built' AND contact_email IS NULL")["n"] == 0
    assert db.q1("SELECT contact_source FROM businesses WHERE stage='skipped' ORDER BY id DESC LIMIT 1")["contact_source"].startswith("no public email")


def test_engine_fixes_2026_12_08():
    """Website engine fixes: hot-lead alert on the first visit, one automatic note to visitors (they used to be
    dropped), the free round of changes, the new-.com add-on (bought + connected via Cloudflare), customer hosts."""
    import re as _re
    from unittest import mock
    from creator_audit import domains, emailer
    c = TestClient(app)
    alerts = lambda: sorted(config.OUTBOX_DIR.glob("*alert*"))  # noqa: E731
    b = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('paid','optout','expired','skipped') AND paid_at IS NULL "
              "ORDER BY id DESC LIMIT 1")
    db.ex("UPDATE businesses SET contact_email='visit@shop.test', contact_source='site', stage='contacted', emails_sent=1, "
          "first_visit_at=NULL, visit_followup_at=NULL, hold_reason=NULL, copy_reviewed=1, approved_at=?, last_emailed_at=?, "
          "expires_at=? WHERE id=?", (db.iso(), db.iso(), db.iso(db.now() + __import__("datetime").timedelta(days=20)), b["id"]))

    # first visit -> alert (email + ntfy push without buyer data); later visits stay quiet
    n = len(alerts())
    pushes = []
    with mock.patch.object(config, "NTFY_TOPIC", "rk-test"), \
            mock.patch("requests.post", side_effect=lambda url, **kw: pushes.append((url, kw))):
        assert c.get(f"/b/{b['token']}").status_code == 200
        assert c.get(f"/b/{b['token']}").status_code == 200
    assert len(alerts()) == n + 1 and "opened their preview" in alerts()[-1].read_text()
    assert len(pushes) == 1 and pushes[0][0] == "https://ntfy.sh/rk-test" and "visit@shop.test" not in pushes[0][1]["data"].decode()
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (b["id"],))["stage"] == "visited"

    # visitor note: off by default; on -> exactly one, a day after the visit, as a reply in the same thread
    saved = (config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT)
    config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT = (0, 24), 10_000
    try:
        assert local.send_emails()["visitor"] == 0
        config.LOCAL_VISITOR_FOLLOWUP = True
        assert local.send_emails()["visitor"] == 0  # visited minutes ago: wait VISITOR_FOLLOWUP_HOURS
        from datetime import datetime, timezone
        for day, off in ((23, False), (24, True), (25, True), (28, False)):  # Christmas (Nikko 2026-12-22)
            with mock.patch.object(db, "now", return_value=datetime(2026, 12, day, 15, tzinfo=timezone.utc)):
                assert local.day_off("Tampa FL") is off and local.day_off("Reno NV") is off, day
        db.ex("UPDATE businesses SET first_visit_at=? WHERE id=?", (db.iso(db.now() - __import__("datetime").timedelta(days=1)), b["id"]))
        with mock.patch.object(local, "day_off", return_value=True), mock.patch.object(local, "local_weekday", return_value=3):
            assert local.send_emails(weekdays_only=True)["visitor"] == 0  # a holiday: everybody waits
        assert local.send_emails()["visitor"] == 1
        assert local.send_emails()["visitor"] == 0
    finally:
        config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT = saved
        config.LOCAL_VISITOR_FOLLOWUP = False
    mail = sorted(config.OUTBOX_DIR.glob("*outreach_followup*visit*"))[-1].read_text()
    body = mail.split("\n\n", 1)[1]
    assert "Subject: Re: " in mail and "ready to go live" in mail and "yourself once, free" in mail
    assert "Unsubscribe" in mail and f"/b/{b['token']}" in mail
    words = len(_plain(mail).split("\n\n", 1)[1].split("Not for you?")[0].split())
    assert words < 90, words
    row = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert row["visit_followup_at"] and row["emails_sent"] == 2 and row["stage"] == "visited"

    # domain add-on hidden until switched on; then $249 + $49 at checkout, buyer picks the address
    assert "Add a new .com" not in c.get(f"/b/{b['token']}?staff=1").text
    config.DOMAIN_SETUP_ENABLED = True
    try:
        pg = c.get(f"/b/{b['token']}?staff=1").text
        assert "Add a new .com" in pg and "$49" in pg and "one free round of changes" in pg
        r = c.post("/checkout", data={"tier": "website", "ref": b["token"], "email": "buyer@shop.test", "addon": "domain"},
                   follow_redirects=False)
        assert r.status_code == 303 and "Checkout opened" in alerts()[-2].read_text() + alerts()[-1].read_text()
        order = db.q1("SELECT * FROM orders WHERE business_id=?", (b["id"],))
        assert order["price_cents"] == 24900 + 4900 and order["addon"] == "domain"
        setup = c.get(r.headers["location"]).text
        assert "Your new web address" in setup and ".com" in setup
        form = {k: v for k, v in _re.findall(r'name="(\w+)"[^>]*value="([^"]*)"', setup)}
        form.update({k: v for k, v in _re.findall(r'<textarea[^>]*name="(\w+)"[^>]*>([^<]*)</textarea>', setup)})
        form.update({"owner_email": "buyer@shop.test", "domain": "My-New-Shop.com"})
        # no Cloudflare token: still goes live now; Nikko is told to buy it by hand
        done = c.post(r.headers["location"], data=form, follow_redirects=False)
        assert done.status_code == 303 and done.headers["location"].startswith("/s/")
        site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
        assert site["domain"] == "my-new-shop.com" and site["domain_status"] == "manual"
        assert "BY HAND" in alerts()[-1].read_text()
        delivery = sorted(config.OUTBOX_DIR.glob("*delivery*"))[-1].read_text()
        assert "being set up for you" in delivery and "/site-edit/" in delivery
    finally:
        config.DOMAIN_SETUP_ENABLED = False

    # the customer's own host serves their site (reelkix.com middleware forwards it here)
    assert "Site by" in c.get("/site-host/www.my-new-shop.com").text
    assert c.get("/site-host/unknown-shop.com").status_code == 404

    # one free round of changes, done by the owner online; the second try is refused
    tok = order["upload_token"]
    ed = c.get(f"/site-edit/{tok}")
    assert ed.status_code == 200 and "Change your website" in ed.text and 'name="owner_email"' not in ed.text
    form = {k: v for k, v in _re.findall(r'name="(\w+)"[^>]*value="([^"]*)"', ed.text)}
    form.update({k: v for k, v in _re.findall(r'<textarea[^>]*name="(\w+)"[^>]*>([^<]*)</textarea>', ed.text)})
    form["services"] = "Brand New Service\nAnother One"
    r = c.post(f"/site-edit/{tok}", data=form, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("?fresh=1") and "Brand New Service" in c.get(r.headers["location"]).text
    assert "Free edit used" in alerts()[-1].read_text()
    assert c.get(f"/site-edit/{tok}").status_code == 403
    assert c.post(f"/site-edit/{tok}", data=form).status_code == 403
    assert c.get("/site-edit/nope").status_code == 404

    # Cloudflare calls (mocked): check -> register -> zone -> DNS + Pages custom domains
    calls = []

    class _R:
        def __init__(self, result, status=200):
            self.status_code, self._d = status, {"success": True, "errors": [], "result": result}

        def json(self):
            return self._d

    def fake(method, url, **kw):
        calls.append((method, url.split("/client/v4", 1)[1], kw.get("json")))
        if url.endswith("/domain-check"):
            name = kw["json"]["domains"][0]
            if name == "taken.com":
                return _R({"domains": [{"name": name, "registrable": False, "reason": "domain_unavailable"}]})
            if name == "pricey.com":
                return _R({"domains": [{"name": name, "registrable": True, "tier": "standard",
                                        "pricing": {"registration_cost": "89.00"}}]})
            return _R({"domains": [{"name": name, "registrable": True, "tier": "standard",
                                    "pricing": {"registration_cost": "10.44"}}]})
        if url.endswith("/registrations"):
            return _R({"domain_name": kw["json"]["domain_name"], "state": "succeeded"}, 201)
        if url.endswith("/zones") and method == "GET":
            return _R([{"id": "z1"}])
        if url.endswith("/dns_records") and method == "GET":
            return _R([])
        return _R({})

    with mock.patch.object(config, "CLOUDFLARE_API_TOKEN", "t"), mock.patch.object(config, "CLOUDFLARE_ACCOUNT_ID", "acc"), \
            mock.patch("requests.request", side_effect=fake):
        assert domains.enabled()
        assert domains.check("taken.com") == {"ok": False, "reason": "already taken"}
        assert not domains.check("pricey.com")["ok"]
        try:
            domains.buy("taken.com")
            raise AssertionError("bought a taken domain")
        except domains.DomainError:
            pass
        assert not any(u.endswith("/registrations") for _, u, _ in calls)
        assert domains.buy("fresh-shop.com") == "connected"
    reg = [j for m, u, j in calls if u.endswith("/registrations")]
    assert reg == [{"domain_name": "fresh-shop.com", "auto_renew": True}]
    assert [j["name"] for m, u, j in calls if u.endswith("/dns_records") and m == "POST"] == ["fresh-shop.com", "www.fresh-shop.com"]
    assert [j["name"] for m, u, j in calls if "/pages/projects/reelkix/domains" in u] == ["fresh-shop.com", "www.fresh-shop.com"]
    assert domains.suggest("Bob's Pizza & Grill") == "bobspizzaandgrill.com" and not domains.valid("not a domain")
    assert emailer.alert  # (kept for the ntfy check above)


def test_sales_and_phone_alerts_2026_12_08():
    """Nikko 2026-12-08: a phone push for every sign-up and sale (with buttons), a "Sign-ups and sales" section on
    /admin/local, and Approve / Deny for the paid new .com, which is bought by hand for now (no auto-buy)."""
    from unittest import mock
    from creator_audit import app_local, domains
    from creator_audit.app import et
    c = TestClient(app)
    pushes = []

    def grab(url, **kw):
        pushes.append({"url": url, "line": kw["data"].decode(), **kw["headers"]})
        return type("R", (), {"status_code": 200})()
    push_on = lambda: (mock.patch.object(config, "NTFY_TOPIC", "rk-test"),  # noqa: E731
                       mock.patch("requests.post", side_effect=grab))

    # the sale from test_engine_fixes: DIY website + paid new .com, live, address still to buy by hand
    site = db.q1("SELECT s.* FROM sites s JOIN orders o ON o.id=s.order_id WHERE o.addon='domain' ORDER BY s.id DESC LIMIT 1")
    order = db.q1("SELECT * FROM orders WHERE id=?", (site["order_id"],))
    assert site["domain_status"] == "manual" and site["domain"] == "my-new-shop.com"
    assert c.get("/admin/local").status_code == 401
    pg = c.get("/admin/local", auth=AUTH).text
    assert 'id="activity"' in pg and 'id="sales"' in pg and "Sign-ups and sales" in pg
    sec = pg[pg.index('id="activity"'):pg.index("<h3", pg.index('id="sales"') + 10)]
    for want in ("my-new-shop.com", "new .com, we buy it", "Needs you:"):
        assert want in sec, (want, sec)
    todo_n = lambda html: int((__import__("re").search(r"Web addresses to set up \((\d+)\)", html) or [0, 0])[1])  # noqa: E731
    before = todo_n(pg)
    assert before >= 1
    assert f'/admin/sales/{site["id"]}/domain-ok' in pg and f'/admin/sales/{site["id"]}/domain-no' in pg
    assert "opened our email preview" in pg and "Phone alerts" in pg and "$298" in pg

    # test alert button: off without a topic; on -> one push with an "Open sales" button to the admin
    assert c.post("/admin/test-push", auth=AUTH).status_code == 400
    p1, p2 = push_on()
    with p1, p2:
        assert c.post("/admin/test-push", auth=AUTH).status_code == 200
    assert pushes[-1]["url"] == "https://ntfy.sh/rk-test" and pushes[-1]["Actions"].startswith("view, Open sales, http")
    assert "/admin/local#activity" in pushes[-1]["Actions"]

    # Deny: address released, owner emailed a link to pick another (already paid for)
    r = c.post(f"/admin/sales/{site['id']}/domain-no", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/local#sales"
    row = db.q1("SELECT * FROM sites WHERE id=?", (site["id"],))
    assert row["domain"] is None and row["domain_status"] == "denied"
    mail = sorted(config.OUTBOX_DIR.glob("*delivery*"))[-1].read_text()
    tok = order["upload_token"]
    assert "Pick another web address" in mail and f"/site-domain/{tok}" in mail and "my-new-shop.com" in mail
    assert c.get("/site-host/my-new-shop.com").status_code == 404
    assert "Waiting for them to pick another address" in c.get("/admin/local", auth=AUTH).text

    # owner picks another address: bad one refused, good one -> push to Nikko, back to "needs you"
    form = c.get(f"/site-domain/{tok}")
    assert form.status_code == 200 and "Pick another web address" in form.text and ".com" in form.text
    assert c.post(f"/site-domain/{tok}", data={"domain": "not a domain"}).status_code == 400
    p1, p2 = push_on()
    with p1, p2:
        done = c.post(f"/site-domain/{tok}", data={"domain": "Second-Shop.com"})
    assert done.status_code == 200 and "second-shop.com" in done.text
    assert "picked second-shop.com" in pushes[-1]["line"] and pushes[-1]["Priority"] == "high"
    row = db.q1("SELECT * FROM sites WHERE id=?", (site["id"],))
    assert row["domain"] == "second-shop.com" and row["domain_status"] == "manual"
    assert c.get(f"/site-domain/{tok}").status_code == 404  # one pick per denial
    assert c.get("/site-domain/nope").status_code == 404

    # Approve: connected, owner emailed the address, the host serves their site
    r = c.post(f"/admin/sales/{site['id']}/domain-ok", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303
    assert db.q1("SELECT domain_status FROM sites WHERE id=?", (site["id"],))["domain_status"] == "connected"
    mail = sorted(config.OUTBOX_DIR.glob("*delivery*"))[-1].read_text()
    assert "Your web address is live: second-shop.com" in mail and "https://second-shop.com" in mail
    assert "Site by" in c.get("/site-host/second-shop.com").text
    pg = c.get("/admin/local", auth=AUTH).text
    assert "Connected, owner emailed" in pg and todo_n(pg) == before - 1
    assert c.post("/admin/sales/999999/domain-ok", auth=AUTH).status_code == 404
    plain = db.q1("SELECT s.id FROM sites s JOIN orders o ON o.id=s.order_id WHERE s.status='live' AND o.addon IS NULL LIMIT 1")
    assert plain and c.post(f"/admin/sales/{plain['id']}/domain-no", auth=AUTH).status_code == 400

    # no auto-buy yet, even with a Cloudflare token: nothing is called, it waits for Nikko
    with mock.patch.object(config, "CLOUDFLARE_API_TOKEN", "t"), mock.patch.object(config, "CLOUDFLARE_ACCOUNT_ID", "a"), \
            mock.patch("requests.request", side_effect=AssertionError("Cloudflare called")):
        assert domains.enabled() and not config.DOMAIN_AUTO_BUY
        assert app_local._new_domain_status("anything-new.com") == "manual"

    # a new sale: checkout opened (high) + SOLD (urgent), each with buttons; consult click pushes once
    b = db.q1("SELECT * FROM businesses WHERE stage IN ('built','contact_found','approved','contacted','visited') "
              "AND paid_at IS NULL ORDER BY id LIMIT 1")
    p1, p2 = push_on()
    with p1, p2:
        assert c.get(f"/b/{b['token']}/consult", follow_redirects=False).status_code == 302
        assert c.get(f"/b/{b['token']}/consult", follow_redirects=False).status_code == 302
        n = len(pushes)
        r = c.post("/checkout", data={"tier": "website", "ref": b["token"], "email": "new@shop.test"}, follow_redirects=False)
        assert r.status_code == 303
    consult = [p for p in pushes if p["line"].startswith("Consult clicked")]
    assert len(consult) == 1 and "See their preview" in consult[0]["Actions"]
    opened, sold = pushes[n], pushes[n + 1]
    assert opened["line"].startswith("Checkout opened") and opened["Priority"] == "high"
    assert sold["line"].startswith("SOLD: website") and sold["Priority"] == "urgent" and "Open sales" in sold["Actions"]
    assert all("new@shop.test" not in p["line"] for p in pushes)
    assert "Waiting for their details form" in c.get("/admin/local", auth=AUTH).text
    assert et("2026-12-08T17:51:00+00:00") == "Dec 8, 12:51 PM"


def test_price_with_web_address_2026_12_08():
    """Nikko 2026-12-08: $299 now includes the web address and our setup; businesses we email get $50 off ($249)
    until a day every email states, honoured on the preview and at checkout. Businesses emailed before the offer
    existed were told $249 with no end date and keep it. The owner picks a new .com or their own on the setup form."""
    import email as _email
    import email.policy
    from datetime import timedelta
    from unittest import mock
    from creator_audit import app as app_mod
    c = TestClient(app)
    def alert_text(i: int = -1) -> str:
        f = sorted(config.OUTBOX_DIR.glob("*alert*"))[i]
        return _email.message_from_bytes(f.read_bytes(), policy=_email.policy.default).get_body(
            preferencelist=("plain",)).get_content()

    def mails(token: str, kind: str = "outreach") -> list[str]:
        out = []
        for f in sorted(config.OUTBOX_DIR.glob(f"*_{kind}*")):
            m = _email.message_from_bytes(f.read_bytes(), policy=_email.policy.default)
            body = m.get_body(preferencelist=("plain",)).get_content()
            if token in body:
                out.append(f"Subject: {m['subject']}\n\n{body}")
        return out
    patches = [mock.patch.object(config, "PRICE_WEBSITE", 29900), mock.patch.dict(app_mod.PRICES, {"website": 29900}),
               mock.patch.object(config, "DOMAIN_INCLUDED", True), mock.patch.object(config, "EMAIL_OFFER_CENTS", 5000),
               mock.patch.object(config, "LOCAL_SEND_HOURS", (0, 24)),
               mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000),
               mock.patch.object(config, "PITCH_PAUSE_S", (0, 0)), mock.patch.object(config, "PITCH_MAX_PER_PASS", 0)]
    for p in patches:
        p.start()
    try:
        bs = db.q("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('optout','expired') "
                  "ORDER BY id DESC LIMIT 3")
        assert len(bs) == 3
        new, old, walkin = bs
        later = db.iso(db.now() + timedelta(days=25))
        db.ex("UPDATE businesses SET contact_email='new@offer.test', stage='approved', emails_sent=0, approved_at=?, "
              "hold_reason=NULL, copy_reviewed=1, first_visit_at=NULL, offer_ends_at=NULL, expires_at=? WHERE id=?",
              (db.iso(), later, new["id"]))
        db.ex("UPDATE businesses SET contact_email='old@offer.test', stage='contacted', emails_sent=1, last_emailed_at=?, "
              "offer_ends_at=NULL, first_visit_at=NULL, expires_at=? WHERE id=?", (db.iso(), later, old["id"]))
        db.ex("UPDATE businesses SET emails_sent=0, offer_ends_at=NULL, stage='built', approved_at=NULL, expires_at=? "
              "WHERE id=?", (later, walkin["id"]))

        # 2026-12-11 (approved drafts): one real date for everyone during the holiday, Dec 31; no price in email 1
        local.send_emails()
        row = db.q1("SELECT * FROM businesses WHERE id=?", (new["id"],))
        assert row["emails_sent"] == 1 and row["offer_ends_at"], dict(row)
        assert db.parse_iso(row["offer_ends_at"]) == local.holiday_ends()
        mail = mails(new["token"])[-1]
        assert "P.S. It's on holiday pricing through December 31, and there's no monthly fee: one payment keeps it online for a full year." in mail, mail
        assert "$249" not in mail and "$299" not in mail and "$749" not in mail, mail
        assert "Reply with 1 or 2 changes" in mail and "Nikko\nI build websites for local businesses\nreelkix.com" in mail
        assert len(mail.split("\n\n", 1)[1].split("Not for you?")[0].split()) < 100, mail
        # the grandfathered business got no new date: it keeps $249 with no end
        assert db.q1("SELECT offer_ends_at FROM businesses WHERE id=?", (old["id"],))["offer_ends_at"] is None

        # preview: emailed -> holiday price card; emailed before the offer -> $249, no date; walk-in -> $299
        pg = c.get(f"/b/{new['token']}?staff=1").text
        assert "Holiday price · through Dec 31" in pg and "<s>$299</s>" in pg and "Get my website · $249" in pg, pg
        assert "Your own web address and setup included." in pg and "Add a new .com" not in pg
        pg = c.get(f"/b/{old['token']}?staff=1").text
        assert "Get my website · $249" in pg and "<s>$299</s>" in pg and "Holiday price" not in pg
        pg = c.get(f"/b/{walkin['token']}?staff=1").text
        assert "Get my website · $299" in pg and "<s>" not in pg and "Holiday price" not in pg

        # email 2: the price with its reason and the real date; email 3: the real take-down day, then we stop
        d = local.live_details(row)
        ctx = local.preview_context(row, d)
        two = local._business_email(row, d, ctx, 1, local._offer_for_email(row, False))
        assert two[0].startswith("Re: ") and "s new website" in two[0]
        assert ("Because it's already built, it's $249 through December 31, our holiday price ($299 after), so it can "
                "be live before the new year.") in two[2], two[2]
        three = local._business_email(row, d, ctx, 2, local._offer_for_email(row, False))[2]
        assert "If you want it, the holiday price holds until December 31." in three and "This is my last email about it." in three
        assert "I'll take it down on " in three or "I'll take it down this week" in three
        # after the holiday: no new deadlines; a date already given stands; nobody else gets a date
        with mock.patch.object(config, "HOLIDAY_ENDS", db.iso(db.now() - timedelta(hours=1))):
            assert local._offer_for_email(dict(row, offer_ends_at=None, emails_sent=0), True) is None
            kept = db.now() + timedelta(days=2)
            o = local._offer_for_email(dict(row, offer_ends_at=db.iso(kept)), False)
            assert o and not o["holiday"] and abs((o["ends"] - kept).total_seconds()) < 2
            ps = local._business_email(dict(row, emails_sent=0), d, ctx, 0, None)[2]
            assert "P.S. There's no monthly fee: one payment keeps it online for a full year." in ps and "holiday" not in ps
        # gone by: the preview shows the full price again
        db.ex("UPDATE businesses SET offer_ends_at=? WHERE id=?", (db.iso(db.now() - timedelta(hours=1)), new["id"]))
        assert "Get my website · $299" in c.get(f"/b/{new['token']}?staff=1").text
        assert local.email_offer(db.q1("SELECT * FROM businesses WHERE id=?", (new["id"],))) is None
        db.ex("UPDATE businesses SET offer_ends_at=? WHERE id=?", (row["offer_ends_at"], new["id"]))

        # Stripe: $299 line + a "$50 off from our email" coupon (made once); if Stripe refuses it, the line is $249
        import stripe
        made = []
        with mock.patch.object(config, "DEV_CHECKOUT", False), mock.patch.object(config, "STRIPE_SECRET_KEY", "sk_x"), \
                mock.patch.object(stripe.Coupon, "retrieve", side_effect=Exception("no such coupon")), \
                mock.patch.object(stripe.Coupon, "create", side_effect=lambda **kw: made.append(kw)), \
                mock.patch.object(stripe.checkout.Session, "create",
                                  side_effect=lambda **kw: made.append(kw) or type("S", (), {"url": "https://pay"})()):
            r = c.post("/checkout", data={"tier": "website", "ref": new["token"]}, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "https://pay"
            coupon, sess = made[0], made[1]
            assert coupon["amount_off"] == 5000 and coupon["id"] == "reelkix_holiday_5000" and coupon["name"] == "Holiday price"
            assert sess["discounts"] == [{"coupon": "reelkix_holiday_5000"}] and sess["metadata"]["off"] == "5000"
            assert sess["line_items"][0]["price_data"]["unit_amount"] == 29900
            assert "web address" in sess["line_items"][0]["price_data"]["product_data"]["description"]
            with mock.patch.object(stripe.Coupon, "create", side_effect=Exception("key can't write coupons")):
                c.post("/checkout", data={"tier": "website", "ref": new["token"]}, follow_redirects=False)
            assert "discounts" not in made[-1] and made[-1]["line_items"][0]["price_data"]["unit_amount"] == 24900
            made.clear()
            c.post("/checkout", data={"tier": "website", "ref": walkin["token"]}, follow_redirects=False)
            assert "discounts" not in made[-1] and made[-1]["metadata"]["off"] == "0"
            assert made[-1]["line_items"][0]["price_data"]["unit_amount"] == 29900
        assert app_mod._off({"off": "5000"}) == 5000 and app_mod._off({"off": "90000"}) == 0
        assert app_mod._off({"off": "x"}) == 0 and app_mod._off({}) == 0

        # buy from the email: $249 recorded, no add-on; the setup form offers a new .com or their own
        r = c.post("/checkout", data={"tier": "website", "ref": new["token"], "email": "buyer@offer.test",
                                      "addon": "domain"}, follow_redirects=False)
        assert r.status_code == 303 and "opened the $249 checkout" in alert_text(-2) and "email offer" in alert_text(-2)
        assert "Order" in alert_text() and "$249, $50 email offer" in alert_text() and "they pick a new .com" in alert_text().lower()
        order = db.q1("SELECT * FROM orders WHERE business_id=?", (new["id"],))
        assert order["price_cents"] == 24900 and not order["addon"]
        setup = c.get(r.headers["location"]).text
        assert 'name="dkind" value="new"' in setup and 'name="dkind" value="own"' in setup and "included" in setup
        form = {k: v for k, v in _re_pairs(setup)}
        form.update({"owner_email": "buyer@offer.test", "dkind": "new", "domain": ""})
        assert c.post(r.headers["location"], data=form).status_code == 400  # a new one needs an address
        form["domain"] = "Fresh-Offer-Shop.com"
        done = c.post(r.headers["location"], data=form, follow_redirects=False)
        assert done.status_code == 303 and done.headers["location"].startswith("/s/")
        order = db.q1("SELECT * FROM orders WHERE id=?", (order["id"],))
        site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
        assert order["addon"] == "domain" and site["domain"] == "fresh-offer-shop.com" and site["domain_status"] == "manual"
        assert "BY HAND" in alert_text() and "in the price" in alert_text()
        assert "being set up for you" in mails("fresh-offer-shop.com", "delivery")[-1]
        assert "fresh-offer-shop.com" in c.get("/admin/local", auth=AUTH).text

        # the grandfathered business buys at $249 and keeps its own address
        r = c.post("/checkout", data={"tier": "website", "ref": old["token"], "email": "old@offer.test"},
                   follow_redirects=False)
        order = db.q1("SELECT * FROM orders WHERE business_id=?", (old["id"],))
        assert order["price_cents"] == 24900
        form = {k: v for k, v in _re_pairs(c.get(r.headers["location"]).text)}
        form.update({"owner_email": "old@offer.test", "dkind": "own", "domain": "old-offer-shop.com"})
        assert c.post(r.headers["location"], data=form, follow_redirects=False).status_code == 303
        order = db.q1("SELECT * FROM orders WHERE id=?", (order["id"],))
        site = db.q1("SELECT * FROM sites WHERE order_id=?", (order["id"],))
        assert not order["addon"] and site["domain"] == "old-offer-shop.com" and site["domain_status"] == "manual"
        assert "Reply with the company's name" in mails("old-offer-shop.com", "delivery")[-1]
    finally:
        for p in patches:
            p.stop()


def test_reach_2026_12_09():
    """Nikko 2026-12-09: more website emails and a wider net. Emails no longer stop when the month's full Google
    details calls run out (name-level calls instead), admin lists don't spend them either, the scan reads every
    website it finds (several at once), skips businesses too new to pay, new trades get their own copy, and
    website pitches take the daily email cap before creator pitches."""
    from unittest import mock
    from creator_audit import copywriter, places, sitecheck, tasks
    c = TestClient(app)
    pc = places.client()

    # email with the full calls used up: name-level details, no wording re-check, still sent
    b = db.q("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('optout','expired','skipped') "
             "AND emails_sent=0 ORDER BY id LIMIT 1")[0]
    db.ex("UPDATE businesses SET contact_email='lite@reach.test', stage='approved', approved_at=?, hold_reason=NULL, "
          "copy_reviewed=NULL, first_visit_at=NULL, expires_at=? WHERE id=?",
          (db.iso(), db.iso(db.now() + __import__("datetime").timedelta(days=20)), b["id"]))
    checked = []
    with mock.patch.object(local, "details_left", return_value=0),             mock.patch.object(local, "copy_problems", side_effect=lambda *a: checked.append(1) or []),             mock.patch.object(config, "LOCAL_SEND_HOURS", (0, 24)),             mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000):
        lite_before, full_before = getattr(pc, "lite_calls", 0), pc.calls
        local.send_emails()
        assert getattr(pc, "lite_calls", 0) > lite_before
    row = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert row["emails_sent"] == 1 and not checked, (dict(row), checked)
    # a business that closed since the scan is never pitched
    b2 = db.q("SELECT * FROM businesses WHERE paid_at IS NULL AND id<>? ORDER BY id DESC LIMIT 1", (b["id"],))[0]
    db.ex("UPDATE businesses SET contact_email='closed@reach.test', stage='approved', approved_at=?, hold_reason=NULL, "
          "copy_reviewed=1, emails_sent=0, first_visit_at=NULL, expires_at=? WHERE id=?",
          (db.iso(), db.iso(db.now() + __import__("datetime").timedelta(days=20)), b2["id"]))
    with mock.patch.object(local, "details_left", return_value=0),             mock.patch.object(local, "lite_details", return_value={"name": "Gone Co", "status": "CLOSED_PERMANENTLY"}),             mock.patch.object(config, "LOCAL_SEND_HOURS", (0, 24)),             mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000):
        local.send_emails()
    row = db.q1("SELECT * FROM businesses WHERE id=?", (b2["id"],))
    assert row["stage"] == "skipped" and row["emails_sent"] == 0

    # admin lists: name-level calls only, the full ones are kept for preview visits
    full_before, lite_before = pc.calls, getattr(pc, "lite_calls", 0)
    assert c.get("/admin/local", auth=AUTH).status_code == 200
    assert pc.calls == full_before and getattr(pc, "lite_calls", 0) > lite_before

    # scan: too few reviews = skipped; websites read several at a time
    with mock.patch.object(config, "LOCAL_CATEGORIES", ["pest control"]),             mock.patch.object(config, "LOCAL_CITIES", ["Boise ID"]), mock.patch.object(config, "LOCAL_MIN_REVIEWS", 10_000),             mock.patch.object(local, "_searches_today", return_value=0):
        st = local.daily_scan(max_searches=1)
    assert st["searches"] == 1 and st["kept"] == 0 and st.get("few_reviews", 0) > 0, st
    read = []
    with mock.patch.object(sitecheck, "safe_analyze", side_effect=lambda url, city="": read.append(url) or {"score": 50}):
        got = local._read_sites([{"place_id": f"p{i}", "website": f"https://s{i}.test"} for i in range(12)], "Tampa FL")
    assert len(got) == 12 and len(read) == 12 and all(v == {"score": 50} for v in got.values())

    # new trades: their own copy, the trades design
    for cat, want in (("pest control", "General pests"), ("moving company", "Local moves"),
                      ("pool service", "Pool cleaning"), ("pressure washing service", "House washing"),
                      ("garage door repair", "Garage door repair"), ("junk removal", "Furniture removal"),
                      ("carpet cleaning", "Carpet cleaning"), ("tree service", "Tree trimming")):
        key = local.theme_for("", cat)["key"]
        assert key in ("trades",), (cat, key)
        names = [x["name"] for x in copywriter.build(name="Test Co", theme_key=key, category=cat)["services"]]
        assert want in names, (cat, names)
    src = Path(config.__file__).read_text(encoding="utf-8")  # the test env sets its own short list
    for cat in ("pest control", "tree service", "moving company", "handyman"):
        assert cat in src.split("LOCAL_CATEGORIES = ")[1][:900]

    # websites take the shared daily email cap first
    order = [t[0] for t in tasks.TASKS]
    assert order.index("local_send") < order.index("outreach_send")


def _assist_data(html: str) -> dict:
    import re as _re
    m = _re.search(r'<script type="application/json" id="rka-data">(.*?)</script>', html, _re.S)
    return json.loads(m.group(1)) if m else {}


def _assist_pick(data: dict, text: str):
    """The page script's matcher (site2.html best()), in Python."""
    from creator_audit import assistant
    n = assistant.norm(text)
    pad, words, top, score = f" {n} ", set(n.split()), None, 0
    for t in data["topics"]:
        s = sum(((2 if f" {k} " in pad else 0) if " " in k else (1 if k in words else 0)) for k in t["kw"])
        if s > score:
            top, score = t, s
    return top["id"] if top else None


def test_website_assistant_2026_12_09():
    """Nikko 2026-12-09: "build it, fixed answers until first sale". A chat button on every preview and paid site
    answers from what the page already says; on a paid site a visitor's message goes to the owner's inbox (one
    reminder if not handled); on a preview nothing typed is sent, only a note (and push) that it was tried."""
    from datetime import timedelta as td
    from creator_audit import assistant
    db.init()
    c = TestClient(app)
    b = db.q1("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('optout','expired') ORDER BY id LIMIT 1")
    if not b:
        local.daily_scan(1)
        b = db.q1("SELECT * FROM businesses ORDER BY id LIMIT 1")
    db.ex("UPDATE businesses SET assistant_tried_at=NULL, expires_at=? WHERE id=?",
          (db.iso(db.now() + td(days=20)), b["id"]))

    # preview: the chat button works, but takes no orders and sends nothing typed
    m = c.get(f"/m/{b['token']}")
    data = _assist_data(m.text)
    assert m.status_code == 200 and data["mode"] == "preview" and data["post"] == f"/m/{b['token']}/assistant"
    assert "<form" not in m.text and 'id="rka-launch"' in m.text
    ids = [t["id"] for t in data["topics"]]
    assert {"hours", "price", "where", "person", "services"} <= set(ids)
    assert ids.index("urgent") < ids.index("services")  # ties go to the more specific answer
    for q, want in (("Are you open on Sundays?", "hours"), ("how much would it cost", "price"),
                    ("where are you located", "where"), ("Do you do emergency service?", "urgent"),
                    ("can I talk to a real person", "person"), ("what services do you offer", "services"),
                    ("are you licensed and insured", "licensed"), ("zxqv blorp", None), ("thanks!", "thanks")):
        assert _assist_pick(data, q) == want, (q, _assist_pick(data, q))
    staff = _assist_data(c.get(f"/m/{b['token']}?staff=1").text)
    assert staff["mode"] == "staff" and staff["post"] == ""
    pv = c.get(f"/b/{b['token']}?staff=1").text
    assert f"/m/{b['token']}?staff=1" in pv and "24/7 website assistant" in pv  # the site in the phone + the sales Q&A
    # someone tries it on their preview: noted once, alert (and push) once, nothing typed is stored
    alerts = len(list(config.OUTBOX_DIR.glob("*alert*")))
    assert c.post(f"/m/{b['token']}/assistant", data={"kind": "q"}).json() == {"ok": True, "first": True}
    assert c.post(f"/m/{b['token']}/assistant", data={"kind": "lead"}).json() == {"ok": True, "first": False}
    assert len(list(config.OUTBOX_DIR.glob("*alert*"))) == alerts + 1
    assert "Assistant tried" in sorted(config.OUTBOX_DIR.glob("*alert*"))[-1].read_text()
    assert db.q1("SELECT assistant_tried_at FROM businesses WHERE id=?", (b["id"],))["assistant_tried_at"]
    assert c.post("/m/nope/assistant", data={"kind": "q"}).status_code == 404

    # paid site: the button is on, messages go to the owner
    oid = db.insert("orders", {"tier": "website", "price_cents": 29900, "email": "owner@assist.test", "status": "paid",
                               "upload_token": db.token(), "created_at": db.iso()})
    sid = db.insert("sites", {"order_id": oid, "slug": "assist-plumbing", "category": "plumber", "status": "live",
                              "created_at": db.iso(), "live_at": db.iso(), "content_json": json.dumps({
                                  "name": "Assist Plumbing", "tagline": "Fast fixes.", "blurb": "Local plumbers.",
                                  "services": ["Drain cleaning", "Water heaters"], "phone": "(813) 555-0100",
                                  "address": "2 Main St, Tampa, FL 33602", "city": "Tampa", "state": "FL",
                                  "maps_uri": "https://maps.google.com/?cid=2", "type": "plumber",
                                  "hours": ["Monday: 8 AM \u2013 5 PM", "Sunday: Closed"]})})
    live = c.get("/s/assist-plumbing")
    d2 = _assist_data(live.text)
    assert d2["mode"] == "live" and d2["post"] == f"{config.BASE_URL}/s/assist-plumbing/lead"
    assert "Drain cleaning" in json.dumps(d2) and d2["hours"][0].startswith("Monday:")
    assert _assist_pick(d2, "do you fix water heaters") == "svc1"
    bad = c.post("/s/assist-plumbing/lead", data={"name": "Sam", "contact": "call me", "message": "hi"})
    assert bad.status_code == 400 and "phone number or email" in bad.json()["error"]
    r = c.post("/s/assist-plumbing/lead", data={"name": "Sam Lee", "contact": "sam@home.test",
                                                 "message": "Water heater is leaking", "website": ""})
    assert r.status_code == 200 and r.json() == {"ok": True} and r.headers["access-control-allow-origin"] == "*"
    lead = db.q1("SELECT * FROM site_leads WHERE site_id=? ORDER BY id DESC LIMIT 1", (sid,))
    assert lead["name"] == "Sam Lee" and lead["status"] == "new" and lead["ip_hash"] and "." not in lead["ip_hash"]
    mail = sorted(config.OUTBOX_DIR.glob("*site_lead*"))[-1].read_text()
    assert "To: owner@assist.test" in mail and "Reply-To: sam@home.test" in mail and "Water heater is leaking" in mail
    assert "New message from your website: Sam Lee" in mail and f"/s/assist-plumbing/lead/{lead['token']}" in mail
    # honeypot: looks fine to the bot, nothing kept
    n = db.q1("SELECT COUNT(*) AS n FROM site_leads")["n"]
    assert c.post("/s/assist-plumbing/lead", data={"name": "Bot", "contact": "555-123-4567",
                                                    "website": "http://spam"}).json() == {"ok": True}
    assert db.q1("SELECT COUNT(*) AS n FROM site_leads")["n"] == n
    # flood guard: 5 an hour from one visitor
    for i in range(4):
        assert c.post("/s/assist-plumbing/lead", data={"name": f"Pat {i}", "contact": "(813) 555-0199"}).status_code == 200
    assert c.post("/s/assist-plumbing/lead", data={"name": "Pat 9", "contact": "(813) 555-0199"}).status_code == 429
    # one reminder for a message nobody marked handled; none for a handled one
    db.ex("UPDATE site_leads SET created_at=? WHERE site_id=?", (db.iso(db.now() - td(hours=5)), sid))
    assert "Mark as handled" in c.get(f"/s/assist-plumbing/lead/{lead['token']}").text
    assert "Marked as handled" in c.post(f"/s/assist-plumbing/lead/{lead['token']}").text
    assert c.get(f"/s/other-site/lead/{lead['token']}").status_code == 404
    res = assistant.remind_owners()
    assert res["reminded"] == 4, res  # the four phone messages, not Sam's (handled)
    assert "Still waiting: Pat" in sorted(config.OUTBOX_DIR.glob("*site_lead*"))[-1].read_text()
    assert assistant.remind_owners()["reminded"] == 0
    # admin can switch it off for a site
    r = c.post(f"/admin/site/{sid}", auth=AUTH, data={"name": "Assist Plumbing", "tagline": "Fast fixes.",
                                                        "blurb": "Local plumbers.", "services": "Drain cleaning"})
    assert r.status_code == 200 and 'id="rka-data"' not in c.get("/s/assist-plumbing").text
    assert c.post("/s/assist-plumbing/lead", data={"name": "Sam Lee", "contact": "sam@home.test"}).status_code == 404
    db.ex("UPDATE sites SET assistant=1 WHERE id=?", (sid,))
    assert 'id="rka-data"' in c.get("/s/assist-plumbing").text
    # messages are deleted after ASSISTANT_KEEP_DAYS
    db.ex("UPDATE site_leads SET created_at=? WHERE site_id=?", (db.iso(db.now() - td(days=91)), sid))
    assert assistant.remind_owners()["purged"] >= 5
    assert "assistant_reminders" in [t[0] for t in __import__("creator_audit.tasks", fromlist=["TASKS"]).TASKS]


def _re_pairs(html: str) -> list[tuple[str, str]]:
    """The setup form's filled-in fields (inputs + textareas, radios skipped)."""
    import re as _re
    out = [(k, v) for k, v in _re.findall(r'<input id="\w+" name="(\w+)"[^>]*value="([^"]*)"', html)]
    return out + _re.findall(r'<textarea[^>]*name="(\w+)"[^>]*>([^<]*)</textarea>', html)


def test_sales_qa_2026_12_09():
    """Nikko 2026-12-09: "can the assistant be put in the emails? for potential clients to answer right then and
    there? ... how much the website cost, what comes with it, can they make changes". An email can't run a chat, so
    the offer page every email links to has a Q&A that answers on the spot from the real settings, the emails point
    at it, and anything it can't answer goes to a person (Nikko) by email."""
    from datetime import timedelta
    from creator_audit import app as app_mod, assistant
    db.init()
    c = TestClient(app)
    b = db.q1("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('optout','expired') ORDER BY id DESC LIMIT 1")
    db.ex("UPDATE businesses SET expires_at=? WHERE id=?", (db.iso(db.now() + timedelta(days=20)), b["id"]))
    page_ = c.get(f"/b/{b['token']}")
    data = _assist_data(page_.text)
    assert page_.status_code == 200 and data["mode"] == "sales" and data["post"] == f"/b/{b['token']}/ask"
    assert data["inline"] and data["send"] and 'id="ask"' in page_.text and 'href="#ask"' in page_.text
    assert 'id="buy"' in page_.text and 'id="rka-launch"' not in page_.text  # inline on this page, no floating button
    price = assistant._money(app_mod.PRICES["website"] - (local.email_offer(b) or {"cents": 0})["cents"])
    ans = {t["id"]: t["a"] for t in data["topics"]}
    assert price in ans["price"] and "no monthly fee" in ans["price"] and "Stripe" in ans["buy"]
    assert ("free round of changes" in ans["changes"]) == bool(config.FREE_EDITS)
    assert "website assistant" in ans["included"] and "PDF" in ans["included"]
    for q, want in (("How much does the website cost?", "price"), ("what comes with it", "included"),
                    ("what's included", "included"), ("can I make changes after it goes live", "changes"),
                    ("can I use my own domain", "domain"), ("is there a monthly fee", "monthly"),
                    ("how long does it take", "fast"), ("do I own it", "own"), ("can I get a refund", "refund"),
                    ("what about renewal next year", "renew"), ("not interested", "stop"),
                    ("can you add my logo and photos", "pro"), ("will this help me rank on google", "seo"),
                    ("can customers book appointments online", "online"), ("how do I pay", "buy"),
                    ("will it work on phones", "mobile"), ("can I talk to a real person", "person"),
                    ("is this a scam", "who"), ("zxqv blorp", None)):
        assert _assist_pick(data, q) == want, (q, _assist_pick(data, q))
    for t in data["topics"]:  # nothing we haven't settled: renewals and ownership go to a person
        if t["id"] in ("renew", "own"):
            assert t["lead"] and "a person will email you back" in t["a"], t
    # websites: no refunds (Nikko 2026-12-09), said in the Q&A and the terms
    assert ans["refund"].startswith("All sales are final") and "refund" not in ans["refund"].lower()
    assert _assist_pick(data, "what if I don't like it") == "refund"
    assert "All website sales are final" in c.get("/audit/terms").text
    staff = _assist_data(c.get(f"/b/{b['token']}?staff=1").text)
    assert staff["mode"] == "staff" and staff["post"] == "" and not staff["send"]

    # a question for a person: emailed to Nikko with Reply-To set to the owner, pushed, kept 90 days
    assert c.post(f"/b/{b['token']}/ask", data={"email": "nope", "message": "hi"}).status_code == 400
    assert c.post("/b/nope/ask", data={"email": "a@b.test", "message": "hi"}).status_code == 404
    saved = config.ADMIN_EMAIL
    config.ADMIN_EMAIL = "nikko@admin.test"
    try:
        r = c.post(f"/b/{b['token']}/ask", data={"email": "owner@shop.test", "message": "Can you add a menu page?",
                                                 "website": ""})
        assert r.status_code == 200 and r.json() == {"ok": True}
        mail = sorted(config.OUTBOX_DIR.glob("*alert*"))[-1].read_text()
        assert "To: nikko@admin.test" in mail and "Reply-To: owner@shop.test" in mail and "add a menu page" in mail
        n = db.q1("SELECT COUNT(*) AS n FROM preview_questions WHERE business_id=?", (b["id"],))["n"]
        assert n == 1
        assert c.post(f"/b/{b['token']}/ask", data={"email": "bot@x.test", "message": "spam",
                                                    "website": "http://spam"}).json() == {"ok": True}
        for i in range(4):
            assert c.post(f"/b/{b['token']}/ask", data={"email": "o@shop.test", "message": f"q {i}"}).status_code == 200
        assert c.post(f"/b/{b['token']}/ask", data={"email": "o@shop.test", "message": "q 9"}).status_code == 429
        assert db.q1("SELECT COUNT(*) AS n FROM preview_questions WHERE business_id=?", (b["id"],))["n"] == 5
    finally:
        config.ADMIN_EMAIL = saved
    db.ex("UPDATE preview_questions SET created_at=? WHERE business_id=?",
          (db.iso(db.now() - timedelta(days=config.ASSISTANT_KEEP_DAYS + 1)), b["id"]))
    assistant.remind_owners()
    assert db.q1("SELECT COUNT(*) AS n FROM preview_questions")["n"] == 0

    # the emails point at it (an email can't run a chat itself)
    d = local.live_details(b)
    first = local._pitch(b, d, local.preview_context(b, d), 0)[1]
    second = local._pitch(b, d, local.preview_context(b, d), 1)[1]
    # approved emails (2026-12-11): one link to the page, and a change is one reply away
    assert sum(1 for p in first if p[0] == "link") == 1 and any("Reply with 1 or 2 changes" in str(p) for p in first)
    assert any(p[0] == "link" and p[1] == "Make it yours:" for p in second)
    print("sales Q&A OK")


def test_held_about_and_queue_2026_12_10():
    """A broken About quote (form/cookie text) no longer holds a preview: build() swaps in our own About line, and old
    holds for only that reason are released without a Google call. Visitors and follow-ups go before first emails."""
    from datetime import timedelta
    from unittest import mock
    from creator_audit import copycheck, copywriter
    bs = db.q("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('paid','optout') ORDER BY id LIMIT 3")
    assert len(bs) == 3
    b = bs[0]
    d = local.live_details(b)
    orig = copywriter.tidy_content

    def junky(c):
        c = orig(c)
        c["about"] = "Please fill out the form below and accept our cookies to continue"
        return c
    with mock.patch.object(copywriter, "tidy_content", junky):
        c = local.site_content(b, d)
    assert c["about"].startswith(d["name"]) and "cookies" not in c["about"], c["about"]
    assert copycheck.ABOUT_JUNK not in copycheck.check(c)
    clean = local.site_content(b, d)["about"]  # a good About (ours or their own words) is left as it was
    assert clean and copycheck.ABOUT_JUNK not in copycheck.check(local.site_content(b, d))

    # old holds for only that reason: released even with no Google details calls left this month
    future = db.iso(db.now() + timedelta(days=20))
    for x, reason in ((bs[1], copycheck.ABOUT_JUNK), (bs[2], "The headline is in ALL CAPS")):
        db.ex("UPDATE businesses SET stage='contact_found', hold_reason=?, contact_email=?, emails_sent=0, approved_at=NULL, "
              "first_visit_at=NULL, expires_at=? WHERE id=?", (reason, f"held{x['id']}@shop.test", future, x["id"]))
    saved_auto = config.LOCAL_AUTO_SEND
    config.LOCAL_AUTO_SEND = True
    try:
        with mock.patch.object(local, "details_left", return_value=0),                 mock.patch.object(local, "live_details", side_effect=AssertionError("no Google call")):
            res = local.recheck_held()
    finally:
        config.LOCAL_AUTO_SEND = saved_auto
    assert res["released"] == 1 and res["checked"] == 0, res
    r1 = db.q1("SELECT * FROM businesses WHERE id=?", (bs[1]["id"],))
    r2 = db.q1("SELECT * FROM businesses WHERE id=?", (bs[2]["id"],))
    assert r1["hold_reason"] is None and r1["stage"] == "approved" and r1["approved_at"]
    assert r2["hold_reason"] == "The headline is in ALL CAPS"  # anything else still waits for a person

    # queue: a due visitor note goes out before the waiting first email (one email allowed this pass)
    db.ex("UPDATE businesses SET stage='visited', contact_email='visitq@shop.test', emails_sent=1, first_visit_at=?, "
          "visit_followup_at=NULL, hold_reason=NULL, copy_reviewed=1, last_emailed_at=?, expires_at=? WHERE id=?",
          (db.iso(db.now() - timedelta(days=2)), db.iso(db.now() - timedelta(days=3)), future, b["id"]))
    saved = (config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT, config.PITCH_MAX_PER_PASS, config.LOCAL_VISITOR_FOLLOWUP)
    config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT, config.PITCH_MAX_PER_PASS = (0, 24), 10_000, 1
    config.LOCAL_VISITOR_FOLLOWUP = True
    try:
        res = local.send_emails()
    finally:
        (config.LOCAL_SEND_HOURS, config.OUTREACH_DAILY_SEND_LIMIT, config.PITCH_MAX_PER_PASS,
         config.LOCAL_VISITOR_FOLLOWUP) = saved
    assert res["visitor"] == 1 and res["sent"] == 0, res
    assert db.q1("SELECT emails_sent FROM businesses WHERE id=?", (bs[1]["id"],))["emails_sent"] == 0
    print("held About + queue OK")


def test_pitch_rewrite_2026_12_11():
    """Approved 2026-12-11: Nikko as the sender (Zoho when its password is set, else Resend), follow-ups threaded,
    the change box on the page + changes by reply (Zoho inbox), Nikko makes the change and sends the note, the last
    email keeps the take-down day it names, pictures served from reelkix.com/i/."""
    from datetime import timedelta
    from email.message import EmailMessage
    from unittest import mock
    from creator_audit import emailer, emailshots, replies
    c = TestClient(app)
    bs = db.q("SELECT * FROM businesses WHERE paid_at IS NULL AND stage NOT IN ('paid','optout','expired','skipped') "
              "ORDER BY id LIMIT 3")
    assert len(bs) == 3
    b, other, third = bs
    later = db.iso(db.now() + timedelta(days=20))
    for i, x in enumerate(bs):
        db.ex("UPDATE businesses SET contact_email=?, stage='contacted', emails_sent=1, expires_at=?, hold_reason=NULL, "
              "replied_at=NULL, preview_json=NULL WHERE id=?", (f"pitch{i}@shop.test", later, x["id"]))
    b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))

    # sender: Resend as Nikko until the Zoho password exists; then Zoho, at most PITCH_ZOHO_DAILY a day
    assert local.pitch_sender() == ("Nikko at Reelkix <nikko@notify.reelkix.com>", None)
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"), mock.patch.object(config, "PITCH_RAMP_FROM", "2099-01-01"):  # base shares
        frm, smtp = local.pitch_sender()
        assert frm == "Nikko at Reelkix <nikko@getreelkix.com>" and smtp["via"] == "zoho" and smtp["port"] == 587
        # 2026-12-13: Zoho's share used -> Resend as Nikko; both shares used -> none today
        with mock.patch.object(local, "_zoho_sent_today", return_value=config.PITCH_ZOHO_DAILY):
            assert local.pitch_sender() == ("Nikko at Reelkix <nikko@notify.reelkix.com>", None)
            with mock.patch.object(local, "_resend_pitches_today", return_value=config.PITCH_RESEND_DAILY):
                assert local.pitch_sender() is None
    assert "Not for you? Reply \"no thanks\"" in emailer._footer_business_text("t") and "An offer from" in emailer._footer_business_text("t")

    # the first email's Message-ID threads the rest (our own domain, so the other engine leaves replies alone)
    eid = emailer.send("outreach", b["contact_email"], f"{local._possessive('Shop')} new website", "<p>x</p>", "x",
                       channel_id="place:" + b["place_id"], business=True, msgid_domain=config.PITCH_MSGID_DOMAIN)
    db.update("emails", eid, {"business_id": b["id"]})
    subj, mid = local._thread(b)
    assert subj == "Shop's new website" and mid.endswith("@websites.reelkix.com>")

    # pictures: a stable key per preview, JPEG in email 1, GIF in email 2, none in the last
    key = emailshots.key_for(b["token"])
    assert key == emailshots.key_for(b["token"]) and len(key) == 20 and b["token"] not in key
    with mock.patch.object(config, "EMAIL_SHOTS", True):
        now_key = emailshots._key(b)
        pic = dict(b, shot_key=now_key)
        assert local.shot_url(pic, 0).endswith(f"/i/{now_key}.jpg") and local.shot_url(pic, 1).endswith(".gif")
        assert local.shot_url(dict(b, shot_key=key), 0) is None  # a picture of an older version of their page
        assert local.shot_url(pic, 2) is None and local.shot_url(dict(b, shot_key=None), 0) is None
    assert local._tier(dict(b, site_json=None)) == 0
    assert local._tier(dict(b, site_json=json.dumps({"checks_v": 2, "checks": [{"key": "https", "passed": False}]}))) == 1
    assert local._tier(dict(b, site_json=json.dumps({"checks_v": 2, "checks": [{"key": "https", "passed": True}]}))) == 2

    # the change box: saved, pushed to Nikko, the visitor sees a confirmation; bots and staff views save nothing
    alerts = len(list(config.OUTBOX_DIR.glob("*alert*")))
    r = c.post(f"/b/{b['token']}/change", data={"message": "Use our blue logo color please"},
               headers={"Accept": "application/json"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert c.post(f"/b/{b['token']}/change", data={"message": "spam", "website": "http://x"}).status_code in (200, 303)
    assert c.post(f"/b/{b['token']}/change", data={"message": "just looking", "staff": "1"},
                  follow_redirects=False).status_code == 303
    rows = db.q("SELECT * FROM change_requests WHERE business_id=?", (b["id"],))
    assert len(rows) == 1 and rows[0]["source"] == "page" and rows[0]["status"] == "new"
    assert len(list(config.OUTBOX_DIR.glob("*alert*"))) == alerts + 1
    assert "Change request" in sorted(config.OUTBOX_DIR.glob("*alert*"))[-1].read_text()
    pg = c.get(f"/b/{b['token']}?staff=1&sent=1").text
    assert "update your preview and email you when it" in pg
    assert c.post("/b/nope/change", data={"message": "hi"}).status_code == 404

    # Nikko makes the change in admin: the preview shows it at once, its pictures are made again
    db.update("businesses", b["id"], {"shot_key": key, "shots_at": db.iso()})
    ad = c.get("/admin/local/changes", auth=AUTH).text
    assert "Use our blue logo color please" in ad and "Your change is in" in ad
    assert "Change requests (1)" in c.get("/admin/local", auth=AUTH).text
    r = c.post(f"/admin/local/changes/{b['id']}/save", auth=AUTH, follow_redirects=False,
               data={"tagline": "Fresh nails, done right.", "blurb": "", "about": "", "services": "Gel\nAcrylic",
                     "color": "#1e5ac8"})
    assert r.status_code == 303
    row = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert json.loads(row["preview_json"]) == {"tagline": "Fresh nails, done right.", "services": ["Gel", "Acrylic"],
                                                "color": "#1e5ac8"} and row["shot_key"] is None
    assert "Fresh nails, done right." in _visible(c.get(f"/m/{b['token']}?staff=1").text)  # the headline may set its last words in italics
    # the note goes as a reply in their thread, from the pitch sender, and closes the request
    r = c.post(f"/admin/local/changes/{b['id']}/send", auth=AUTH, follow_redirects=False,
               data={"text": local.change_ready_text(row, {"name": "Shop"})})
    assert r.status_code == 303
    note = db.q1("SELECT * FROM emails WHERE business_id=? ORDER BY id DESC LIMIT 1", (b["id"],))
    assert note["subject"] == "Re: Shop's new website" and note["kind"] == "outreach_followup"
    raw = sorted(config.OUTBOX_DIR.glob("*outreach_followup*"))[-1].read_text()
    assert f"In-Reply-To: {mid}" in raw and "Your change is in" in _plain(raw)
    assert db.q1("SELECT status FROM change_requests WHERE business_id=?", (b["id"],))["status"] == "done"

    # replies to our emails (read from the Zoho inbox): a person -> change request + emails stop; "no thanks" ->
    # opt-out; robots ignored; replies to the other engine's emails left alone
    def reply(frm, body, refs=None, **hdr):
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = frm, "nikko@getreelkix.com", "Re: Shop's new website"
        m["Message-ID"] = f"<r{abs(hash((frm, body)))}@mail.test>"
        if refs:
            m["In-Reply-To"] = m["References"] = refs
        for k, v in hdr.items():
            m[k.replace("_", "-")] = v
        m.set_content(body)
        return m
    assert replies.handle(reply("owner@elsewhere.test", "Can you put the menu first?\n\nOn Tue, Nikko wrote:\n> old",
                                refs=mid)) == "change"
    req = db.q1("SELECT * FROM change_requests WHERE business_id=? ORDER BY id DESC LIMIT 1", (b["id"],))
    assert req["source"] == "reply" and req["message"] == "Can you put the menu first?"
    assert db.q1("SELECT replied_at FROM businesses WHERE id=?", (b["id"],))["replied_at"]
    assert replies.handle(reply("pitch0@shop.test", "I'm away until Monday", refs=mid, Auto_Submitted="auto-replied")) == "auto"
    assert replies.handle(reply("pitch1@shop.test", "No thanks.")) == "optout"
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (other["id"],))["stage"] == "optout"
    assert replies.handle(reply("pitch2@shop.test", "Sure, call me", refs="<abc@getreelkix.com>")) == "other"
    assert replies.handle(reply("stranger@nowhere.test", "hello")) == "other"
    # 2026-12-15 (Nikko: "make sure this constitutes as a opt out"): a polite no counts, also from a colleague's
    # address when Resend changed our Message-ID (found by the preview link quoted below the reply)
    polite = ("Hi Nikko,\n\nThank you for reaching out and sharing this with us! We appreciate you thinking of us, but "
              "we'll have to pass at this time.\n\nThank you again, and we wish you all the best!")
    for yes in (polite, polite.replace("'", "\u2019"), "Thanks, but we are not interested.", "We will pass.", "Please unsubscribe us",
                "Appreciate it but no thank you", "We'll have to pass this time.", "Hi, please take us off your list"):
        assert replies.said_no(yes), yes
    for no in ("Love it! Can you use our blue logo?", "I have to pass this along to my husband first", "How much? We were not "
               "interested before", "I will pass it on to the owner", "Call me tomorrow", "We'll pass your note to the manager"):
        assert not replies.said_no(no), no
    for yes in ("No", "no.", "Nope!", "No\n\nSent from my iPhone", "No\n-Maria", "no\n\nThanks,\nBest regards"):
        assert replies.said_no(yes) and replies.bare_no(yes), yes
    for no in ("No\nChange the color to blue", "No website yet, how much is it?", "No problem, call me", "", "No\n\nHow much?", "No\nThanks, but how much is it?",
               "No\nThank you for asking, please call me at 5", "No\nBest to call me first"):
        assert not replies.bare_no(no), no
    bare = {}
    for tag, seen in (("quiet", None), ("looked", db.iso())):
        bare[tag] = db.insert("businesses", {"place_id": f"bare-{tag}", "token": f"bare-no-{tag}-0123456789", "category": "bakery",
                                             "city": "Austin, TX", "stage": "visited" if seen else "contacted", "emails_sent": 1,
                                             "contact_email": f"{tag}@bare.test", "first_visit_at": seen,
                                             "created_at": db.iso(), "updated_at": db.iso()})
    assert replies.handle(reply("quiet@bare.test", "No.")) == "optout"
    assert replies.handle(reply("looked@bare.test", "No.")) == "change"  # goes to Nikko, the preview stays
    for i in bare.values():
        db.ex("DELETE FROM change_requests WHERE business_id=?", (i,))
        db.ex("DELETE FROM businesses WHERE id=?", (i,))
    tok = "polite-no-test-token-0123456789"
    pid = db.insert("businesses", {"place_id": tok, "token": tok, "category": "bakery", "city": "Austin, TX", "stage": "contacted",
                                   "contact_email": "info@bakery.test", "emails_sent": 2, "created_at": db.iso(), "updated_at": db.iso()})
    quoted = (f"\n\nOn Mon, Dec 14, 2026 at 7:52 AM Nikko at Reelkix <\nnikko@notify.reelkix.com> wrote:\n> Make it yours: "
              f"https://reelkix.com/b/{tok}\n> Not for you? Reply \"no thanks\" and I won't write again")
    ses = "<0100019-abc@us-east-2.amazonses.com>"
    with mock.patch.object(config, "ADMIN_EMAIL", ""):
        assert replies.handle(reply("nikko@getreelkix.com", "no thanks" + quoted, refs=ses)) == "other"  # our own mail
        assert "no thanks" not in replies._text(reply("x@y.test", "Looks great" + quoted)).lower()
        assert replies.handle(reply("faith@bakery.test", polite + quoted, refs=ses)) == "optout"
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (pid,))["stage"] == "optout"
    assert emailer.is_dnc("info@bakery.test") and emailer.is_dnc("faith@bakery.test") and emailer.is_dnc(None, "place:" + tok)
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"):  # Resend emails answer to the mailbox that is read
        assert local.pitch_reply_to(None) == config.ZOHO_ADDR and local.pitch_reply_to({"via": "zoho"}) is None
    assert replies.run() == {"skipped": "ZOHO_APP_PASSWORD not set (replies go to SUPPORT_EMAIL)"}

    # the last email names the take-down day, so sending it doesn't move the day
    exp = db.q1("SELECT expires_at FROM businesses WHERE id=?", (third["id"],))["expires_at"]
    local._mark_contacted(db.q1("SELECT * FROM businesses WHERE id=?", (third["id"],)), "email", extend=False)
    assert db.q1("SELECT expires_at FROM businesses WHERE id=?", (third["id"],))["expires_at"] == exp
    local._mark_contacted(db.q1("SELECT * FROM businesses WHERE id=?", (third["id"],)), "email")
    assert db.q1("SELECT expires_at FROM businesses WHERE id=?", (third["id"],))["expires_at"] != exp
    print("pitch rewrite OK")


def _visible(html: str) -> str:
    import re as _re
    html = _re.sub(r"(?s)<(style|script|title)\b.*?</\1>", " ", html)
    html = _re.sub(r"(?s)<[^>]+>", " ", html)
    return _re.sub(r"\s+", " ", html)


def test_upgrade_2026_12_13():
    """Own photos on previews (live, never stored, credited, daily budget, stock fallback), less filler, real review
    quotes, two senders, top-rated big-ticket businesses first."""
    import re
    from unittest import mock
    from urllib.parse import unquote
    from creator_audit import copycheck, copywriter, emailer, emailshots, places
    from creator_audit.report import env
    c = TestClient(app)
    b = db.q1("SELECT * FROM businesses WHERE (site_json IS NULL OR site_json='') AND paid_at IS NULL "
              "AND stage NOT IN ('optout','expired','skipped') ORDER BY id LIMIT 1")
    db.ex("UPDATE businesses SET category='roofing contractor', city='Denver CO', preview_json=NULL, expires_at=? "
          "WHERE id=?", (db.iso(db.now() + __import__('datetime').timedelta(days=20)), b["id"]))
    b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    refs = [{"name": f"places/{b['place_id']}/photos/ph{i}", "w": 1600, "h": 1200,
             "credit": [{"name": f"Owner {i}", "uri": f"https://maps.google.com/maps/contrib/{i}"}]} for i in range(6)]
    quotes = [
        {"text": "They replaced our roof in two days. Honest quote, fair price and they cleaned up every nail.",
         "author": "Karen Miller", "author_uri": "https://www.google.com/maps/contrib/7", "rating": 5, "when": "2 weeks ago", "lang": "en"},
        {"text": "Very professional and honest. Fair price for the repair and they explained everything.",
         "author": "James Ortega", "author_uri": "https://www.google.com/maps/contrib/8", "rating": 5, "when": "a month ago", "lang": "en"},
        {"text": "BEST ROOFERS EVER!!! Call them now!", "author": "Sam", "author_uri": "", "rating": 5, "when": "", "lang": "en"},
        # a third review naming it: "known for" needs 3 (2026-12-15)
        {"text": "Honest people, fair price!", "author": "Lena", "author_uri": "", "rating": 5, "when": "", "lang": "en"},
        {"text": "Terrible, never called back about the estimate after two weeks of waiting.", "author": "Pat Lee",
         "author_uri": "", "rating": 1, "when": "", "lang": "en"},
    ]
    d = {"place_id": b["place_id"], "name": "Summit Peak Roofing", "address": "4410 W 38th Ave, Denver, CO 80212, USA",
         "postal": {"city": "Denver", "state": "CO"}, "phone": "(303) 555-0142", "website": None, "rating": 4.8,
         "reviews": 127, "hours": [f"{x}: 7:00 AM – 6:00 PM" for x in ("Monday", "Tuesday", "Wednesday", "Thursday",
                                    "Friday", "Saturday", "Sunday")], "photos": 6, "maps_uri": "https://maps.google.com/?cid=9",
         "type": "roofing_contractor", "type_label": "Roofing contractor", "status": "OPERATIONAL",
         "photo_refs": refs, "review_quotes": quotes}

    # Google content that must stay live: the cached/non-view copy never has photo names or reviews
    pc = places.client()
    assert pc.details(b["place_id"])["photo_refs"] == [] and pc.details(b["place_id"])["review_quotes"] == []
    assert "photo_refs" in pc.details(b["place_id"], live=True)
    assert local.site_content(b, d)["photo_source"] == "stock"  # not a view (e.g. emails, checks): stock photos only

    # a view: their own Google photos through our route, each credited, plus Google Maps attribution
    cv = local.site_content(b, d, view=True)
    assert cv["photo_source"] == "google" and len(cv["photos"]) == 6
    assert all(p.startswith(f"/m/{b['token']}/photo?n=") for p in cv["photos"]) and cv["photo_credits"][0][0]["name"] == "Owner 0"
    with mock.patch.object(local, "live_details", return_value=d):
        r = c.get(f"/m/{b['token']}")
    assert r.status_code == 200 and 'translate="no">Google Maps' in r.text and "Owner 0" in r.text and "Owner 5" in r.text
    assert 'property="og:image"' not in r.text  # link previews must not pull Google photos
    # the photo route: signed names only, fetched now, never cached
    src = cv["photos"][0].replace("&amp;", "&")
    n, sig = re.search(r"n=([^&]+)&s=(\w+)", src).groups()
    before = places.photos_left_today()
    pr = c.get(src, follow_redirects=False)
    assert pr.status_code == 302 and "googleusercontent.com" in pr.headers["location"]
    assert pr.headers["cache-control"] == "no-store" and places.photos_left_today() == before - 1
    assert c.get(f"/m/{b['token']}/photo?n={n}&s={'0' * 24}", follow_redirects=False).status_code == 404
    other = unquote(n).replace("ph0", "ph9")
    assert c.get(f"/m/{b['token']}/photo?n={other}&s={sig}", follow_redirects=False).status_code == 404
    # budget: the day's photo calls used up -> the page uses stock photos, the route has no picture (never ours under a
    # photographer's name; the page takes the frame away)
    with mock.patch.object(config, "PLACES_DAILY_CAP_PHOTOS", config.PLACES_DAILY_CAP_PHOTOS - places.photos_left_today()):
        assert places.photos_left_today() == 0
        assert local.site_content(b, d, view=True)["photo_source"] == "stock"
        pr = c.get(src, follow_redirects=False)
        assert pr.status_code == 404
    # fewer than 2 photos -> stock for the trade (roofing pictures for a roofer)
    one = {**d, "photo_refs": refs[:1]}
    co = local.site_content(b, one, view=True)
    assert co["photo_source"] == "stock" and co["hero_photo"] == "/m/_stock/roof-1.jpg"
    st = c.get("/m/_stock/roof-1.jpg")
    assert st.status_code == 200 and st.headers["content-type"] == "image/jpeg" and st.content[:2] == b"\xff\xd8"
    assert c.get("/m/_stock/..%2Fsecret.jpg").status_code == 404 and c.get("/m/_stock/nope-1.jpg").status_code == 404
    for theme in local.THEMES:  # every theme has its pictures (health: only dentists, see stock_key)
        k = local.stock_key(theme, "dentist" if theme == "health" else "")
        assert k and (local.STOCK_DIR / f"{k}-1.jpg").is_file() and (local.STOCK_DIR / f"{k}-2.jpg").is_file(), theme
    assert local.stock_key("health", "veterinarian") is None
    assert local.stock_key("trades", "hvac contractor") == "hvac" and local.stock_key("food", "mexican restaurant") == "food"
    # emailed pictures are stored files: stock only, inlined (the capture has no server)
    html, _ = emailshots.site_html(b, d)
    assert "/photo?" not in html and "googleusercontent" not in html and "data:image/jpeg;base64," in html
    assert "Sample photo" in html
    # the redesign lane keeps their own logo and photos
    site = {"score": 40, "checks": [], "paragraphs": [], "photos": ["https://their.site/a.jpg", "https://their.site/b.jpg"],
            "logo": "https://their.site/logo.png"}
    rb = dict(b, site_json=json.dumps(site))
    cr = local.site_content(rb, d, view=True)
    assert cr["photos"] == site["photos"] and cr["photo_source"] is None and cr["logo"] == site["logo"]

    # filler: the rating at most twice, the town not on every line, real reviews quoted with a first name
    page = env.get_template("site2.html").render(c=cv, mock=True, preview_link="#", assist=None)
    text = _visible(page)
    assert text.count("4.8") <= 2, text.count("4.8")
    assert text.replace(d["address"], "").count("Denver") <= 3, text.count("Denver")  # eyebrow, About, "Find us in"
    assert "Based in" not in text and "Right here in" not in text and "Local to" not in text
    assert len(cv["quotes"]) == 2 and {q["name"] for q in cv["quotes"]} == {"Karen", "James"}
    assert "Karen" in text and "Miller" not in text and "BEST ROOFERS" not in text and "Terrible" not in text
    assert "word for word" in text and "Google review" in text
    assert cv["headline"].startswith("Roofing contractor known for") and "fair prices" in cv["headline"]
    assert any(w["title"].startswith("Customers mention") for w in cv["why"])
    assert copycheck.check(cv) == [], copycheck.check(cv)
    assert copycheck.rating_mentions(cv) <= 1 and copycheck.town_mentions(cv) <= 2
    bad = dict(cv, trust=[{"icon": "star", "text": "4.8 stars"}], why=cv["why"] + [{"icon": "home", "title": "Based in Denver",
                                                                                     "text": "Right here in Denver."}])
    probs = copycheck.check(bad)
    assert any("rating is repeated" in p for p in probs) and any("town name is repeated" in p for p in probs), probs
    # without live reviews the headline is still theirs when their own site says a year; else the trade line
    assert copywriter.build(name="X Roofing", theme_key="trades", category="roofing contractor",
                            site={"paragraphs": ["We have been in business since 1998."]})["headline"] == "Roofing contractor since 1998."

    # two senders: Zoho (10) and Resend (15) take turns, then none for the day
    used = {"z": 0, "r": 0}
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"), mock.patch.object(config, "PITCH_RAMP_FROM", "2099-01-01"), \
            mock.patch.object(local, "_zoho_sent_today", side_effect=lambda: used["z"]), \
            mock.patch.object(local, "_resend_pitches_today", side_effect=lambda: used["r"]):
        order = []
        while (snd := local.pitch_sender()) is not None and len(order) < 40:
            k = "z" if snd[1] else "r"
            used[k] += 1
            order.append(k)
    assert order.count("z") == config.PITCH_ZOHO_DAILY == 10 and order.count("r") == config.PITCH_RESEND_DAILY == 15
    assert order[:2] == ["z", "r"] and "zzz" not in "".join(order)  # spread out, not one mailbox in a burst
    assert config.PITCH_ZOHO_DAILY + config.PITCH_RESEND_DAILY <= config.OUTREACH_DAILY_SEND_LIMIT
    # Resend count: website emails only (pitch rows carry the business), Zoho rows not counted
    n0 = local._resend_pitches_today()
    e1 = emailer.send("outreach", "r1@shop.test", "s", "<p>x</p>", "x", channel_id="place:r1", business=True)
    db.update("emails", e1, {"business_id": b["id"]})
    assert local._resend_pitches_today() == n0 + 1

    # queue: 4.7+ with many reviews in a big-ticket trade first, then either one, then the rest
    assert local.top_rated({"rating": 4.8, "reviews": 127}) and not local.top_rated({"rating": 4.6, "reviews": 300})
    assert not local.top_rated({"rating": 4.9, "reviews": 5})
    assert local.big_ticket("roofing contractor") and local.big_ticket("restaurant") and not local.big_ticket("nail salon")
    rows = [{"category": "nail salon", "top_rated": 1, "site_json": None, "checks_json": "[]"},
            {"category": "plumber", "top_rated": 0, "site_json": None, "checks_json": "[]"},
            {"category": "barber shop", "top_rated": 0, "site_json": None, "checks_json": "[]"},
            {"category": "roofing contractor", "top_rated": 1, "site_json": json.dumps({"checks": []}), "checks_json": "[]"},
            {"category": "hvac contractor", "top_rated": 1, "site_json": None, "checks_json": "[]"},
            # built before top_rated existed: the stored audit yes/no stands in
            {"category": "electrician", "top_rated": None, "site_json": None,
             "checks_json": json.dumps([{"key": "rating", "passed": True}, {"key": "reviews", "passed": True}])}]
    got = [r["category"] for r in sorted(rows, key=local.queue_key)]
    with mock.patch.object(config, "NEED_FIRST_FROM", "2099-01-01"):  # before need-first starts: the same order
        assert [r["category"] for r in local.queue_order(rows)] == got
    assert got == ["hvac contractor", "electrician", "roofing contractor", "nail salon", "plumber", "barber shop"], got
    # scan stores the yes/no only (never the rating) and keeps the review floor
    assert "top_rated" in dict(db.q1("SELECT * FROM businesses LIMIT 1")).keys()
    assert not set(dict(db.q1("SELECT * FROM businesses LIMIT 1")).keys()) & {"rating", "reviews", "photo_refs"}
    with mock.patch.object(config, "LOCAL_MIN_REVIEWS", 10_000):
        st = local.daily_scan(1)
        assert st.get("kept", 0) == 0
    print("upgrade 2026-12-13 OK")


def test_design_2026_12_14():
    """The premium redesign: every theme loads a real Google font spec (Archivo has no opsz axis: asking for one broke
    the font), headings set their last words in the italic serif without changing the words, their initials stand in
    for a missing logo, and the page keeps every section the tests above rely on."""
    import re
    from creator_audit import copywriter
    from creator_audit.report import env
    for theme, pal in copywriter.PALETTES.items():
        c = copywriter.build(name="Blue Fox & Sons Roofing", theme_key=theme, category="roofing contractor",
                             phone="(303) 555-0100", maps_uri="https://maps.google.com/?cid=1", rating=4.8, reviews=50)
        page = env.get_template("site2.html").render(c=c, mock=True, preview_link="#", assist=None)
        font = re.search(r'href="(https://fonts.googleapis.com/css2\?[^"]+)"', page).group(1)
        fam = pal[3].replace(" ", "+")
        assert f"family={fam}:" in font and "Instrument+Serif" in font, (theme, font)
        if pal[3] != "Fraunces":
            assert "opsz,wght@9..144" not in font.split(f"family={fam}:")[1].split("&")[0], (theme, font)
        assert '<span class="mono" aria-hidden="true">BF</span>' in page, theme
        assert "<em>" in page.split("<h1")[1].split("</h1>")[0], theme
        text = _visible(page)
        assert c["headline"] in text and "Blue Fox & Sons Roofing" in text.replace("&amp;", "&"), theme
        for need in ('id="services"', 'id="about"', 'id="visit"', 'class="bar"', 'class="hero', "data-open" if c["hours"] else ""):
            assert need in page, (theme, need)
    print("design 2026-12-14 OK")


def test_plain_terms_2026_12_14():
    """Nikko 2026-12-14: the price is a year online with their own .com; half the first emails say so plainly (new
    subject too), the offer page and Q&A say it, buyers get a 1-page getting-seen plan, and Nikko hears 30 days
    before a paid year ends."""
    from unittest import mock
    import re
    from creator_audit import assistant, bizpdf, sitepub
    config.PITCH_AB = True
    rows = db.q("SELECT * FROM businesses WHERE contact_email IS NOT NULL ORDER BY id LIMIT 6")
    odd = next(r for r in rows if r["id"] % 2 == 1)
    even = next(r for r in rows if r["id"] % 2 == 0)
    d = {"name": "Summit Peak Roofing", "rating": 4.8, "reviews": 127, "hours": ["Monday: 7:00 AM – 6:00 PM"],
         "phone": "(303) 555-0142", "maps_uri": "https://maps.google.com/?cid=9", "type": "roofing_contractor",
         "photos": 4, "website": None}
    ctx_o, ctx_e = local.preview_context(odd, d), local.preview_context(even, d)
    sb, _, tb = local._business_email(odd, d, ctx_o, 0, None)
    sa, _, ta = local._business_email(even, d, ctx_e, 0, None)
    assert local.pitch_variant(odd) == "b" and local.pitch_variant(even) == "a"
    assert sb == "I built Summit Peak Roofing a website" and sa == "Summit Peak Roofing's new website"
    assert "online for you for a full year" in tb and "nothing technical" in tb and "1-page plan" in tb
    assert "no login, nothing to download" in tb and f"${config.PRICE_WEBSITE // 100}" in tb
    assert "1-page plan" not in ta and "no monthly fee" in ta  # the shorter version
    assert "online for you for a full year" in local._business_email(odd, d, ctx_o, 1, None)[2]
    with mock.patch.object(config, "PITCH_AB", False):
        assert local.pitch_variant(odd) == "a"
    # the offer page and its Q&A
    c = TestClient(app)
    live = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('optout','expired','skipped','paid') AND paid_at IS NULL "
                 "ORDER BY id DESC LIMIT 1")
    page = c.get(f"/b/{live['token']}?staff=1").text
    assert "online for a full year" in page and "good with computers" in page, live["stage"]
    with mock.patch.object(config, "DOMAIN_INCLUDED", True):
        kb = assistant.sales_knowledge(odd, name=d["name"], price=24900, full_price=29900, offer_until=None,
                                       pro_price=None, expires=None, redesign=False, staff=True)
        assert "your own .com (first year included, yours to keep)" in local._business_email(odd, d, ctx_o, 0, None)[2]
    by = {t["id"]: t["a"] for t in kb["topics"]}
    assert "full year" in by["renew"] and "yours to keep" in by["own"] and "full year" in by["monthly"]
    # the 1-page plan: their own checks, their trade's channels, three priorities, one page
    sc, ch = local.run_checks(d, None)
    plan = local.seen_plan("trades", local.insights(d, ch, "roofing contractor", "Denver"))
    assert len(plan["priorities"]) == 3 and plan["priorities"][0][0] == "Put your new website everywhere"
    assert any("Nextdoor" in how for _, how in plan["channels"])
    pdf = bizpdf.render("Summit Peak Roofing", "Denver", plan, "https://reelkix.com/s/x", False, "roofing contractor")
    assert pdf[:4] == b"%PDF" and pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") == 1, "the plan must fit on one page"
    # 30 days before a paid year ends, Nikko gets one alert per site
    db.insert("sites", {"slug": "year-test", "status": "live", "created_at": db.iso(),
                        "live_at": db.iso(db.now() - __import__("datetime").timedelta(days=340))})
    with mock.patch("creator_audit.emailer.alert") as al:
        assert sitepub.year_alerts() >= 1 and sitepub.year_alerts() == 0
    assert "Email the owner about the next year" in al.call_args.args[1]
    print("plain terms 2026-12-14 OK")


def test_need_first_2026_12_14():
    """Nikko 2026-12-14: businesses down to 2.5 stars, most in need first with the rating bands taking turns, who buys
    counted by band, and more sends a day that grow each week and fall back after bounces or a spam mark."""
    import datetime as dt
    from unittest import mock
    assert local.rating_band({"rating": 2.7}) == "low" and local.rating_band({"rating": 4.2}) == "mid"
    assert local.rating_band({"rating": 4.8}) == "top" and local.rating_band({}) is None
    # queue: no website first, then broken sites, then modern; inside, mid / low / top / unknown take turns
    broken = json.dumps({"checks_v": 2, "checks": [{"key": "https", "passed": False}]})
    modern = json.dumps({"checks_v": 2, "checks": [{"key": "https", "passed": True}]})

    def row(n, band, site=None, cat="nail salon", top=0):
        return {"n": n, "category": cat, "top_rated": top, "rating_band": band, "site_json": site, "checks_json": "[]"}
    rows = [row("m-top", "top", modern), row("n-top", "top"), row("n-mid1", "mid"), row("n-mid2", "mid"),
            row("b-low", "low", broken), row("n-low", "low"), row("n-old", None), row("n-mid-roof", "mid", cat="roofing"),
            row("n-oldtop", None, top=1)]
    with mock.patch.object(config, "NEED_FIRST_FROM", "2000-01-01"):
        got = [r["n"] for r in local.queue_order(rows)]
    assert got == ["n-mid-roof", "n-low", "n-top", "n-old", "n-mid1", "n-oldtop", "n-mid2", "b-low", "m-top"], got
    # 2026-12-22: inside a band, company addresses and restaurants first (they are the ones that click); need still leads
    def mail(n, addr, cat="nail salon", site=broken):
        return {**row(n, "mid", site, cat), "contact_email": addr}
    rows = [mail("gmail", "a@gmail.com"), mail("own", "a@shop.example"), mail("roof-gmail", "a@yahoo.com", "roofing contractor"),
            mail("rest-gmail", "b@gmail.com", "restaurant"), mail("rest-own", "a@cafe.example", "restaurant"),
            mail("nosite-gmail", "c@gmail.com", site=None)]
    with mock.patch.object(config, "NEED_FIRST_FROM", "2000-01-01"):
        got = [r["n"] for r in local.queue_order(rows)]
    assert got == ["nosite-gmail", "rest-own", "rest-gmail", "own", "roof-gmail", "gmail"], got
    # new scans skip under the floor
    with mock.patch.object(config, "LOCAL_MIN_RATING", 9.0), mock.patch.object(local, "_searches_today", return_value=0):
        st = local.daily_scan(max_searches=1)
    assert st.get("kept", 0) == 0, st
    assert "rating_band" in dict(db.q1("SELECT * FROM businesses LIMIT 1")).keys()
    # a band missing at the email is recorded when the preview opens, and never overwritten
    b = db.q1("SELECT * FROM businesses ORDER BY id LIMIT 1")
    db.ex("UPDATE businesses SET rating_band=NULL WHERE id=?", (b["id"],))
    for d, want in (({}, None), ({"rating": 2.9}, "low"), ({"rating": 4.9}, "low")):
        local.fill_band(local.get(b["token"]), d)
        assert db.q1("SELECT rating_band r FROM businesses WHERE id=?", (b["id"],))["r"] == want
    db.ex("UPDATE businesses SET rating_band=? WHERE id=?", (b["rating_band"], b["id"]))

    # send caps: base before the ramp, +5 a week from its first day up to the max, base again after a spam mark
    def when(*a):
        return mock.patch.object(db, "now", return_value=dt.datetime(*a, 15, tzinfo=dt.timezone.utc))
    with mock.patch.object(config, "PITCH_RAMP_FROM", "2026-12-15"), \
            mock.patch.object(local, "_pitch_health", return_value=(100, 1, 0)):
        with when(2026, 12, 14):
            assert local.pitch_caps() == (config.PITCH_ZOHO_DAILY, config.PITCH_RESEND_DAILY) == (10, 15)
        with when(2026, 12, 15):
            assert local.pitch_caps() == (15, 20)
        with when(2026, 12, 22):
            assert local.pitch_caps() == (20, 25)
        with when(2027, 2, 1):
            assert local.pitch_caps() == (25, 25)
            assert sum(local.pitch_caps()) <= 70  # inside cron.yml's OUTREACH_DAILY_SEND_LIMIT
            with mock.patch.object(local, "_pitch_health", return_value=(100, 0, 1)):
                assert local.pitch_caps() == (10, 15)
            with mock.patch.object(local, "_pitch_health", return_value=(100, 4, 0)):
                assert local.pitch_caps() == (10, 15)
            with mock.patch.object(local, "_pitch_health", return_value=(10, 2, 0)):  # too few sends to judge
                assert local.pitch_caps() == (25, 25)
    sent, bounces, spam = local._pitch_health()
    assert sent >= 0 and bounces >= 0 and spam >= 0
    cron = open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "cron.yml"), encoding="utf-8").read()
    assert 'OUTREACH_DAILY_SEND_LIMIT: "70"' in cron and 'LOCAL_MIN_RATING: "2.5"' in cron
    print("need first 2026-12-14 OK")


def test_price_test_2027_01():
    """Nikko 2026-12-14: from Jan 1 (after the holiday price) half the businesses first emailed are quoted $399, half
    $299, split by id // 2 (not the wording A/B's id % 2). The quote is stored at the first email, and the emails,
    the preview page and the checkout all use it."""
    from unittest import mock
    c = TestClient(app)
    later = "2099-01-01T00:00:00+00:00"
    with mock.patch.object(config, "PRICE_TEST_FROM", later):
        assert not local.price_test_on()
        assert local.website_price({"id": 2, "price_cents": None}, assign=True) == config.PRICE_WEBSITE
    # Nikko cancelled it on 2026-12-22, before it began: $299 for everyone. The code stays tested in case it is wanted again.
    with mock.patch.object(config, "PRICE_TEST_FROM", "2000-01-01T00:00:00+00:00"):
        assert config.PRICE_TEST is False and not local.price_test_on()
        assert local.website_price({"id": 2, "price_cents": None}, assign=True) == config.PRICE_WEBSITE
    with mock.patch.object(config, "PRICE_TEST", True), \
            mock.patch.object(config, "PRICE_TEST_FROM", "2000-01-01T00:00:00+00:00"):
        assert local.price_arm({"id": 2}) == "high" and local.price_arm({"id": 4}) == "base"
        assert {local.price_arm({"id": i}) for i in (1, 3)} == {"base", "high"}  # independent of odd/even
        assert local.website_price({"id": 2, "price_cents": None}, assign=True) == config.PRICE_WEBSITE_HIGH == 39900
        assert local.website_price({"id": 4, "price_cents": None}, assign=True) == config.PRICE_WEBSITE
        assert local.website_price({"id": 2, "price_cents": None}) == config.PRICE_WEBSITE  # not assigned until emailed
        assert local.website_price({"id": 4, "price_cents": 39900}) == 39900  # a stored quote always stands
        # the first email stores the quote, and says it
        b = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('optout','expired','skipped','paid') AND paid_at IS NULL "
                  "AND contact_email IS NOT NULL ORDER BY id DESC LIMIT 1")
        db.ex("UPDATE businesses SET stage='approved', emails_sent=0, approved_at=?, hold_reason=NULL, price_cents=NULL, "
              "copy_reviewed=1, replied_at=NULL, first_visit_at=NULL, offer_ends_at=NULL WHERE id=?", (db.iso(), b["id"]))
        db.ex("DELETE FROM dnc WHERE lower(email)=?", (b["contact_email"].lower(),))
        with mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10_000), \
                mock.patch.object(config, "PITCH_RESEND_DAILY", 10_000), mock.patch.object(config, "PITCH_MAX_PER_PASS", 0), \
                mock.patch.object(local, "queue_order", side_effect=lambda rows: [r for r in rows if r["id"] == b["id"]]), \
                mock.patch.object(local, "is_expired", return_value=False):
            local.send_due(ignore_hours=True)
        bb = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
        assert bb["emails_sent"] == 1, dict(bb)
        want = config.PRICE_WEBSITE_HIGH if local.price_arm(bb) == "high" else config.PRICE_WEBSITE
        assert bb["price_cents"] == want
        # a $399 quote: emails, preview page and checkout all say $399
        db.ex("UPDATE businesses SET price_cents=39900, stage='contacted' WHERE id=?", (b["id"],))
        bb = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
        assert "$399" in local._price_line(None, "a", bb) and "$399" in local.plain_terms("X", None, bb)
        d = {"name": "Summit Peak Roofing", "rating": 4.8, "reviews": 127, "phone": "(303) 555-0142",
             "maps_uri": "https://maps.google.com/?cid=9", "type": "roofing_contractor", "photos": 4, "website": None}
        assert "$399" in local._business_email(bb, d, local.preview_context(bb, d), 1, None)[2]  # email 2 states the price
        page = c.get(f"/b/{bb['token']}?staff=1").text
        assert "$399" in page
        r = c.post("/checkout", data={"tier": "website", "ref": bb["token"], "email": "q@shop.test"},
                   follow_redirects=False)
        assert r.status_code == 303, r.text
        o = db.q1("SELECT * FROM orders WHERE business_id=? ORDER BY id DESC LIMIT 1", (b["id"],))
        assert o["price_cents"] == 39900
        # first emailed after the holiday: no $50 off that its emails never mentioned; before: what was said stands
        with mock.patch.object(config, "EMAIL_OFFER_CENTS", 5000), mock.patch.object(config, "HOLIDAY_ENDS", "2000-01-01T00:00:00+00:00"):
            late = dict(bb, price_cents=39900, offer_ends_at=None, paid_at=None)
            assert local.email_offer(late) is None and local._offer_for_email(late, False) is None
            old = dict(late, price_cents=None)
            assert local.email_offer(old)["cents"] == 5000 and local._offer_for_email(old, False)["ends"] is None
    print("price test 2027-01 OK")


def test_short_first_2026_12_15():
    """Nikko 2026-12-15 ("Yes do the test"): half the first emails (id // 4 odd) are the short plain email: about 45
    words, no picture, no price, one link, a yes/no question; the other half stay as they are."""
    from unittest import mock
    rows = db.q("SELECT * FROM businesses WHERE contact_email IS NOT NULL ORDER BY id")
    short = next(r for r in rows if (r["id"] // 4) % 2 == 1)
    long_ = next(r for r in rows if (r["id"] // 4) % 2 == 0)
    d = {"name": "Rossi Roofing", "rating": 4.8, "reviews": 212, "hours": ["Monday: 7:00 AM - 6:00 PM"],
         "phone": "(918) 555-0142", "maps_uri": "https://maps.google.com/?cid=9", "type": "roofing_contractor",
         "photos": 4, "website": None}
    with mock.patch.object(config, "PITCH_SHORT_TEST", True), mock.patch.object(config, "PITCH_SHORT_FROM", "2000-01-01"):
        assert local.short_first(short) and not local.short_first(long_)
        for site in (None, {"domain": "rossiroofing.com", "checks": []}):
            ctx = dict(local.preview_context(short, d), site=site)
            subj, html, text = local._business_email(short, d, ctx, 0, {"cents": 5000, "ends": db.now(), "holiday": True},
                                                     True, "https://x.test/shot.jpg")
            assert subj == "Rossi Roofing website", subj
            assert "<img" not in html and "$" not in text and "holiday" not in text.lower()
            assert html.count("<a ") == 1 and "Want me to put it live for you?" in text and text.endswith("Nikko")
            assert len(text.split()) <= 60, len(text.split())
            opener = ("came across you on Google Maps and made you a new website" if site else
                      "Your Google listing has no website button, so I made you one.")
            assert opener in text
        # follow-ups and the other half are unchanged
        ctx = local.preview_context(short, d)
        assert "$" in local._business_email(short, d, ctx, 1, None)[2]
        assert local._business_email(long_, d, local.preview_context(long_, d), 0, None)[0] != "Rossi Roofing website"
    with mock.patch.object(config, "PITCH_SHORT_FROM", "2099-01-01"):
        assert not local.short_first(short)


def test_a_click_always_gets_their_site_2026_12_15():
    """The emailed link: the waiting page gets the picture of their site, opening it is counted even when they leave
    before the preview loads, and the page opens on the name alone when Google's monthly full calls are used up."""
    from unittest import mock
    from creator_audit import places
    c, tok, n = TestClient(app), "click-test-token-0123456789", db.iso()
    bid = db.insert("businesses", {"place_id": "ChIJclicktest0123456789", "token": tok, "category": "nail salon", "city": "Tampa FL",
                                   "stage": "contacted", "contact_email": "c@click.test", "emails_sent": 1, "created_at": n, "updated_at": n})
    b = local.get(tok)
    with mock.patch.object(config, "WAKE_LINKS", True):
        assert local.preview_link(b) == f"{config.BASE_URL}/go/#/b/{tok}"
        db.update("businesses", bid, {"shot_key": "abc123"})
        link = local.preview_link(local.get(tok))
        assert link == f"{config.BASE_URL}/go/?i=abc123#/b/{tok}"
        html, text = local._compose([("link", "See it:", link, "")])
        assert f"/b/{tok}</a>" in html and "?i=abc123#/b/" in html and "go/?i" not in html.split("</a>")[0].split(">")[-1]
        assert link in text
    assert c.get("/healthz?p=/b/" + tok).json() == {"ok": True} and c.get("/healthz?p=nonsense").json() == {"ok": True}
    row = local.get(tok)
    assert row["link_opened_at"] and not row["first_visit_at"] and row["stage"] == "contacted"
    with mock.patch.object(local, "live_details", return_value=None):
        r = c.get(f"/b/{tok}")
        assert r.status_code == 200 and "ready to go live" in r.text and "opening hours" not in r.text.lower().split("questions")[0]
        assert c.get(f"/m/{tok}").status_code == 200
    assert local.get(tok)["first_visit_at"]
    db.ex("DELETE FROM businesses WHERE id=?", (bid,))


def test_dead_domains_2026_12_15():
    """Nikko 2026-12-15 ("Yes, add it"): a cold email never goes to a domain that can't receive mail. Both resolvers
    must agree; DNS trouble never drops anyone; it isn't counted as a bounce. (No network: the answers are faked.)"""
    from unittest import mock
    from creator_audit import emailer, mailcheck
    g, cf = mailcheck.RESOLVERS
    zone = {("good.test", "MX"): (0, ["10 mx.good.test."]), ("mx.good.test", "A"): (0, ["1.2.3.4"]),
            ("nomail.test", "MX"): (0, ["0 ."]), ("badmx.test", "MX"): (0, ["5 gone.badmx.test."]),
            ("webonly.test", "MX"): (0, []), ("webonly.test", "A"): (0, ["1.2.3.4"]),
            ("slow.test", "MX"): None, ("broken.test", "MX"): (2, [])}
    ask = lambda r, n, t: zone.get((n, t), (3, []))  # noqa: E731
    split = lambda r, n, t: ask(r, n, t) if r == g else (0, ["1 mx.good.test."]) if t == "MX" else (0, ["1.2.3.4"])  # noqa: E731
    with mock.patch.object(mailcheck, "_cache", {}), mock.patch.object(mailcheck, "_ask", side_effect=ask) as asked:
        want = {"good.test": "ok", "gone.test": "dead", "nomail.test": "dead", "badmx.test": "dead",
                "webonly.test": "no_mx", "slow.test": "unknown", "broken.test": "unknown", "gmail.com": "ok"}
        assert {d: mailcheck.status("Info@" + d.upper()) for d in want} == want
        assert all("@" not in str(c) for c in asked.call_args_list)  # the domain only, never the address
        n = asked.call_count
        mailcheck.status("other@good.test"), mailcheck.status("x@gone.test")
        assert asked.call_count == n  # remembered
    with mock.patch.object(mailcheck, "_cache", {}), mock.patch.object(mailcheck, "_ask", side_effect=split):
        assert mailcheck.status("x@gone.test") == "ok"  # one resolver says no, the other finds it
    on = lambda: (mock.patch.object(mailcheck, "_cache", {}), mock.patch.object(mailcheck, "_ask", side_effect=ask),  # noqa: E731
                  mock.patch.object(config, "EMAIL_DOMAIN_CHECK", True), mock.patch.object(config, "SMTP_HOST", "smtp.test"))
    a, b_, c_, d_ = on()
    ids = []
    try:
        with a, b_, c_, d_, mock.patch.object(emailer.smtplib, "SMTP") as smtp:
            before, health = db.q1("SELECT COUNT(*) n FROM emails")["n"], local._pitch_health()
            try:
                emailer.send("outreach", "info@gone.test", "s", "<p>x</p>", "x")
                raise AssertionError("sent to a dead domain")
            except emailer.SendBlocked:
                pass
            assert not smtp.called and db.q1("SELECT COUNT(*) n FROM emails")["n"] == before
            assert emailer.is_dnc("info@gone.test")
            assert not emailer.block_dead_domain("x@slow.test") and not emailer.is_dnc("x@slow.test")
            # the website send pass drops the business before it spends a send, a pause or a Google call
            tok = "dead-domain-test"
            ids.append(db.insert("businesses", {"place_id": tok, "token": tok, "category": "roofing", "city": "Austin, TX",
                                                "stage": "approved", "contact_email": "hi@badmx.test", "approved_at": db.iso(),
                                                "emails_sent": 0, "created_at": db.iso(), "updated_at": db.iso()}))
            me = db.q1("SELECT * FROM businesses WHERE id=?", (ids[0],))
            with mock.patch.object(local, "queue_order", return_value=[me]), \
                    mock.patch.object(local, "in_local_send_hours", return_value=True), \
                    mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10 ** 6), \
                    mock.patch.object(config, "LOCAL_FOLLOWUP_DAILY", 0), \
                    mock.patch.object(config, "LOCAL_VISITOR_FOLLOWUP", False), \
                    mock.patch.object(local, "_email_details", side_effect=AssertionError("no Google call")):
                res = local.send_emails(weekdays_only=False)
            assert res["dead_domain"] == 1 and res["sent"] == 0, res
            assert db.q1("SELECT stage FROM businesses WHERE id=?", (ids[0],))["stage"] == "skipped"
            assert local._pitch_health()[1:] == health[1:]  # not a bounce
    finally:
        for i in ids:
            db.ex("DELETE FROM businesses WHERE id=?", (i,))
        db.ex("DELETE FROM dnc WHERE email IN ('info@gone.test','hi@badmx.test')")


def test_website_share_2026_12_14():
    """Nikko 2026-12-14 ("Yes, fix it"): creator emails took 60 of the 70 shared sends in one morning pass and no
    website first email went out. Until 11 a.m. Pacific on weekdays, creator and ad emails leave website emails
    their share of the day (up to 25, never more than today's website caps), and only while website emails wait."""
    from unittest import mock
    from creator_audit import outreach
    tok = "share-test-" + str(db.q1("SELECT COUNT(*) n FROM businesses")["n"])
    bid = db.insert("businesses", {"place_id": tok, "token": tok, "category": "roofing", "city": "Austin, TX", "stage": "approved",
                                   "contact_email": "share@example.test", "approved_at": db.iso(), "emails_sent": 0,
                                   "created_at": db.iso(), "updated_at": db.iso()})
    try:
        start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
        done = db.q1("SELECT COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND kind IN ('outreach','outreach_followup') "
                     "AND status IN ('sent','pending') AND created_at>=?", (start,))["n"]
        with mock.patch.object(local, "pitch_caps", return_value=(10, 15)), \
                mock.patch.object(local, "local_weekday", return_value=0):
            with mock.patch.object(local, "local_hour", return_value=10):
                assert local.website_sends_held() == max(0, 25 - done)
                with mock.patch.object(config, "OUTREACH_WEBSITE_RESERVE", 0):
                    assert local.website_sends_held() == 0
                with mock.patch.object(local, "pitch_caps", return_value=(5, 5)):
                    assert local.website_sends_held() == max(0, 10 - done)
            with mock.patch.object(local, "local_hour", return_value=14):  # last website window has closed
                assert local.website_sends_held() == 0
        with mock.patch.object(local, "local_weekday", return_value=5), mock.patch.object(local, "local_hour", return_value=10):
            assert local.website_sends_held() == 0  # no website emails on weekends
        # creator emails see less room while the share is held
        with mock.patch.object(local, "website_sends_held", return_value=config.OUTREACH_DAILY_SEND_LIMIT), \
                mock.patch.object(outreach, "_sent_today", return_value=0):
            assert outreach.send_due(ignore_hours=True)["sent"] == 0
        # 2026-12-14 (Nikko): creator emails are the fewest: none past OUTREACH_CREATOR_DAILY
        with mock.patch.object(config, "OUTREACH_CREATOR_DAILY", 0), mock.patch.object(local, "website_sends_held", return_value=0):
            r = outreach.send_due(ignore_hours=True)
            assert r["sent"] == r["followups"] == 0, r
    finally:
        db.ex("DELETE FROM businesses WHERE id=?", (bid,))


def test_seen_plan_for_them_2026_12_14():
    """Nikko 2026-12-14: the buyer's 1-page plan is written for THEM: their old website, their area's busy season,
    what their reviews praise and complain about, who their customers are, how fresh the reviews are, their hours and
    their social pages; the priorities follow from that, and it always fits one page."""
    from creator_audit import bizpdf, seenplan
    hours = ["Monday: 7:00\u202fAM\u2009\u2013\u20096:00\u202fPM", "Saturday: 8:00\u202fAM\u2009\u2013\u20092:00\u202fPM",
             "Sunday: Closed"]
    b = {"id": 1, "category": "roofing contractor", "city": "Tampa FL", "kind": "redesign",
         "facebook_url": "https://facebook.com/x", "instagram_url": None, "site_json": None}
    d = {"name": "Summit Peak Roofing", "rating": 4.6, "reviews": 87, "hours": hours, "photos": 6, "phone": "(813) 555-0142",
         "website": "https://summit.test", "type": "roofing_contractor", "type_label": "Roofing contractor",
         "review_quotes": [
             {"text": "Fair price and they cleaned up everything after the storm at my mom's house.", "rating": 5, "when": "2 months ago"},
             {"text": "Honest quote, fair price, friendly crew.", "rating": 5, "when": "3 months ago"},
             {"text": "Fixed a leak fast, fair price. Friendly guys.", "rating": 5, "when": "5 months ago"},
             {"text": "Had to wait two weeks and they never called back.", "rating": 2, "when": "4 months ago"}]}
    site = {"domain": "summit.test", "services": ["Roof repair"], "socials": {},
            "checks": [{"key": "mobile", "passed": False}, {"key": "call", "passed": False}]}
    sc, ch = local.run_checks(d, None)
    ins = [i for i in local.insights(d, ch, "roofing contractor", "Tampa") if i["label"] != "Website"]
    plan = local.seen_plan("trades", ins, b, d, site)
    noticed = dict(plan["noticed"])
    assert "summit.test wasn't set up for phones and had no tap-to-call button" in noticed["Your old website"]
    assert "Hurricane season" in noticed["Your area"] and "Tampa, Florida" in noticed["Your area"]
    assert "fair prices" in noticed["What customers say"] and "not calling back" in noticed["What to watch"]
    assert "We found your Facebook page" in noticed["Social media"]
    assert plan["priorities"][0][0] == "Point everything at your new site"
    assert any(t == "Answer the complaints, then fix the cause" for t, _ in plan["priorities"])
    # a salon with no website, a low rating, old reviews and no Instagram, somewhere without a state-specific season
    b2 = dict(b, category="nail salon", city="Minneapolis MN", kind="no_website", facebook_url=None)
    d2 = dict(d, name="Lily Nails", rating=3.3, type="nail_salon", type_label="Nail salon", website=None,
              review_quotes=[{"text": "Waited 40 minutes and the staff was rude.", "rating": 2, "when": "a year ago"},
                             {"text": "So friendly and kind with my daughter.", "rating": 5, "when": "a year ago"}])
    sc, ch = local.run_checks(d2, None)
    plan2 = local.seen_plan("beauty", local.insights(d2, ch, "nail salon", "Minneapolis"), b2, d2, None)
    n2 = dict(plan2["noticed"])
    assert "had no website" in n2["Online until now"] and "Your area" not in n2
    assert "a year ago" in n2["Review freshness"] and "families" in n2["Who your customers are"]
    assert "We didn't find an Instagram page" in n2["Social media"]
    assert [t for t, _ in plan2["priorities"]][:2] == ["Put your new website everywhere", "Answer the complaints, then fix the cause"]
    assert seenplan.where("St. Petersburg FL") == ("St. Petersburg", "FL")
    assert seenplan._age_months("a year ago") == 12 and seenplan._age_months("3 weeks ago") == 0
    for pl, nm in ((plan, "Summit Peak Roofing"), (plan2, "Lily Nails")):
        pdf = bizpdf.render(nm, "1 Main St", pl, "https://reelkix.com/s/x", False, "roofing contractor")
        assert pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") == 1
        assert bizpdf.fits(nm, "1 Main St", pl, "https://reelkix.com/s/x", False)
    print("seen plan for them 2026-12-14 OK")


def test_listing_kit_2026_12_28():
    """Nikko 2026-12-28: help with ChatGPT and Google is part of the website, not a separate offer. Page 2 of the buyer's
    PDF holds the details they confirmed, ready to copy; no links, prices or discounts in the description."""
    from creator_audit import bizpdf
    from creator_audit.report import _latin
    plan = {"why": "Many people look on Google first.", "stand": [], "priorities": [("Add photos", "A few each month.")], "habits": [], "channels": []}
    c = {"name": "Summit Peak Roofing", "phone": "(303) 555-0142", "address": "12 Main St, Denver, CO 80202",
         "hours": ["Monday: 8:00\u202fAM\u2009\u2013\u20095:00\u202fPM", "Sunday: Closed"],
         "blurb": "We fix roofs in Denver. See www.x.test for more. Roofs from $99. Call us with any questions.",
         "about": "An old line from their old website.", "services": ["Roof repair", "Gutters"]}
    url = "https://reelkix.com/s/x"
    k = bizpdf.listing_kit(c, url, "summit.test")
    r = dict(k["rows"])
    assert r["Description"] == "We fix roofs in Denver. Call us with any questions. Services: Roof repair, Gutters."  # what they typed
    assert r["Website"] == "https://www.summit.test"
    assert dict(bizpdf.listing_kit(c, url)["rows"])["Website"].startswith(url)  # their own address isn't connected yet
    assert _latin(c["hours"][0]) == "Monday: 8:00 AM - 5:00 PM"  # Google's thin spaces printed as question marks
    assert _latin("Nguyễn's Café™") == "Nguyen's CaféTM"
    assert "joesroof" not in dict(bizpdf.listing_kit({**c, "blurb": "Good roofs. See joesroof.com today."}, url)["rows"])["Description"]
    assert "Phone" not in dict(bizpdf.listing_kit({**c, "phone": ""}, url)["rows"])
    assert "Services" not in dict(bizpdf.listing_kit({**c, "services": []}, url)["rows"])
    big = {**c, "blurb": "We fix roofs of every kind in Denver. " * 30, "services": [f"Service number {i} with a long name" for i in range(12)],
           "hours": [f"{d}: 8:00 AM - 5:00 PM" for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")]}
    kb = bizpdf.listing_kit(big, url)
    assert len(dict(kb["rows"])["Description"]) <= 750 and len(dict(kb["rows"])["Services"].split("\n")) == 12
    for kit in (k, kb):
        pdf = bizpdf.render(c["name"], c["address"], plan, url, False, "roofing contractor", kit)
        assert pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") == 2
    dry = bizpdf._PDF(format="Letter"); dry.set_margins(16, 13, 16); dry.set_auto_page_break(False)
    assert bizpdf._kit(dry, kb, 0.68) <= dry.h - bizpdf.BOTTOM  # the longest one still fits its page
    print("listing kit 2026-12-28 OK")


def test_true_texts_2026_12_15():
    """What we tell website buyers is what they get (fact check 2026-12-15)."""
    import datetime as dt
    import re
    from unittest import mock
    from creator_audit import app_local, sitepub
    from creator_audit import seenplan
    from creator_audit.app import _product, google_stays
    c = TestClient(app)
    b = db.q1("SELECT * FROM businesses WHERE paid_at IS NULL AND site_json IS NULL AND stage NOT IN "
              "('optout','expired','paid') ORDER BY id LIMIT 1")
    db.update("businesses", b["id"], {"category": "roofing contractor", "preview_json": json.dumps(
        {"color": "#123456", "about": "Family roofers since the first day."})})
    b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    # told before they pay: Google's photos and quotes can't move to their own site
    stock, d = "your site starts with stock photos", local.live_details(b)
    assert stock in _product("website", b)["description"] and "stay on Google" not in _product("website_pro", b)["description"]
    redesign = _product("website", {"site_json": "{}"})["description"]
    assert "Review quotes the preview shows from Google stay on Google." in redesign and stock not in redesign
    assert "Google" not in _product("website")["description"]
    # a vet gets no stock photos: not promised at the checkout, on the setup page or by the chat (a dentist does)
    for cat, typ, yes in (("veterinarian", "veterinary_care", False), ("dentist", "dentist", True)):
        bh, dh = dict(b, category=cat), dict(d, type=typ, type_label=cat.title())
        with mock.patch.object(local, "lite_details", return_value=dh):
            for text in (_product("website", bh)["description"], google_stays(bh, dh)):
                assert (stock in text) is yes and "stay on Google" in text, (cat, text)
        sold = {"content_json": json.dumps({"name": "X", "type": typ, "category": cat, "type_label": cat.title()}), "id": 1}
        assert bool(sitepub.site_content(sold)["photos"]) is yes, cat
    with mock.patch.object(local, "lite_details", side_effect=OSError("no network")):  # Google down: the sale goes on
        assert stock not in _product("website", b)["description"]
    with mock.patch.object(config, "DOMAIN_INCLUDED", False):
        r = c.post("/checkout", data={"tier": "website_pro", "ref": b["token"], "email": "y@roof.com"}, follow_redirects=False)
        r = c.post(r.headers["location"], follow_redirects=False, data={
            "name": "True Roof", "tagline": "Dry.", "blurb": "Roofers.", "services": "Roof repair", "owner_email": "y@roof.com"})
    assert r.headers.get("location") == "/s/true-roof", r.text[:500]
    site = db.q1("SELECT * FROM sites WHERE slug='true-roof'")
    content = sitepub.site_content(site)
    sold = json.loads(site["content_json"])  # Google's label decides the pictures, as on the preview
    key = local.stock_key(sold["theme"], "roofing contractor", sold["type_label"])
    assert key and content["photo_source"] == "stock" and len(content["photos"] or []) + bool(content["hero_photo"]) >= 2
    page = c.get("/s/true-roof").text
    assert f"/m/_stock/{key}-1.jpg" in page and "#123456" in page and "Family roofers since the first day." in page
    # the static copy carries the pictures itself
    db.ex("DELETE FROM sites WHERE content_json IS NULL AND slug='year-test'")  # the bare row of test_plain_terms
    files = sitepub.build_files()
    html = files["/s/true-roof/index.html"].decode()
    assert files[f"/s/true-roof/img/{key}-1.jpg"][:2] == b"\xff\xd8" and f"img/{key}-1.jpg" in html and "/m/_stock/" not in html
    # the paid year counts from the first day online: a later edit doesn't move it
    old = db.iso(db.now() - dt.timedelta(days=340))
    db.ex("UPDATE sites SET year_alert_at=COALESCE(year_alert_at, ?)", (db.iso(),))
    db.update("sites", site["id"], {"first_live_at": old, "live_at": db.iso(), "year_alert_at": None, "pro_alert_at": None})
    with mock.patch("creator_audit.emailer.alert") as al:
        assert sitepub.year_alerts() == 1 and sitepub.year_alerts() == 0
        end = dt.datetime.fromisoformat(old) + dt.timedelta(days=config.WEBSITE_TERM_DAYS)
        assert f"{end:%B} {end.day}, {end.year}" in al.call_args.args[1]
    # done-for-you: one reminder, a business day before the promised day
    db.ex("UPDATE sites SET pro_alert_at=?", (db.iso(),))
    db.update("sites", site["id"], {"pro_alert_at": None, "first_live_at": db.iso()})
    with mock.patch("creator_audit.emailer.alert") as al:
        assert sitepub.pro_due_alerts() == 0
        db.update("sites", site["id"], {"first_live_at": db.iso(db.now() - dt.timedelta(days=7))})
        assert sitepub.pro_due_alerts() == 1 and sitepub.pro_due_alerts() == 0 and "/s/true-roof" in al.call_args.args[0]
    # their services in the reviews: whole words only
    said = [{"text": "They checked the entire car. Great space, I spared no words.", "rating": 5}]
    assert seenplan._services_mentioned(said, "auto", None, {"services": ["Spa", "Car", "Tires"]}) == ["Car"]
    said = [{"text": "New tires and a brake job.", "rating": 5}, {"text": "Tires again! Good pick-up service.", "rating": 5}]
    assert seenplan._services_mentioned(said, "auto", None, {"services": ["Pick-up service"]}) == ["Tires", "Pick-up service", "Brakes"]
    # the site they buy shows the rating, not the reviews
    d5 = {"phone": "1", "hours": ["Monday: 9 AM"], "rating": 4.5, "reviews": 40}
    assert "Your opening hours and your Google rating on the page" in app_local.preview_bullets(d5, {})
    assert "Your Google rating on the page" in app_local.preview_bullets(dict(d5, hours=None), {})
    for no in (dict(d5, reviews=3), dict(d5, rating=None)):
        assert not any("Google" in x for x in app_local.preview_bullets(no, {}))
    # the line about their rating only when the page shows it
    fails = [{"key": "reviews"}, {"key": "mobile"}]
    assert len(app_local.whats_new({"d": {"rating": 4.5, "reviews": 9}, "site_fails": fails})) == 2
    assert len(app_local.whats_new({"d": {"rating": 4.5, "reviews": 3}, "site_fails": fails})) == 1
    # IP addresses of preview searches go after 30 days, as the privacy page says
    db.ex("UPDATE lookups SET created_at='2020-01-01T00:00:00+00:00' WHERE id=(SELECT MIN(id) FROM lookups)")
    n = db.q1("SELECT COUNT(*) n FROM lookups")["n"]
    assert n, "an earlier test searched"
    local.expire_and_purge()
    assert db.q1("SELECT COUNT(*) n FROM lookups")["n"] == n - 1
    print("true texts 2026-12-15 OK")


def test_lead_pool_2026_12_15():
    """Owners with no website from open data: kept only when Google shows the same phone and no website; small start."""
    from unittest import mock
    from creator_audit import leadpool, places
    db.init()
    db.ex("DELETE FROM lead_pool")
    base = {"trade": "handyman", "city": "Tampa FL"}
    rows = [dict(base, ref=f"pool{i}", name=f"Pool Crew {i}", phone=f"+1813666010{i}", email=f"poolcrew{i}@gmail.com")
            for i in range(6)]
    assert leadpool.add(rows + [dict(rows[0], ref="x", email="crew@theirsite.com"), dict(rows[0], ref="y", phone="1")]) == 6
    assert leadpool.add(rows) == 0

    def listing(i, **kw):
        d = places.FakePlaces()._make(f"ChIJpool{i}", "nail salon", "Tampa FL")
        return dict(d, name=f"Pool Crew {i}", phone=f"(813) 666-010{i}", website=None, rating=4.5, reviews=12) | kw

    def search(self, query, page_size=20):
        i = int(query.split()[2])
        return [listing(0), listing(1, website="https://poolcrew.com"), listing(2, website="https://www.facebook.com/crew"),
                listing(3, phone="(813) 555-0000"), listing(4, status="CLOSED_PERMANENTLY"), listing(5)][i:i + 1]
    with mock.patch.object(places.FakePlaces, "text_search", search), mock.patch.object(config, "POOL_SEARCHES", 20):
        got = leadpool.lookups(20)
    assert got == {"kept": 2, "has_website": 1, "social_page_only": 1, "not_on_google": 1, "closed": 1}, got
    assert db.q1("SELECT COUNT(*) n FROM lead_pool WHERE email IS NOT NULL OR name IS NOT NULL OR "
                 "(phone IS NOT NULL AND (status<>'kept' OR business_id IS NULL))")["n"] == 0
    kept = db.q("SELECT * FROM businesses WHERE contact_source=?", (leadpool.SOURCE,))
    assert len(kept) == 2 and all(b["kind"] == "no_website" and b["stage"] == "approved" and local._tier(b) == 0 for b in kept)
    assert leadpool.add([dict(rows[0], ref="again")]) == 0  # we already hold that address
    # a no-website business we scanned before and found no address for joins the queue with this one
    db.ex("UPDATE businesses SET stage='skipped', contact_email=NULL, contact_source='no public email found', approved_at=NULL, "
          "created_at='2026-11-20T00:00:00+00:00' WHERE id=?", (kept[0]["id"],))
    assert leadpool.add([dict(rows[0], ref="again")]) == 1
    with mock.patch.object(places.FakePlaces, "text_search", search):
        assert leadpool.lookups(5) == {"email_found_for_old": 1}
    old = db.q1("SELECT * FROM businesses WHERE id=?", (kept[0]["id"],))
    assert old["stage"] == "approved" and old["contact_source"] == leadpool.SOURCE and old["created_at"] > "2026-12"
    assert db.q1("SELECT COUNT(*) n FROM businesses WHERE contact_source=?", (leadpool.SOURCE,))["n"] == 2

    # the sends: at most today's share, and none once too many bounced
    db.ex("UPDATE businesses SET stage='skipped' WHERE contact_source<>? OR contact_source IS NULL", (leadpool.SOURCE,))
    with mock.patch.object(config, "POOL_PILOT_DAILY", 1), mock.patch.object(config, "PITCH_PAUSE_S", (0, 0)), \
            mock.patch.object(config, "LOCAL_SEND_HOURS", (0, 24)), mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 9999), \
            mock.patch.object(places.FakePlaces, "details", lambda self, pid, live=False: listing(int(pid[-1]), place_id=pid)):
        assert local.send_emails()["sent"] == 1 and local.send_emails()["sent"] == 0
    assert leadpool.health() == (1, 0) and leadpool.daily_cap() == config.POOL_PILOT_DAILY
    with mock.patch.object(leadpool, "health", lambda: (30, 3)):
        assert leadpool.daily_cap() == 0 and leadpool.lookups(5) == {}
    with mock.patch.object(leadpool, "health", lambda: (60, 3)):
        assert leadpool.daily_cap() == config.POOL_DAILY


def test_pictures_without_full_calls_2026_12_15():
    """Pictures are still made when the month's full Google calls are down to the visitors' reserve, first emails first."""
    from unittest import mock
    from creator_audit import emailshots
    b = db.q1("SELECT * FROM businesses WHERE stage NOT IN ('optout','expired') ORDER BY id DESC LIMIT 1")
    put, seen = {}, []
    pw = mock.MagicMock()
    real = emailshots.site_html
    with mock.patch.dict("sys.modules", {"playwright": pw, "playwright.sync_api": pw}), \
            mock.patch.object(emailshots, "available", return_value=True), mock.patch.object(emailshots, "due", return_value=[b]), \
            mock.patch.object(emailshots, "served", return_value=True), mock.patch.object(emailshots, "deploy", put.update), \
            mock.patch.object(emailshots, "file_hash", return_value="h"), mock.patch.object(local, "details_left", return_value=0), \
            mock.patch.object(local, "live_details", side_effect=AssertionError("kept for visitors")), \
            mock.patch.object(emailshots, "site_html", lambda b, d: seen.append(d) or real(b, d)), \
            mock.patch.object(emailshots, "_capture", return_value=(b"", b"", [])), \
            mock.patch.object(emailshots, "make_jpg", return_value=b"j"), mock.patch.object(emailshots, "make_gif", return_value=b"g"):
        assert emailshots.run()["made"] == 1
    assert len(put) == 3 and seen[0]["name"] and seen[0]["phone"] == local.known_phone(b)
    assert db.q1("SELECT shot_key FROM businesses WHERE id=?", (b["id"],))["shot_key"]


def test_instant_copy_2026_12_15():
    """The emailed link shows a copy of their site while the server wakes: nothing in it that gets old or opens the
    preview; reading it is a visit; deleted, bought or changed previews go to the real page and their files go offline."""
    from unittest import mock
    from creator_audit import emailshots
    c = TestClient(app)
    tok, n = "instant_copy_token_12345", db.iso()
    bid = db.insert("businesses", {"place_id": "place_instant", "category": "nail salon", "city": "Tampa FL", "token": tok,
                                   "stage": "contacted", "emails_sent": 1, "created_at": n, "updated_at": n,
                                   "expires_at": "2099-01-01T00:00:00+00:00"})
    db.insert("lead_pool", {"ref": "inst", "category": "nail salon", "city": "Tampa FL", "status": "kept",
                            "phone": "8135550177", "business_id": bid, "created_at": n})
    b = local.get(tok)
    d = dict(local.live_details(b), rating=4.8, reviews=321, hours=["Monday: 9:00 AM - 6:00 PM"])
    html = emailshots.instant_html(b, d)
    assert d["name"] in html and "(813) 555-0177" in html and "tel:" in html
    assert tok not in html and "321" not in html and d["address"] not in html and "9:00 AM" not in html and d["phone"] not in html
    assert local.known_phone(dict(b, site_json=json.dumps({"phones": ["+18135550100"]}))) == "(813) 555-0100"
    assert local.known_phone(dict(b, site_json=json.dumps({"phones": ["8135550100", "8135550101"]}))) is None

    alerts = len(list(config.OUTBOX_DIR.glob("*alert*")))
    assert c.get(f"/healthz?p=/b/{tok}").json() == {"ok": True} and not local.get(tok)["first_visit_at"]
    assert c.get(f"/healthz?p=/b/{tok}&seen=1").json() == {"ok": True}
    assert local.get(tok)["stage"] == "visited" and len(list(config.OUTBOX_DIR.glob("*alert*"))) == alerts + 1
    c.get(f"/healthz?p=/b/{tok}&seen=1")
    assert len(list(config.OUTBOX_DIR.glob("*alert*"))) == alerts + 1  # told once
    db.update("businesses", bid, {"preview_json": "{}"})
    assert c.get(f"/healthz?p=/b/{tok}&seen=1").json() == {"ok": True, "go": True}
    db.update("businesses", bid, {"preview_json": None})
    assert c.get("/healthz?p=/b/no_such_preview_12345").json() == {"ok": True, "go": True}
    # their own site's prices and hours get old: those lines stay out of the copy
    old = json.loads(emailshots._lasting(json.dumps({"headline": "Nails since 1999", "services": ["Gel from $25", "Pedicure"],
                     "paragraphs": ["Open 9am to 5pm on weekdays.", "Call 24/7.", "Doors open 10:30 daily", "A family shop."]})))
    assert old == {"headline": "Nails since 1999", "services": ["Pedicure"], "paragraphs": ["Call 24/7.", "A family shop."]}

    for ext in ("jpg", "gif", "html"):
        db.insert("shot_files", {"path": f"/i/inst.{ext}", "hash": "h", "business_id": bid, "created_at": n})
    went = []
    with mock.patch.object(emailshots, "deploy", went.append), mock.patch.object(config, "CLOUDFLARE_API_TOKEN", "x"), \
            mock.patch.object(config, "CLOUDFLARE_ACCOUNT_ID", "x"):
        emailshots.take_down()
        went.clear()
        assert emailshots.take_down() == {"down": 0} and "/i/inst.html" in emailshots.live_manifest()
        for col in ("paid_at", "preview_json"):  # bought or changed: the copy goes, the pictures in sent emails stay
            db.update("businesses", bid, {col: "{}" if col == "preview_json" else n})
            assert emailshots.take_down() == {"down": 1} and "/i/inst.jpg" in emailshots.live_manifest()
            db.update("businesses", bid, {col: None})
            db.insert("shot_files", {"path": "/i/inst.html", "hash": "h", "business_id": bid, "created_at": n})
        went.clear()
        local.optout(local.get(tok))
        assert c.get(f"/healthz?p=/b/{tok}&seen=1").json() == {"ok": True, "go": True}
        assert emailshots.take_down() == {"down": 3} and went == [{}] and "/i/inst.html" not in emailshots.live_manifest()
    local.expire_and_purge()
    assert db.q1("SELECT phone FROM lead_pool WHERE ref='inst'")["phone"] is None


def test_second_tries_2026_12_16():
    """Nikko 2026-12-16: people who don't click get another try. Follow-ups take turns with first emails; addresses that
    bounce a lot wait; after a long rest a business comes back once, unless we promised "my last email"."""
    import datetime as dt
    from unittest import mock
    from creator_audit import emailer
    assert local.mix(list("abcdefg"), [1, 2, 3, 4]) == ["a", "b", "c", "d", "e", 1, 2, 3, "f", "g", 4]
    assert local.mix([], [1]) == [1] and local.mix(["a"], []) == ["a"]
    listed = {"contact_source": "listed with their phone number on https://x.test/a", "contact_email": "info@shop.test"}
    assert not local.risky_address(listed)  # the older tests run with it off
    with mock.patch.object(config, "HOLD_RISKY_ADDRESSES", True):
        assert local.risky_address(listed) and not local.risky_address(dict(listed, contact_email="Shop@GMAIL.com"))
        assert not local.risky_address(dict(listed, contact_source="published on their website (https://shop.test)"))

    def ago(days):
        return db.iso(db.now() - dt.timedelta(days=days))
    ids = []

    def biz(tag, sent, last, first=None, **kw):
        tok = f"second-try-{tag}-0123456789"
        row = {"place_id": tok, "token": tok, "category": "nail salon", "city": "Tampa FL", "stage": "expired",
               "contact_email": f"{tag}@second.test", "emails_sent": sent, "last_emailed_at": ago(last), "approved_at": ago(200),
               "created_at": ago(200), "updated_at": ago(last - 30), "expires_at": ago(last - 30)} | kw
        ids.append(db.insert("businesses", row))
        for i in range(max(sent, 1) if sent else 0):
            db.insert("emails", {"token": f"{tok}{i}", "kind": "outreach_followup" if i else "outreach", "to_email": row["contact_email"],
                                 "subject": "s", "status": "sent", "created_at": first or ago(last + 4 * (sent - 1 - i)),
                                 "business_id": ids[-1]})
        return ids[-1]
    stage = lambda i: (db.q1("SELECT stage FROM businesses WHERE id=?", (i,)) or {"stage": None})["stage"]
    from_day = ago(400)
    with mock.patch.object(config, "LOCAL_SEQUENCE_V2_FROM", ago(300)), mock.patch.object(config, "LOCAL_COMEBACK_DAYS", 90):
        quiet = biz("quiet", 2, 95, offer_ends_at=ago(80))
        opened = biz("opened", 1, 95, first_visit_at=ago(95))
        answered = biz("answered", 1, 95, replied_at=ago(94))
        soon = biz("soon", 2, 60)
        promised = biz("promised", 2, 95, first=ago(310))  # told "this is the last email"
        assert local.bring_back() == {"back": 0}  # off until the wording is approved
        with mock.patch.object(config, "LOCAL_COMEBACK_FROM", db.iso()[:10]):
            assert not local.comeback_on()  # from tomorrow: this morning's "last email" was a promise
        local.expire_and_purge()
        assert stage(quiet) == "expired" and stage(soon) == "expired"  # kept, so a scan can't start over with them
        with mock.patch.object(config, "LOCAL_COMEBACK_FROM", from_day):
            assert local.bring_back()["back"] == 1
            assert [stage(i) for i in (quiet, opened, answered, soon, promised)] == ["approved"] + ["expired"] * 4
            b = db.q1("SELECT * FROM businesses WHERE id=?", (quiet,))
            assert b["emails_sent"] == 0 and b["email_round"] == 2 and not local.is_expired(b)
            # the quoted price stays, outside the price test
            assert b["price_cents"] == config.PRICE_WEBSITE
            new = [dict(b, id=-i, email_round=None) for i in range(1, 11)]
            assert [r["id"] for r in local.first_order([b] + new)].index(b["id"]) == 8
            d = local.live_details(b)
            subj, html, text = local._business_email(b, d, local.preview_context(b, d), 0)
            assert subj.endswith("website, updated") and "I've updated it and put it back up" in text and "$" not in text
            last = local._business_email(b, d, local.preview_context(b, d), 2)[2]
            assert "check back in a few months" in last and "last email" not in last
            assert local.bring_back()["back"] == 0
        assert "This is my last email about it." in local._business_email(b, d, local.preview_context(b, d), 2)[2]

        # an address that had our emails never gets a "first" email again under a new row; a real second round does
        again = biz("again", 0, 0, stage="approved", contact_email="quiet@second.test", expires_at=ago(-30), updated_at=ago(0))
        sent = []
        with mock.patch.object(local, "in_local_send_hours", return_value=True), \
                mock.patch.object(config, "OUTREACH_DAILY_SEND_LIMIT", 10 ** 6), mock.patch.object(config, "PITCH_MAX_PER_PASS", 0), \
                mock.patch.object(config, "LOCAL_VISITOR_FOLLOWUP", False), mock.patch.object(config, "LOCAL_FOLLOWUP_DAILY", 0), \
                mock.patch.object(config, "LOCAL_COMEBACK_FROM", from_day), \
                mock.patch.object(local, "_email_details", return_value=(dict(d, website=None), True)), \
                mock.patch.object(local, "queue_order", side_effect=lambda rows: [r for r in rows if r["id"] in (again, quiet)]), \
                mock.patch.object(emailer, "block_dead_domain", return_value=False), \
                mock.patch.object(emailer, "send", side_effect=lambda *a, **k: sent.append(a) or db.insert("emails", {
                    "token": f"st{len(sent)}", "kind": a[0], "to_email": a[1], "subject": a[2], "status": "sent",
                    "created_at": db.iso()})):
            res = local.send_emails()
        assert res["emailed_before"] == 1 and stage(again) == "skipped", res
        assert [s[2].endswith("website, updated") for s in sent] == [True], (sent, res)
    # after the click: the price counts as seen only for someone who opened the page; the checkout is remembered
    c = TestClient(app)
    db.update("businesses", quiet, {"stage": "contacted", "first_visit_at": None, "price_seen_at": None})
    tok = local.get("second-try-quiet-0123456789")["token"]
    col = lambda k: db.q1(f"SELECT {k} v FROM businesses WHERE id=?", (quiet,))["v"]
    assert c.post(f"/b/{tok}/price-seen").json() == {"ok": True} and not col("price_seen_at")
    page = c.get(f"/b/{tok}").text
    assert 'id="offer"' in page and 'id="stick"' in page and page.index('id="buy"') < page.index('id="who"') < page.index('id="change"')
    c.post(f"/b/{tok}/price-seen")
    assert col("price_seen_at") and not col("checkout_at")
    small, whole = c.get(f"/m/{tok}?embed=1").text, c.get(f"/m/{tok}").text
    assert 'class="concept"' not in small and f'/b/{tok}#offer' in whole and 'class="concept"' in whole
    c.post("/checkout", data={"tier": "website", "ref": tok}, follow_redirects=False)
    assert col("checkout_at")
    for i in ids:
        db.ex("DELETE FROM emails WHERE business_id=?", (i,))
        db.ex("DELETE FROM businesses WHERE id=?", (i,))


if __name__ == "__main__":
    test_wording_check()
    test_public_logs_hide_prospects()
    test_local_flow()
    test_redesign_flow()
    test_self_serve_preview()
    test_contact_finding()
    test_engine_fixes_2026_12_08()
    test_sales_and_phone_alerts_2026_12_08()
    test_price_with_web_address_2026_12_08()
    test_reach_2026_12_09()
    test_website_assistant_2026_12_09()
    test_sales_qa_2026_12_09()
    test_held_about_and_queue_2026_12_10()
    test_pitch_rewrite_2026_12_11()
    test_upgrade_2026_12_13()
    test_design_2026_12_14()
    test_plain_terms_2026_12_14()
    test_need_first_2026_12_14()
    test_price_test_2027_01()
    test_seen_plan_for_them_2026_12_14()
    test_listing_kit_2026_12_28()
    test_website_share_2026_12_14()
    print("website share 2026-12-14 OK")
    test_short_first_2026_12_15()
    print("short first email 2026-12-15 OK")
    test_a_click_always_gets_their_site_2026_12_15()
    test_dead_domains_2026_12_15()
    print("dead domains 2026-12-15 OK")
    test_true_texts_2026_12_15()
    test_lead_pool_2026_12_15()
    print("lead pool 2026-12-15 OK")
    test_pictures_without_full_calls_2026_12_15()
    print("pictures without full calls 2026-12-15 OK")
    test_instant_copy_2026_12_15()
    print("instant copy 2026-12-15 OK")
    test_second_tries_2026_12_16()
    print("second tries 2026-12-16 OK")
    print("LOCAL PASSED", "postgres" if db.is_pg() else "sqlite", TMP)
