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
from unittest import mock

TMP = tempfile.mkdtemp(prefix="facts_test_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "GOOGLE_PLACES_API_KEY": "fake", "YOUTUBE_API_KEY": "fake",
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
    assert {c["key"] for c in sitecheck.trusted_fails({"checks": checks, "checks_v": 2})} == {"reviews", "call"}
    assert len(sitecheck.trusted_fails({"checks": checks, "checks_v": sitecheck.CHECKS_V})) == 4
    assert sitecheck.trusted_fails(None) == []


def _biz(**kw) -> dict:
    row = {"place_id": f"p{db.token()[:8]}", "token": db.token(), "category": "nail salon", "city": "Tampa FL",
           "stage": "approved", "contact_email": f"o{db.token()[:6].lower()}@shop.test", "approved_at": db.iso(), "copy_reviewed": 1,
           "emails_sent": 0, "checks_json": "[]", "expires_at": db.iso(db.now() + timedelta(days=20)),
           "created_at": db.iso(), "updated_at": db.iso(), **kw}
    return db.q1("SELECT * FROM businesses WHERE id=?", (db.insert("businesses", row),))


def _run(details, full=True) -> dict:
    keep = local._email_details, local.in_local_send_hours, local.copy_problems, emailer.wording_hold
    local._email_details = lambda b, must_look=False: (dict(details), full)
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


def test_creator_and_clip_replies_are_read():
    """2026-12-15 (Nikko: "I shouldn't have to send you that information"): creator and clip emails answer to the mailbox
    the app reads too, and a no there opts them out by itself."""
    n = db.iso()

    def prospect(tag):
        pid = db.insert("prospects", {"channel_id": f"UCreply{tag}", "channel_title": "Chan", "stage": "emailed", "emails_sent": 1,
                                      "contact_email": f"{tag}@creator.test", "created_at": n, "updated_at": n})
        db.insert("emails", {"token": f"replytoken-{tag}-0123456789", "kind": "outreach", "to_email": f"{tag}@creator.test",
                             "subject": "s", "prospect_id": pid, "status": "sent", "created_at": n})
        return pid

    def clip(tag):
        lid = db.insert("clip_leads", {"feed_url": f"https://feeds.test/{tag}.xml", "show": "Show", "email": f"{tag}@pod.test",
                                       "stage": "emailed", "emails_sent": 1, "created_at": n, "updated_at": n})
        db.insert("emails", {"token": f"replytoken-{tag}-0123456789", "kind": "clip_pitch", "to_email": f"{tag}@pod.test",
                             "subject": "s", "clip_lead_id": lid, "status": "sent", "created_at": n})
        return lid

    def msg(body, sender, tag=None, refs="<0100-x@us-east-2.amazonses.com>"):
        m = EmailMessage()
        m["From"], m["Subject"], m["In-Reply-To"] = sender, "Re: hi", refs
        m.set_content(body + (f"\n\nYou got this because this address is listed online. No thanks means no.\nUnsubscribe: "
                              f"https://reelkix.com/u/replytoken-{tag}-0123456789" if tag else ""))
        return m
    a, b, c, d = prospect("a"), prospect("b"), clip("c"), clip("d")
    stage = lambda t, i: db.q1(f"SELECT stage FROM {t} WHERE id=?", (i,))["stage"]  # noqa: E731
    with mock.patch.object(config, "ADMIN_EMAIL", ""):
        # a manager answers for the creator: both addresses are blocked
        assert replies.handle(msg("Thanks, but we'll have to pass.", "manager@agency.test", "a")) == "optout"
        assert emailer.is_dnc("a@creator.test") and emailer.is_dnc("manager@agency.test") and stage("prospects", a) == "unsubscribed"
        assert replies.handle(msg("Tell me more?", "b@creator.test", "b")) == "reply" and not emailer.is_dnc("b@creator.test")
        assert db.q1("SELECT replied_at FROM prospects WHERE id=?", (b,))["replied_at"]
        assert replies.handle(msg("not interested", "c@pod.test")) == "optout"   # nothing quoted: found by the sender
        assert emailer.is_dnc("c@pod.test") and stage("clip_leads", c) == "unsubscribed"
        assert replies.handle(msg("Sure, how much?", "d@pod.test", "d")) == "reply" and stage("clip_leads", d) == "replied"
    with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"):
        assert {emailer.reply_inbox(k) for k in emailer.OUTREACH_KINDS} == {config.ZOHO_ADDR}
        assert emailer.reply_inbox("delivery") == config.SUPPORT_EMAIL   # customers still reach Nikko


def test_a_delay_notice_is_not_a_bounce():
    n = db.iso()
    for tag, code, act, want in (("slow", "4.4.1", "delayed", "other"), ("full", "4.2.2", "failed", "bounce"),
                                 ("gone", "5.1.1", "failed", "bounce")):
        db.insert("businesses", {"place_id": f"dsn-{tag}", "token": f"dsn-{tag}", "category": "bakery", "city": "Austin, TX",
                                 "stage": "contacted", "contact_email": f"{tag}@dsn.test", "emails_sent": 1, "created_at": n,
                                 "updated_at": n})
        m = EmailMessage()
        m["From"], m["Subject"] = "mailer-daemon@mail.zoho.com", "Undelivered Mail Returned to Sender"
        m.set_content(f"Final-Recipient: rfc822; {tag}@dsn.test\nAction: {act}\nStatus: {code}\nhost 10.4.4.1 said no")
        assert replies.handle(m) == want and emailer.is_dnc(f"{tag}@dsn.test") == (want == "bounce")


def test_replies_in_the_spam_folder_count():
    class Box:
        def __init__(self, *a, **k): self.box = None
        def login(self, *a): pass
        def logout(self): pass
        def select(self, box, readonly=False):
            self.box = box
            return ("OK", [b"1"]) if box in self.boxes else ("NO", [b""])
        def search(self, *a): return "OK", [b"1"]
        def fetch(self, num, what): return "OK", [(b"1", f"Message-ID: <{self.box}@x.test>\nFrom: z@x.test\n\nhi".encode())]
    for boxes, want in ((("INBOX", "Spam"), 2), (("INBOX",), 0)):   # no Spam folder: nothing breaks; seen mail isn't read twice
        Box.boxes = boxes
        with mock.patch.object(config, "ZOHO_APP_PASSWORD", "x"), mock.patch.object(replies.imaplib, "IMAP4_SSL", Box), \
                mock.patch.object(replies, "share_stops", lambda: 0):
            assert sum(replies.run().values()) == want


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


# ---- 2026-12-16: what the final wording check found ----
def test_footer_year_only_when_a_visitor_sees_it():
    y = db.now().year
    for text, html in (("© 2012-", "© 2012-<script>document.write(new Date().getFullYear())</script>"),
                       ("© 2016 -", '© 2016 - <span id="year"></span>'), ("Photo © 2015 Ann © ", "new Date().getFullYear()")):
        assert sitecheck.footer_years(text, html) == []
    assert sitecheck.footer_years(f"© 2019-{y % 100}") == [y]
    assert sitecheck.footer_years("© 2012 -") == [y]                        # an open range: we don't know, so no claim
    assert sitecheck.footer_years("© 2012 Shop. All rights reserved") == [2012]
    assert sitecheck.footer_years("© 2012-2014 Shop") == [2014]
    assert sitecheck.footer_years("Since 2008 in Tampa © 2012 Shop") == [2012]
    for text in (f"© 2012, {y}", f"© 2012 & {y}", f"© 2012 | {y}", f"© 2012 through {y}", f"Photo © 2015 Ann. Roof Co {y} ©",
                 f"© Roof Co {y}. Theme © 2017 X", f"© 2012 Shop. Holiday hours {y - 1}"):
        assert sitecheck.footer_years(text) == [], text
    for html in ('© <span id="year">2019</span>', "© <span class='copyright-year'>2019</span>", "© <b class=year>2019</b>"):
        assert sitecheck.footer_years("© 2019", html) == [], html


def test_https_is_never_judged_by_a_time_out():
    import requests
    tries = []

    def answer(exc):
        def get(*a, **k):
            tries.append(1)
            raise exc
        tries.clear()
        with mock.patch.object(sitecheck.requests, "get", get), mock.patch.object(sitecheck, "_public_host", lambda h: True), \
                mock.patch.object(sitecheck.time, "sleep", lambda s: None):
            return sitecheck.https_works("http://a.test/")
    assert answer(requests.ConnectTimeout("x")) is None and answer(requests.ReadTimeout("x")) is None
    bad = "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
    for e in (requests.exceptions.SSLError(bad + "unable to get local issuer certificate"), requests.exceptions.SSLError(
            "UNEXPECTED_EOF_WHILE_READING"), requests.exceptions.SSLError("UNSAFE_LEGACY_RENEGOTIATION_DISABLED"),
            requests.exceptions.ConnectionError("Remote end closed connection without response"),
            requests.exceptions.ConnectionError("Network is unreachable"), requests.exceptions.TooManyRedirects("x")):
        assert answer(e) is None, e
    assert answer(requests.exceptions.SSLError(bad + "certificate has expired")) is False and len(tries) == 2
    assert answer(requests.exceptions.ConnectionError("[Errno 111] Connection refused")) is False and len(tries) == 2
    html = "<html><h1>Shop</h1></html>"
    page = sitecheck._parse("http://a.test/", html)
    assert "https" not in {c["key"] for c in sitecheck._checks(page, "http://a.test/", 1, 1, [], html, https="unknown")}


def test_description_and_call_link_we_might_have_missed():
    def keys(html):
        return {c["key"]: c["passed"] for c in sitecheck._checks(sitecheck._parse("https://a.test/", html), "https://a.test/", 1, 1, [], html)}
    assert keys('<meta name="description" content="Roofs in Tampa"><meta name="description" content="">')["description"]
    assert keys("<p>x</p>")["call"] is False and keys("<p>x</p>")["description"] is False
    assert "call" not in keys('<a href=" tel:1-800-ROOFERS">Call</a>') and "call" not in keys("<button onclick=\"location='TEL:813'\">")


def test_website_tip_is_read_again_before_email_two():
    old = {"domain": "a.test", "final_url": "http://a.test/", "checks_v": sitecheck.CHECKS_V, "score": 50,
           "checks": [{"key": "call", "passed": False, "finding": "x"}]}
    fixed = dict(old, checks=[{"key": "call", "passed": True, "finding": ""}])
    assert "tap-to-call" in local.tip({}, {}, {"site": old}, full=False)
    for now in (fixed, None):
        with mock.patch.object(sitecheck, "safe_analyze", lambda u, c="": now):
            assert local.tip({}, {}, {"site": local.site_today(old, "Tampa FL")}, full=False) is None
    # and the sender really does it, for email 2 only
    ago = db.iso(db.now() - timedelta(days=config.LOCAL_FOLLOWUP_DAYS + 1))
    for sent, looks in ((1, 1), (2, 0)):
        b = _biz(stage="contacted", emails_sent=sent, last_emailed_at=ago, site_json=json.dumps(old))
        for i in range(sent):
            db.insert("emails", {"business_id": b["id"], "to_email": b["contact_email"], "kind": "outreach", "status": "sent",
                                 "created_at": ago, "token": db.token()})
        with mock.patch.object(sitecheck, "safe_analyze", return_value=fixed) as look:
            res = _run(D)
            assert res["followups"] == 1, (sent, res)
        assert look.call_count == looks
        db.ex("DELETE FROM businesses WHERE id=?", (b["id"],))


def test_no_website_claim_takes_a_full_look():
    web, lite = {"website": "https://new.test"}, {"name": "x"}
    with mock.patch.object(local, "live_details", lambda b: web), mock.patch.object(local, "lite_details", lambda b: lite):
        with mock.patch.object(local, "details_left", lambda: config.DETAILS_VISIT_RESERVE - 20):
            assert local._email_details({}, must_look=True) == (web, True)
            assert local._email_details({}) == (lite, False)
        with mock.patch.object(local, "details_left", lambda: config.DETAILS_LOOK_RESERVE):
            assert local._email_details({}, must_look=True) == (lite, False)
    # last night's scan is the look: no second one is paid for; an older one needs it
    for days, want in ((0, False), (3, True)):
        b, asked = _biz(created_at=db.iso(db.now() - timedelta(days=days))), []
        keep = local.in_local_send_hours
        local.in_local_send_hours = lambda city: True
        try:
            with mock.patch.object(local, "_email_details", lambda row, must_look=False: (asked.append(must_look), False)):
                local.send_emails()
        finally:
            local.in_local_send_hours = keep
            db.ex("DELETE FROM businesses WHERE id=?", (b["id"],))
        assert asked == [want], asked


def test_old_upload_numbers_of_a_young_channel():
    from creator_audit import narrative
    m = {"channel": {"videos_analyzed": 14, "title": "T"}, "cadence": {"uploads_last_90_days": 14}}
    assert narrative.shaky_cadence(m)
    assert not narrative.shaky_cadence({**m, "channel": {"videos_analyzed": 15}})
    assert not narrative.shaky_cadence({**m, "cadence": {"uploads_last_90_days": 14, "young": True}})


def test_clip_note_says_nothing_about_all_their_episodes():
    lead = {"feed_url": "https://feeds.test/x", "youtube": "", "niche": ""}
    for old in ("Your episodes go up on YouTube as audio with cover art, so I made these as captioned audiograms. That format "
                "works well for audio-first shows on Shorts, Reels and TikTok.",
                "Your episodes go up on YouTube as audio with cover art, so I made these as captioned audiograms, sized for "
                "Shorts, Reels and TikTok."):
        body = clips.checked_body(lead, f"Hi,\n\n{old}\n\nWant these every week?")
        assert "cover art" not in body and "from the audio of the episode" in body and "\n\nWant these" in body
        assert "cover art" not in (clips.checked_note(lead, old) or "")



def test_unsubscribe_clicks_reach_the_other_program():
    db.ex("DELETE FROM dnc")
    assert replies.share_stops() == 0
    b = _biz(emails_sent=1)
    eid = db.insert("emails", {"business_id": b["id"], "to_email": b["contact_email"], "kind": "outreach", "status": "sent",
                               "created_at": db.iso(), "token": "unsubtok1"})
    db.insert("dnc", {"email": "gone@dead.test", "reason": "hard bounce: x", "created_at": db.iso()})
    assert outreach.unsubscribe("unsubtok1") == b["contact_email"] and eid
    sent = []
    with mock.patch.object(emailer, "send", lambda kind, to, subject, html, text, **k: sent.append((to, subject, text))):
        assert replies.share_stops() == 1
    assert sent[0][0] == config.ZOHO_ADDR and b["contact_email"] in sent[0][2] and "gone@dead.test" not in sent[0][2]

    def msg(frm, subject="Stop list (outreach)"):
        m = EmailMessage()
        m["From"], m["Subject"] = frm, subject
        m.set_content("Asked us to stop.\n\nbob@cuts.test\nAnn@Nails.test\nnikko@getreelkix.com\n")
        return m
    assert replies.handle(msg("x@other.test")) == "other" and not emailer.is_dnc("bob@cuts.test")
    assert replies.handle(msg("Nikko <nikko@getreelkix.com>")) == "stop_list"
    assert emailer.is_dnc("bob@cuts.test") and emailer.is_dnc("ann@nails.test") and not emailer.is_dnc("nikko@getreelkix.com")
    with mock.patch.object(emailer, "send", lambda *a, **k: sent.append(a)):      # never sent back
        db.insert("emails", {"to_email": "x", "kind": "alert", "subject": "Stop list (websites)", "status": "sent",
                             "created_at": db.iso(db.now() + timedelta(seconds=1)), "token": db.token()})
        assert replies.share_stops() == 0 and len(sent) == 1


def test_a_bare_no_to_the_second_round_is_a_no():
    for n, (rnd, want) in enumerate(((2, "optout"), (1, "change"))):
        b = _biz(stage="visited", emails_sent=1, first_visit_at=db.iso(), email_round=rnd)
        db.insert("emails", {"business_id": b["id"], "to_email": b["contact_email"], "kind": "outreach", "status": "sent",
                             "created_at": db.iso(), "token": f"round{n}", "message_id": f"<round{n}@websites.reelkix.com>"})
        m = EmailMessage()
        m["From"], m["Subject"], m["In-Reply-To"] = b["contact_email"], "Re: website", f"<round{n}@websites.reelkix.com>"
        m.set_content("No")
        assert replies.handle(m) == want and emailer.is_dnc(b["contact_email"]) == (want == "optout")


if __name__ == "__main__":
    db.init()
    _approve_all_wording()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "OK")
    print("FACTS PASSED")
