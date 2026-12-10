"""Local Business Scanner: Google Places -> no-website businesses -> mini audit + mock homepage
-> email (contact found by a person or lead source) or the self-serve preview page (the business
looks itself up) -> preview visit -> website purchase ($299 with their web address, $249 from our email, or $749
done-for-you, or consult) -> owner fills setup form
-> site goes live (static copy on Netlify) + check-up PDF with a 30-day plan.

Online only (owner decision 2026-11-16): no postcards, no texts, no calls.

Guardrails from the spec: only place IDs are stored (details are re-fetched), no Google photos on
mock sites, "Concept by Reelkix, not affiliated" banner, noindex + private link, expiry, no
booking/ordering/payment forms acting as the business, no automated texts, no calls.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import random
import re
import time
from datetime import datetime, timedelta, timezone

from . import config, contactfind, copywriter, db, emailer, places, sitecheck

log = logging.getLogger("local")

# ------------------------------------------------------------------ audit
CHECKS = [
    # key, weight, label
    ("website", 30, "Website"),
    ("hours", 15, "Opening hours"),
    ("photos", 15, "Photos"),
    ("rating", 15, "Rating"),
    ("reviews", 15, "Review count"),
    ("phone", 5, "Phone number"),
    ("ai", 5, "Named by AI assistants"),
]
PHOTO_TARGET = 10  # Places returns at most 10 photo references
RATING_TARGET = 4.3
REVIEW_TARGET = 25


def run_checks(d: dict, ai_mentioned: bool | None) -> tuple[int, list[dict]]:
    passed = {
        "website": bool(d.get("website")),
        "hours": bool(d.get("hours")),
        "photos": d.get("photos", 0) >= PHOTO_TARGET,
        "rating": (d.get("rating") or 0) >= RATING_TARGET,
        "reviews": (d.get("reviews") or 0) >= REVIEW_TARGET,
        "phone": bool(d.get("phone")),
        "ai": ai_mentioned,
    }
    checks, got, total = [], 0, 0
    for key, w, _ in CHECKS:
        if passed[key] is None:
            continue
        total += w
        got += w if passed[key] else 0
        checks.append({"key": key, "passed": bool(passed[key])})
    return (round(got / total * 100) if total else 0), checks


def insights(d: dict, checks: list[dict], category: str, city: str) -> list[dict]:
    """Human-readable findings. Values come from the live Place Details fetch, so nothing
    from Google is stored; the text is fixed templates (no AI-written numbers)."""
    name = d.get("name") or "Your business"
    out = []
    for c in checks:
        k, ok = c["key"], c["passed"]
        if k == "website":
            out.append({"label": "Website", "passed": ok,
                        "finding": "You have a website linked." if ok else
                        f"No website is listed on your Google profile. People searching for a {category} in {city} can't click through to see your services, prices or hours.",
                        "fix": "" if ok else "Add a simple website with your services, hours, a call button and a map, and link it on your Google Business Profile. (We built you one below.)"})
        elif k == "hours":
            out.append({"label": "Opening hours", "passed": ok,
                        "finding": "Your opening hours are listed." if ok else "Your opening hours are missing, so Google can't show you as 'Open now' and customers aren't sure when to come.",
                        "fix": "" if ok else "Add your regular hours (and holiday hours) in your Google Business Profile."})
        elif k == "photos":
            n = d.get("photos", 0)
            out.append({"label": "Photos", "passed": ok,
                        "finding": f"Your profile has {n} photo{'s' if n != 1 else ''}." + ("" if ok else " Profiles with plenty of recent photos look more active and trustworthy."),
                        "fix": "" if ok else f"Upload at least {PHOTO_TARGET} clear photos: storefront, inside, your work, your team. Add a few new ones every month."})
        elif k == "rating":
            r = d.get("rating")
            out.append({"label": "Rating", "passed": ok,
                        "finding": f"Your rating is {r} stars." if r else "You don't have a star rating yet.",
                        "fix": "" if ok else "Reply to every review (good and bad), fix what complaints point to, and ask happy customers to leave a review."})
        elif k == "reviews":
            n = d.get("reviews", 0)
            out.append({"label": "Reviews", "passed": ok,
                        "finding": f"You have {n} Google review{'s' if n != 1 else ''}.",
                        "fix": "" if ok else f"Aim for at least {REVIEW_TARGET}. Put a QR code to your review link at the counter and send it with receipts or follow-up texts to customers who opted in."})
        elif k == "phone":
            out.append({"label": "Phone number", "passed": ok,
                        "finding": "Your phone number is listed." if ok else "No phone number is listed.",
                        "fix": "" if ok else "Add a phone number so mobile searchers can tap to call."})
        elif k == "ai":
            out.append({"label": "AI assistants", "passed": ok,
                        "finding": f"An AI assistant named {name} when asked for the best {category} in {city}." if ok else
                        f"When we asked an AI assistant for the best {category} in {city}, {name} wasn't mentioned.",
                        "fix": "" if ok else "AI assistants lean on websites, reviews and listings. A website plus more reviews and complete profile info give them something to cite."})
    out.sort(key=lambda x: x["passed"])
    return out


def ai_mention_check(name: str, category: str, city: str) -> bool | None:
    """Optional: ask Claude (with web search) for the best <category> in <city> and see if the
    business is named. Off by default (LOCAL_AI_CHECK) because each check costs API usage."""
    if not (config.LOCAL_AI_CHECK and config.ANTHROPIC_API_KEY):
        return None
    import anthropic
    try:
        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
        resp = client.messages.create(
            model=config.CLAUDE_MODEL, max_tokens=4000, output_config={"effort": "low"},
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 3}],
            messages=[{"role": "user", "content": f"What are the best {category}s in {city}? List the top 10 by name only."}])
        if resp.stop_reason == "refusal":
            return None
        text = " ".join(b.text for b in resp.content if b.type == "text").lower()
        core = re.sub(r"[^a-z0-9 ]", "", name.lower()).strip()
        return bool(core) and core in re.sub(r"[^a-z0-9 ]", "", text)
    except Exception as e:  # noqa: BLE001
        log.warning("AI check failed: %s", e)
        return None


# ------------------------------------------------------------------ mock site themes (stock, no Google photos)
THEMES = {
    "beauty": {"types": ["nail_salon", "beauty_salon", "hair_salon", "hair_care", "spa", "barber_shop"],
               "accent": "#c2477a", "bg": "#fff6f9", "tagline": "Look good. Feel better.",
               "services": ["Signature service", "Express appointment", "Deluxe treatment", "Walk-ins welcome", "Gift cards"],
               "blurb": "A friendly neighborhood studio focused on clean, careful work and a relaxing visit."},
    "barber": {"types": ["barber_shop"], "accent": "#1f4e79", "bg": "#f4f7fb", "tagline": "Sharp cuts. Easy chairs.",
               "services": ["Classic cut", "Skin fade", "Beard trim & line-up", "Hot towel shave", "Kids' cut"],
               "blurb": "Cuts done right, every time, by barbers who know your name."},
    "food": {"types": ["restaurant", "cafe", "bakery", "meal_takeaway", "bar", "coffee_shop", "pizza_restaurant"],
             "accent": "#b5531c", "bg": "#fffaf3", "tagline": "Made fresh, served with care.",
             "services": ["Dine in", "Takeout", "Catering", "Daily specials", "Private events"],
             "blurb": "Honest food made from good ingredients, in a place that feels like home."},
    "carwash": {"types": ["car_wash"], "accent": "#0369a1", "bg": "#f0f7fc", "tagline": "A clean car, close to home.",
                "services": ["Exterior wash", "Interior cleaning", "Detailing"], "blurb": "Car washing and cleaning."},
    "auto": {"types": ["car_repair", "tire_shop"],
             "accent": "#0f766e", "bg": "#f3faf9", "tagline": "Honest repairs. Fair prices.",
             "services": ["Diagnostics", "Brakes", "Oil change", "Tires & alignment", "A/C repair"],
             "blurb": "Straight answers and quality work to keep you on the road."},
    "health": {"types": ["dentist", "doctor", "physiotherapist", "chiropractor", "veterinary_care"],
               "accent": "#2563eb", "bg": "#f5f8ff", "tagline": "Care you can count on.",
               "services": ["New patients welcome", "Consultations", "Routine visits", "Follow-up care", "Insurance help"],
               "blurb": "Attentive, unhurried care from a team that puts you first."},
    "trades": {"types": ["plumber", "electrician", "roofing_contractor", "general_contractor", "locksmith", "painter"],
               "accent": "#c2410c", "bg": "#fff8f3", "tagline": "Done right the first time.",
               "services": ["Free estimates", "Repairs", "Installations", "Emergency service", "Maintenance plans"],
               "blurb": "Licensed pros who show up on time and leave the place clean."},
    "default": {"types": [], "accent": "#1e5ac8", "bg": "#f6f8fc", "tagline": "Proudly serving our neighbors.",
                "services": ["Our services", "Friendly team", "Fair prices", "Local and trusted", "Call for details"],
                "blurb": "A local business that takes pride in great service."},
}


_CATEGORY_THEME = [  # scan category / Google type words -> design + copy pack
    (("nail", "beauty", "salon", "spa", "lash", "brow", "hair"), "beauty"), (("barber",), "barber"),
    (("restaurant", "cafe", "bakery", "food", "pizza", "coffee", "bar", "grill", "kitchen"), "food"),
    (("car wash", "car_wash", "detailing"), "carwash"),
    (("auto", "car ", "car_", "tire", "mechanic"), "auto"),
    (("dent", "doctor", "chiro", "physio", "clinic", "veterin", "health"), "health"),
    (("plumb", "electric", "roof", "contractor", "painter", "locksmith", "landscap", "lawn", "clean", "hvac",
      "heating", "moving", "handyman", "pest", "pool", "garage door", "tree", "fence", "fencing", "concrete", "floor",
      "remodel", "renovat", "junk", "haul", "pressure wash", "power wash", "appliance", "mover"), "trades"),
]


def theme_for(place_type: str, category: str = "") -> dict:
    for key, t in THEMES.items():
        if place_type in t["types"]:
            return {"key": key, **t}
    text = f"{place_type} {category}".lower().replace("_", " ")
    for words, key in _CATEGORY_THEME:
        if any(w in text for w in words):
            return {"key": key, **THEMES[key]}
    return {"key": "default", **THEMES["default"]}


def _chain_site(url: str) -> bool:
    """Location pages of chains/franchises, or a website we've already pitched (same domain, other branch)."""
    from urllib.parse import urlparse
    u = urlparse(url if "://" in url else "https://" + url)
    if re.search(r"/(locations?|stores?|branches|find-a|salons?/[a-z-]+-[a-z]{2})(/|$)", u.path.lower()):
        return True
    host = (u.hostname or "").removeprefix("www.")
    return bool(host and db.q1("SELECT 1 FROM businesses WHERE site_url LIKE ? OR site_url LIKE ?",
                               (f"%://{host}%", f"%://www.{host}%")))


def site_content(b, d: dict, owner: dict | None = None) -> dict:
    """Everything the premium site template renders: live Google details + what their own site says
    (redesigns) + what the owner confirmed (paid sites). See copywriter.py for the research behind it."""
    site = json.loads(b["site_json"]) if b and b["site_json"] else None
    pc = d.get("postal") or {}
    return copywriter.build(
        name=d["name"], theme_key=theme_for(d.get("type", ""), b["category"] if b else "")["key"],
        city=pc.get("city", ""), state=pc.get("state", ""), phone=d.get("phone"), address=d.get("address", ""),
        maps_uri=d.get("maps_uri"), hours=d.get("hours"), rating=d.get("rating"), reviews=d.get("reviews") or 0,
        site=site, owner=owner, type_label=d.get("type_label", ""), category=b["category"] if b else "",
        scan_city=b["city"] if b else "")


def copy_problems(b, d: dict) -> list[str]:
    """Wording check on the preview this business would see (copycheck.py). Empty = fine to email."""
    from . import copycheck
    if b["contact_email"] and sitecheck.bad_email(b["contact_email"]):
        return [f"The email address looks wrong for this business (a placeholder or a government address): "
                f"{b['contact_email']}. Paste their real email or skip them"]
    try:
        return copycheck.check(site_content(b, d))
    except Exception as e:  # noqa: BLE001  a broken check holds the email rather than sending blind
        return [f"wording check failed: {type(e).__name__}"]


def hold(b, problems: list[str]) -> None:
    """Keep a preview from being emailed until someone reviews it in /admin/local."""
    upd = {"hold_reason": "; ".join(problems)[:1000], "hold_rules": rules_version(), "updated_at": db.iso()}
    if not b["emails_sent"]:
        upd.update({"stage": "contact_found" if b["contact_email"] else "built", "approved_at": None})
    db.update("businesses", b["id"], upd)



def rules_version() -> str:
    """Changes whenever the wording rules or auto-fixes change (their source files), so a held preview is
    re-checked once per rule change instead of every run (each check costs a Google details call)."""
    from pathlib import Path
    h = hashlib.sha1()
    for f in ("copycheck.py", "copywriter.py", "places.py"):
        h.update((Path(__file__).parent / f).read_bytes())
    return h.hexdigest()[:10]


def recheck_held(limit: int = 10) -> dict:
    """Re-run the wording check on held, never-emailed previews (the auto-fixes may have cleared them).
    Clean ones are released (approved again when auto-send is on); the rest get the current, plain-English reason."""
    from .copycheck import ABOUT_JUNK
    ver = rules_version()
    res = {"checked": 0, "released": 0, "still_held": 0}
    # Held only for a broken About quote: the preview now shows our own About line instead (copywriter.build),
    # so there is nothing left to review and no Google call is needed (Nikko 2026-12-10: don't let them sit).
    for b in db.q("SELECT * FROM businesses WHERE hold_reason=? AND contact_email IS NOT NULL AND emails_sent=0 "
                  "AND stage IN ('built','contact_found')", (ABOUT_JUNK,)):
        _release(b)
        res["released"] += 1
    rows = db.q("SELECT * FROM businesses WHERE hold_reason IS NOT NULL AND contact_email IS NOT NULL AND emails_sent=0 "
                "AND stage IN ('built','contact_found') AND (hold_rules IS NULL OR hold_rules<>?) "
                "ORDER BY updated_at LIMIT ?", (ver, limit))
    for b in rows:
        if details_left() <= config.DETAILS_VISIT_RESERVE:
            break  # full calls are kept for preview visits now: try again next month
        d = live_details(b)
        if not d:
            break  # no Places calls left right now: try again next run
        res["checked"] += 1
        problems = copy_problems(b, d)
        if problems:
            db.update("businesses", b["id"], {"hold_reason": "; ".join(problems)[:1000], "hold_rules": ver,
                                              "updated_at": db.iso()})
            res["still_held"] += 1
            continue
        _release(b)
        res["released"] += 1
    return res


def _release(b) -> None:
    """A held preview passed: clear the hold (approved again when auto-send is on)."""
    upd = {"hold_reason": None, "updated_at": db.iso()}
    if config.LOCAL_AUTO_SEND:
        upd.update({"stage": "approved", "approved_at": db.iso()})
    db.update("businesses", b["id"], upd)


# ------------------------------------------------------------------ scanning
def _searches_today() -> int:
    start = db.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.q1("SELECT COUNT(*) n FROM local_scan_log WHERE created_at>=?", (db.iso(start),))["n"]


def _is_dnc_place(place_id: str) -> bool:
    return bool(db.q1("SELECT 1 FROM dnc WHERE channel_id=?", ("place:" + place_id,)))


def _no_contact_recent(place_id: str) -> bool:
    """Looked already and found no public email: skip for 120 days (a 'site'-only look is retried once web
    search is switched on)."""
    r = db.q1("SELECT method, checked_at FROM no_contact WHERE place_id=?", (place_id,))
    if not r or db.now() - db.parse_iso(r["checked_at"]) > timedelta(days=120):
        return False
    return r["method"] == "web" or not contactfind.search_ready()


def _mark_no_contact(place_id: str, method: str) -> None:
    if db.q1("SELECT 1 FROM no_contact WHERE place_id=?", (place_id,)):
        db.ex("UPDATE no_contact SET method=?, checked_at=? WHERE place_id=?", (method, db.iso(), place_id))
    else:
        db.insert("no_contact", {"place_id": place_id, "method": method, "checked_at": db.iso()})


def _save_found(bid: int, found: dict, auto_send: bool | None = None) -> None:
    try:
        set_social(bid, found.get("facebook") or "", found.get("instagram") or "", found.get("source") or "web search")
    except ValueError:
        pass
    db.ex("UPDATE businesses SET contact_checked=? WHERE id=?", (found.get("method") or "site", bid))
    email = found.get("email")
    if email and not emailer.is_dnc(email):
        set_contact(bid, email, found["source"], approve=config.REDESIGN_AUTO_SEND if auto_send is None else auto_send)


def build_business(d: dict, category: str, city: str, site: dict | None = None, auto_send: bool | None = None,
                   found: dict | None = None) -> int:
    ai = ai_mention_check(d["name"], category, city)
    score, checks = run_checks(d, ai)
    now = db.now()
    bid = db.insert("businesses", {
        "place_id": d["place_id"], "category": category, "city": city, "stage": "built", "token": db.token(),
        "score": score, "checks_json": json.dumps(checks), "ai_mentioned": None if ai is None else int(ai),
        "kind": "redesign" if site else "no_website", "site_url": (site or {}).get("final_url"),
        "site_json": json.dumps(site) if site else None, "site_score": (site or {}).get("score"),
        "expires_at": db.iso(now + timedelta(days=config.MOCK_EXPIRY_DAYS)),
        "created_at": db.iso(now), "updated_at": db.iso(now)})
    if site:  # contact details THEY publish on their own website
        socials = site.get("socials") or {}
        try:
            set_social(bid, socials.get("facebook", ""), socials.get("instagram", ""), site["final_url"])
        except ValueError:
            pass
        for email in site.get("emails") or []:
            if not emailer.is_dnc(email):
                set_contact(bid, email, f"published on their website ({site['final_url']})",
                            approve=config.REDESIGN_AUTO_SEND if auto_send is None else auto_send)
                break
    if found:
        _save_found(bid, found, auto_send)
    b = db.q1("SELECT * FROM businesses WHERE id=?", (bid,))
    problems = copy_problems(b, d)
    if problems:  # shown in /admin/local; the send loop re-checks before every email anyway
        hold(b, problems)
    return bid


def daily_scan(max_searches: int | None = None) -> dict:
    pc = places.client()
    if not pc:
        return {"skipped": "GOOGLE_PLACES_API_KEY not set"}
    budget = min(max_searches or config.LOCAL_SEARCHES_PER_DAY, config.LOCAL_SEARCHES_PER_DAY) - _searches_today()
    # fixed shuffled order: consecutive days hit different cities and trades across the country
    pairs = sorted(itertools.product(config.LOCAL_CATEGORIES, config.LOCAL_CITIES),
                   key=lambda p: hashlib.sha1(f"{p[0]}|{p[1]}".encode()).hexdigest())
    stats = {"searches": 0, "found": 0, "no_website": 0, "kept": 0, "sites_read": 0, "redesigns": 0, "emails_found": 0}
    if budget <= 0 or not pairs:
        return stats
    start = db.q1("SELECT COUNT(*) n FROM local_scan_log")["n"]
    t_start = time.monotonic()
    for i in range(budget):
        category, city = pairs[(start + i) % len(pairs)]
        query = f"{category} {city}"
        try:
            results = pc.text_search(query)
        except places.PlacesError as e:
            log.error("places search failed: %s", e)
            break
        found = len(results)
        no_site = kept = 0
        cands = []
        for d in results:
            if d["status"] != "OPERATIONAL":
                continue
            if db.q1("SELECT 1 FROM businesses WHERE place_id=?", (d["place_id"],)) or _is_dnc_place(d["place_id"]):
                continue
            if (d.get("reviews") or 0) < config.LOCAL_MIN_REVIEWS:  # brand new or barely trading: can't pay yet
                stats["few_reviews"] = stats.get("few_reviews", 0) + 1
                continue
            if d["website"] and _chain_site(d["website"]):
                stats["chains"] = stats.get("chains", 0) + 1
                continue  # a branch of a chain can't buy a redesign of the chain's website
            cands.append(d)
        # their own websites, read several at a time (2026-12-09: every one, not the first 60 a day)
        room = config.SITECHECKS_PER_SCAN - stats["sites_read"]
        if not config.REDESIGN_ENABLED or time.monotonic() - t_start >= config.SITECHECK_BUDGET_S:
            room = 0
        sites = _read_sites([d for d in cands if d["website"]][:max(room, 0)], city)
        stats["sites_read"] += len(sites)
        for d in cands:
            site = None
            if not d["website"]:
                no_site += 1
            elif _chain_site(d["website"]):  # another branch of the same site was just built from this search
                stats["chains"] = stats.get("chains", 0) + 1
                continue
            elif d["place_id"] in sites:
                site = sites[d["place_id"]]
                if not site:
                    stats["unreadable"] = stats.get("unreadable", 0) + 1
                    continue
                band = f"score_{site['score'] // 10 * 10}s"
                stats[band] = stats.get(band, 0) + 1
                if site["score"] >= config.REDESIGN_MAX_SCORE:
                    continue  # already a decent site: nothing honest to pitch
                stats["redesigns"] += 1
                stats["emails_found"] += bool(site.get("emails"))
            elif not (config.LOCAL_TARGET == "no_website_or_weak" and run_checks(d, None)[0] < 60):
                continue
            contact = None
            if config.CONTACT_REQUIRED and not (site and site.get("emails")):
                # no email on the pages the redesign check read: look deeper, then search the web.
                # No public email anywhere = no way to reach them = no preview built (saves Google calls).
                if (_no_contact_recent(d["place_id"]) or stats.get("contact_lookups", 0) >= config.CONTACT_LOOKUPS_PER_SCAN
                        or time.monotonic() - t_start > config.SITECHECK_BUDGET_S + 600):
                    stats["no_contact"] = stats.get("no_contact", 0) + 1
                    continue
                stats["contact_lookups"] = stats.get("contact_lookups", 0) + 1
                pa = d.get("postal") or {}
                contact = contactfind.find(d["name"], pa.get("city") or city, pa.get("state", ""), d.get("phone") or "",
                                         d.get("website") or "")
                if not contact["email"]:
                    _mark_no_contact(d["place_id"], contact["method"])
                    stats["no_contact"] = stats.get("no_contact", 0) + 1
                    continue
                stats["emails_found_deep"] = stats.get("emails_found_deep", 0) + 1
            build_business(d, category, city, site, found=contact)
            kept += 1
        db.insert("local_scan_log", {"category": category, "city": city, "query": query, "found": found,
                                     "no_website": no_site, "kept": kept, "created_at": db.iso()})
        stats["searches"] += 1
        stats["found"] += found
        stats["no_website"] += no_site
        stats["kept"] += kept
    log.info("local scan: %s", stats)
    return stats


def _read_sites(cands: list[dict], city: str) -> dict:
    """{place_id: sitecheck result or None} for each business's own website, SITECHECK_THREADS at a time.
    sitecheck only fetches their pages (no database writes), so it is safe to run in threads."""
    if not cands:
        return {}
    from concurrent.futures import ThreadPoolExecutor

    def one(d):
        return d["place_id"], sitecheck.safe_analyze(d["website"], (d.get("postal") or {}).get("city") or city)
    with ThreadPoolExecutor(max_workers=max(1, config.SITECHECK_THREADS)) as ex:
        return dict(ex.map(one, cands))


def _details_reserve() -> int:
    """Google details calls to keep for the rest of the month: every pitch and preview visit needs one.
    About 12 per weekday left, plus 50 for visits; backfill only uses what is above that."""
    import calendar
    t = db.now()
    last = calendar.monthrange(t.year, t.month)[1]
    weekdays = sum(1 for d in range(t.day, last + 1) if calendar.weekday(t.year, t.month, d) < 5)
    return 12 * weekdays + 50


def _batch_search_ok() -> bool:
    """Backfill may use a Google text search only above what the daily scans need for the rest of the month."""
    import calendar
    t = db.now()
    days_left = calendar.monthrange(t.year, t.month)[1] - t.day + 1
    used = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_search'", (t.strftime("%Y-%m"),))
    left = config.PLACES_MONTHLY_CAP_SEARCH - (used["n"] if used else 0)
    return left > config.LOCAL_SEARCHES_PER_DAY * days_left + 30


def contact_backfill(limit: int | None = None) -> dict:
    """Previews built before contact finding existed, still waiting with no email: look deeper on their own
    site, then search the web. Found = email saved (and approved like any site email). Every free route tried
    and nothing found = skipped automatically (no way to reach them)."""
    if not config.CONTACT_REQUIRED:
        return {"skipped": "CONTACT_REQUIRED=false"}
    web = contactfind.search_ready()
    cond = "(contact_checked IS NULL OR contact_checked='site')" if web else "contact_checked IS NULL"
    # least recently tried first, so previews still waiting on Google don't block the rest of the queue
    rows = db.q(f"SELECT * FROM businesses WHERE stage='built' AND contact_email IS NULL AND {cond} "
                "ORDER BY updated_at, COALESCE(site_score, score), id LIMIT ?", (limit or config.BACKFILL_PER_PASS,))
    stats = {"checked": 0, "found": 0, "skipped": 0, "waiting": 0, "batch_searches": 0, "from_batch": 0}
    month = db.now().strftime("%Y-%m")
    batch: dict[str, dict] = {}   # place_id -> live result from one Google text search (held in memory only)
    searched: set[tuple] = set()
    for b in rows:
        stats["checked"] += 1
        found = {"email": None, "source": None, "facebook": None, "instagram": None, "method": "site"}
        if b["site_url"] and not b["contact_checked"]:
            s = contactfind.site_emails(b["site_url"])
            found.update({k: s[k] for k in ("email", "source", "facebook", "instagram")})
        if not found["email"] and web and contactfind.searches_left() > config.BACKFILL_SEARCH_RESERVE:
            # name + phone come from Google live (we only store the place ID). One text search returns up to
            # 20 businesses with name and phone, so re-running the scan's own search ("plumber Tampa FL")
            # costs 1 call for a whole group instead of 1 details call each.
            key = (b["category"], b["city"])
            if b["place_id"] not in batch and key not in searched and _batch_search_ok():
                searched.add(key)
                pc = places.client()
                try:
                    for r in (pc.text_search(f"{b['category']} {b['city']}") if pc else []):
                        batch[r["place_id"]] = r
                    stats["batch_searches"] += 1
                except places.PlacesError as e:
                    log.warning("backfill search unavailable: %s", e)
            d = batch.get(b["place_id"])
            if d:
                stats["from_batch"] += 1
            else:
                used = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_details'", (month,))
                details_left = config.PLACES_MONTHLY_CAP_DETAILS - (used["n"] if used else 0)
                d = live_details(b) if details_left > _details_reserve() else None
            if d:
                pa = d.get("postal") or {}
                w = contactfind.web_lookup(d["name"], pa.get("city", ""), pa.get("state", ""), d.get("phone") or "",
                                           b["site_url"] or "")
                found["method"] = "web"
                for k in ("email", "source", "facebook", "instagram"):
                    found[k] = found[k] or w[k]
        _save_found(b["id"], found)
        if found["email"]:
            stats["found"] += 1
        elif found["method"] == "web":
            db.ex("UPDATE businesses SET stage='skipped', contact_source=?, updated_at=? WHERE id=? AND stage='built'",
                  ("no public email found (automatic search)", db.iso(), b["id"]))
            stats["skipped"] += 1
        else:
            stats["waiting"] += 1  # web search not on yet (or this month's searches kept for new scans)
            db.ex("UPDATE businesses SET updated_at=? WHERE id=?", (db.iso(), b["id"]))  # back of the queue
    stats["searches_left"] = contactfind.searches_left()
    used = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_details'", (month,))
    stats["details_left"] = config.PLACES_MONTHLY_CAP_DETAILS - (used["n"] if used else 0)
    log.info("contact backfill: %s", stats)
    return stats


# ------------------------------------------------------------------ helpers used by pages
def get(token: str):
    return db.q1("SELECT * FROM businesses WHERE token=?", (token,))


def live_details(b) -> dict | None:
    """Fresh details from Google, or None (no key, outage, or the monthly free cap is used up)."""
    pc = places.client()
    if not pc:
        return None
    try:
        return pc.details(b["place_id"])
    except places.PlacesError as e:
        log.warning("place details unavailable: %s", e)
        return None


def lite_details(b) -> dict | None:
    """Name, address and type from Google (Pro SKU, 5,000 free a month): enough for an email or an admin row.
    Phone, website, rating, reviews and hours come back empty."""
    pc = places.client()
    if not pc:
        return None
    try:
        return pc.details_lite(b["place_id"])
    except places.PlacesError as e:
        log.warning("place details (lite) unavailable: %s", e)
        return None


def details_left() -> int:
    """Full (Enterprise) details calls left this month."""
    used = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_details'", (db.now().strftime("%Y-%m"),))
    return config.PLACES_MONTHLY_CAP_DETAILS - (used["n"] if used else 0)


def _email_details(b) -> tuple[dict | None, bool]:
    """(details, full) for an email. Full details while the month has more than DETAILS_VISIT_RESERVE left for
    preview visits, then the name-level call, so emails never stop mid-month (2026-12-09: December's full calls
    were gone by the 8th, which would have stopped every email). The wording check ran on full details when the
    preview was built, so an email written from the lite call doesn't run it again."""
    if details_left() > config.DETAILS_VISIT_RESERVE:
        d = live_details(b)
        if d:
            return d, True
    return lite_details(b), False


def preview_context(b, d: dict) -> dict:
    checks = json.loads(b["checks_json"] or "[]")
    # re-score from live details so the page always matches what Google shows today
    ai = None if b["ai_mentioned"] is None else bool(b["ai_mentioned"])
    score, checks = run_checks(d, ai)
    site = json.loads(b["site_json"]) if b["site_json"] else None
    if site:  # they have a website: the listing check shouldn't fail them for "no website"
        checks = [c for c in checks if c["key"] != "website"]
        score = round((score + site["score"]) / 2)
    return {"b": b, "d": d, "score": score, "insights": insights(d, checks, b["category"], b["city"]),
            "theme": theme_for(d.get("type", ""), b["category"]), "site": site,
            "site_fails": sorted([c for c in (site or {}).get("checks", []) if not c["passed"]],
                                 key=lambda c: -sitecheck.WEIGHTS.get(c["key"], 0))}  # biggest problems first


def record_visit(b) -> bool:
    """Count a visit to the preview. True on the business's first visit (the hot-lead moment)."""
    db.ex("UPDATE businesses SET visits=visits+1, first_visit_at=COALESCE(first_visit_at, ?), updated_at=?, "
          "stage=CASE WHEN stage IN ('built','contact_found','approved','contacted') THEN 'visited' ELSE stage END "
          "WHERE id=?", (db.iso(), db.iso(), b["id"]))
    return not b["first_visit_at"]


def is_expired(b) -> bool:
    exp = db.parse_iso(b["expires_at"])
    return b["stage"] in ("expired", "optout") or (exp is not None and exp < db.now() and not b["paid_at"])


def optout(b, reason: str = "opt-out link") -> None:
    db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
          (b["contact_email"].lower() if b["contact_email"] else None, "place:" + b["place_id"], reason, db.iso()))
    db.update("businesses", b["id"], {"stage": "optout", "updated_at": db.iso()})


def _mark_contacted(b, via: str) -> None:
    prev = b["contacted_via"]
    both = "both" if prev and prev != via else via
    db.ex("UPDATE businesses SET contacted_via=?, updated_at=?, expires_at=?, "
          "stage=CASE WHEN stage IN ('built','contact_found','approved') THEN 'contacted' ELSE stage END WHERE id=?",
          (both, db.iso(), db.iso(db.now() + timedelta(days=config.MOCK_EXPIRY_DAYS)), b["id"]))


# ------------------------------------------------------------------ contacts (email)
def set_contact(bid: int, email: str, source: str, approve: bool = False, reviewed: bool = False) -> None:
    from .outreach import EMAIL_RE
    email = email.strip()
    if not EMAIL_RE.match(email):
        raise ValueError("That doesn't look like an email address")
    if not source.strip():
        raise ValueError("Record where the business published this email (Facebook, Instagram, Yelp, lead source)")
    if emailer.is_dnc(email):
        raise ValueError("That email is on the do-not-contact list")
    b = db.q1("SELECT * FROM businesses WHERE id=?", (bid,))
    stage = b["stage"]
    if stage in ("built", "contact_found"):
        stage = "approved" if approve else "contact_found"
    upd = {"contact_email": email, "contact_source": source.strip(), "stage": stage,
           "approved_at": db.iso() if approve else b["approved_at"], "updated_at": db.iso()}
    if approve and reviewed:  # a person looked at the preview and approved it: clears any wording hold
        upd.update({"hold_reason": None, "copy_reviewed": 1})
    db.update("businesses", bid, upd)


_SOCIAL = {"facebook_url": ("facebook.com", "fb.com", "m.facebook.com"), "instagram_url": ("instagram.com",)}


def clean_social(url: str, kind: str) -> str | None:
    """Normalise a Facebook/Instagram profile link; None if blank, ValueError if it isn't one."""
    u = (url or "").strip()
    if not u:
        return None
    if u.startswith("@") and kind == "instagram_url":
        u = "instagram.com/" + u[1:]
    if not u.startswith("http"):
        u = "https://" + u
    host = u.split("://", 1)[1].split("/", 1)[0].lower().removeprefix("www.")
    path = u.split("://", 1)[1].partition("/")[2].split("?")[0].strip("/")
    if host not in _SOCIAL[kind] or not path:
        raise ValueError(f"That isn't a {'Facebook' if kind == 'facebook_url' else 'Instagram'} profile link")
    return f"https://www.{_SOCIAL[kind][0]}/{path}"


def set_social(bid: int, facebook: str = "", instagram: str = "", source: str = "") -> None:
    """Store the social profiles a business publishes (kept even without an email, for later contact)."""
    fb, ig = clean_social(facebook, "facebook_url"), clean_social(instagram, "instagram_url")
    if not (fb or ig):
        return
    upd = {"social_source": source.strip() or "admin", "updated_at": db.iso()}
    if fb:
        upd["facebook_url"] = fb
    if ig:
        upd["instagram_url"] = ig
    db.update("businesses", bid, upd)


def import_leads(raw: bytes, default_source: str) -> dict:
    """CSV columns: place_id, email, source, facebook, instagram. Email and/or social links; only ones the
    business published. Rows with socials but no email are kept for future social contact."""
    import csv
    import io
    res = {"updated": 0, "errors": []}
    for i, r in enumerate(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))), 2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        b = db.q1("SELECT id FROM businesses WHERE place_id=?", (r.get("place_id", ""),))
        if not b:
            res["errors"].append(f"row {i}: unknown place_id")
            continue
        try:
            src = r.get("source") or default_source
            set_social(b["id"], r.get("facebook", ""), r.get("instagram", ""), src)
            if r.get("email"):
                set_contact(b["id"], r["email"], src, approve=config.OUTREACH_AUTO_APPROVE_IMPORTS)
            elif not (r.get("facebook") or r.get("instagram")):
                raise ValueError("needs an email, facebook or instagram")
            res["updated"] += 1
        except ValueError as e:
            res["errors"].append(f"row {i}: {e}")
    return res


def _h(s) -> str:
    from markupsafe import escape
    return str(escape(s or ""))


# ------------------------------------------------------------------ emails
# Pitch emails, rewritten 2026-12-05 from the first 102 sends (38% opened, 5% clicked, 0 sales) and the rulebook in
# reports/Cold email reply tactics.md: 3-6 word subject with their name, under ~70 words, open with a fact about
# THEM (never "I..."), one link, price up front as a one-time fee, one short question, no tracking pixel, and three
# emails over ~8 days that each add something, ending with the real date the preview comes down.
_FIX_ORDER = ("mobile", "call", "speed", "cta", "reviews", "modern", "fresh", "headline", "local", "description",
              "schema", "share")
SIGN = "Reelkix Websites"


def _top_fixes(fails: list[dict], n: int = 2) -> list[str]:
    ranked = sorted(fails, key=lambda i: _FIX_ORDER.index(i.get("key")) if i.get("key") in _FIX_ORDER else 99)
    return [i["finding"] for i in ranked[:n]]


def _first_sentence(s: str) -> str:
    s = (s or "").strip()
    m = re.match(r"(.+?[.!?])(\s|$)", s)
    s = m.group(1) if m else s
    return s[:1].lower() + s[1:] if s[:2] not in ("I ", "AI") else s


def _city(b) -> str:
    return (b["city"] or "").split(",")[0].strip()


def _take_down(b) -> str:
    """The real day the preview expires (previews are deleted after that), as 'Friday, January 9'."""
    try:
        t = db.parse_iso(b["expires_at"]) if b["expires_at"] else None
    except Exception:  # noqa: BLE001
        t = None
    if not t or t <= db.now() + timedelta(days=1):
        return "this week"
    return f"on {t:%A, %B} {t.day}"


def _col(row, key: str):
    """row[key], or None when the row has no such column (test doubles, rows read before a migration)."""
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def _offer_end(days: int) -> datetime:
    """End of the calendar day `days` from now, held until midnight in California so no US time zone loses it."""
    d = (db.now() + timedelta(days=days)).date()
    return datetime(d.year, d.month, d.day, 7, 59, tzinfo=timezone.utc) + timedelta(days=1)


def offer_day(t: datetime) -> str:
    """The day an offer ends, as 'Friday, December 18'."""
    t = t - timedelta(hours=8)
    return f"{t:%A, %B} {t.day}"


def email_offer(b) -> dict | None:
    """$50 off the website for a business we emailed (Nikko 2026-12-08): {"cents", "ends"}, ends None = no end.
    Businesses first emailed before the offer existed were told $249 with no end date, so for them it never ends."""
    if not config.EMAIL_OFFER_CENTS or not _col(b, "emails_sent") or _col(b, "paid_at"):
        return None
    ends = db.parse_iso(_col(b, "offer_ends_at"))
    if ends is None:
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": None}
    return {"cents": config.EMAIL_OFFER_CENTS, "ends": ends} if ends > db.now() else None


def _offer_for_email(b, first: bool) -> dict | None:
    """The offer an email about to go out states. The first email starts it (EMAIL_OFFER_DAYS); a later email whose
    end day is under 2 days away (or gone) moves it 3 days out, so every date we put in an email is one we honour."""
    if not config.EMAIL_OFFER_CENTS:
        return None
    if first:
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": _offer_end(config.EMAIL_OFFER_DAYS)}
    ends = db.parse_iso(_col(b, "offer_ends_at"))
    if ends is None:  # emailed before the offer existed: their $249 has no end date
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": None}
    if ends < db.now() + timedelta(days=2):
        ends = _offer_end(3)
    return {"cents": config.EMAIL_OFFER_CENTS, "ends": ends}


def _price_now(offer: dict | None) -> int:
    return (config.PRICE_WEBSITE - (offer["cents"] if offer else 0)) // 100


def _compose(paras: list[str], link: str) -> tuple[str, str]:
    """Paragraphs -> (html, text). The paragraph that is exactly the link becomes a plain clickable link."""
    html = "".join(f"<p><a href='{link}'>{link}</a></p>" if p == link else f"<p>{_h(p)}</p>" for p in paras)
    return html.replace("'", '"'), "\n\n".join(paras)


def _ask_line(short: bool = False) -> list[str]:
    """2026-12-09 (Nikko): the offer page has a Q&A that answers price / what's included / changes / web address on
    the spot (assistant.sales_knowledge), so the emails point at it. An email can't run a chat itself."""
    if not config.ASSISTANT_ENABLED or config.LOCAL_GATE == "consult":
        return []
    return (["Questions? That page answers them."] if short else
            ["Questions about the price, changes or your web address? Ask on that page and you get an answer "
             "right away."])


def _pitch(b, d: dict, ctx: dict, step: int, offer: dict | None = None) -> tuple[str, list[str]]:
    """2026-12-08 (Nikko): the price includes their web address + our setup (DOMAIN_INCLUDED), and the emails carry
    the $50-off email offer with its real end day: $299 list, $249 from our email."""
    link = config.link(f"/b/{b['token']}")
    name = d["name"]
    price, pro, full = _price_now(offer), config.PRICE_WEBSITE_PRO // 100, config.PRICE_WEBSITE // 100
    web = config.DOMAIN_INCLUDED
    ends = offer["ends"] if offer else None
    tail = f" (${offer['cents'] // 100} off our ${full} price until {offer_day(ends)})" if ends else ""
    runs = f" The ${price} price runs until {offer_day(ends)}." if ends else ""
    site = ctx.get("site")
    if site:  # they have a website: one thing a phone visitor runs into, then the rebuilt version
        domain = site.get("domain", "your website").removeprefix("www.")
        subject = f"New website for {name}"
        fixes = _top_fixes(ctx.get("site_fails") or [], 1)
        fact = (f"Looked at {domain} on a phone: {_first_sentence(fixes[0])}" if fixes else
                f"{domain} works, but it isn't built for the phones most of your customers use.")
        steps = [
            [f"Hi {name} team,", fact,
             "So I rebuilt it with your own details: quick on phones, with a tap-to-call button on every screen. "
             "It's private:", link,
             (f"It's ${price} to put it live on {domain}, set up for you, no monthly fee{tail}. Worth a look?" if web else
              f"${price} one time to put it live, no monthly fee, or ${pro} and we do all of it for you. Worth a look?"),
             *_ask_line(short=True), SIGN],
            ["Hi again,",
             f"Quick add: the new version can go live on {domain}, your current address, so customers and Google find "
             f"it in the same place.{' We set that up for you.' + runs if web else ''} Still here:", link,
             *_ask_line(), SIGN],
        ]
    else:  # no website on their Google listing
        r, n = d.get("rating"), d.get("reviews") or 0
        subject = f"Website for {name}"
        fact = (f"{name} has {n} Google review{'s' if n != 1 else ''} at {r} stars, but there's no website on the "
                f"listing, so people checking you out on their phone have nothing to tap." if r and n >= 3 else
                f"{name} is on Google Maps, but there's no website on the listing, so people checking you out on "
                f"their phone have nothing to tap.")
        steps = [
            [f"Hi {name} team,", fact,
             "So I made you one with your name, hours and phone number. It's private:", link,
             (f"It's ${price} to put it live with your own .com, bought and set up for you, no monthly fee{tail}. "
              "Worth a look?" if web else f"${price} one time to put it live, no monthly fee. Worth a look?"),
             *_ask_line(short=True), SIGN],
            ["Hi again,",
             (f"Quick add: the ${price} includes your own web address, bought and set up for you, and there's "
              f"nothing to pay each month.{runs.replace(f'The ${price} price', 'That price')} Still here:" if web else
              f"Quick add: the site for {name} can go on your own web address, and after the ${price} there's nothing "
              f"to pay each month. Still here:"), link, *_ask_line(), SIGN],
        ]
    steps.append(["Hi,", (f"Your ${price} price ends {offer_day(ends)}, and I'm taking the {name} preview down "
                          f"{_take_down(b)}. Want it live before then?" if ends else
                          f"I'm taking the {name} preview down {_take_down(b)}. Want it live before then?"), link,
                  "This is my last email about it.", SIGN])
    return (subject if step == 0 else f"Re: {subject}"), steps[min(step, 2)]


def _business_email(b, d: dict, ctx: dict, step: int | bool = 0, offer: dict | None = None) -> tuple[str, str, str]:
    """(subject, html, text) for email `step` of the sequence: 0 first email, 1 day ~4, 2 close-out day ~8."""
    step = int(step)
    subject, paras = _pitch(b, d, ctx, step, offer)
    html, text = _compose(paras, config.link(f"/b/{b['token']}"))
    return subject, html, text


def _visitor_email(b, d: dict, ctx: dict, offer: dict | None = None) -> tuple[str, str, str]:
    """The one email a business gets after opening its preview (2026-12-08). Before this, a visit stopped every
    email and nobody heard from us again. No calls: it says how the site goes live online, in under 70 words."""
    link = config.link(f"/b/{b['token']}")
    name, price = d["name"], _price_now(offer)
    ends = offer["ends"] if offer else None
    deal = f"${price} one time" + (f", ${offer['cents'] // 100} off until {offer_day(ends)}" if ends else "")
    edit = " After launch you get one free round of changes." if config.FREE_EDITS else ""
    dom = ("Your web address is included: we buy a new .com for you or connect yours." if config.DOMAIN_INCLUDED else
           "Want a new web address too? Add it at checkout and we buy and connect it for you."
           if config.DOMAIN_SETUP_ENABLED else "It can go on your own web address too.")
    paras = [f"Hi {name} team,",
             f"Your new site is ready to go live, and it's all done online: tap \"Get my website\" ({deal}), "
             f"check your details, and it's live in minutes.{edit}", link,
             f"{dom} The preview comes down {_take_down(b)}. Anything you'd change on it?", *_ask_line(short=True), SIGN]
    html, text = _compose(paras, link)
    return f"Re: {_pitch(b, d, ctx, 0)[0]}", html, text


def send_emails(weekdays_only: bool = False) -> dict:
    from .outreach import _sent_today
    res = {"sent": 0, "followups": 0, "blocked": 0, "held": 0}
    room = config.OUTREACH_DAILY_SEND_LIMIT - _sent_today()
    cutoff = db.iso(db.now() - timedelta(days=config.LOCAL_FOLLOWUP_DAYS))
    first = db.q("SELECT * FROM businesses WHERE stage IN ('approved','contacted') AND contact_email IS NOT NULL "
                 "AND approved_at IS NOT NULL AND emails_sent=0 AND hold_reason IS NULL ORDER BY approved_at")
    follow = db.q("SELECT * FROM businesses WHERE stage='contacted' AND emails_sent BETWEEN 1 AND ? AND last_emailed_at<=? "
                  "AND first_visit_at IS NULL AND hold_reason IS NULL "
                  # businesses first emailed before 2026-12-06 were promised one follow-up at most: keep that promise
                  "AND (emails_sent < 2 OR id IN (SELECT business_id FROM emails WHERE business_id IS NOT NULL "
                  "GROUP BY business_id HAVING MIN(created_at) >= ?))",
                  (config.LOCAL_MAX_FOLLOWUPS, cutoff, config.LOCAL_SEQUENCE_V2_FROM))
    # 2026-12-08: businesses that opened their preview get one "how it goes live" email (they used to get nothing)
    visitors = db.q("SELECT * FROM businesses WHERE stage IN ('visited','consult') AND contact_email IS NOT NULL "
                    "AND emails_sent>=1 AND visit_followup_at IS NULL AND paid_at IS NULL AND hold_reason IS NULL "
                    "AND first_visit_at<=? ORDER BY first_visit_at",
                    (db.iso(db.now() - timedelta(hours=config.VISITOR_FOLLOWUP_HOURS)),)) \
        if config.LOCAL_VISITOR_FOLLOWUP else []
    res["visitor"] = 0
    # Warmest first (2026-12-10): with 100+ first emails waiting, a first-emails-first queue filled every pass, so no
    # follow-up went out after Dec 4 and no preview visitor ever got their note.
    queue = [(b, "visitor") for b in visitors] + [(b, "follow") for b in follow] + [(b, "first") for b in first]
    for b, kind in queue:
        is_follow = kind == "follow"
        if room <= 0:
            break
        done = res["sent"] + res["followups"] + res["visitor"]
        if config.PITCH_MAX_PER_PASS and done >= config.PITCH_MAX_PER_PASS:
            break
        if not in_local_send_hours(b["city"]) or (weekdays_only and local_weekday(b["city"]) >= 5):
            continue  # nationwide: wait for business hours in the business's own time zone
        if done and config.PITCH_PAUSE_S[1] > 0:  # spaced out: bursts of cold email hurt delivery
            time.sleep(random.uniform(*config.PITCH_PAUSE_S))
            now_b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))  # may have visited, opted out or been emailed meanwhile
            if not now_b or now_b["stage"] != b["stage"] or now_b["emails_sent"] != b["emails_sent"]:
                continue
            if (now_b["paid_at"] or now_b["visit_followup_at"]) if kind == "visitor" else now_b["first_visit_at"]:
                continue
        if emailer.is_dnc(b["contact_email"], "place:" + b["place_id"]) or is_expired(b):
            res["blocked"] += 1
            continue
        d, full = _email_details(b)
        if not d:
            continue
        if d.get("status", "OPERATIONAL") != "OPERATIONAL":  # closed since the scan: never pitch it
            db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
            res["blocked"] += 1
            continue
        if not b["copy_reviewed"] or sitecheck.bad_email(b["contact_email"]):
            # lite details: only the address check (the wording passed on full details when it was built)
            problems = copy_problems(b, d) if full or sitecheck.bad_email(b["contact_email"]) else []
            if problems:  # wording isn't right for this business: hold for a human, never send
                hold(b, problems)
                res["held"] += 1
                continue
        offer = _offer_for_email(b, kind == "first")  # the $50 off and its end day, as this email states it
        if kind == "visitor":
            subject, html, text = _visitor_email(b, d, preview_context(b, d), offer)
        else:
            subject, html, text = _business_email(b, d, preview_context(b, d), b["emails_sent"] if is_follow else 0,
                                                  offer)
        mail_kind = "outreach" if kind == "first" else "outreach_followup"  # visitor note = a follow-up (DNC, unsubscribe, cap)
        ends = offer["ends"] if offer else None
        mark = "UPDATE businesses SET emails_sent=emails_sent+1, last_emailed_at=?" + \
               (", visit_followup_at=?" if kind == "visitor" else "") + (", offer_ends_at=?" if ends else "") + \
               " WHERE id=?"
        args = tuple([db.iso()] + ([db.iso()] if kind == "visitor" else []) + ([db.iso(ends)] if ends else [])
                     + [b["id"]])
        try:
            eid = emailer.send(mail_kind, b["contact_email"], subject, html, text,
                               channel_id="place:" + b["place_id"], business=True)
        except emailer.AlreadySent:   # it already went out once: record it, never send it again
            db.ex(mark, args)
            res["duplicate_blocked"] = res.get("duplicate_blocked", 0) + 1
            continue
        except emailer.SendBlocked:
            res["blocked"] += 1
            continue
        db.update("emails", eid, {"business_id": b["id"]})
        db.ex(mark, args)
        if kind == "visitor":
            res["visitor"] += 1
        else:
            _mark_contacted(b, "email")
            res["followups" if is_follow else "sent"] += 1
        room -= 1
    return res


def _utc_offset(city: str | None) -> int:
    """Hours from UTC where the business is (standard-time offset from its state; US Eastern if unknown)."""
    from .us_cities import STATE_UTC
    state = (city or "").strip().split(" ")[-1].upper()
    off = STATE_UTC.get(state, -5)
    if 3 <= db.now().month <= 10:  # rough daylight saving (Mar-Oct); AZ and HI don't change
        off += 0 if state in ("AZ", "HI") else 1
    return off


def local_hour(city: str | None) -> int:
    return (db.now().hour + _utc_offset(city)) % 24


def local_weekday(city: str | None) -> int:
    """Monday = 0 ... Sunday = 6, where the business is."""
    return (db.now() + timedelta(hours=_utc_offset(city))).weekday()


def in_local_send_hours(city: str | None) -> bool:
    return config.LOCAL_SEND_HOURS[0] <= local_hour(city) < config.LOCAL_SEND_HOURS[1]


def send_due(ignore_hours: bool = False) -> dict:
    """Runs every scheduler pass; each business is only emailed inside its own local business hours."""
    if ignore_hours:
        old, config.LOCAL_SEND_HOURS = config.LOCAL_SEND_HOURS, (0, 24)
        try:
            return {"emails": send_emails()}
        finally:
            config.LOCAL_SEND_HOURS = old
    if not config.LOCAL_AUTO_SEND:
        return {"emails": "paused (LOCAL_AUTO_SEND=false)"}
    return {"emails": send_emails(weekdays_only=True)}


# ------------------------------------------------------------------ tracking + retention
def funnel() -> list[dict]:
    scans = {(r["category"], r["city"]): dict(r) for r in db.q(
        "SELECT category, city, SUM(found) scanned, SUM(no_website) no_website, SUM(kept) built FROM local_scan_log "
        "GROUP BY category, city")}
    rows = db.q("SELECT category, city, SUM(emails_sent>0) emailed, "
                "SUM(first_visit_at IS NOT NULL) visited, SUM(consult_clicked_at IS NOT NULL) consult, "
                "SUM(paid_at IS NOT NULL) paid, SUM(stage='optout') optout FROM businesses GROUP BY category, city")
    out = []
    for r in rows:
        s = scans.get((r["category"], r["city"]), {})
        out.append({"category": r["category"], "city": r["city"], "scanned": s.get("scanned", 0),
                    "no_website": s.get("no_website", 0), "built": s.get("built", 0), **{k: r[k] for k in
                    ("emailed", "visited", "consult", "paid", "optout")}})
    return out


def expire_and_purge() -> dict:
    now = db.iso()
    n_exp = db.ex("UPDATE businesses SET stage='expired', updated_at=? WHERE expires_at<? AND paid_at IS NULL "
                  "AND stage NOT IN ('expired','optout','paid')", (now, now))
    cutoff = db.iso(db.now() - timedelta(days=30))
    cur = db.conn().execute("DELETE FROM businesses WHERE stage='expired' AND updated_at<?", (cutoff,))
    db.conn().commit()
    return {"deleted": cur.rowcount}


# ------------------------------------------------------------------ self-serve preview
class LookupLimited(Exception):
    pass


def _lookups_since(hours: int, ip: str | None = None) -> int:
    since = db.iso(db.now() - timedelta(hours=hours))
    if ip:
        return db.q1("SELECT COUNT(*) n FROM lookups WHERE created_at>=? AND ip=?", (since, ip))["n"]
    return db.q1("SELECT COUNT(*) n FROM lookups WHERE created_at>=?", (since,))["n"]


def _check_limits(ip: str) -> None:
    if not places.client() or not config.SELF_SERVE_ENABLED:
        raise LookupLimited("The free preview isn't available right now.")
    if _lookups_since(24, ip) >= config.SELF_SERVE_PER_IP_PER_DAY:
        raise LookupLimited("You've reached today's limit for free previews. Try again tomorrow.")
    if _lookups_since(24) >= config.SELF_SERVE_PER_DAY:
        raise LookupLimited("We've hit today's limit for free previews. Try again tomorrow.")


def self_serve_search(name: str, city: str, ip: str) -> list[dict]:
    """A business owner types their name + city. One Places Text Search call, rate-limited per visitor
    and per day overall so the free tier isn't exceeded. Results are shown once, not stored."""
    _check_limits(ip)
    pc = places.client()
    query = f"{name.strip()} {city.strip()}"[:120]
    try:
        results = pc.text_search(query, page_size=5)
    except places.PlacesCapReached:
        raise LookupLimited("Free previews are paused for now. Try again in a few days.") from None
    db.insert("lookups", {"ip": ip, "query": query, "result": str(len(results)), "created_at": db.iso()})
    return [d for d in results if d.get("status") == "OPERATIONAL"][:5]


def self_serve_build(place_id: str, ip: str) -> str:
    """Create (or reuse) the check-up + mock site for a place the visitor picked. Returns the token."""
    if _is_dnc_place(place_id):
        raise LookupLimited("This business asked us not to build a preview.")
    b = db.q1("SELECT * FROM businesses WHERE place_id=?", (place_id,))
    if b:
        if b["stage"] == "optout":
            raise LookupLimited("This business asked us not to build a preview.")
        if b["stage"] == "expired":  # bring it back for another round
            db.update("businesses", b["id"], {"stage": "built", "updated_at": db.iso(),
                                              "expires_at": db.iso(db.now() + timedelta(days=config.MOCK_EXPIRY_DAYS))})
        return b["token"]
    _check_limits(ip)
    pc = places.client()
    try:
        d = pc.details(place_id)
    except places.PlacesError:
        raise LookupLimited("Free previews are paused for now. Try again in a few days.") from None
    db.insert("lookups", {"ip": ip, "query": "details:" + place_id[:80], "result": "1" if d else "0",
                          "created_at": db.iso()})
    if not d:
        raise LookupLimited("We couldn't load that business from Google. Try the search again.")
    pa = d.get("postal") or {}
    city = " ".join(x for x in (pa.get("city"), pa.get("state")) if x) or ""
    category = (d.get("type_label") or d.get("type") or "business").lower()
    # they already have a website: read it so their preview is a redesign of THEIR site (any score: they asked).
    # They came to us, so nothing is emailed to them automatically.
    site = sitecheck.safe_analyze(d["website"]) if d.get("website") and config.REDESIGN_ENABLED else None
    bid = build_business(d, category, city, site, auto_send=False)
    db.update("businesses", bid, {"source": "self_serve"})
    return db.q1("SELECT token FROM businesses WHERE id=?", (bid,))["token"]


# ------------------------------------------------------------------ 30-day plan (paid website buyers)
_PLAN_STEPS = {
    # check key -> (week, task) used when that check failed; fixed text, no AI-written numbers
    "website": (1, "Add your new website as the 'Website' on your Google Business Profile (Edit profile > Contact)."),
    "hours": (1, "Fill in your regular hours and any holiday hours on your Google Business Profile."),
    "phone": (1, "Add your main phone number to your Google Business Profile so mobile searchers can tap to call."),
    "photos": (2, f"Upload at least {PHOTO_TARGET} clear photos: storefront, inside, your work and your team."),
    "rating": (3, "Reply to every review from the last 6 months, good and bad. Short, polite and specific."),
    "reviews": (3, f"Ask every happy customer this week for a Google review (counter QR code + a line on receipts). Goal: {REVIEW_TARGET}+ reviews."),
    "ai": (4, "Make sure your name, address and phone are exactly the same on your website, Google, Facebook and Yelp."),
}
_PLAN_ALWAYS = [
    (1, "Check your new website on your phone: tap-to-call, directions and hours all work."),
    (2, "Post one Google Business Profile update (an offer, a new service or a photo of recent work)."),
    (3, "Share your website link on your Facebook / Instagram profile and pin it."),
    (4, "Post another Google update and add 3 new photos. Keep doing this every month."),
    (4, "Day 30 check-in: compare calls, website clicks and direction requests in your Google Business Profile insights with last month."),
]
_WEEK_THEMES = {1: "Week 1: get found (days 1-7)", 2: "Week 2: look active (days 8-14)",
                3: "Week 3: build trust (days 15-21)", 4: "Week 4: keep it going (days 22-30)"}


def plan_30(insights_list: list[dict]) -> list[dict]:
    """Weekly to-do list built from this business's failed checks plus habits everyone needs."""
    label_key = {"Website": "website", "Opening hours": "hours", "Photos": "photos", "Rating": "rating",
                 "Reviews": "reviews", "Phone number": "phone", "AI assistants": "ai"}
    keys = {label_key.get(i["label"]) for i in insights_list if not i["passed"]}
    rows = [(w, t) for k, (w, t) in _PLAN_STEPS.items() if k in keys] + _PLAN_ALWAYS
    return [{"week": w, "title": _WEEK_THEMES[w], "tasks": [t for ww, t in rows if ww == w]} for w in sorted(_WEEK_THEMES)]
