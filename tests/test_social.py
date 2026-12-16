"""The messages Nikko sends by hand: the list, the links, the page, opt-outs and the daily limit. Nothing is ever sent.

    python tests/test_social.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="social_test_"), "WORDING_GATE": "false", "SMTP_HOST": "",
                   "ADMIN_PASSWORD": "pw", "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL", "SOCIAL_DAILY": "2"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402
from creator_audit import app, config, db, emailer, social  # noqa: E402

db.init()
H = social.handle
assert H("https://www.facebook.com/123456789", "facebook") == "123456789"
assert H("facebook.com/SmithHomes/", "facebook") == "smithhomes"
assert H("https://m.facebook.com/profile.php?id=100012345", "facebook") == "100012345"
assert H("https://www.facebook.com/pages/Smith-Homes/123456789", "facebook") == "123456789"
for bad in ("https://www.facebook.com/sharer/sharer.php?u=x", "https://evil.example/facebook.com/abc", "javascript:alert(1)",
            "https://www.facebook.com/a\"onclick=x", "https://www.facebook.com/groups/123456", "", None):
    assert H(bad, "facebook") is None, bad
assert H("https://instagram.com/Smith.Homes?igsh=1", "instagram") == "smith.homes"
assert H("https://instagram.com/p/abc", "instagram") is None
assert H("https://www.tiktok.com/@smith", "tiktok") == "smith" and H("https://www.tiktok.com/smith", "tiktok") is None
assert social.short_name("Smith Homes, LLC | Tampa") == "Smith Homes" and social.short_name("Jo - Keller") == "Jo"

db.ex("INSERT INTO dnc (email, reason, created_at) VALUES ('x@stopped.example','unsubscribed',?)", (db.iso(),))
mk = lambda i, lane, **k: {"ref": f"r{i}", "lane": lane, "name": f"Biz {i} <b>", "facebook": f"https://www.facebook.com/{10**6+i}",  # noqa: E731
                           "website": f"https://biz{i}.example", "email": f"a@biz{i}.example", "city": "Town, FL", **k}
rows = [mk(i, l) for i, l in enumerate(list(social.LANES) * 3)]
rows[0]["instagram"], rows[0]["tiktok"] = "https://instagram.com/biz0", "https://www.tiktok.com/@biz0"
assert social.add(rows) == 12 and social.add(rows) == 0
assert social.add([mk(50, "realtor", website="https://www.stopped.example/me")]) == 0, "their company told us to stop"
assert [x["r"]["lane"] for x in social.queue()][:4] == list(social.LANES), "the kinds take turns"
for lane in social.LANES:
    t = social.message(lane, "Smith Homes")
    assert "{" not in t and "Nikko" in t and t.endswith("I won't message again.") and "http" not in t

c = TestClient(app.app)
assert c.get("/admin/messages").status_code == 401
assert c.post("/admin/messages/1/sent", data={"via": "facebook"}).status_code == 401
c.auth = ("admin", "pw")
h = c.get("/admin/messages").text
assert "Biz 0 &lt;b&gt;" in h and "<b>\"" not in h and "https://m.me/1000000" in h and "https://ig.me/m/biz0" in h and "tiktok.com/@biz0" in h
assert c.get("/admin/messages?lane=zzz").status_code == 200
first = social.queue("rental")[0]["r"]["id"]
assert c.post(f"/admin/messages/{first}/sent", data={"via": "email", "body": "x"}).status_code == 400
for lid in [x["r"]["id"] for x in social.queue("rental")][:2]:
    assert c.post(f"/admin/messages/{lid}/sent", data={"via": "facebook", "body": "Hi", "lane": "rental"}, follow_redirects=False).status_code == 303
assert social.sent_today() == {"facebook": 2, "instagram": 0, "tiktok": 0}
assert "Facebook: done for today" in c.get("/admin/messages").text, "the daily limit closes the button"
assert "Open chat" in c.get("/admin/messages?tab=sent").text
assert c.post(f"/admin/messages/{first}/mark", data={"status": "said_no", "tab": "sent"}, follow_redirects=False).status_code == 303
r = db.q1("SELECT * FROM social_leads WHERE id=?", (first,))
assert r["status"] == "said_no" and social.blocked(None, None, r["facebook"]) and social.blocked(r["email"], None, None)
assert social.add([mk(60, "rental", ref="new", email=None, website=f"http://www.{r['website'][8:]}/contact")]) == 0, "their other page"
assert emailer.is_dnc("someone@" + r["website"][8:]) and not emailer.is_dnc("someone@biz1.example")
assert "@" + r["website"][8:] in [x["email"] for x in db.q("SELECT email FROM dnc WHERE email IS NOT NULL")], "goes to the other program"
cased = [mk(61, "rental", website=None, email=None, facebook="https://facebook.com/PageOne"), mk(62, "rental", website=None, email=None, facebook="https://facebook.com/pageone")]
assert social.add(cased) == 1
same = [mk(70 + i, "rental", website=None, email=None, facebook=f"https://facebook.com/{u}") for i, u in enumerate(
    ["smith.homes", "smithhomes", "Smith-Homes-123456789012", "pages/Smith-Homes/123456789012"])]
assert social.add(same) == 2, "one page, spelled two ways"
agent = mk(63, "realtor", email=None, website="https://bigbroker.example/agents/jo")
assert social.add([agent]) == 1
lid = db.q1("SELECT id FROM social_leads WHERE ref='r63'")["id"]
social.mark_sent(lid, "instagram", "Hi"), social.mark(lid, "said_no")
assert social.add([mk(80, "realtor", email=None, website="http://www.BigBroker.example/agents/jo/")]) == 0, "their second page"
assert social.add([mk(81, "realtor", email=None, website="https://bigbroker.example/agents/al")]) == 1
assert social.add([mk(82, "realtor", email=None, website="https://jo-homes.example/home")]) == 1
lid = db.q1("SELECT id FROM social_leads WHERE ref='r82'")["id"]
social.mark_sent(lid, "instagram", "Hi"), social.mark(lid, "said_no")
assert emailer.is_dnc("jo@jo-homes.example"), "an agent's own site"
assert not emailer.is_dnc("other@bigbroker.example"), "one agent's no is not the whole brokerage's"
left = social.queue("builder")[0]["r"]
db.ex("INSERT INTO dnc (email, reason, created_at) VALUES (?,'unsubscribed',?)", (left["email"], db.iso()))
assert left["id"] not in [x["r"]["id"] for x in social.queue("builder")], "opted out after they were added"
skip = social.queue("realtor")[0]["r"]["id"]
social.mark(skip, "skipped")
assert skip not in [x["r"]["id"] for x in social.queue("realtor")]
config.WORDING_GATE, social.wording_lock.hold = True, lambda lane: "1 sentence not checked"
assert "waiting for their wording check" in c.get("/admin/messages").text and "m.me" not in c.get("/admin/messages").text
print("ok")
