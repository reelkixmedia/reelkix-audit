"""Instagram replies from the businesses Nikko wrote to (inbox.py), with a stand-in for Meta. Nothing is sent anywhere.

    python tests/test_inbox.py
"""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="inbox_test_"), "WORDING_GATE": "false", "SMTP_HOST": "",
                   "ADMIN_PASSWORD": "pw", "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL", "META_PAGE_TOKEN": "",
                   "FB_PAGE_ID": "", "IG_USER_ID": ""})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402
from creator_audit import app, config, db, emailer, igbot, inbox, social  # noqa: E402

db.init()
c = TestClient(app.app)
c.auth = ("admin", "pw")
assert inbox.run()["skipped"] and "isn't connected yet" in c.get("/admin/messages?tab=replies").text


def lead(i, ig, status="sent"):
    social.add([{"ref": f"r{i}", "lane": "website", "name": f"Shop {i}", "city": "Springfield, MO", "email": None,
                 "website": None, "facebook": f"https://www.facebook.com/shoppage{i}", "instagram": f"https://instagram.com/{ig}"}])
    lid = db.q1("SELECT id FROM social_leads WHERE ref=?", (f"r{i}",))["id"]
    if status != "new":
        social.mark_sent(lid, "instagram", "Hi")
    return lid


a, b, n, stranger = lead(1, "shop.one"), lead(2, "shop_two"), lead(3, "shop3", "new"), None
config.META_PAGE_TOKEN, config.FB_PAGE_ID, config.IG_USER_ID, config.IG_USERNAME = "t", "PAGE", "IG", "reelkixmedia"
now = db.now()
T = lambda m: (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S+0000")  # noqa: E731
CONVS = []


def conv(uid, user, *msgs):
    CONVS.append({"participants": {"data": [{"id": "IG", "username": "reelkixmedia"}, {"id": uid, "username": user}]},
                  "messages": {"data": [{"id": mid, "message": text, "from": {"id": frm, "username": user if frm == uid else "reelkixmedia"},
                                         "created_time": T(ago)} for mid, frm, text, ago in reversed(msgs)]}})


conv("U1", "shop.one", ("m1", "IG", "Hi", 300), ("m2", "U1", "Yes! How much is it?", 20))
conv("U2", "Shop_Two", ("m3", "IG", "Hi", 300), ("m4", "U2", "No thanks, we're good.", 10))
conv("U3", "shop3", ("m5", "U3", "who is this?", 5))           # on the list but never written to
conv("U4", "someone", ("m6", "U4", "can you do a preview for me?", 5))  # not on the list: igbot's
pushes, sent = [], []
with mock.patch.object(igbot, "_get", lambda path, **p: {"data": CONVS} if path == "PAGE/conversations" else {"data": []}), \
        mock.patch.object(emailer, "notify", lambda *a, **k: pushes.append((a, k)) or True):
    s = inbox.run()
    assert s["saved"] == 4 and s["new_replies"] == 2, s
    assert inbox.run()["saved"] == 0 and len(pushes) == 2, "nothing twice"
assert db.q1("SELECT status FROM social_leads WHERE id=?", (a,))["status"] == "answered"
assert db.q1("SELECT status FROM social_leads WHERE id=?", (b,))["status"] == "said_no", "a no stops everything"
assert db.q1("SELECT status FROM social_leads WHERE id=?", (n,))["status"] == "new"
assert "tab=replies#tU1" in pushes[0][1]["click"] and pushes[0][1]["priority"] == "high" and "How much" not in str(pushes)
assert igbot._new_dm_requests.__code__ and inbox.is_lead("SHOP.ONE") and not inbox.is_lead("someone") and not inbox.is_lead("shop3")

h = c.get("/admin/messages?tab=replies").text
assert "Yes! How much is it?" in h and h.index("tU1") < h.index("tU2") and "U3" not in h and "U4" not in h
assert 'Replies<b>1</b>' in h, "one waits for his answer"

# his answer: sent right away with the token here
with mock.patch.object(igbot, "_post", lambda path, body=None, **k: sent.append((path, body)) or {"message_id": "m7"}):
    r = c.post("/admin/messages/replies/U1", data={"body": "It's $249, the price is on the page."}, follow_redirects=False)
assert r.status_code == 303 and "note=&" in r.headers["location"] and sent == [("PAGE/messages", {"recipient": {"id": "U1"}, "message": {"text": "It's $249, the price is on the page."}})]
assert 'Replies<b></b>' in c.get("/admin/messages?tab=replies").text
# Meta lists it later under its own id: not saved twice
CONVS[0]["messages"]["data"].insert(0, {"id": "m7", "message": "It's $249, the price is on the page.", "from": {"id": "IG"}, "created_time": T(0)})
with mock.patch.object(igbot, "_get", lambda path, **p: {"data": CONVS}), mock.patch.object(emailer, "notify", lambda *a, **k: True):
    assert inbox.run()["saved"] == 0
# no token on the server: saved, and the next run sends it
config.META_PAGE_TOKEN = ""
r = c.post("/admin/messages/replies/U1", data={"body": "Want me to put it live?"}, follow_redirects=False)
assert "10%20minutes" in r.headers["location"] and db.q1("SELECT status FROM social_dms WHERE body='Want me to put it live?'")["status"] == "queued"
config.META_PAGE_TOKEN = "t"
with mock.patch.object(igbot, "_get", lambda path, **p: {"data": []}), mock.patch.object(igbot, "_post", lambda *a, **k: {}):
    assert inbox.run()["answers_sent"] == 1
# more than a day after their last message: only in the app
db.ex("UPDATE social_dms SET at=? WHERE thread='U2'", (db.iso(now - timedelta(days=2)),))
assert "day" in c.post("/admin/messages/replies/U2", data={"body": "ok"}, follow_redirects=False).headers["location"]
assert "only lets you answer in the app" in c.get("/admin/messages?tab=replies").text
assert c.post("/admin/messages/replies/NOPE", data={"body": "x"}, follow_redirects=False).status_code == 303
assert TestClient(app.app).get("/admin/messages?tab=replies").status_code == 401
assert TestClient(app.app).post("/admin/messages/replies/U1", data={"body": "x"}).status_code == 401
# Meta refuses: shown as not sent, nothing crashes
with mock.patch.object(igbot, "_post", mock.Mock(side_effect=RuntimeError("400: outside of allowed window"))):
    db.ex("UPDATE social_dms SET at=? WHERE thread='U1' AND mine=0", (db.iso(now),))
    c.post("/admin/messages/replies/U1", data={"body": "Hello?"})
assert "not sent" in c.get("/admin/messages?tab=replies").text
# Meta down: counts only
with mock.patch.object(igbot, "_get", mock.Mock(side_effect=RuntimeError("boom secret"))):
    assert inbox.run()["read_failed"] == "RuntimeError"
print("ok")
