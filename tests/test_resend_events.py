"""Offline test of the Resend bounce check (resend_events.py): no network, no email sent.

    python tests/test_resend_events.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="resend_events_test_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "WORDING_GATE": "false", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw", "BASE_URL": "http://testserver",
                   "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "YOUTUBE_API_KEY": "fake",
                   "GOOGLE_PLACES_API_KEY": "fake", "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL"})
os.environ.pop("RESEND_READ_API_KEY", None)
if os.environ.get("TEST_DATABASE_URL"):
    os.environ.update({"DATABASE_URL": os.environ["TEST_DATABASE_URL"], "ALLOW_OUTBOX": "true"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from creator_audit import clips, config, db, emailer, resend_events  # noqa: E402

SENDER = "Nikko at Reelkix <nikko@notify.reelkix.com>"


class Resp:
    def __init__(self, status: int, body: dict | None = None, headers: dict | None = None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def lead(i: int, email: str, stage: str, emails_sent: int = 0) -> int:
    return db.insert("clip_leads", {"feed_url": f"https://feeds.example.com/{i}.xml", "show": f"Show {i}",
                                    "email": email, "stage": stage, "emails_sent": emails_sent,
                                    "created_at": db.iso(), "updated_at": db.iso()})


def item(rid: str, to: str, ev: str, days_ago: float = 1) -> dict:
    when = (db.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S.%f+00")
    return {"id": rid, "to": [to], "from": SENDER, "created_at": when, "subject": "s", "last_event": ev}


def test_resend_events():
    db.init()
    # a podcast lead pitched 4 days ago (first follow-up due on day 3) whose address bounced
    bounced = lead(1, "Host1@Show1.com", "emailed", emails_sent=1)
    db.insert("emails", {"token": "t1", "kind": "clip_pitch", "to_email": "Host1@Show1.com", "subject": "s",
                         "status": "sent", "created_at": db.iso(db.now() - timedelta(days=4)), "clip_lead_id": bounced})
    approved = lead(2, "host2@show2.com", "approved")        # spam mark before its first email went out
    replied = lead(3, "host3@show3.com", "replied")         # closed leads keep their stage
    fine = lead(4, "host4@show4.com", "emailed", emails_sent=1)
    known = lead(5, "old@bounce.test", "emailed", emails_sent=2)
    assert [l["id"] for l in clips.due_followups()] == [bounced]

    # 1) no read key: the known-bounces list still works (hashes only), the Resend read is skipped and says why
    resend_events.KNOWN_BOUNCED_SHA = {hashlib.sha256(b"old@bounce.test").hexdigest()[:24]}
    r = resend_events.run(get=lambda *a: (_ for _ in ()).throw(AssertionError("no key: must not call Resend")))
    assert r["known_dnc_added"] == 1 and r["known_leads_closed"] == 1 and "RESEND_READ_API_KEY" in r["skipped"], r
    assert emailer.is_dnc("old@bounce.test") and clips.get(known)["stage"] == "bounced"
    assert resend_events.run(get=None)["known_dnc_added"] == 0          # second pass: nothing new

    # 2) a sending-only key: Resend says 401 -> skipped with the hint, nothing changed
    os.environ["RESEND_READ_API_KEY"] = "re_test_sending_only"
    r = resend_events.run(get=lambda url, params, headers: Resp(401, {"message": "This API key is restricted"}))
    assert "full access" in r["skipped"] and not emailer.is_dnc("host1@show1.com"), r

    # 3) a full-access key: two pages, newest first; the first good read looks back the backfill window
    page1 = [item("e1", "Host One <HOST1@show1.com>", "bounced"), item("e2", "host2@show2.com", "complained"),
             item("e3", "host3@show3.com", "suppressed"), item("e4", "host4@show4.com", "delivered"),
             item("e5", "slow@x.com", "delivery_delayed"), item("e6", "fail@x.com", "failed")]
    page2 = [item("e7", "late@x.com", "bounced", days_ago=30), item("e8", "too-old@x.com", "bounced", days_ago=60)]
    calls: list[dict] = []

    def get(url, params, headers):
        assert url == resend_events.API and headers["Authorization"] == "Bearer re_test_full"
        calls.append(params)
        if len(calls) == 1:
            return Resp(429, headers={"retry-after": "0"})              # rate limited once: retried
        if "after" not in params:
            return Resp(200, {"object": "list", "has_more": True, "data": page1})
        assert params["after"] == "e6"
        return Resp(200, {"object": "list", "has_more": True, "data": page2})   # oldest is past the window: stop

    os.environ["RESEND_READ_API_KEY"] = "re_test_full"
    r = resend_events.run(get=get, sleep=lambda s: None)
    assert len(calls) == 3, calls
    assert r["days"] == config.RESEND_EVENTS_BACKFILL_DAYS
    assert (r["read"], r["bounced"], r["complained"], r["suppressed"], r["delayed"], r["failed"]) == (8, 3, 1, 1, 1, 1), r
    assert r["dnc_added"] == 5 and r["clip_leads_closed"] == 2, r    # host1, host2, host3, late, too-old
    assert "@" not in str(r), "cron log is public: counts only"
    for a in ("host1@show1.com", "host2@show2.com", "host3@show3.com", "late@x.com"):
        assert emailer.is_dnc(a), a
    assert not emailer.is_dnc("host4@show4.com") and not emailer.is_dnc("slow@x.com") and not emailer.is_dnc("fail@x.com")
    assert db.q1("SELECT reason FROM dnc WHERE email='host1@show1.com'")["reason"] == "hard bounce (Resend)"
    assert clips.get(bounced)["stage"] == "bounced" and clips.get(approved)["stage"] == "bounced"
    assert clips.get(replied)["stage"] == "replied" and clips.get(fine)["stage"] == "emailed"

    # the bounced lead gets no follow-up any more
    assert [l["id"] for l in clips.due_followups()] == []

    # 4) later passes look back the short window and change nothing new
    calls.clear()
    r = resend_events.run(get=lambda url, params, headers: Resp(200, {"has_more": False, "data": page1}),
                          sleep=lambda s: None)
    assert r["days"] == config.RESEND_EVENTS_DAYS and r["dnc_added"] == 0 and r["clip_leads_closed"] == 0, r

    # 5) the scheduler runs it before the sends
    from creator_audit import tasks
    names = [t[0] for t in tasks.TASKS]
    assert names.index("resend_events") < min(names.index(n) for n in ("local_send", "outreach_send", "clip_send", "ads_send"))
    os.environ.pop("RESEND_READ_API_KEY", None)
    print("resend events OK")


if __name__ == "__main__":
    test_resend_events()
