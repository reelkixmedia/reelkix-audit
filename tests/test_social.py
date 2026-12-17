"""The messages Nikko sends by hand: the list, the links, the page, opt-outs and the daily limit. Nothing is ever sent.

    python tests/test_social.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="social_test_"), "WORDING_GATE": "false", "SMTP_HOST": "",
                   "ADMIN_PASSWORD": "pw", "BUSINESS_ADDRESS": "Reelkix, 1 Test St, Tampa, FL", "SOCIAL_DAILY": "2", "SOCIAL_SITES_PER_DAY": "99", "PRICE_WEBSITE_CENTS": "29900"})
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
assert "Biz 0 &lt;b&gt;" in h and "<b>\"" not in h and "https://m.me/1000000" in h and "https://ig.me/m/biz0" in h
plan = social.plan("", {"facebook": 0, "instagram": 0, "tiktok": 0})
assert len({x["r"]["id"] for x in plan}) == len(plan) and h.count('class="card lead"') == len(plan), "each business once, one app picked"
assert all(x["app"]["key"] in ("facebook", "instagram") for x in plan) and plan[0]["app"]["key"] == "facebook"
assert [x["r"]["instagram"] for x in social.plan("", {"facebook": 2, "instagram": 0, "tiktok": 0})] == ["biz0"], "Facebook used up: only who has Instagram"
assert social.plan("", {"facebook": 2, "instagram": 2, "tiktok": 0}) == []
assert c.get("/admin/messages?lane=zzz").status_code == 200
first = social.queue("rental")[0]["r"]["id"]
assert c.post(f"/admin/messages/{first}/sent", data={"via": "email", "body": "x"}).status_code == 400
for lid in [x["r"]["id"] for x in social.queue("rental")][:2]:
    assert c.post(f"/admin/messages/{lid}/sent", data={"via": "facebook", "body": "Hi", "lane": "rental"}, follow_redirects=False).status_code == 303
assert social.sent_today() == {"facebook": 2, "instagram": 0, "tiktok": 0}
assert "https://m.me/" not in c.get("/admin/messages").text.replace("data-chat=\"https://m.me/1000000\" data-fills=\"1\">Use", ""), "the daily limit closes Facebook"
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

# 2026-12-16: their finished site in the message
from unittest import mock  # noqa: E402
from creator_audit import local, places  # noqa: E402
assert social.add([mk(90 + i, "website", name="Jo's Nails, LLC" if i == 0 else f"Other {i}", website=None, city="Springfield, MO") for i in range(5)]) == 5
ids = [db.q1("SELECT id FROM social_leads WHERE ref=?", (f"r{90 + i}",))["id"] for i in range(5)]
base = places.FakePlaces().text_search("nail salon Springfield MO", 1)[0] if hasattr(places, "FakePlaces") else places.client().text_search("nail salon Springfield MO", 1)[0]
fit = {**base, "name": "Jo\u2019s Nails", "postal": {"city": "Springfield", "state": "MO"}, "website": None, "status": "OPERATIONAL", "rating": 4.5}


class P:
    def __init__(self, found): self.found = found
    def text_search(self, q, page_size=5): return self.found


def make(found, lid=ids[0]):
    with mock.patch.object(places, "client", return_value=P(found)):
        return c.post(f"/admin/messages/{lid}/site", data={"lane": "website"}, follow_redirects=False).headers["location"]


for found, why in (([], "one%20clear%20match"), ([fit, {**fit, "place_id": "ChIJother"}], "one%20clear%20match"), ([{**fit, "name": "Jo Nails"}], "one%20clear%20match"),
                   ([{**fit, "postal": {"city": "Springfield", "state": "IL"}}], "one%20clear%20match"), ([{**fit, "postal": {}, "address": ""}], "one%20clear%20match"), ([{**fit, "website": "https://jo.example"}], "already%20shows"),
                   ([{**fit, "status": "CLOSED_PERMANENTLY"}], "closed"), ([{**fit, "rating": 2.0}], "rating")):
    assert why in make(found), why
assert not db.q1("SELECT business_id FROM social_leads WHERE id=?", (ids[0],))["business_id"]
lead = db.q1("SELECT * FROM social_leads WHERE id=?", (ids[3],))
assert not social._same({**dict(lead), "name": "\u7f8e\u5bb9"}, {**fit, "name": "\u5bff\u53f8"}), "names without Latin letters never match"
with mock.patch.object(places, "client", return_value=mock.Mock(text_search=mock.Mock(side_effect=__import__("requests").Timeout()))):
    assert "answer" in c.post(f"/admin/messages/{ids[0]}/site", follow_redirects=False).headers["location"]
for col, val in (("contact_email", "x@shop.example"), ("kind", "redesign"), ("hold_reason", "x"), ("emails_sent", 1)):
    old = local.build_business({**fit, "place_id": "ChIJold" + col}, "nail salon", "Springfield MO", auto_send=False)
    db.update("businesses", old, {col: val, **({"hold_reason": None} if col != "hold_reason" else {})})
    assert "another%20list" in make([{**fit, "place_id": "ChIJold" + col}]), col
assert "note=" not in make([fit])
bid = db.q1("SELECT business_id FROM social_leads WHERE id=?", (ids[0],))["business_id"]
b = db.q1("SELECT * FROM businesses WHERE id=?", (bid,))
assert b["source"] == "social" and not b["contact_email"] and b["stage"] == "built"
with mock.patch.object(local.contactfind, "search_ready", return_value=False):
    db.ex("UPDATE businesses SET contact_checked='web' WHERE id<>?", (bid,))
    assert local.contact_backfill()["checked"] == 0, "the email side never picks up a site made for a message"
x = next(x for x in social.queue("website", 50) if x["r"]["id"] == ids[0])
assert "/b/" + b["token"] in x["text"] and "staff" not in x["text"] and "staff=1" in x["site"] and "Jo's Nails" in x["text"] and "LLC" not in x["text"]
assert make([], ids[0]).endswith(f"#l{ids[0]}") and db.q1("SELECT COUNT(*) n FROM businesses WHERE id=?", (bid,))["n"] == 1, "pressed twice"
assert "not%20for" not in make([fit], ids[1]) and "note=" in make([fit], ids[1]), "another business never gets this site"
# 2026-12-16 (Nikko: "Yes, $249"): the holiday price on the page and at the checkout, $299 from January 1
import datetime as dt  # noqa: E402
real_now = db.now
for day, off in ((dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc), 5000), (dt.datetime(2027, 1, 1, 7, 58, tzinfo=dt.timezone.utc), 5000),
                 (dt.datetime(2027, 1, 1, 8, 1, tzinfo=dt.timezone.utc), 0)):
    with mock.patch.object(db, "now", lambda day=day: day):
        o = local.email_offer(b)
        assert (o["cents"] if o else 0) == off and local.website_price(b) == 29900, day
        with mock.patch.object(local, "live_details", return_value={**fit, "reviews": 20}):
            h = c.get(f"/b/{b['token']}?staff=1").text
        assert ("$249" in h) == bool(off) and ("Holiday price" in h) == bool(off) and "$299" in h, day
assert local.email_offer({**dict(b), "source": "self_serve"}) is None, "nobody else's price changes"
social.mark_sent(ids[0], "instagram", x["text"])
st = next(s for s in social.stats() if s["key"] == "website")
assert (st["with_site"], st["opened"]) == (1, 0)
local.record_visit(b)
assert next(s for s in social.stats() if s["key"] == "website")["opened"] == 1 and "1 of 1" in c.get("/admin/messages?tab=sent").text
db.ex("UPDATE businesses SET expires_at='2020-01-01T00:00:00+00:00' WHERE id=?", (bid,))  # a no after the site came down counts too
social.mark(ids[0], "said_no")
assert db.q1("SELECT stage FROM businesses WHERE id=?", (bid,))["stage"] == "optout" and local._is_dnc_place(b["place_id"])
with mock.patch.object(config, "SOCIAL_SITES_PER_DAY", 0):
    assert "limit" in make([fit], ids[2])
# ahead of time, every hour: sites made, unclear ones keep the short message, ones with a website are dropped
db.ex("UPDATE social_leads SET status='skipped' WHERE lane='website'")
assert social.add([mk(110 + i, "website", name=f"Prep {i}", website=None, city="Springfield, MO") for i in range(5)]) == 5


class Prep:
    def text_search(self, q, page_size=5):
        i = int(q.split()[1])
        return [] if i == 1 else [{**fit, "name": f"Prep {i}", "place_id": f"ChIJprep{i}", "website": "https://x.example" if i == 2 else None}]


with mock.patch.object(places, "client", return_value=Prep()), mock.patch.object(config, "SOCIAL_SITES_READY", 2):
    assert social.prepare() == {"made": 2, "no_match": 1, "skipped": 1} and social.prepare() == {"made": 0, "no_match": 0, "skipped": 0}
with mock.patch.object(places, "client", return_value=None):
    assert social.prepare() == {"made": 0, "no_match": 0, "skipped": 0}, "no Google: nothing is lost"
w = social.queue("website", 10, "facebook")
assert [x["r"]["name"] for x in w] == ["Prep 0", "Prep 3", "Prep 1", "Prep 4"] and "/b/" in w[0]["text"] and "/b/" not in w[2]["text"], "ready sites first"
assert c.post("/admin/messages/1/site").status_code in (200, 303) and TestClient(app.app).post("/admin/messages/1/site").status_code == 401
config.WORDING_GATE, social.wording_lock.hold = True, lambda lane: "1 sentence not checked"
assert "waiting for their wording check" in c.get("/admin/messages").text and "m.me" not in c.get("/admin/messages").text
# 2026-12-16: Google writes the state in full ("Missouri"), so no business ever matched
g = places._norm({"id": "x", "displayName": {"text": "Jo's Nails"}, "formattedAddress": "Springfield, MO 65807, USA",
                  "postalAddress": {"locality": "Springfield", "administrativeArea": "Missouri"}})
jo = {"city": "Springfield, MO", "name": "Jo's Nails"}
assert g["postal"]["state"] == "MO" and social._same(jo, g) and social._same(jo, {**g, "postal": {}}), "a hidden street too"
assert not social._same(jo, {**g, "postal": {}, "address": "West Springfield, MO, USA"})
assert not social._same(jo, {**g, "postal": {"city": "Springfield", "state": "IL"}})
assert local._utc_offset("Seattle Washington") == local._utc_offset("Seattle WA") != local._utc_offset("Tampa FL")
assert local._utc_offset("Charleston West Virginia") == local._utc_offset("Charleston WV")
print("ok")
