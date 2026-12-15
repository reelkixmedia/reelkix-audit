"""Every fact an email states is checked again right before it goes out (2026-12-15 fact check). Offline.

    python tests/test_facts.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="facts_test_")
os.environ.update({"DATA_DIR": TMP, "EMAIL_DOMAIN_CHECK": "false", "GOOGLE_PLACES_API_KEY": "fake", "YOUTUBE_API_KEY": "fake",
                   "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw",
                   "BASE_URL": "http://testserver", "WORDING_GATE": "true", "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL",
                   "LOCAL_VISITOR_FOLLOWUP": "true"})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from creator_audit import clips, config, db, emailer, local, outreach, replies, sitecheck, wording_lock, youtube  # noqa: E402

NOW_YEAR = db.now().year


def test_footer_year_is_what_a_visitor_sees():
    y = sitecheck.footer_years
    assert y("© 2014 Smith Roofing") == [2014]
    assert y("Copyright © 2019 - Present Smith") == [NOW_YEAR]
    assert y(f"© 2019 – {NOW_YEAR} Smith") == [NOW_YEAR]
    assert y("(c) 2012") == [2012] and y("Serving Tampa since 1998") == []
    html = ("<html><head><script>/* Copyright 2015 jQuery */</script></head><body><h1>Hi</h1><!-- © 2011 theme -->"
            f"<footer>&copy; 2019 &ndash; {NOW_YEAR} Smith</footer></body></html>")
    c = {x["key"]: x for x in sitecheck._checks(sitecheck._parse("https://a.test/", html), "https://a.test/", 1, 1, [], html)}
    assert c["fresh"]["passed"]
    old = html.replace(f"2019 &ndash; {NOW_YEAR}", "2014")
    c = {x["key"]: x for x in sitecheck._checks(sitecheck._parse("https://a.test/", old), "https://a.test/", 1, 1, [], old)}
    assert not c["fresh"]["passed"] and "2014" in c["fresh"]["finding"]


def test_https_and_reviews_are_looked_at_properly():
    html = "<html><body><h1>Hi</h1><p>We fix roofs</p></body></html>"
    page = sitecheck._parse("http://a.test/", html)
    def keys(**kw):
        return {x["key"]: x["passed"] for x in sitecheck._checks(page, "http://a.test/", 1, 1, [], kw.pop("html", html), **kw)}
    assert keys(https=True)["https"] and not keys(https=False)["https"]
    assert not keys()["reviews"]
    assert keys(html=html + "<script src='https://static.elfsight.com/x.js'></script>")["reviews"]
    assert keys(more="<h2>Testimonials</h2>")["reviews"]


def test_old_site_readings_do_not_carry_the_shaky_checks():
    checks = [{"key": k, "passed": False, "finding": k} for k in ("https", "fresh", "reviews", "call")]
    assert [c["key"] for c in sitecheck.trusted_fails({"checks": checks})] == ["call"]
    assert len(sitecheck.trusted_fails({"checks": checks, "checks_v": 2})) == 4
    assert sitecheck.trusted_fails(None) == []


def _biz(**kw) -> dict:
    row = {"place_id": f"p{db.token()[:8]}", "token": db.token(), "category": "nail salon", "city": "Tampa FL",
           "stage": "approved", "contact_email": f"o{db.token()[:6].lower()}@shop.test", "approved_at": db.iso(), "copy_reviewed": 1,
           "emails_sent": 0, "checks_json": "[]", "expires_at": db.iso(db.now() + timedelta(days=20)),
           "created_at": db.iso(), "updated_at": db.iso(), **kw}
    return db.q1("SELECT * FROM businesses WHERE id=?", (db.insert("businesses", row),))


def _run(details, full=True) -> dict:
    keep = local._email_details, local.in_local_send_hours, local.copy_problems, emailer.wording_hold
    local._email_details = lambda b: (dict(details), full)
    local.in_local_send_hours = lambda city: True
    local.copy_problems = lambda b, d: []
    try:
        return local.send_emails()
    finally:
        local._email_details, local.in_local_send_hours, local.copy_problems, emailer.wording_hold = keep


D = {"name": "Kim Nails", "type": "nail_salon", "phone": "+18135550101", "rating": 4.7, "reviews": 80, "hours": {"Mon": "9-5"},
     "website": None, "status": "OPERATIONAL", "photos": 8}


def _approve_all_wording():
    """A list on which every sentence is approved, so these tests are about the facts."""
    data = json.loads(Path(wording_lock.LIST).read_text("utf-8"))
    for lane in data["lanes"].values():
        lane["mode"] = "report"
    f = Path(TMP) / "list.json"
    f.write_text(json.dumps(data), "utf-8")
    wording_lock.LIST = str(f)
    wording_lock._cache.clear()


def test_no_website_is_checked_again_before_the_first_email():
    b = _biz()
    r = _run({**D, "website": "https://kimnails.test"})
    assert r["sent"] == 0 and r["has_website_now"] == 1
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (b["id"],))["stage"] == "skipped"
    old = _biz(created_at=db.iso(db.now() - timedelta(days=20)))
    r = _run(D, full=False)
    assert r["sent"] == 0 and r["listing_too_old"] == 1
    assert db.q1("SELECT stage FROM businesses WHERE id=?", (old["id"],))["stage"] == "approved"   # waits, not dropped
    assert _run(D)["sent"] == 1


def test_no_visitor_email_after_the_last_email():
    seen = db.iso(db.now() - timedelta(days=3))
    a = _biz(stage="visited", emails_sent=config.LOCAL_MAX_FOLLOWUPS + 1, first_visit_at=seen, last_emailed_at=seen)
    b = _biz(stage="visited", emails_sent=1, first_visit_at=seen, last_emailed_at=seen)
    assert _run(D)["visitor"] == 1
    rows = {r["id"]: r["visit_followup_at"] for r in db.q("SELECT id, visit_followup_at FROM businesses")}
    assert rows[a["id"]] is None and rows[b["id"]]


def test_stop_to_the_other_program_counts_here_too():
    def msg(body, refs="<1@reelkix.com>", sender="Bob <bob@roofer.test>"):
        m = EmailMessage()
        m["From"], m["Subject"], m["In-Reply-To"] = sender, "Re: your ad", refs
        m.set_content(body)
        return m
    assert replies.handle(msg("Sure, tell me more")) == "other" and not emailer.is_dnc("bob@roofer.test")
    assert replies.handle(msg("STOP", refs="")) == "other" and not emailer.is_dnc("bob@roofer.test")  # not a reply to us
    assert replies.handle(msg("STOP\n\nThank you for contacting Bob's Roofing")) == "optout"
    assert emailer.is_dnc("bob@roofer.test")


def test_clip_notes_and_pages():
    stream = {"feed_url": "https://www.twitch.tv/someone", "page_expires": None}
    pod = {"feed_url": "https://feeds.test/1.xml", "page_expires": None}
    note = "I noticed the channel doesn't post Shorts yet. Whatever the worker wrote."
    assert clips.checked_note(stream, note) is None and clips.checked_note(pod, note) in clips.NOTES.values()
    assert clips.checked_note(pod, "Something new nobody checked") is None
    body = f"Hi,\n\n{clips.NOTES['I noticed the channel doesn' + chr(39) + 't post Shorts']}\n\nWant these every week?"
    assert clips.checked_body(stream, body) == "Hi,\n\nWant these every week?" and clips.checked_body(pod, body) == body
    assert clips.page_ends_soon({"page_expires": (db.now() + timedelta(days=1)).date().isoformat()})
    assert not clips.page_ends_soon({"page_expires": (db.now() + timedelta(days=9)).date().isoformat()})


def test_creator_numbers_are_read_again():
    class YT:
        def __init__(self, published):
            self.p = published
        def channels(self, ids):
            return [{"uploads_playlist": "UU1"}]
        def upload_ids(self, pl, limit=None):
            return ["v"]
        def videos(self, ids):
            return [{"published": self.p}]
    p = {"channel_id": "c", "api_data_fetched_at": db.iso(db.now() - timedelta(days=5)),
         "last_upload_at": db.iso(db.now() - timedelta(days=40))}
    assert outreach._still_true(YT(db.iso(db.now() - timedelta(days=40))), p)
    assert not outreach._still_true(YT(db.iso(db.now() - timedelta(days=1))), p)
    assert outreach._still_true(YT("x"), {**p, "api_data_fetched_at": db.iso()})                    # read just now


def test_unchecked_wording_stops_a_cold_lane_but_not_customer_mail():
    data = json.loads(Path(wording_lock.LIST).read_text("utf-8"))
    data["lanes"]["creator"] = {**data["lanes"]["creator"], "mode": "hold", "approved": {}}
    f = Path(TMP) / "hold.json"
    f.write_text(json.dumps(data), "utf-8")
    wording_lock.LIST = str(f)
    wording_lock._cache.clear()
    assert "waiting_fact_check" in outreach.send_due(ignore_hours=True)
    try:
        emailer.send("outreach", "x@y.test", "s", "<p>h</p>", "t", prospect_id=1)
        raise AssertionError("went out")
    except emailer.SendBlocked as e:
        assert "fact check" in str(e)
    emailer.send("report", "buyer@y.test", "Your report", "<p>h</p>", "t")


if __name__ == "__main__":
    db.init()
    _approve_all_wording()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "OK")
    print("FACTS PASSED")
