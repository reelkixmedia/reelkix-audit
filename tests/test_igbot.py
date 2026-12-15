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
os.environ.update({"DATA_DIR": TMP, "WORDING_GATE": "false", "BASE_URL": "http://testserver", "META_PAGE_TOKEN": "tok", "FB_PAGE_ID": "PAGE",
                   "IG_USER_ID": "IGU", "IG_USERNAME": "reelkixmedia", "IGBOT_ENABLED": "false", "NTFY_TOPIC": ""})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from creator_audit import config, db, igbot, local  # noqa: E402

now = datetime.now(timezone.utc)
fmt = "%Y-%m-%dT%H:%M:%S+0000"
fresh = now.strftime(fmt)
old = (now - timedelta(days=9)).strftime(fmt)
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
    "PAGE/conversations": {"data": []},
}
posts: list[tuple[str, dict | None, dict]] = []


def fake_post(path, json_body=None, **p):
    posts.append((path, json_body, p))
    rid = (json_body or {}).get("recipient", {}).get("comment_id")
    return {"recipient_id": f"R-{rid}"} if rid else {}


igbot._get = lambda path, **p: GETS[path]
igbot._post = fake_post
db.init()
db.conn().executescript(igbot.SCHEMA)

# 1) dry run: matches recorded, nothing sent
s = igbot.run()
assert s["checked"] == 4 and s["matched"] == 2 and s["dry_run"] == 2, s
assert posts == []

config.IGBOT_ENABLED = True
# 2) a business we already have (its Instagram is on file) gets its finished preview straight away
db.ex("INSERT INTO businesses (place_id, token, stage, instagram_url, created_at, updated_at) VALUES (?,?,?,?,?,?)",
      ("pl1", "tokBAY", "built", "https://www.instagram.com/BayPlumbingTampa/", db.iso(), db.iso()))
local.lite_details = lambda b: {"name": "Bay Plumbing"} if b["place_id"] == "pl1" else None
GETS["M1/comments"]["data"].append({"id": "c6", "text": "AUDIT", "username": "bayplumbingtampa", "timestamp": fresh})
# 3) someone we don't know gets one friendly question
GETS["M1/comments"]["data"].append({"id": "c7", "text": "website pls", "username": "unknown_biz", "timestamp": fresh})
s = igbot.run()
assert s["preview_sent"] == 1 and s["asked"] == 1 and s["checked"] == 2, s
dms = {p[1]["recipient"]["comment_id"]: p[1]["message"]["text"] for p in posts if p[0] == "PAGE/messages"}
assert "Bay Plumbing" in dms["c6"] and "http://testserver/b/tokBAY" in dms["c6"] and "30 days" in dms["c6"]
assert "name of your business" in dms["c7"]
for t in dms.values():  # reads like a person: no instructions, no automation talk
    low = t.lower()
    assert "type" not in low and " ai" not in low and "automat" not in low and "bot" not in low, t
assert ("c6/replies", None, {"message": "Sent! Check your DMs"}) in posts
assert igbot.run()["checked"] == 0  # nobody is messaged twice

# 4) they answer with their business: we find it, build the preview and send it as a plain message
later = (now + timedelta(minutes=5)).strftime(fmt)
GETS["PAGE/conversations"] = {"data": [{"messages": {"data": [
    {"message": "Sunrise Bakery in Orlando", "from": {"id": "R-c7"}, "created_time": later}]}}]}
local.self_serve_search = lambda name, city, ip: [
    {"place_id": "pl9", "name": "Sunrise Bakery", "address": "1 Main St, Orlando, FL"},
    {"place_id": "pl8", "name": "Sunrise Bakery", "address": "9 Bay St, Tampa, FL"}]
local.self_serve_build = lambda place_id, ip: f"tok-{place_id}"
posts.clear()
s = igbot.run()
assert s["preview_sent"] == 1, s
dm = [p for p in posts if p[0] == "PAGE/messages"][0][1]
assert dm["recipient"] == {"id": "R-c7"} and "Sunrise Bakery" in dm["message"]["text"]
assert "http://testserver/b/tok-pl9" in dm["message"]["text"]  # the Orlando one they named

# 5) an unclear answer goes to Nikko, nobody gets a guessed preview
GETS["P1/comments"]["data"].append({"id": "f2", "message": "Website", "from": {"id": "u8"}, "created_time": fresh})
igbot.run()
GETS["PAGE/conversations"] = {"data": [{"messages": {"data": [
    {"message": "lol idk", "from": {"id": "R-f2"}, "created_time": later}]}}]}
local.self_serve_search = lambda name, city, ip: [{"place_id": "a", "name": "Ace Roofing", "address": "Tampa"},
                                                  {"place_id": "b", "name": "Best Pools", "address": "Tampa"}]
posts.clear()
s = igbot.run()
assert s["needs_nikko"] == 1 and not [p for p in posts if p[0] == "PAGE/messages"], s

# 6) a failed DM is recorded, not retried
igbot._post = lambda path, json_body=None, **p: (_ for _ in ()).throw(RuntimeError("400: blocked"))
GETS["P1/comments"]["data"].append({"id": "f3", "message": "Website", "from": {"id": "u7"}, "created_time": fresh})
s = igbot.run()
assert s["failed"] == 1, s
assert db.q1("SELECT status FROM social_comments WHERE comment_id='f3'")["status"] == "failed"
assert igbot.run()["checked"] == 0
print("igbot ok")

# 7) someone DMs us first (no comment) asking for one: same friendly question, then the same preview flow
igbot._post = fake_post
posts.clear()
GETS["PAGE/conversations"] = {"data": [{"messages": {"data": [
    {"id": "m1", "message": "hey can you do one for me?", "from": {"id": "S1", "username": "newshop"}, "created_time": fresh}]}},
    {"messages": {"data": [{"id": "m2", "message": "love your videos", "from": {"id": "S2"}, "created_time": later}]}}]}
s = igbot.run()
assert s.get("dm_requests") == 1 and s["asked"] == 1, s
dm = [p for p in posts if p[0] == "PAGE/messages"]
assert len(dm) == 1 and dm[0][1]["recipient"] == {"id": "S1"} and "name of your business" in dm[0][1]["message"]["text"]
posts.clear()
assert igbot.run().get("dm_requests") is None  # not asked twice
# their answer builds + sends the preview
GETS["PAGE/conversations"] = {"data": [{"messages": {"data": [
    {"id": "m3", "message": "Sunrise Bakery Orlando", "from": {"id": "S1"},
     "created_time": (now + timedelta(minutes=30)).strftime(fmt)}]}}]}
local.self_serve_search = lambda name, city, ip: [{"place_id": "pl9", "name": "Sunrise Bakery", "address": "Orlando, FL"}]
s = igbot.run()
assert s["preview_sent"] == 1, s
assert igbot.match_dm("MOCKUP") == "MOCKUP" and igbot.match_dm("free preview?") == "ASK" and not igbot.match_dm("thanks!")
print("igbot DM ok")
