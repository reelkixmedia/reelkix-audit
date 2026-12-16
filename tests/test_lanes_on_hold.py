"""Creator audits and podcast clips are on hold (2026-12-16): nothing is scanned, sampled or emailed, and the rest works.

    python tests/test_lanes_on_hold.py
"""
import os
import sys
import tempfile
from pathlib import Path

for k in ("CREATOR_LANE_ON", "CLIP_LANE_ON"):
    os.environ.pop(k, None)
os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="hold_test_"), "WORDING_GATE": "false", "SMTP_HOST": "",
                   "YOUTUBE_API_KEY": "fake", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false",
                   "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from creator_audit import clips, config, db, emailer, outreach, youtube  # noqa: E402

db.init()


def boom(*a, **k):
    raise AssertionError("a lane on hold did something")


emailer.send, youtube.client = boom, boom
db.ex("INSERT INTO clip_leads (feed_url, show, email, stage, created_at, updated_at) VALUES "
      "('https://y.example/feed','Y','b@y.example','new',?,?)", (db.iso(), db.iso()))
assert not config.CREATOR_LANE_ON and not config.CLIP_LANE_ON
assert "on hold" in outreach.daily_scan()["skipped"]
assert "on hold" in outreach.creator_contact_backfill()["skipped"]
assert "on hold" in outreach.send_due(ignore_hours=True)["skipped"]
assert "on hold" in clips.send_due(ignore_hours=True)["skipped"]
assert clips.claim() is None
config.CLIP_LANE_ON = True
assert clips.claim(), "switched back on, the worker gets work again"
print("ok")
