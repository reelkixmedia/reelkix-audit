"""Messages Nikko sends by hand on Facebook, Instagram and TikTok (2026-12-16: "draft the messages, and have a site to
where I can just click a button and click send").

scripts/fill_social_leads.py (workflow social-leads.yml) picks businesses that publish a Facebook page in open data
(Overture Maps) and reads the Instagram and TikTok links on their own websites. /admin/messages shows each one with a
message already written. Nothing here sends anything: Meta and TikTok only let a program answer someone who wrote first,
so a button opens the right chat (Facebook: text filled in; the others: text copied, to paste) and Nikko presses send.

Never print a name, handle or address: the Actions logs are public.
"""
from __future__ import annotations

import re
from datetime import timedelta
from urllib.parse import parse_qs, unquote, urlparse

import requests

from . import config, db, emailer, places, wording_lock

LANES = {"rental": "Vacation rentals", "builder": "Builders", "realtor": "Realtors", "website": "Websites"}
PLATFORMS = {"facebook": "Facebook", "instagram": "Instagram", "tiktok": "TikTok"}
RESULTS = {"answered": "They answered", "said_no": "Said no", "won": "Became a customer"}

STOP_REASON = "said no to a social message"
# not anybody's own domain: a stop on these would silence strangers
SHARED_HOSTS = re.compile(r"(?:^|\.)(?:facebook|instagram|tiktok|linktr|airbnb|vrbo|booking|zillow|realtor|google|gmail|yahoo|"
                          r"linkedin|youtube|yelp)\.(?:com|ee)$")

NO_THANKS = "If it's not for you, just say so and I won't message again."
MESSAGES = {
    "rental": "Hi! I'm Nikko with Reelkix. I make walk-throughs of vacation rentals from the photos you already have, so "
              "guests can tap through the place room by room. Would you like to see a sample made from one of yours?",
    "builder": "Hi! I'm Nikko with Reelkix. We're starting 3D video tours of model homes, made from the floor plan, so "
               "buyers can see a home before it's built. Would you be open to sending me one plan so I can try a short sample?",
    "realtor": "Hi! I'm Nikko with Reelkix. We make short listing tour videos with a cartoon host who walks buyers "
               "through the home and ends on your contact card. Is that something you'd use for a listing?",
    "website": "Hi! I'm Nikko with Reelkix. We build websites for local businesses. Does {name} have one yet? If not, "
               "and you're on Google Maps, I can send you a free preview of yours, so you see it before you decide anything.",
}

# 2026-12-16 (Nikko: "we need to figure out how to get clicks"): the owner sees the finished site, not a question about one
SITE_MESSAGE = ("Hi! I'm Nikko with Reelkix. I couldn't find a website for {name}, so I made you one: {link}\n\n"
                "Looking is free, and the price is on the page. Want me to put it live for you?")


def short_name(name: str) -> str:
    """"Smith Homes, LLC | Tampa" -> "Smith Homes" (he can still change the message before sending)."""
    n = re.split(r"\s*[|•]\s*|\s+[-–—]\s+|,\s", (name or "").strip())[0]
    n = re.sub(r"[\s,]+(llc|l\.l\.c\.|inc|inc\.|corp|corp\.|ltd|co\.)$", "", n, flags=re.I).strip()
    return n or "your business"


def message(lane: str, name: str, link: str = "") -> str:
    text = SITE_MESSAGE.replace("{link}", link) if link else MESSAGES[lane]
    return text.replace("{name}", short_name(name)) + " " + NO_THANKS


def handle(url: str | None, platform: str) -> str | None:
    """The page id or username in a profile link; None for posts, share buttons and anything that isn't a profile."""
    u = (url or "").strip()
    if not u:
        return None
    p = urlparse(u if "://" in u else "https://" + u)
    host = re.sub(r"^(www|m|web|business|[a-z]{2}-[a-z]{2})\.", "", (p.hostname or "").lower())
    parts = [unquote(x) for x in p.path.split("/") if x]
    if platform == "facebook":
        if host not in ("facebook.com", "fb.com"):
            return None
        if parts[:1] == ["profile.php"]:
            h = (parse_qs(p.query).get("id") or [""])[0]
            return h if re.fullmatch(r"\d{5,20}", h) else None
        if parts and parts[0].lower() in ("pages", "people", "p"):
            m = re.search(r"(\d{5,20})$", parts[-1])
            return m.group(1) if m else None
        if len(parts) != 1 or parts[0].lower() in ("sharer", "sharer.php", "share", "dialog", "plugins", "groups", "events",
                                                   "login", "home.php", "help", "policies", "privacy", "tr", "watch",
                                                   "marketplace", "facebook", "reel", "hashtag", "wix", "squarespace"):
            return None
        m = re.search(r"-(\d{10,20})$", parts[0])  # Smith-Homes-123456789012 = page 123456789012
        if m:
            return m.group(1)
        return parts[0].lower() if re.fullmatch(r"[A-Za-z0-9.\-]{3,80}", parts[0]) else None
    if platform == "instagram":
        bad = ("p", "reel", "reels", "explore", "accounts", "stories", "tv", "instagram", "wix", "squarespace", "about", "share")
        if host != "instagram.com" or len(parts) != 1 or parts[0].lower() in bad:
            return None
        return parts[0].lower() if re.fullmatch(r"[A-Za-z0-9._]{2,30}", parts[0]) else None
    if platform == "tiktok":
        if host != "tiktok.com" or len(parts) != 1 or not re.fullmatch(r"@[A-Za-z0-9._]{2,30}", parts[0]):
            return None
        return None if parts[0].lower() in ("@tiktok", "@wix", "@squarespace") else parts[0][1:].lower()
    return None


def links(r) -> list[dict]:
    """One per place we can reach them: chat = opens the conversation, page = their profile to look at first."""
    out = []
    if r["facebook"]:
        out.append({"key": "facebook", "label": "Facebook", "chat": f"https://m.me/{r['facebook']}", "fills": True,
                    "page": f"https://www.facebook.com/{r['facebook']}"})
    if r["instagram"]:
        out.append({"key": "instagram", "label": "Instagram", "chat": f"https://ig.me/m/{r['instagram']}", "fills": False,
                    "page": f"https://www.instagram.com/{r['instagram']}/"})
    if r["tiktok"]:  # TikTok has no link that opens a chat: their profile, then its Message button
        out.append({"key": "tiktok", "label": "TikTok", "chat": f"https://www.tiktok.com/@{r['tiktok']}", "fills": False,
                    "page": f"https://www.tiktok.com/@{r['tiktok']}"})
    return out


def _fb_key(facebook: str) -> str:
    """Facebook treats smith.homes and SmithHomes as the same page."""
    return "fb:" + re.sub(r"^.*-(?=\d{10,20}$)", "", facebook.lower().replace(".", ""))


def _site_key(website: str | None) -> str | None:
    """The exact page they list as their website: "site:smithrealty.com/agents/jo"."""
    u = (website or "").strip()
    path = urlparse(u if "://" in u else "https://" + u).path.strip("/").lower() if u else ""
    return f"site:{_host(website)}/{path}" if _host(website) else None


def _host(website: str | None) -> str:
    u = (website or "").strip()
    return (urlparse(u if "://" in u else "https://" + u).hostname or "").lower().removeprefix("www.") if u else ""


def blocked(email: str | None, website: str | None, facebook: str | None) -> bool:
    """They told one of our engines to stop, by email or here (then their whole website's domain is on the list)."""
    if emailer.is_dnc(email, _fb_key(facebook) if facebook else None) or emailer.is_dnc(None, _site_key(website)):
        return True
    host = _host(website)
    return bool(host and db.q1("SELECT 1 FROM dnc WHERE lower(email) LIKE ?", ("%@" + host,)))


def _stop(r) -> None:
    """A no, for every engine: the page, the address and the company's domain ("@smithhomes.com"; share_stops mails it
    to the outreach program). An agent's page on a brokerage's site (smithrealty.com/agents/jo) isn't their own domain."""
    for key in (_fb_key(r["facebook"]), _site_key(r["website"])):
        if key:
            db.ex("INSERT INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)", (None, key, STOP_REASON, db.iso()))
    host = _host(r["website"])
    u = (r["website"] or "").strip()
    path = urlparse(u if "://" in u else "https://" + u).path.strip("/").lower()
    deep = bool(path) and not re.fullmatch(r"(home|index|main|welcome|about|contact)([-_][a-z]+)*(\.\w+)?|[a-z]{2}", path)
    own = host and "." in host and not (r["lane"] == "realtor" and deep) and not SHARED_HOSTS.search(host)
    for stop in (r["email"], f"@{host}" if own else None):
        if stop:
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (stop.lower(), None, STOP_REASON, db.iso()))


def _words(name: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", short_name(name or "").lower().replace("&", " and ").replace("'", "").replace("\u2019", ""))


def _same(r, d: dict) -> bool:
    """The same name in the same town. Nikko still looks at the site next to their page before he sends anything."""
    town, _, state = (x.strip().lower() for x in (r["city"] or "").partition(","))
    pa, name = d.get("postal") or {}, _words(r["name"])
    if not (town and state and name) or name != _words(d.get("name")):
        return False
    there = (pa.get("city") or "").strip().lower(), places.state_code(pa.get("state")).lower()
    # owners who hide their street have no town in the fields, only in the address line ("Springfield, MO 65807, USA")
    return there == (town, state) if all(there) else bool(
        re.search(rf"(?:^|, ){re.escape(town)}, {re.escape(state)}\b", (d.get("address") or "").lower()))


class Later(ValueError):
    """Nothing wrong with this business: try again another time."""


class Skip(ValueError):
    """This business shouldn't get a website message at all."""


def prepare() -> dict:
    """Hourly (tasks.py): keep SOCIAL_SITES_READY website owners waiting with their finished site, so he never waits for
    one on his phone. Uses Google only as fast as he sends."""
    stats = {"made": 0, "no_match": 0, "skipped": 0}
    ready = db.q1("SELECT COUNT(*) n FROM social_leads s JOIN businesses b ON b.id=s.business_id WHERE s.status='new' AND "
                  "s.lane='website' AND b.stage NOT IN ('expired','optout') AND b.expires_at>?", (db.iso(),))["n"]
    for r in db.q("SELECT id FROM social_leads WHERE status='new' AND lane='website' AND business_id IS NULL AND site_checked IS NULL "
                  "ORDER BY id LIMIT ?", (config.SOCIAL_SITES_PER_DAY,)):
        if ready + stats["made"] >= config.SOCIAL_SITES_READY:
            break
        try:
            make_site(r["id"])
            stats["made"] += 1
        except Later:
            break
        except Skip:
            db.ex("UPDATE social_leads SET status='skipped', site_checked=? WHERE id=?", (db.iso(), r["id"]))
            stats["skipped"] += 1
        except ValueError:
            stats["no_match"] += 1
    return stats


def make_site(lid: int) -> int:
    """Their finished site for the message: found on Google by name and town, only when exactly one listing fits, it is
    open and shows no website. Returns the business id; ValueError = the reason, in words for Nikko."""
    from . import local
    r = db.q1("SELECT * FROM social_leads WHERE id=?", (lid,))
    if not r or r["lane"] != "website" or r["status"] != "new":
        raise ValueError("A site can't be made for this one.")
    if site_for(r):
        return r["business_id"]
    if blocked(r["email"], r["website"], r["facebook"]):
        raise Skip("They asked us to stop. Skip this one.")
    if r["email"] and db.q1("SELECT 1 FROM emails WHERE lower(to_email)=?", (r["email"],)):
        raise Skip("They already had our emails. Skip this one.")
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    if db.q1("SELECT COUNT(*) n FROM lookups WHERE ip='social' AND created_at>=?", (start,))["n"] >= config.SOCIAL_SITES_PER_DAY:
        raise Later("That's today's limit for new sites. Try again tomorrow.")
    pc = places.client()
    if not pc:
        raise Later("Google isn't connected here.")
    try:
        found = pc.text_search(f"{short_name(r['name'])} {r['city']}", page_size=5)
        db.insert("lookups", {"ip": "social", "query": f"social:{lid}", "result": str(len(found)), "created_at": db.iso()})
        fits = [d for d in found if _same(r, d)]
        db.ex("UPDATE social_leads SET site_checked=? WHERE id=?", (db.iso(), lid))
        if len(fits) != 1:
            raise ValueError("Google doesn't show one clear match, so no site was made. Send the short message or skip.")
        d = fits[0]
        if d.get("status") != "OPERATIONAL":
            raise Skip("Google says they're closed. Skip this one.")
        if d.get("website"):
            raise Skip("Google already shows a website for them. Skip this one.")
        if d.get("rating") is not None and d["rating"] < config.LOCAL_MIN_RATING:
            raise Skip("Their Google rating is under our limit. Skip this one.")
        if local._is_dnc_place(d["place_id"]):
            raise Skip("They asked us to stop. Skip this one.")
        b = db.q1("SELECT * FROM businesses WHERE place_id=?", (d["place_id"],))
        # a business the email side already holds (an address, a redesign, held wording) stays with the email side
        if b and (b["emails_sent"] or b["paid_at"] or b["first_visit_at"] or b["stage"] == "optout" or b["contact_email"]
                  or b["kind"] != "no_website" or b["hold_reason"]
                  or db.q1("SELECT 1 FROM social_leads WHERE business_id=? AND id<>?", (b["id"], lid))):
            raise Skip("We already have this business on another list. Skip this one.")
        if b:
            db.update("businesses", b["id"], {"stage": "built", "source": "social", "updated_at": db.iso(), "expires_at":
                                              db.iso(db.now() + timedelta(days=config.MOCK_EXPIRY_DAYS))})
            bid = b["id"]
        else:
            pa = d.get("postal") or {}
            city = " ".join(x for x in (pa.get("city"), pa.get("state")) if x) or (r["city"] or "").replace(",", "")
            bid = local.build_business(d, (d.get("type_label") or d.get("type") or "business").lower(), city, auto_send=False)
            db.update("businesses", bid, {"source": "social"})
    except (places.PlacesError, requests.RequestException):
        raise Later("Google didn't answer, or this month's free lookups are used up. Try again later.") from None
    if db.q1("SELECT hold_reason FROM businesses WHERE id=?", (bid,))["hold_reason"]:
        raise ValueError("The site didn't pass our wording check, so it isn't offered. Send the short message or skip.")
    db.ex("UPDATE social_leads SET business_id=? WHERE id=?", (bid, lid))
    return bid


def site_for(r):
    """The business whose finished site this message links to, while the site is up."""
    from . import local
    b = db.q1("SELECT * FROM businesses WHERE id=?", (r["business_id"],)) if r["business_id"] else None
    return b if b and not local.is_expired(b) else None


def add(rows: list[dict]) -> int:
    n = 0
    for r in rows:
        fb, email = handle(r.get("facebook"), "facebook"), (r.get("email") or "").strip().lower() or None
        if r["lane"] not in LANES or not fb or not (r.get("name") or "").strip():
            continue
        if db.q1("SELECT 1 FROM social_leads WHERE replace(lower(facebook),'.','')=? OR ref=?", (_fb_key(fb)[3:], r["ref"])) or blocked(email, r.get("website"), fb):
            continue
        if r["lane"] == "website" and email and db.q1("SELECT 1 FROM emails WHERE lower(to_email)=?", (email,)):
            continue  # already has our website emails
        db.insert("social_leads", {
            "ref": r["ref"], "lane": r["lane"], "name": r["name"].strip()[:100], "city": (r.get("city") or "")[:60],
            "email": email, "website": (r.get("website") or "")[:300] or None, "facebook": fb,
            "instagram": handle(r.get("instagram"), "instagram"), "tiktok": handle(r.get("tiktok"), "tiktok"),
            "status": "new", "created_at": db.iso()})
        n += 1
    return n


def drop_old() -> None:
    """Businesses he never wrote to are deleted after a while; the ones he did are kept so nobody is written to twice."""
    db.ex("DELETE FROM social_leads WHERE status='new' AND created_at<?",
          (db.iso(db.now() - timedelta(days=config.SOCIAL_KEEP_DAYS)),))


def _day_start() -> str:
    from datetime import timezone
    from zoneinfo import ZoneInfo
    t = db.now().astimezone(ZoneInfo(config.CLIP_SEND_TZ)).replace(hour=0, minute=0, second=0, microsecond=0)
    return db.iso(t.astimezone(timezone.utc))


def sent_today() -> dict:
    got = {r["via"]: r["n"] for r in db.q("SELECT via, COUNT(*) n FROM social_leads WHERE sent_at>=? GROUP BY via", (_day_start(),))}
    return {k: got.get(k, 0) for k in PLATFORMS}


def plan(lane: str, today: dict) -> list[dict]:
    """Today's list for his phone (2026-12-16: "has to work on my phone ... click multiple times through multiple platforms
    to one business is not going to work"): each business once, with ONE app already picked. Facebook first, because it fills
    in the message; once today's Facebook messages are used up, the ones with Instagram. TikTok is never picked: it has no
    link to a chat. A few spares, for the ones he skips."""
    out, seen = [], set()
    for app in ("facebook", "instagram"):
        left = config.SOCIAL_DAILY - today[app]
        for x in queue(lane, left + 4, app) if left > 0 else []:
            if x["r"]["id"] not in seen:
                seen.add(x["r"]["id"])
                out.append({**x, "app": next(l for l in x["links"] if l["key"] == app)})
    return out


def queue(lane: str = "", limit: int = 10, app: str = "") -> list[dict]:
    """The next ones to write to. "" = the kinds take turns. Opt-outs are checked again here, not only when added."""
    lanes = [lane] if lane in LANES else list(LANES)
    # Facebook: the ones without Instagram first, so the others are left for Instagram
    only, first = (("AND instagram IS NOT NULL ", "id") if app == "instagram" else
                   ("", "CASE WHEN instagram IS NULL THEN 0 ELSE 1 END" if app else "CASE WHEN instagram IS NOT NULL OR tiktok IS NOT NULL THEN 0 ELSE 1 END"))
    per = []
    for l in lanes:
        rows = []
        # website owners whose site is ready come first, then the ones Google has no clear match for (short message)
        for r in db.q(f"SELECT * FROM social_leads WHERE status='new' AND lane=? {only}ORDER BY CASE WHEN business_id IS NOT NULL "
                      f"THEN 0 WHEN site_checked IS NOT NULL THEN 1 ELSE 2 END, {first}, id LIMIT ?", (l, limit * 2)):
            if len(rows) >= (limit if len(lanes) == 1 else limit // 2 + 1):
                break
            if blocked(r["email"], r["website"], r["facebook"]):
                db.ex("UPDATE social_leads SET status='blocked' WHERE id=?", (r["id"],))
                continue
            b = site_for(r)
            link = config.link(f"/b/{b['token']}") if b else ""
            rows.append({"r": r, "links": links(r), "text": message(l, r["name"], link),
                         "site": config.link(f"/b/{b['token']}?staff=1") if b else ""})
        per.append(rows[:limit])
    mixed = [rows[i] for i in range(limit) for rows in per if i < len(rows)]
    return mixed[:limit]


def held() -> str:
    """Why no message may be used yet ("" = every sentence passed the two reviewers)."""
    return wording_lock.hold("social") if config.WORDING_GATE else ""


def mark_sent(lid: int, via: str, body: str) -> None:
    if via not in PLATFORMS:
        raise ValueError("Pick Facebook, Instagram or TikTok.")
    db.ex("UPDATE social_leads SET status='sent', via=?, body=?, sent_at=? WHERE id=? AND status='new'",
          (via, (body or "").strip()[:1000], db.iso(), lid))


def mark(lid: int, status: str) -> None:
    r = db.q1("SELECT * FROM social_leads WHERE id=?", (lid,))
    if not r:
        raise ValueError("That business isn't on the list any more.")
    if status == "new" and r["status"] in ("skipped", "sent"):  # pressed by mistake
        db.ex("UPDATE social_leads SET status='new', via=NULL, body=NULL, sent_at=NULL WHERE id=?", (lid,))
    elif status == "skipped" and r["status"] == "new":
        db.ex("UPDATE social_leads SET status='skipped' WHERE id=?", (lid,))
    elif status in RESULTS and r["status"] in ("sent", *RESULTS):
        db.ex("UPDATE social_leads SET status=?, answered_at=COALESCE(answered_at, ?) WHERE id=?", (status, db.iso(), lid))
        if status == "said_no":  # no more messages here, and no emails from our engines either
            _stop(r)
            b = db.q1("SELECT * FROM businesses WHERE id=?", (r["business_id"],)) if r["business_id"] else None
            if b and not b["paid_at"] and b["stage"] != "optout":
                from . import local
                local.optout(b, STOP_REASON)  # their site comes down too
    else:
        raise ValueError("That can't be changed from here.")


def stats() -> list[dict]:
    """Per kind: waiting, sent, answered (a no counts as an answer), customers."""
    got: dict = {}
    for r in db.q("SELECT lane, status, COUNT(*) n FROM social_leads GROUP BY lane, status"):
        got[(r["lane"], r["status"])] = r["n"]
    c = lambda l, *s: sum(got.get((l, x), 0) for x in s)  # noqa: E731
    with_site = db.q1("SELECT COUNT(*) n, SUM(CASE WHEN b.first_visit_at IS NOT NULL THEN 1 ELSE 0 END) opened FROM social_leads s "
                      "JOIN businesses b ON b.id=s.business_id WHERE s.sent_at IS NOT NULL AND s.body LIKE '%/b/%'")
    return [{"key": l, "label": label, "with_site": with_site["n"] if l == "website" else 0,
             "opened": int(with_site["opened"] or 0) if l == "website" else 0, "waiting": c(l, "new"), "sent": c(l, "sent", *RESULTS), "answered": c(l, *RESULTS),
             "said_no": c(l, "said_no"), "won": c(l, "won")} for l, label in LANES.items()]


def sent_list(limit: int = 100) -> list[dict]:
    return [{"r": r, "links": links(r)} for r in db.q(
        "SELECT * FROM social_leads WHERE status IN ('sent','answered','said_no','won') ORDER BY sent_at DESC LIMIT ?", (limit,))]
