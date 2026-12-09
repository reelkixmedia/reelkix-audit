"""Offline test of the comment-to-DM bot with a fake Graph API.

    python tests/test_igbot.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="igbot_test_")
os.environ.update({"DATA_DIR": TMP, "BASE_URL": "http://testserver", "META_PAGE_TOKEN": "tok", "FB_PAGE_ID": "PAGE",
                   "IG_USER_ID": "IGU", "IG_USERNAME": "reelkixmedia", "IGBOT_ENABLED": "false"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from creator_audit import config, db, igbot  # noqa: E402

now = datetime.now(timezone.utc)
fresh = now.strftime("%Y-%m-%dT%H:%M:%S+0000")
old = (now - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%S+0000")
GETS = {
    "IGU/media": {"data": [{"id": "M1"}]},
    "M1/comments": {"data": [
        {"id": "c1", "text": "Mockup please!", "username": "joes_pizza", "timestamp": fresh},
        {"id": "c2", "text": "nice video", "username": "someone", "timestamp": fresh},
        {"id": "c3", "text": "MOCKUP", "username": "reelkixmedia", "timestamp": fresh},  # our own reply
        {"id": "c4", "text": "mockup", "username": "late", "timestamp": old},  # past Meta's 7 days
        {"id": "c5", "text": "mockups4u spam", "username": "x", "timestamp": fresh},  # not the whole word
    ]},
    "PAGE/posts": {"data": [{"id": "P1"}]},
    "P1/comments": {"data": [{"id": "f1", "message": "website?", "from": {"id": "u9"}, "created_time": fresh}]},
}
posts: list[tuple[str, dict | None, dict]] = []
igbot._get = lambda path, **p: GETS[path]
igbot._post = lambda path, json_body=None, **p: posts.append((path, json_body, p)) or {}

db.init()
# dry run: matches recorded, nothing sent
s = igbot.run()
assert s["checked"] == 4 and s["matched"] == 2 and s["dry_run"] == 2 and s["sent"] == 0, s
assert posts == []
# enabling later does not message the dry-run matches (they were recorded); new comments do get sent
config.IGBOT_ENABLED = True
GETS["M1/comments"]["data"].append({"id": "c6", "text": "AUDIT", "username": "new_biz", "timestamp": fresh})
s = igbot.run()
assert s["sent"] == 1 and s["checked"] == 1, s
dm = [p for p in posts if p[0] == "PAGE/messages"]
assert len(dm) == 1 and dm[0][1]["recipient"] == {"comment_id": "c6"}
assert "http://testserver/website-preview" in dm[0][1]["message"]["text"]
assert ("c6/replies", None, {"message": "Sent! Check your DMs"}) in posts
# second run: nobody is messaged twice
s = igbot.run()
assert s["sent"] == 0 and s["checked"] == 0, s
# a failed DM is recorded, not retried
igbot._post = lambda path, json_body=None, **p: (_ for _ in ()).throw(RuntimeError("400: blocked"))
GETS["P1/comments"]["data"].append({"id": "f2", "message": "Website", "from": {"id": "u8"}, "created_time": fresh})
s = igbot.run()
assert s["failed"] == 1, s
assert db.q1("SELECT status FROM social_comments WHERE comment_id='f2'")["status"] == "failed"
assert igbot.run()["checked"] == 0
print("igbot ok")
