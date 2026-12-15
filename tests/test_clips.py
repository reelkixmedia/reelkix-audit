"""Offline test of podcast clip outreach: worker uploads leads -> claims one -> posts samples -> admin approves
-> send window / daily cap -> pitch + follow-ups (outbox) -> reply stops follow-ups -> unsubscribe link.

    python tests/test_clips.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="clips_test_")
os.environ.update({"DATA_DIR": TMP, "WORDING_GATE": "false", "EMAIL_DOMAIN_CHECK": "false", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver",
                   "VIDEO_WORKER_KEY": "wk", "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "YOUTUBE_API_KEY": "fake",
                   "GOOGLE_PLACES_API_KEY": "fake", "CLIP_DAILY_LIMIT": "3", "CLIP_REVIEW_BACKLOG": "1", "CLIP_AUTO_APPROVE": "false",
                   "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL"})
if os.environ.get("TEST_DATABASE_URL"):
    os.environ.update({"DATABASE_URL": os.environ["TEST_DATABASE_URL"], "ALLOW_OUTBOX": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from creator_audit import clips, config, db  # noqa: E402
from creator_audit.app import app  # noqa: E402

AUTH = ("admin", "pw")
W = {"X-Worker-Key": "wk"}
PAGE = "https://reelkix-clips.netlify.app/abc123def456/"


def lead(i: int, **kw) -> dict:
    return {"feed_url": f"https://feeds.example.com/{i}.xml", "show": f"Show {i}", "host": f"Host {i}", "greeting": f"Host{i}",
            "email": f"host{i}@show{i}.com", "niche": "business", "subs": 5000 + i, "shorts_recent": i % 2,
            "episode_title": f"Episode about thing {i}", "episode_url": f"https://youtube.com/watch?v={i}", **kw}


def outbox() -> list[str]:
    return sorted(p.name for p in config.OUTBOX_DIR.glob("*.eml"))


def test_clip_flow():
    db.init()
    c = TestClient(app)

    # worker auth + lead upload (dupes by feed or email are skipped, DNC emails land closed)
    assert c.post("/api/clips/leads", json=[lead(1)]).status_code == 401
    db.ex("INSERT INTO dnc (email, reason, created_at) VALUES (?,?,?)", ("host3@show3.com", "test", db.iso()))
    r = c.post("/api/clips/leads", headers=W, json=[lead(1), lead(2), lead(3), lead(1), {"show": "no feed"}]).json()
    assert r == {"added": 3, "skipped": 2}, r
    assert db.q1("SELECT stage FROM clip_leads WHERE email='host3@show3.com'")["stage"] == "unsubscribed"

    # claim: lead with 0 recent Shorts first; backlog of 1 stops a second claim
    got = c.post("/api/clips/claim", headers=W).json()
    assert got["show"] == "Show 2", got
    assert c.post("/api/clips/claim", headers=W).json() == {}
    bad = c.post(f"/api/clips/{got['id']}/samples", headers=W, json={"clips": []})
    assert bad.status_code == 409
    clips_in = [{"title": f"Clip {k}", "url": f"{PAGE}clip{k}.mp4", "start": 10 * k, "end": 10 * k + 30} for k in (1, 2, 3)]
    assert c.post(f"/api/clips/{got['id']}/samples", headers=W,
                  json={"page_url": PAGE, "page_expires": "2030-01-01", "clips": clips_in}).json() == {"ok": True}
    l2 = clips.get(got["id"])
    assert l2["stage"] == "samples_ready" and PAGE in l2["body"] and "Hey Host2," in l2["body"] and "Clip 3" in l2["body"]
    # a redo (re-cut after the wording check) replaces clips, keeps it in review, stores flags + niche
    redo = [{**x, "title": x["title"] + " fixed"} for x in clips_in]
    assert c.post(f"/api/clips/{got['id']}/samples", headers=W, json={"page_url": PAGE, "clips": redo, "redo": True,
                  "flags": ["Title changed: was 'X is fake'"], "niche": "Investing"}).json() == {"ok": True}
    l2 = clips.get(got["id"])
    assert l2["stage"] == "samples_ready" and "Clip 3 fixed" in l2["body"] and l2["niche"] == "Investing"
    assert c.post(f"/api/clips/{got['id']}/samples", headers=W, json={"page_url": PAGE, "clips": redo}).status_code == 409

    # retire closes only untouched leads (Show 1 is new; Show 2 is in review and stays)
    r = c.post("/api/clips/retire", headers=W, json={"feed_urls": [lead(1)["feed_url"], lead(2)["feed_url"]],
                                                      "reason": "old list"}).json()
    assert r == {"retired": 1}, r
    assert db.q1("SELECT stage FROM clip_leads WHERE show='Show 1'")["stage"] == "skipped"
    assert clips.get(got["id"])["stage"] == "samples_ready"
    db.ex("UPDATE clip_leads SET stage='new', reason=NULL WHERE show='Show 1'")

    # board renders for admin only, with the clips embedded
    assert c.get("/admin/clips").status_code == 401
    page = c.get("/admin/clips?tab=review", auth=AUTH).text
    assert "Show 2" in page and f"{PAGE}clip1.mp4" in page and "Approve and queue" in page
    assert "Wording check" in page and "was &#39;X is fake&#39;" in page

    # approve requires the link to stay in the body
    r = c.post(f"/admin/clips/{got['id']}/approve", auth=AUTH, data={"subject": "s", "body": "no link"},
               follow_redirects=False)
    assert r.status_code == 400
    body = l2["body"].replace("I cut", "I really cut")
    r = c.post(f"/admin/clips/{got['id']}/approve", auth=AUTH, data={"subject": "made 3 clips", "body": body},
               follow_redirects=False)
    assert r.status_code == 303 and clips.get(got["id"])["stage"] == "approved"

    # send window: a Saturday never sends; a weekday at 11:00 New York does
    sat = datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    wed = datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc)
    assert not clips.in_send_window(sat) and clips.in_send_window(wed)
    before = len(outbox())
    res = clips.send_due(ignore_hours=True)
    assert res["pitches"] == 1, res
    l2 = clips.get(got["id"])
    assert l2["stage"] == "emailed" and l2["emails_sent"] == 1
    eml = (config.OUTBOX_DIR / outbox()[-1]).read_text(errors="ignore")
    assert len(outbox()) == before + 1
    assert "Reply-To:" in eml and "nikko@notify.reelkix.com" in eml and "public feed" in eml and "List-Unsubscribe" in eml
    assert "I really cut" in eml

    # follow-up #1 only after day 3; #2 after day 8; then nothing
    assert clips.send_due(ignore_hours=True)["followups"] == 0
    first = db.q1("SELECT id FROM emails WHERE clip_lead_id=? AND kind='clip_pitch'", (got["id"],))["id"]
    db.ex("UPDATE emails SET created_at=? WHERE id=?", (db.iso(db.now() - timedelta(days=3, minutes=1)), first))
    assert clips.send_due(ignore_hours=True)["followups"] == 1
    assert clips.send_due(ignore_hours=True)["followups"] == 0
    db.ex("UPDATE emails SET created_at=? WHERE id=?", (db.iso(db.now() - timedelta(days=8, minutes=1)), first))
    res = clips.send_due(ignore_hours=True)
    assert res["followups"] == 1 or res.get("skipped") == "daily limit reached", res
    if res.get("skipped"):
        db.ex("UPDATE emails SET created_at=? WHERE kind='clip_followup'", (db.iso(db.now() - timedelta(days=1)),))
        assert clips.send_due(ignore_hours=True)["followups"] == 1
    assert clips.get(got["id"])["emails_sent"] == 3
    assert clips.send_due(ignore_hours=True)["followups"] == 0
    last = (config.OUTBOX_DIR / outbox()[-1]).read_text(errors="ignore")
    assert "Re: made 3 clips" in last and "comes down" in last

    # a second lead: claim -> samples -> approve -> pitch, then "Replied" stops its follow-ups
    nxt = c.post("/api/clips/claim", headers=W).json()
    assert nxt["show"] == "Show 1"
    c.post(f"/api/clips/{nxt['id']}/samples", headers=W, json={"page_url": PAGE, "clips": clips_in})
    clips.approve(nxt["id"], "subj", clips.get(nxt["id"])["body"])
    db.ex("DELETE FROM emails WHERE kind LIKE 'clip_%' AND clip_lead_id=?", (got["id"],))  # free today's cap
    assert clips.send_due(ignore_hours=True)["pitches"] == 1
    r = c.post(f"/admin/clips/{nxt['id']}/mark", auth=AUTH, data={"stage": "won", "tab": "pitched"}, follow_redirects=False)
    assert r.status_code == 303 and clips.get(nxt["id"])["stage"] == "won"
    p1 = db.q1("SELECT id FROM emails WHERE clip_lead_id=? AND kind='clip_pitch'", (nxt["id"],))["id"]
    db.ex("UPDATE emails SET created_at=? WHERE id=?", (db.iso(db.now() - timedelta(days=9)), p1))
    assert clips.send_due(ignore_hours=True)["followups"] == 0

    # unsubscribe link closes the lead and adds the email to do-not-contact
    tok = db.q1("SELECT token FROM emails WHERE clip_lead_id=? AND kind='clip_pitch'", (nxt["id"],))["token"]
    assert c.get(f"/u/{tok}").status_code == 200
    assert clips.get(nxt["id"])["stage"] == "unsubscribed"
    assert db.q1("SELECT 1 FROM dnc WHERE email='host1@show1.com'")

    # click tracking may redirect to the clip page host
    r = c.get(f"/c/{tok}", params={"u": PAGE}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == PAGE

    # auto-approve: a clean set (or one with only automatic fixes) skips Review, a "Check" note waits;
    # the worker pauses when approved sets pile up
    c.post("/api/clips/leads", headers=W, json=[lead(10)])
    got = c.post("/api/clips/claim", headers=W).json()
    c.post(f"/api/clips/{got['id']}/samples", headers=W,
           json={"page_url": PAGE, "clips": clips_in, "flags": ['Clip 1 caption fixed: "a" -> "and"']})
    assert clips.get(got["id"])["stage"] == "samples_ready"  # auto-approve off: waits
    config.CLIP_AUTO_APPROVE = True
    assert clips.release_clean_review() == 1 and clips.get(got["id"])["stage"] == "approved"
    clips.mark(got["id"], "skipped")
    c.post("/api/clips/leads", headers=W, json=[lead(7), lead(8), lead(11)])
    for want, flags in (("approved", []), ("approved", ['Clip 2 title: "x" -> "y" (one casing style)']),
                        ("samples_ready", ["Check clip 2: could sound harsh out of context"])):
        got = c.post("/api/clips/claim", headers=W).json()
        assert got, want
        c.post(f"/api/clips/{got['id']}/samples", headers=W, json={"page_url": PAGE, "clips": clips_in, "flags": flags})
        assert clips.get(got["id"])["stage"] == want, (want, clips.get(got["id"])["stage"])
        if want == "samples_ready":
            assert clips.release_clean_review() == 0
            clips.mark(got["id"], "skipped")
    old = config.CLIP_APPROVED_BACKLOG
    config.CLIP_APPROVED_BACKLOG = 1
    c.post("/api/clips/leads", headers=W, json=[lead(9)])
    assert c.post("/api/clips/claim", headers=W).json() == {}
    config.CLIP_APPROVED_BACKLOG, config.CLIP_AUTO_APPROVE = old, False

    # targeting: shows already posting Shorts and tiny channels are never sampled; 10K-150K channels go first
    c.post("/api/clips/leads", headers=W, json=[lead(20, shorts_recent=5), lead(21, youtube="https://youtube.com/@t", subs=400),
                                                lead(22, priority=99), lead(23, subs=40_000)])
    old_bl, config.CLIP_REVIEW_BACKLOG = config.CLIP_REVIEW_BACKLOG, 99
    order = []
    while (g := c.post("/api/clips/claim", headers=W).json()):
        order.append(g["show"])
        clips.mark(g["id"], "skipped")
    config.CLIP_REVIEW_BACKLOG = old_bl
    assert order[:2] == ["Show 23", "Show 22"] and "Show 20" not in order and "Show 21" not in order, order

    # Resend webhook: a signed hard bounce or spam complaint puts the address on do-not-contact; soft bounces don't
    import base64, hashlib, hmac, time as _t
    from creator_audit import emailer
    key = b"0123456789abcdef0123456789abcdef"
    config.RESEND_WEBHOOK_SECRET = "whsec_" + base64.b64encode(key).decode()

    def hook(ev, good=True):
        body = json.dumps(ev).encode()
        mid, ts = "msg_1", str(int(_t.time()))
        sig = base64.b64encode(hmac.new(key if good else b"x" * 32, f"{mid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
        return c.post("/webhooks/resend", content=body, headers={"svix-id": mid, "svix-timestamp": ts, "svix-signature": "v1," + sig})

    soft = {"type": "email.bounced", "data": {"to": ["soft@x.com"], "bounce": {"type": "Transient"}}}
    hard = {"type": "email.bounced", "data": {"to": ["Hard@X.com"], "bounce": {"type": "Permanent", "subType": "General"}}}
    spam = {"type": "email.complained", "data": {"to": ["spam@x.com"]}}
    assert hook(hard, good=False).status_code == 400 and not emailer.is_dnc("hard@x.com")
    assert hook(soft).json().get("ignored") and not emailer.is_dnc("soft@x.com")
    assert hook(hard).json()["dnc_added"] == 1 and emailer.is_dnc("hard@x.com")
    assert hook(spam).json()["dnc_added"] == 1 and emailer.is_dnc("spam@x.com")
    config.RESEND_WEBHOOK_SECRET = ""
    assert hook(hard).status_code == 404

    # every tab renders
    for key, _, _ in clips.BOARD:
        assert c.get(f"/admin/clips?tab={key}", auth=AUTH).status_code == 200
    print("clip flow OK")


def test_exact_duplicate_is_never_sent():
    from creator_audit import emailer
    before = len(outbox())
    emailer.send("clip_pitch", "dup@example.org", "made 3 clips", "<p>hi</p>", "hi there")
    try:
        emailer.send("clip_pitch", "DUP@example.org", "made 3 clips", "<p>hi</p>", "hi  there")
        raise AssertionError("second identical pitch was sent")
    except emailer.AlreadySent:
        pass
    emailer.send("clip_followup", "dup@example.org", "Re: made 3 clips", "<p>f1</p>", "follow-up one")
    emailer.send("clip_followup", "dup@example.org", "Re: made 3 clips", "<p>f2</p>", "follow-up two")  # different text: ok
    try:
        emailer.send("clip_followup", "dup@example.org", "Re: made 3 clips", "<p>f2</p>", "follow-up two")
        raise AssertionError("second identical follow-up was sent")
    except emailer.AlreadySent:
        pass
    assert len(outbox()) == before + 3, (len(outbox()), before)
    assert emailer.duplicate_report() == []
    # backstop: a duplicate that slipped in some other way raises the alert
    config.ADMIN_EMAIL = "admin@example.org"
    db.insert("emails", {"token": db.token(16), "kind": "clip_pitch", "to_email": "dup@example.org",
                         "subject": "made 3 clips", "status": "sent", "created_at": db.iso(),
                         "body_hash": emailer.body_hash("made 3 clips", "hi there")})
    assert emailer.duplicate_watch() == {"duplicates": 1}
    assert db.q1("SELECT COUNT(*) n FROM emails WHERE kind='alert' AND subject LIKE '%duplicate outreach%'")["n"] == 1
    emailer.duplicate_watch()   # only one alert a day
    assert db.q1("SELECT COUNT(*) n FROM emails WHERE kind='alert' AND subject LIKE '%duplicate outreach%'")["n"] == 1
    print("duplicate guard OK")


def test_gaming_wording():
    g = {"show": "KryoGTA", "greeting": "Kryo", "episode_title": "GTA 6 story mode part 4", "niche": "gaming",
         "page_url": "https://clips.reelkix.com/x/", "clips_json": '[{"title": "t"}]', "page_expires": None}
    body = clips.draft(g)[1]
    assert "channel link" in body and "next stream or video" in body
    assert "my own gaming channel" in clips.followup_body(g, 1)
    church = {**g, "show": "Grace Church", "episode_title": "Sunday live stream", "niche": "Religion"}
    assert "show link" in clips.draft(church)[1] and clips.SHORTS_PROOF in clips.followup_body(church, 1)
    tw = {**g, "feed_url": "https://www.twitch.tv/kryogta", "episode_title": "GTA 6 Ch. 4"}
    assert 'Your stream "GTA 6 Ch. 4" had some strong moments' in clips.draft(tw)[1]
    assert 'clips from your stream "GTA 6 Ch. 4"' in clips.followup_body(tw, 1)
    assert "Your stream" not in clips.draft(g)[1]
    print("gaming wording OK")


if __name__ == "__main__":
    test_clip_flow()
    test_exact_duplicate_is_never_sent()
    test_gaming_wording()
