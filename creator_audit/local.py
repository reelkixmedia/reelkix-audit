"""Local Business Scanner: Google Places -> no-website businesses -> mini audit + mock homepage
-> email (contact found by a person or lead source) or the self-serve preview page (the business
looks itself up) -> preview visit -> website purchase ($299 with their web address, $249 from our email, or $749
done-for-you, or consult) -> owner fills setup form
-> site goes live (static copy on Netlify) + 1-page getting-seen plan (PDF).

Online only (owner decision 2026-11-16): no postcards, no texts, no calls.

Guardrails from the spec: only place IDs are stored (details are re-fetched). Google photos and reviews (2026-12-13)
are only fetched while someone views a preview and never stored or cached, with the authors credited; emailed
pictures (stored files) use our stock photos. "Concept by Reelkix, not affiliated" banner, noindex + private link, expiry, no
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

from . import config, contactfind, copywriter, db, emailer, leadpool, mailcheck, places, scenes, sitecheck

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
                        "fix": "" if ok else "Reply to every review (good and bad), fix what complaints point to, and ask every customer to leave a review."})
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


# ------------------------------------------------------------------ mock site themes
THEMES = {
    "beauty": {"accent": "#c2477a", "bg": "#fff6f9", "tagline": "Look good. Feel better.",
               "services": ["Signature service", "Express appointment", "Deluxe treatment", "Walk-ins welcome", "Gift cards"],
               "blurb": "A friendly neighborhood studio focused on clean, careful work and a relaxing visit."},
    "barber": {"accent": "#1f4e79", "bg": "#f4f7fb", "tagline": "Sharp cuts. Easy chairs.",
               "services": ["Classic cut", "Skin fade", "Beard trim & line-up", "Hot towel shave", "Kids' cut"],
               "blurb": "Cuts done right, every time, by barbers who know your name."},
    "food": {"accent": "#b5531c", "bg": "#fffaf3", "tagline": "Made fresh, served with care.",
             "services": ["Dine in", "Takeout", "Catering", "Daily specials", "Private events"],
             "blurb": "Honest food made from good ingredients, in a place that feels like home."},
    "carwash": {"accent": "#0369a1", "bg": "#f0f7fc", "tagline": "A clean car, close to home.",
                "services": ["Exterior wash", "Interior cleaning", "Detailing"], "blurb": "Car washing and cleaning."},
    "auto": {"accent": "#0f766e", "bg": "#f3faf9", "tagline": "Honest repairs. Fair prices.",
             "services": ["Diagnostics", "Brakes", "Oil change", "Tires & alignment", "A/C repair"],
             "blurb": "Straight answers and quality work to keep you on the road."},
    "health": {"accent": "#2563eb", "bg": "#f5f8ff", "tagline": "Care you can count on.",
               "services": ["New patients welcome", "Consultations", "Routine visits", "Follow-up care", "Insurance help"],
               "blurb": "Attentive, unhurried care from a team that puts you first."},
    "trades": {"accent": "#c2410c", "bg": "#fff8f3", "tagline": "Done right the first time.",
               "services": ["Free estimates", "Repairs", "Installations", "Emergency service", "Maintenance plans"],
               "blurb": "Licensed pros who show up on time and leave the place clean."},
    "default": {"accent": "#1e5ac8", "bg": "#f6f8fc", "tagline": "Proudly serving our neighbors.",
                "services": ["Our services", "Friendly team", "Fair prices", "Local and trusted", "Call for details"],
                "blurb": "A local business that takes pride in great service."},
}


def theme_for(place_type: str, category: str = "", type_label: str = "") -> dict:
    """Design + copy pack for a business, from Google's words for it first (copywriter.theme_of)."""
    key = copywriter.theme_of(category, type_label, place_type)
    return {"key": key, **THEMES[key]}


def _chain_site(url: str) -> bool:
    """Location pages of chains/franchises, or a website we've already pitched (same domain, other branch)."""
    from urllib.parse import urlparse
    u = urlparse(url if "://" in url else "https://" + url)
    if re.search(r"/(locations?|stores?|branches|find-a|salons?/[a-z-]+-[a-z]{2})(/|$)", u.path.lower()):
        return True
    host = (u.hostname or "").removeprefix("www.")
    return bool(host and db.q1("SELECT 1 FROM businesses WHERE site_url LIKE ? OR site_url LIKE ?",
                               (f"%://{host}%", f"%://www.{host}%")))


# ------------------------------------------------------------------ preview photos (2026-12-13)
# Previews of businesses with no website used to show an icon on a gradient. Now: their own Google photos while
# someone is looking (photo_route in app_local.py fetches each one live; nothing is stored), else hand-picked stock
# photos for the trade (Pexels License, hosted with the site: creator_audit/static/stock, sources in CREDITS.json).
STOCK_DIR = __import__("pathlib").Path(__file__).parent / "static" / "stock"
_STOCK_SUB = {"roof", "plumb", "electric", "hvac", "landscap", "remodel", "clean", "paint", "hair"}
GOOGLE_PHOTOS_MAX = 6  # hero + About + up to 4 in the gallery


def stock_key(theme_key: str, category: str = "", type_label: str = "") -> str | None:
    kind = copywriter.kind_text(category, type_label)
    if kind and kind == copywriter._kind(type_label):  # Google says what they are (as copywriter.build)
        theme_key = copywriter.theme_of(category, type_label)
    sub = copywriter._subtrade(category, type_label) if theme_key in ("trades", "beauty", "food", "default") else None
    if sub in _STOCK_SUB:
        return sub
    if theme_key == "trades" and sub and sub != "handyman":  # the general picture shows a man painting: wrong for a fence or a tree company, so they get their trade's outline (copywriter.SUB_ICON)
        return None
    if sub in ("cater", "camp", "groom", "kennel", "account"):  # a shop front would be wrong there: no stock yet
        return None
    if theme_key == "health":  # a dentist's chair on a vet's or chiropractor's page would be wrong: no stock there
        return "dental" if re.search(r"\bdent", kind) else None
    return theme_key if (STOCK_DIR / f"{theme_key}-1.jpg").exists() else None


def stock_photos(theme_key: str, category: str = "", type_label: str = "") -> list[str]:
    k = stock_key(theme_key, category, type_label)
    return [f"/m/_stock/{k}-{i}.jpg" for i in (1, 2)] if k else []


def _photo_sig(token: str, name: str) -> str:
    import hmac
    key = hashlib.sha256(f"photos|{config.ADMIN_PASSWORD}|{config.GOOGLE_PLACES_API_KEY}".encode()).digest()
    return hmac.new(key, f"{token}|{name}".encode(), hashlib.sha256).hexdigest()[:24]


def photo_sig_ok(token: str, name: str, sig: str) -> bool:
    import hmac
    return bool(sig) and hmac.compare_digest(_photo_sig(token, name), sig)


def google_photos(b, d: dict) -> list[dict]:
    """[{src, credit}] for the preview being viewed: the business's own Google photos through our photo route, or []
    (fewer than 2, switched off, or not enough of today's photo budget left for the whole page)."""
    from urllib.parse import quote
    refs = [r for r in d.get("photo_refs") or [] if r.get("name")][:GOOGLE_PHOTOS_MAX]
    if not config.PREVIEW_GOOGLE_PHOTOS or len(refs) < 2 or not b or not _col(b, "token"):
        return []
    if places.photos_left_today() < len(refs):
        return []
    return [{"src": f"/m/{b['token']}/photo?n={quote(r['name'], safe='')}&s={_photo_sig(b['token'], r['name'])}",
             "credit": r.get("credit") or []} for r in refs]


def preview_pictures(b, d: dict) -> str:
    """Which pictures this preview shows, for the offer page's Q&A (assistant.sales_knowledge): own | logo | none for a
    redesign, "listing" (their Google photos while someone looks, else stock), "" when there are no stock photos."""
    site = json.loads(b["site_json"]) if b["site_json"] else None
    if not site and scenes.scene_of(b, d):
        return ""  # a 3D design shows no stock photos
    if site:
        return "own" if site.get("photos") or site.get("og_image") else "logo" if site.get("logo") else "none"
    label = d.get("type_label", "")
    return "listing" if stock_photos(theme_for(d.get("type", ""), b["category"], label)["key"], b["category"], label) else ""


def site_content(b, d: dict, owner: dict | None = None, view: bool = False, scene: str | None = None) -> dict:
    """Everything the premium site template renders: live Google details + what their own site says
    (redesigns) + what the owner confirmed (paid sites). See copywriter.py for the research behind it.
    view=True: someone is looking at the page right now (/m/<token>), so their Google photos and reviews may be used
    (d must come from live_details(b, view=True)). Otherwise the page uses stock photos and no reviews.
    scene: show it in this 3D design whatever the test says (staff look, app_local.mock_site)."""
    site = json.loads(b["site_json"]) if b and b["site_json"] else None
    if owner is None and b is not None and _col(b, "preview_json"):  # changes the owner asked for on their preview
        owner = json.loads(b["preview_json"])
    pc = d.get("postal") or {}
    theme_key = theme_for(d.get("type", ""), b["category"] if b else "", d.get("type_label", ""))["key"]
    category = b["category"] if b else ""
    photos = credits = source = None
    if not site and not (owner or {}).get("photos"):  # the redesign lane keeps their own logo and photos
        g = google_photos(b, d) if view else []
        if g:
            photos, credits, source = [x["src"] for x in g], [x["credit"] for x in g], "google"
        else:
            photos = stock_photos(theme_key, category, d.get("type_label", "")) or None
            source = "stock" if photos else None
    quotes = (d.get("review_quotes") or []) if view else []

    def build(review_quotes):
        return copywriter.build(
            name=d["name"], theme_key=theme_key,
            city=pc.get("city", ""), state=pc.get("state", ""), phone=d.get("phone"), address=d.get("address", ""),
            maps_uri=d.get("maps_uri"), hours=d.get("hours"), rating=d.get("rating"), reviews=d.get("reviews") or 0,
            site=site, owner=owner, type_label=d.get("type_label", ""), category=category,
            scan_city=b["city"] if b else "", photos=photos, photo_credits=credits, photo_source=source,
            review_quotes=review_quotes)
    c = build(quotes)
    if quotes:  # the review-based lines get the same wording check; if they add a problem, the page goes without them
        from . import copycheck
        plain = build([])
        if len(copycheck.check(c)) > len(copycheck.check(plain)):
            c = plain
    return scenes.apply(c, scene or scenes.scene_of(b, d), own_headline=bool((owner or {}).get("tagline")),
                        own_color=(owner or {}).get("color") or (site or {}).get("color"))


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
        "score": score, "top_rated": int(top_rated(d)), "rating_band": rating_band(d), "checks_json": json.dumps(checks), "ai_mentioned": None if ai is None else int(ai),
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
    budget -= _lookups_since(24, "social")  # sites made from /admin/messages come out of the same free Google searches
    # fixed shuffled order: consecutive days hit different cities and trades across the country
    pairs = sorted(itertools.product(config.LOCAL_CATEGORIES, config.LOCAL_CITIES),
                   key=lambda p: hashlib.sha1(f"{p[0]}|{p[1]}".encode()).hexdigest())
    stats = {"searches": 0, "found": 0, "no_website": 0, "kept": 0, "sites_read": 0, "redesigns": 0, "emails_found": 0}
    if budget <= 0 or not pairs:
        return stats
    # 2026-12-15: owners with no website from open data first (leadpool.py); the category searches get the rest
    pooled = db.q1("SELECT COUNT(*) n FROM local_scan_log WHERE query='pool' AND created_at>=?",
                   (db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0)),))["n"]
    pool = leadpool.lookups(min(budget, config.POOL_SEARCHES - pooled))
    if pool:
        stats["pool"] = pool
        budget -= sum(pool.values())
    start = db.q1("SELECT COUNT(*) n FROM local_scan_log WHERE query IS NULL OR query<>'pool'")["n"]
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
            if d.get("rating") is not None and d["rating"] < config.LOCAL_MIN_RATING:  # 2026-12-14: 2.5 stars and up
                stats["low_rating"] = stats.get("low_rating", 0) + 1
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
                    # already a decent site: nothing honest to pitch. An online shop is a spec-ad prospect instead.
                    if config.ADS_FIND:
                        from . import adspec
                        stats["ad_shops"] = stats.get("ad_shops", 0) + adspec.from_scan(site)
                    continue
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
    rows = db.q(f"SELECT * FROM businesses WHERE stage='built' AND contact_email IS NULL AND COALESCE(source,'')<>'social' AND {cond} "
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


def live_details(b, view: bool = False) -> dict | None:
    """Fresh details from Google, or None (no key, outage, or the monthly free cap is used up).
    view=True: for a page someone is viewing now: a fresh call with photo names and reviews (never cached)."""
    pc = places.client()
    if not pc:
        return None
    try:
        return pc.details(b["place_id"], live=view)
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


def known_phone(b) -> str | None:
    """Their phone number from somewhere other than Google: the only one on their own website, or the open business
    directory (leadpool.py). For the Call button while Google's full details aren't asked for."""
    try:
        nums = {re.sub(r"\D", "", n)[-10:] for n in (json.loads(_col(b, "site_json") or "{}").get("phones") or [])}
    except Exception:  # noqa: BLE001
        nums = set()
    if not nums and _col(b, "id"):
        row = db.q1("SELECT phone FROM lead_pool WHERE business_id=? AND phone IS NOT NULL", (b["id"],))
        nums = {row["phone"]} if row else set()
    n = nums.pop() if len(nums) == 1 else ""
    return f"({n[:3]}) {n[3:6]}-{n[6:]}" if len(n) == 10 else None


def details_left() -> int:
    """Full (Enterprise) details calls left this month."""
    used = db.q1("SELECT n FROM api_calls WHERE month=? AND sku='places_details'", (db.now().strftime("%Y-%m"),))
    return config.PLACES_MONTHLY_CAP_DETAILS - (used["n"] if used else 0)


def _email_details(b, must_look: bool = False) -> tuple[dict | None, bool]:
    """(details, full) for an email. Full details while the month has more than DETAILS_VISIT_RESERVE left for
    preview visits, then the name-level call, so emails never stop mid-month (2026-12-09: December's full calls
    were gone by the 8th, which would have stopped every email). The wording check ran on full details when the
    preview was built, so an email written from the lite call doesn't run it again."""
    # must_look (2026-12-16): the email says "no website on your listing", which only a full look can confirm. It may
    # use most of the visit reserve (previews are opened a few times a month); without a look the email waits.
    if details_left() > (config.DETAILS_LOOK_RESERVE if must_look else config.DETAILS_VISIT_RESERVE):
        d = live_details(b)
        if d:
            return d, True
    return lite_details(b), False


def site_today(site: dict | None, city: str | None) -> dict | None:
    """Their website read again right before email 2, whose tip says what is wrong with it today (2026-12-16: the scan
    can be weeks old). Only the checks are replaced. Can't be read now = no findings, so no tip about the website."""
    if not site:
        return site
    now = sitecheck.safe_analyze(site.get("final_url") or site.get("url") or "", city or "")
    return dict(site, checks=now["checks"] if now else [], checks_v=now.get("checks_v", 1) if now else 1)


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
            "theme": theme_for(d.get("type", ""), b["category"], d.get("type_label", "")), "site": site,
            "site_fails": sorted(sitecheck.trusted_fails(site),
                                 key=lambda c: -sitecheck.WEIGHTS.get(c["key"], 0))}  # biggest problems first


def robot_click(b, seconds: int | None = None) -> bool:
    """Opened within a minute of our last email: a mail filter checking the links. It must not count as a visit (a visit
    stops their emails and alerts Nikko). A person who comes back, or stays and presses something later, still counts."""
    seconds = config.ROBOT_CLICK_S if seconds is None else seconds
    wrote = db.parse_iso(_col(b, "last_emailed_at"))
    if not wrote or not seconds or not timedelta(0) <= db.now() - wrote < timedelta(seconds=seconds):
        return False
    db.ex("UPDATE businesses SET robot_at=COALESCE(robot_at, ?) WHERE id=?", (db.iso(), b["id"]))
    return True


def record_visit(b) -> bool:
    """Count a visit to the preview. True on the business's first visit (the hot-lead moment)."""
    if robot_click(b):
        return False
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
    _empty_previews("id=?", b["id"])


def _empty_previews(where: str = "1=1", *args) -> None:
    """The opt-out page says the preview is deleted: the copy of their website, the changes made for them and the links
    to their pictures go too (a paid site keeps its own copy in sites). What stays is what keeps us away from them:
    the place ID, their site's address and the do-not-contact row."""
    db.ex("UPDATE businesses SET site_json=NULL, site_score=NULL, preview_json=NULL, shot_key=NULL, shots_at=NULL "
          f"WHERE {where} AND stage='optout' AND paid_at IS NULL AND (site_json IS NOT NULL OR preview_json IS NOT NULL "
          "OR shot_key IS NOT NULL)", args)


def _mark_contacted(b, via: str, extend: bool = True) -> None:
    """extend=False: the email just sent named the take-down day, so the preview's expiry stays where it is."""
    prev = b["contacted_via"]
    both = "both" if prev and prev != via else via
    exp = db.iso(db.now() + timedelta(days=config.MOCK_EXPIRY_DAYS)) if extend or not b["expires_at"] else b["expires_at"]
    db.ex("UPDATE businesses SET contacted_via=?, updated_at=?, expires_at=?, "
          "stage=CASE WHEN stage IN ('built','contact_found','approved') THEN 'contacted' ELSE stage END WHERE id=?",
          (both, db.iso(), exp, b["id"]))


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
# 2026-12-11 rewrite. Nikko: "YOU BUILT IT... stop being spammy". The old pitch matched the "I found problems on your
# website" scam on every point (brand sender, criticism opener, price + rolling deadline in email 1, a page that
# opened with a grade). Research: reports/Cold email that shows the product.md. Nikko approved the drafts word for
# word (email_preview_mockup_v1/Website_Emails_and_Preview_DRAFT_v1.html, Email_Signature_DRAFT_v1.html):
#   email 1: from a person, "{name}'s new website", something true and good about them, their actual new site as a
#            picture (linked), one link, "reply with 1 or 2 changes", the holiday as a P.S. No price, no deadline.
#   email 2: a real reply in the thread, one verified free tip, the site scrolling as a GIF, $249 through Dec 31.
#   email 3: keep it up or take it down on the real date, then we stop.
_FIX_ORDER = ("mobile", "call", "speed", "cta", "reviews", "modern", "fresh", "headline", "local", "description",
              "schema", "share")
SIGN = "Nikko"
SIGN_LINES = ["Nikko", "I build websites for local businesses", "reelkix.com"]
_PEOPLE = {"food": "regulars", "beauty": "clients", "barber": "clients", "health": "patients"}
# visible upgrade signals: these businesses go before modern working sites (research: "send first" tiers)
_GAP_KEYS = {"https", "mobile", "fresh", "call", "modern"}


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
    """The real day the preview expires (previews are deleted after that), as 'on Friday, January 9'."""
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


def _short_day(t: datetime) -> str:
    """'December 31' (the holiday line in the approved emails has no weekday)."""
    t = t - timedelta(hours=8)
    return f"{t:%B} {t.day}"


def abbr_day(t: datetime) -> str:
    """'Dec 31' (the price card on the approved preview page)."""
    t = t - timedelta(hours=8)
    return f"{t:%b} {t.day}"


def holiday_ends() -> datetime:
    return db.parse_iso(config.HOLIDAY_ENDS)


def holiday_on() -> bool:
    return bool(config.EMAIL_OFFER_CENTS) and db.now() < holiday_ends()


def email_offer(b) -> dict | None:
    """What a business we emailed pays: {"cents" off, "ends", "holiday"}; ends None = no end (emailed before the offer
    existed, their emails said $249 with no date). None = the full price. Read at checkout and on the preview page."""
    if not config.EMAIL_OFFER_CENTS or _col(b, "paid_at"):
        return None
    if _col(b, "source") == "social":  # the site in a message Nikko sends by hand: the same holiday price (his yes, 2026-12-16)
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": holiday_ends(), "holiday": True} if holiday_on() else None
    if not _col(b, "emails_sent"):
        return None
    ends = db.parse_iso(_col(b, "offer_ends_at"))
    if ends is None:
        if _col(b, "price_cents"):  # first emailed after the holiday: quoted the full price of its half of the price test
            return None
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": None, "holiday": False}
    if ends <= db.now():
        return None
    return {"cents": config.EMAIL_OFFER_CENTS, "ends": ends, "holiday": ends == holiday_ends()}


def _offer_for_email(b, first: bool) -> dict | None:
    """The offer an email about to go out states (and that send_emails stores, so checkout honours it). During the
    holiday everyone gets the one real date, Dec 31; a business already told a later date keeps it. After the holiday
    only what was already promised stands (no new rolling deadlines, ever)."""
    if not config.EMAIL_OFFER_CENTS:
        return None
    stored = db.parse_iso(_col(b, "offer_ends_at"))
    if not first and _col(b, "emails_sent") and stored is None and not _col(b, "price_cents"):  # emailed before the offer existed: $249, no end
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": None, "holiday": False}
    if holiday_on():
        hol = holiday_ends()
        ends = max(stored, hol) if stored else hol
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": ends, "holiday": ends == hol}
    if stored and stored > db.now():
        return {"cents": config.EMAIL_OFFER_CENTS, "ends": stored, "holiday": False}
    return None


def price_test_on() -> bool:
    return config.PRICE_TEST and db.now() >= db.parse_iso(config.PRICE_TEST_FROM)


def price_arm(b) -> str:
    """'high' or 'base': this business's half of the price test (by id, independent of the wording A/B)."""
    return "high" if (b["id"] // 2) % 2 == 1 else "base"


def website_price(b=None, assign: bool = False) -> int:
    """The full website price (cents) for this business: what its first email quoted (stored), else the normal price.
    assign=True (its first email is about to go out): while the price test runs, its half of the test."""
    v = _col(b, "price_cents") if b is not None else None
    if v:
        return int(v)
    if assign and b is not None and price_test_on():
        return config.PRICE_WEBSITE_HIGH if price_arm(b) == "high" else config.PRICE_WEBSITE
    return config.PRICE_WEBSITE


def _price_now(offer: dict | None, b=None) -> int:
    return (website_price(b) - (offer["cents"] if offer else 0)) // 100


def _and(bits: list[str]) -> str:
    return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1] if bits else ""


def preview_link(b) -> str:
    """Their preview's link in our emails. While the free server wakes up, the waiting page shows the picture of their
    new site (2026-12-15), so it carries the picture's key; the key can't open anything by itself."""
    link, key = config.link(f"/b/{b['token']}"), _col(b, "shot_key")
    return link.replace("/go/#", f"/go/?i={key}#", 1) if key and re.fullmatch(r"[a-z0-9]+", key) else link


def link_preview(path: str):
    """The business whose preview an emailed link opens, or None."""
    m = re.fullmatch(r"/b/([A-Za-z0-9_-]{16,64})", path or "")
    return get(m.group(1)) if m else None


def copy_outdated(b) -> bool:
    """The copy of their site on Cloudflare (emailshots.instant_html) shouldn't be what they look at: deleted, expired,
    bought, or changed at their request. The waiting page then goes straight to the real preview."""
    return is_expired(b) or bool(b["paid_at"] or _col(b, "preview_json"))


def record_link_open(path: str) -> None:
    """Someone opened the link in our email: the waiting page says so on its first ping. Counted apart from a visit,
    which needs the preview itself to load, so people who gave up waiting aren't invisible any more."""
    m = re.fullmatch(r"/b/([A-Za-z0-9_-]{16,64})", path or "")
    b = db.q1("SELECT * FROM businesses WHERE token=?", (m.group(1),)) if m else None
    if b and not robot_click(b):
        db.ex("UPDATE businesses SET link_opened_at=COALESCE(link_opened_at, ?) WHERE id=?", (db.iso(), b["id"]))


def _possessive(name: str) -> str:
    return name + ("'" if name.endswith("s") else "'s")


def subject_for(name: str, variant: str = "a") -> str:
    return f"I built {name} a website" if variant == "b" else f"{_possessive(name)} new website"


def short_first(b) -> bool:
    """The short plain first email (test from 2026-12-15): business id // 4 odd, so it's apart from the A/B (id % 2)
    and the price test (id // 2)."""
    if not config.PITCH_SHORT_TEST or (int(b["id"]) // 4) % 2 != 1:
        return False
    try:
        return db.now() >= db.parse_iso(config.PITCH_SHORT_FROM + "T00:00:00+00:00")
    except Exception:  # noqa: BLE001
        return False


def _short_pitch(b, d: dict, ctx: dict, link: str) -> tuple[str, list[tuple]]:
    """Wording approved by Nikko 2026-12-15. No picture, no price (the preview page and email 2 have both)."""
    name = d["name"]
    opener = ("I came across you on Google Maps and made you a new website, to show what it could look like on a phone."
              if ctx.get("site") else "Your Google listing has no website button, so I made you one.")
    return f"{name} website", [("p", f"Hi {name} team,"), ("p", opener),
                                ("link", "Here it is, hidden from search engines, nothing to sign up for:", link, ""),
                                ("p", "Want me to put it live for you?"), ("sig", [SIGN])]


def pitch_variant(b) -> str:
    """A/B test of the first email (2026-12-14): "b" = the plain-words version, for odd business ids."""
    return "b" if config.PITCH_AB and int(b["id"]) % 2 == 1 else "a"


def plain_terms(name: str, offer: dict | None, b=None) -> str:
    """Variant b: what the price buys, for owners who aren't technical (Nikko 2026-12-14: one year online, their
    own web address, a 1-page plan)."""
    dom = ", with your own .com (first year included, yours to keep)" if config.DOMAIN_INCLUDED else ""
    return (f"No catch, and with a new .com there's nothing technical for you to do. If you like it, it's ${_price_now(offer, b)} once and I put it "
            f"online for you for a full year{dom}, plus a 1-page plan for getting {name} seen more online. The link "
            "just opens the site: no login, nothing to download.")


def _praise(d: dict, b, full: bool) -> tuple[int, float] | None:
    """(reviews, rating) worth leading with: a real, good number from Google (full details only)."""
    n, r = d.get("reviews") or 0, d.get("rating")
    if full and r and n >= 10 and float(r) >= 4.0:
        return n, float(r)
    return None


def _built_with(d: dict, every_screen: bool = True) -> str:
    """The approved drafts: "...and one-tap calling on every screen" (has a site) / "...and one-tap calling" (none)."""
    bits = []
    if d.get("hours"):
        bits.append("your hours")
    if (d.get("reviews") or 0) >= 5 and d.get("rating"):
        bits.append("your Google rating")
    if d.get("phone"):
        bits.append("one-tap calling on every screen" if every_screen else "one-tap calling")
    return _and(bits)


def tip(b, d: dict, ctx: dict, full: bool = True) -> str | None:
    """One verified finding from our scan, given as help they keep whether or not they buy (email 2). Only from what
    the scan really saw; None when there's nothing true and useful to say (the line is left out)."""
    site = ctx.get("site")
    n, r = d.get("reviews") or 0, d.get("rating")
    if site:
        dom = (site.get("domain") or "your site").removeprefix("www.")
        fails = {c["key"]: c for c in sitecheck.trusted_fails(site)}
        if "reviews" in fails and full and r and n >= 10 and float(r) >= 4.0:
            return (f"I didn't see your {n:,} Google reviews on the homepage of {dom}. Even one line like "
                    f"\"{float(r):.1f} stars from {n:,} reviews\" next to your phone number helps people pick you.")
        if "call" in fails:
            return (f"I didn't find a tap-to-call link on {dom}. With one, people on a phone can call you with one tap. "
                    "Turning your number into a tap-to-call link is a quick fix in most site builders.")
        if "https" in fails:
            return (f"{dom} doesn't load over https, so browsers show a \"Not secure\" warning next to your address. "
                    "Many hosting companies include https for free.")
        m = re.search(r"says (\d{4})", (fails.get("fresh") or {}).get("finding", ""))
        if m:
            return (f"the footer on {dom} still says {m.group(1)}. Changing it to {db.now().year} takes a minute "
                    "and shows customers the site is looked after.")
        if "description" in fails:
            return (f"{dom} has no description set for Google, so Google picks the text under your name in search results by itself. Most site "
                    "builders have an SEO description box: one sentence about what you do and where gives Google a "
                    "good one to pick.")
    if not full:  # name-level details only: we can't vouch for the listing, so no listing tip
        return None
    if not d.get("hours"):
        return ("your Google listing has no opening hours, so Google can't show you as \"Open now\". Adding them in "
                "your Google Business Profile takes two minutes.")
    if not d.get("phone"):
        return "your Google listing has no phone number, so people can't tap to call you from Google Maps."
    photos = d.get("photos", PHOTO_TARGET)
    if photos < 5:
        return (f"your Google listing has {'no photos yet' if not photos else f'only {photos} photo' + ('s' if photos != 1 else '')}. "
                "Adding a few of your work, storefront or team is free and makes the listing look more active.")
    return None


def _ps(offer: dict | None) -> str:
    if offer and offer.get("holiday"):
        return f"P.S. It's on holiday pricing through {_short_day(offer['ends'])}, and there's no monthly fee: one payment keeps it online for a full year."
    return "P.S. There's no monthly fee: one payment keeps it online for a full year."


def _covers() -> str:
    bits = (["your web address", "setup"] if config.DOMAIN_INCLUDED else ["setup"]) + \
        (["one round of text changes"] if config.FREE_EDITS else [])
    return _and(bits)


def _price_line(offer: dict | None, variant: str = "a", b=None) -> str:
    full = website_price(b) // 100
    price = _price_now(offer, b)
    cover = (f"That covers {_covers()}, and I put it online for you for a full year, with no monthly fee."
             if variant == "b" else f"That covers {_covers()}, and it stays online for a full year, with no monthly fee.")
    if offer and offer.get("holiday"):
        return (f"Because it's already built, it's ${price} through {_short_day(offer['ends'])}, our holiday price "
                f"(${full} after), so it can be live before the new year. {cover}")
    if offer and offer.get("ends"):
        return f"Because it's already built, it's ${price} until {offer_day(offer['ends'])} (${full} after). {cover}"
    if offer:
        return f"Because it's already built, it's ${price}. {cover}"
    return f"Because it's already built, it's ${full}, one time. {cover}"


def _pitch(b, d: dict, ctx: dict, step: int, offer: dict | None = None, full: bool = True,
           shot: str | None = None, subject: str | None = None, variant: str = "a") -> tuple[str, list[tuple]]:
    """(subject, blocks) for email `step` (0 first, 1 day ~4, 2 last). Blocks: ("p", text), ("link", intro, url,
    after), ("img", src, alt), ("sig", lines). `shot` is the picture for this step (JPEG in email 1, GIF in email 2);
    without one the text reads on its own. `subject` = the first email's subject, so follow-ups stay in its thread."""
    link = preview_link(b)
    name = d["name"]
    theme = theme_for(d.get("type", ""), b["category"] or "", d.get("type_label") or "")["key"]
    if step == 0 and _col(b, "email_round") == 2:
        return _comeback_pitch(b, d, link)
    if step == 0 and short_first(b) and not scenes.in_test(b, d):  # both halves of the 3D test show the picture
        return _short_pitch(b, d, ctx, link)
    subject = subject or subject_for(name, variant)
    if step == 0:
        with_ = _built_with(d, every_screen=bool(ctx.get("site")))
        end = ":" if shot else "."
        praise = _praise(d, b, full)
        if ctx.get("site"):  # they have a website: something true and kind, never a grade
            people = _PEOPLE.get(theme, "customers")
            lead = (f"{praise[0]:,} Google reviews at {praise[1]:.1f} stars is a lot of happy {people}. "
                    f"I built {name} a new phone-first website" if praise else
                    f"{name} came up on Google Maps in {_city(b)}, so I built you a new phone-first website")
            opener = lead + (f", with {with_}" if with_ else "") + end
        else:  # no website on their Google listing
            fact = (f"You have {praise[0]:,} Google reviews at {praise[1]:.1f} stars, but no website on your listing"
                    if praise else f"{name} is on Google Maps, but there's no website on your listing")
            opener = (f"{fact}, so people who find you there have no website to open. So I built you one"
                      + (f", with {with_}" if with_ else "") + end)
        ask = ("Want something different, like a new headline or other colors? " if theme == "food" else
               "Want something different? ") + "Reply with 1 or 2 changes and I'll make them before you decide anything."
        blocks = [("p", f"Hi {name} team,"), ("p", opener)]
        if shot:
            blocks.append(("img", shot, f"Screenshot of the new website we built for {name}"))
        blocks += [("link", "See the whole site (hidden from search engines):", link, "")]
        if variant == "b":
            blocks.append(("p", plain_terms(name, offer, b)))
        blocks += [("p", ask),
                   ("sig", SIGN_LINES), ("p", _ps(offer))]
        return subject, blocks
    if step == 1:
        blocks = [("p", "Hi again,")]
        t = tip(b, d, ctx, full)
        if t:
            blocks.append(("p", f"One thing worth fixing whether or not you want the new site: {t}"))
        if shot:
            blocks += [("p", "Here's the top half of the new site, the way a customer scrolls it on a phone:"),
                       ("img", shot, f"The new {name} website scrolling on a phone")]
        blocks += [("p", _price_line(offer, variant, b)),
                   ("link", "Make it yours:", link, "Or reply with a change and I'll do that first."),
                   ("sig", [SIGN])]
        return f"Re: {subject}", blocks
    keep = f"If you want it, the holiday price holds until {_short_day(offer['ends'])}. " \
        if offer and offer.get("holiday") else ""
    blocks = [("p", "Hi,"),
              ("p", f"Should I keep {_possessive(name)} new site up for you, or take it down? I'll take it down "
                    f"{_take_down(b)} unless you'd like it."),
              ("link", "", link, ""),
              ("p", keep + ("If not, no reply needed. I may check back in a few months." if comeback_on() else
                            "If not, no reply needed. This is my last email about it.")), ("sig", [SIGN])]
    return f"Re: {subject}", blocks


def _compose(blocks: list, link: str | None = None) -> tuple[str, str]:
    """Blocks -> (html, text). Pictures are plain <img> tags linking to the preview (no attachment, no tracking);
    the text part reads the same without them."""
    html, text = [], []
    for blk in blocks:
        if isinstance(blk, str):  # old callers: a plain paragraph, or the bare link
            blk = ("link", "", blk, "") if blk == link else ("p", blk)
        kind = blk[0]
        if kind == "p":
            html.append(f"<p>{_h(blk[1])}</p>")
            text.append(blk[1])
        elif kind == "link":
            _, intro, url, after = blk
            shown = re.sub(r"/go/(\?i=[a-z0-9]+)?#/", "/", url.replace("https://", ""))
            parts = ([_h(intro)] if intro else []) + [f'<a href="{url}">{_h(shown)}</a>'] + ([_h(after)] if after else [])
            html.append("<p>" + "<br>".join(parts) + "</p>")
            text.append("\n".join(([intro] if intro else []) + [url] + ([after] if after else [])))
        elif kind == "img":
            _, src, alt = blk
            href = link or ""
            width = 280 if src.endswith(".gif") else 560
            img = (f'<img src="{src}" alt="{_h(alt)}" width="{width}" style="display:block;width:100%;'
                   f'max-width:{width}px;height:auto;border:0;border-radius:6px">')
            html.append(f'<p><a href="{href}">{img}</a></p>' if href else f"<p>{img}</p>")
        elif kind == "sig":
            lines = blk[1]
            html.append('<p style="margin-top:18px;line-height:1.45"><b>' + _h(lines[0]) + "</b>"
                        + "".join(f'<br><span style="color:#555">{_h(x)}</span>' for x in lines[1:]) + "</p>")
            text.append("\n".join(lines))
    return "".join(html), "\n\n".join(text)


def _ask_line(short: bool = False) -> list[str]:
    """2026-12-09 (Nikko): the offer page has a Q&A that answers price / what's included / changes / web address on
    the spot (assistant.sales_knowledge). Not in the 2026-12-11 pitch emails (one link, a reply is the ask)."""
    if not config.ASSISTANT_ENABLED or config.LOCAL_GATE == "consult":
        return []
    return (["Questions? That page answers them."] if short else
            ["Questions about the price, changes or your web address? Ask on that page and you get an answer "
             "right away."])


def _business_email(b, d: dict, ctx: dict, step: int | bool = 0, offer: dict | None = None, full: bool = True,
                    shot: str | None = None, subject: str | None = None) -> tuple[str, str, str]:
    """(subject, html, text) for email `step` of the sequence: 0 first email, 1 day ~4, 2 close-out day ~8."""
    subj, blocks = _pitch(b, d, ctx, int(step), offer, full, shot, subject, pitch_variant(b))
    html, text = _compose(blocks, preview_link(b))
    return subj, html, text


def _visitor_email(b, d: dict, ctx: dict, offer: dict | None = None, subject: str | None = None) -> tuple[str, str, str]:
    """The one email a business gets after opening its preview (2026-12-08, wording approved then). Before this, a
    visit stopped every email and nobody heard from us again. No calls: it says how the site goes live online."""
    link = preview_link(b)
    name, price = d["name"], _price_now(offer, b)
    ends = offer["ends"] if offer else None
    deal = f"${price} one time" + (f" through {offer_day(ends)}, ${price + offer['cents'] // 100} after" if ends else "")
    edit = " After launch you can change the text, services and hours yourself once, free." if config.FREE_EDITS else ""
    dom = ("Your web address is included: we buy a new .com for you or help you connect yours. A new .com takes a little longer than the site itself." if config.DOMAIN_INCLUDED else
           "Want a new web address too? Add it at checkout and we buy and connect it for you."
           if config.DOMAIN_SETUP_ENABLED else "It can go on your own web address too.")
    paras = [("p", f"Hi {name} team,"),
             ("p", f"Your new site is ready to go live, and it's all done online: tap \"Get my website\" ({deal}), "
                   f"check your details, and it's live in minutes on a reelkix.com address.{edit}"
                   + (" It stays online for a full year, and with a new .com you don't need to do anything technical."
                      if pitch_variant(b) == "b" else "")), ("link", "", link, ""),
             ("p", f"{dom} The preview comes down {_take_down(b)}. Anything you'd change on it?"),
             ("sig", [SIGN])]
    html, text = _compose(paras, link)
    return f"Re: {subject or subject_for(name)}", html, text


# ------------------------------------------------------------------ change requests (page box or a reply)
def change_hint(d: dict, b) -> str:
    theme = theme_for(d.get("type", ""), (b["category"] if b else "") or "", d.get("type_label") or "")["key"]
    return ("e.g. Change the headline, use our blue logo color" if theme == "food" else
            "e.g. Use our blue logo color, change the headline")


def add_change_request(b, source: str, text: str, from_email: str | None = None, msg_id: str | None = None) -> int:
    """A business asked for a change before buying (Nikko 2026-12-11: "1 or 2 changes right away"). Saved for the
    admin list, pushed to Nikko's phone; the email sequence stops (the next email is the "your change is in" note)."""
    rid = db.insert("change_requests", {"business_id": b["id"], "source": source, "message": text[:1500],
                                        "from_email": (from_email or "")[:200] or None, "msg_id": msg_id,
                                        "status": "new", "created_at": db.iso()})
    if from_email and not b["contact_email"]:  # a self-serve preview: now we know where to send "it's ready"
        db.update("businesses", b["id"], {"contact_email": from_email.strip().lower(), "contact_source": "change box"})
    name = b["category"] or "business"
    staff = config.link(f"/b/{b['token']}?staff=1")
    emailer.alert(f"Change request ({source}): {b['city']}", f"A business asked for a change on its preview:\n\n"
                  f"{text[:1500]}\n\nPreview: {staff}\nMake it: {config.admin_link('/admin/local/changes')}",
                  push=f"Change request from a {name} in {b['city']}", click=config.admin_link("/admin/local/changes"),
                  priority="high", tags="pencil2",
                  actions=[("Make the change", config.admin_link("/admin/local/changes")), ("See their preview", staff)])
    return rid


def save_preview_changes(b, fields: dict) -> None:
    """Admin made the change: headline, intro, about, services (list) or color, kept per business and used by the
    preview, its pictures (made again) and the paid site's setup form."""
    cur = json.loads(_col(b, "preview_json") or "{}")
    for k in ("tagline", "blurb", "about", "color"):
        v = (fields.get(k) or "").strip()
        if v:
            cur[k] = v
        else:
            cur.pop(k, None)
    svc = [x.strip() for x in (fields.get("services") or "").splitlines() if x.strip()][:12]
    if svc:
        cur["services"] = svc
    else:
        cur.pop("services", None)
    if cur.get("color") and not re.fullmatch(r"#[0-9a-fA-F]{6}", cur["color"]):
        cur.pop("color")
    db.update("businesses", b["id"], {"preview_json": json.dumps(cur) if cur else None, "shot_key": None,
                                      "shots_at": None, "updated_at": db.iso()})


def change_ready_text(b, d: dict) -> str:
    """The default "your change is in" note (Nikko edits it before it goes; from the research playbook)."""
    offer = _offer_for_email(b, False)
    link = preview_link(b)
    price = (f" If you'd like it live, it's ${_price_now(offer, b)} through {_short_day(offer['ends'])}, with your web "
             "address, setup and a full year online included, and no monthly fee." if offer and offer.get("holiday") else
             f" If you'd like it live, it's ${_price_now(offer, b)} one time, with your web address, setup and a full year "
             "online included, and no monthly fee.")
    return (f"Hi {d['name']} team,\n\nYour change is in: {link}\n\nYou can ask for one more tweak before "
            f"deciding.{price}\n\nNikko")


def send_change_ready(b, text: str, name: str) -> int:
    """Send the note (a reply in their thread, from the pitch mailbox) and mark their requests done."""
    sender = pitch_sender(b["contact_email"]) or (f"{config.PITCH_FROM_NAME} <{config.PITCH_RESEND_ADDR}>", None)
    from_addr, smtp = sender
    subj, mid = _thread(b)
    paras = [x.strip() for x in text.replace("\r", "").split("\n\n") if x.strip()]
    link = preview_link(b)
    blocks = []
    for x in paras:
        if link in x and x.strip() != link:
            before, _, after = x.partition(link)
            blocks.append(("link", before.strip(), link, after.strip()))
        else:
            blocks.append(("link", "", link, "") if x == link else ("p", x))
    html, body = _compose(blocks, link)
    eid = emailer.send("outreach_followup", b["contact_email"], f"Re: {subj or subject_for(name)}",
                       html, body, channel_id="place:" + b["place_id"], business=True, from_addr=from_addr, smtp=smtp,
                       reply_to=pitch_reply_to(smtp), in_reply_to=mid, msgid_domain=config.PITCH_MSGID_DOMAIN)
    db.update("emails", eid, {"business_id": b["id"]})
    db.ex("UPDATE change_requests SET status='done', done_at=? WHERE business_id=? AND status='new'", (db.iso(), b["id"]))
    db.ex("UPDATE businesses SET last_emailed_at=?, updated_at=? WHERE id=?", (db.iso(), db.iso(), b["id"]))
    return eid


# ------------------------------------------------------------------ who sends a pitch
def _zoho_sent_today() -> int:
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    r = db.q1("SELECT COUNT(*) n FROM emails WHERE via='zoho' AND created_at>=? AND status IN ('sent','pending')",
              (start,))
    return r["n"] if r else 0


def _resend_pitches_today() -> int:
    """Website emails sent through Resend today (pitch rows carry the business; Zoho rows say via='zoho')."""
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    r = db.q1("SELECT COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND (via IS NULL OR via<>'zoho') "
              "AND kind IN ('outreach','outreach_followup') AND created_at>=? AND status IN ('sent','pending')", (start,))
    return r["n"] if r else 0


def shares_left() -> tuple[int, int]:
    """What the (Zoho, Resend) mailboxes may still send for websites today. Without Zoho nothing is counted here."""
    if not config.ZOHO_APP_PASSWORD:
        return 0, 1
    z_cap, r_cap = pitch_caps()
    return max(z_cap - _zoho_sent_today(), 0), max(r_cap - _resend_pitches_today(), 0)


def pitch_sender(to: str | None = None, left: tuple[int, int] | None = None) -> tuple[str, dict | None] | None:
    """(From, smtp) for the next website pitch. With the Zoho app password set (2026-12-13): BOTH the Zoho mailbox
    (at most PITCH_ZOHO_DAILY a day; the other outreach engine uses it too) and Resend as Nikko (at most
    PITCH_RESEND_DAILY), taking turns by how much of each one's share is used. Without Zoho: Resend only.
    None = both shares for today are used up: no more pitches today.
    With `to` (2026-12-28): Google inboxes only from Resend, everybody else only from Zoho; None = the share this
    address needs is used up, it waits for tomorrow. left = shares_left(), when the caller already knows it."""
    resend = (f"{config.PITCH_FROM_NAME} <{config.PITCH_RESEND_ADDR}>", None)
    if not config.ZOHO_APP_PASSWORD:
        return resend
    zoho = (f"{config.PITCH_FROM_NAME} <{config.ZOHO_ADDR}>",
            {"host": config.ZOHO_SMTP_HOST, "port": 587, "user": config.ZOHO_ADDR,
             "password": config.ZOHO_APP_PASSWORD, "via": "zoho"})
    if to and config.PITCH_GOOGLE_VIA_RESEND:
        z_left, r_left = left or shares_left()
        if mailcheck.google(to):
            return resend if r_left > 0 else None
        return zoho if z_left > 0 else None
    z_used, r_used = _zoho_sent_today(), _resend_pitches_today()
    z_cap, r_cap = pitch_caps()
    z_left, r_left = z_cap - z_used, r_cap - r_used
    if z_left <= 0 and r_left <= 0:
        return None
    if r_left <= 0:
        return zoho
    if z_left <= 0:
        return resend
    # the one with the smaller share used goes next (Zoho on a tie), so the day's emails alternate
    return zoho if z_used / max(z_cap, 1) <= r_used / max(r_cap, 1) else resend


def pitch_reply_to(smtp: dict | None) -> str | None:
    """Where replies to a website pitch go. Emails sent through Resend used to answer to SUPPORT_EMAIL, which nothing
    reads, so a "no" there never stopped the follow-ups (2026-12-15). They now go to the Zoho mailbox replies.py reads."""
    return config.ZOHO_ADDR if config.ZOHO_APP_PASSWORD and not smtp else None


def _pitch_health(days: int = 7) -> tuple[int, int, int]:
    """(website emails sent, hard bounces, spam marks) over the last few days. Bounces and spam marks from both
    mailboxes land on do-not-contact (Resend: webhook + resend_events; Zoho: bounce mails read over IMAP)."""
    since = db.iso(db.now() - timedelta(days=days))
    sent = db.q1("SELECT COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND kind IN ('outreach','outreach_followup') "
                 "AND status='sent' AND created_at>=?", (since,))
    bad = db.q1("SELECT SUM(CASE WHEN lower(d.reason) LIKE '%spam%' THEN 0 ELSE 1 END) bounces, "
                "SUM(CASE WHEN lower(d.reason) LIKE '%spam%' THEN 1 ELSE 0 END) spam FROM dnc d "
                "WHERE d.created_at>=? AND d.email IS NOT NULL AND (lower(d.reason) LIKE '%bounce%' OR "
                "lower(d.reason) LIKE '%spam%' OR lower(d.reason) LIKE '%suppressed%') AND lower(d.email) IN "
                "(SELECT lower(contact_email) FROM businesses WHERE contact_email IS NOT NULL AND emails_sent>0)",
                (since,))
    return (sent["n"] if sent else 0), int((bad["bounces"] if bad else 0) or 0), int((bad["spam"] if bad else 0) or 0)


def website_sends_held() -> int:
    """Sends of today's shared OUTREACH_DAILY_SEND_LIMIT that creator and ad emails must leave for website emails
    (2026-12-14). Weekdays only, until OUTREACH_WEBSITE_HOLD_UNTIL (Eastern), only while website emails are
    waiting, and never more than today's website caps."""
    if not config.OUTREACH_WEBSITE_RESERVE or local_weekday(None) >= 5 \
            or local_hour(None) >= config.OUTREACH_WEBSITE_HOLD_UNTIL:
        return 0
    waiting = db.q1("SELECT COUNT(*) n FROM businesses WHERE stage IN ('approved','contacted') "
                    "AND contact_email IS NOT NULL AND hold_reason IS NULL AND replied_at IS NULL "
                    "AND (emails_sent=0 AND approved_at IS NOT NULL OR emails_sent BETWEEN 1 AND ?)",
                    (config.LOCAL_MAX_FOLLOWUPS,))
    if not waiting or not waiting["n"]:
        return 0
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    done = db.q1("SELECT COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND kind IN ('outreach','outreach_followup') "
                 "AND status IN ('sent','pending') AND created_at>=?", (start,))
    want = min(config.OUTREACH_WEBSITE_RESERVE, sum(pitch_caps()))
    return max(0, want - (done["n"] if done else 0))


def pitch_caps() -> tuple[int, int]:
    """Today's (Zoho, Resend) shares for website emails. From PITCH_RAMP_FROM each grows by PITCH_RAMP_STEP a week
    (first step on that day) up to PITCH_*_MAX; back to the base PITCH_*_DAILY while the last 7 days had a spam mark,
    or (with 20+ sends to judge by) more than PITCH_RAMP_MAX_BOUNCE hard bounces."""
    base = (config.PITCH_ZOHO_DAILY, config.PITCH_RESEND_DAILY)
    try:
        start = db.parse_iso(config.PITCH_RAMP_FROM + "T00:00:00+00:00")
    except Exception:  # noqa: BLE001
        return base
    if not config.PITCH_RAMP_STEP or db.now() < start:
        return base
    sent, bounces, spam = _pitch_health()
    if spam or (sent >= 20 and bounces / sent > config.PITCH_RAMP_MAX_BOUNCE):
        return base
    steps = ((db.now() - start).days // 7 + 1) * config.PITCH_RAMP_STEP
    return (max(base[0], min(base[0] + steps, config.PITCH_ZOHO_MAX)),
            max(base[1], min(base[1] + steps, config.PITCH_RESEND_MAX)))


def _thread(b) -> tuple[str | None, str | None]:
    """(subject, Message-ID) of the first email this business got, so follow-ups are real replies in that thread."""
    r = db.q1("SELECT subject, message_id FROM emails WHERE business_id=? AND status='sent' AND kind='outreach' "
              "ORDER BY id DESC LIMIT 1", (b["id"],))  # the newest: a second round is its own thread
    if not r:
        return None, None
    subj = re.sub(r"^(re:\s*)+", "", r["subject"] or "", flags=re.I) or None
    return subj, r["message_id"]


def shot_url(b, step: int) -> str | None:
    """The picture for this email, once it's live on reelkix.com/i/: a phone screenshot in email 1, the page
    scrolling (GIF) in email 2, none after that (emailshots.py makes them before the send pass)."""
    from . import emailshots
    key = _col(b, "shot_key")
    if not key or step > 1 or not config.EMAIL_SHOTS or key != emailshots._key(b):
        return None  # never a picture of an older version of their page
    return f"{config.BASE_URL}/i/{key}.{'jpg' if step == 0 else 'gif'}"


def _picture_first(b) -> bool:
    """In the 3D websites test the first email waits for its picture (the next picture pass makes it): otherwise the new design's half
    would more often go without one, as only its pictures are new."""
    from . import emailshots
    return bool(config.EMAIL_SHOTS and scenes.design(b) in ("scene", "flat") and emailshots._needs(b))


def top_rated(d: dict) -> bool:
    """4.7+ on Google with many reviews (2026-12-13). Stored as this yes/no only (like the audit score), never the
    rating itself."""
    return (d.get("rating") or 0) >= config.LOCAL_TOP_RATING and (d.get("reviews") or 0) >= config.LOCAL_TOP_MIN_REVIEWS


def rating_band(d: dict) -> str | None:
    """low (under 3.5), mid, or top (4.7+) on Google; None when unrated. Only this band is stored (2026-12-14), so the
    funnel report can show which ratings actually buy."""
    r = d.get("rating")
    if r is None:
        return None
    return "top" if r >= config.LOCAL_TOP_RATING else "mid" if r >= 3.5 else "low"


def fill_band(b, d: dict) -> None:
    """Record the rating band of a business built before bands existed, once full details are at hand."""
    if not _col(b, "rating_band") and rating_band(d):
        db.ex("UPDATE businesses SET rating_band=? WHERE id=?", (rating_band(d), b["id"]))


def big_ticket(category: str, type_label: str = "") -> bool:
    """Trades where one job is worth a lot (roofing, HVAC, plumbing, electrical, landscaping, remodeling, restaurants)."""
    text = f"{category} {type_label}".lower().replace("_", " ")
    return any(w in text for w in config.BIG_TICKET_WORDS)


def _top(b) -> bool:
    v = _col(b, "top_rated")
    if v is not None:
        return bool(v)
    try:  # built before 2026-12-13: the audit's own yes/no (4.3+ and 25+ reviews) is the nearest stored signal
        ok = {c["key"]: c["passed"] for c in json.loads(_col(b, "checks_json") or "[]")}
    except Exception:  # noqa: BLE001
        return False
    return bool(ok.get("rating") and ok.get("reviews"))


def queue_key(b) -> tuple[int, int]:
    """First-email order: highly rated businesses in big-ticket trades first, then either one, then the rest; inside
    each, no website first, then visibly broken sites, then modern ones (_tier). Stable sort keeps approved_at order."""
    big, top = big_ticket(b["category"] or ""), _top(b)
    return (0 if big and top else 1 if big or top else 2), _tier(b)


def _band(b) -> str:
    v = _col(b, "rating_band")
    return v or ("top" if _top(b) else "unknown")


def likely_to_click(b) -> int:
    """Send order inside a tier and rating band, 0 = first. 2026-12-22, counted over the 300 website businesses emailed
    so far: 6 of 142 with a company address opened their preview and 0 of 158 with Gmail and the like; restaurants 4 of
    28, every other trade together 2 of 272. Only the order changes: everybody still gets their email."""
    webmail = (_col(b, "contact_email") or "").lower().rsplit("@", 1)[-1] in mailcheck.WEBMAIL
    return int(webmail) + int("restaurant" not in (b["category"] or "").lower())


def queue_order(rows) -> list:
    """First-email order. From NEED_FIRST_FROM (Nikko 2026-12-14: "we are pitching at million dollar homes when they're
    on mobile homes that actually need help"): most in need first, no website, then a visibly broken one, then
    modern sites (_tier); inside each, the rating bands take turns (mid, low, top, then ones built before bands
    existed) so every day reaches all of them and the funnel report can show who buys; the ones most likely to
    open it first inside a band (likely_to_click), then big-ticket trades, approved_at order after that. Before that day: queue_key (top-rated big-ticket first)."""
    rows = list(rows)
    try:
        need_first = db.now() >= db.parse_iso(config.NEED_FIRST_FROM + "T00:00:00+00:00")
    except Exception:  # noqa: BLE001
        need_first = True
    if not need_first:
        return sorted(rows, key=queue_key)
    out = []
    for tier in (0, 1, 2):
        lanes = {k: [] for k in ("mid", "low", "top", "unknown")}
        for b in rows:
            if _tier(b) == tier:
                lanes[_band(b)].append(b)
        for k in lanes:
            lanes[k].sort(key=lambda b: (likely_to_click(b), 0 if big_ticket(b["category"] or "") else 1))  # stable: approved_at within
        while any(lanes.values()):
            for k in lanes:
                if lanes[k]:
                    out.append(lanes[k].pop(0))
    return out


def _tier(b) -> int:
    """Send order for first emails (research tiers): no website first, then sites with a visible gap (no https, not
    built for phones, an old year, no tap-to-call, old code), then modern working sites."""
    raw = _col(b, "site_json")
    if not raw:
        return 0
    try:
        site = json.loads(raw)
        if site.get("checks_v") == 2:                    # only the order of sending: good enough for that
            site["checks_v"] = sitecheck.CHECKS_V
        fails = {c["key"] for c in sitecheck.trusted_fails(site)}
    except Exception:  # noqa: BLE001
        return 2
    return 1 if fails & _GAP_KEYS else 2


LISTING_FRESH_DAYS = 1  # how long "your listing has no website" is taken from our scan without looking again (was 14)


def risky_address(b) -> bool:
    """A company address (not Gmail and the like) that we only saw next to their phone number on some other site: these
    bounce far more than the rest (config.HOLD_RISKY_ADDRESSES)."""
    return bool(config.HOLD_RISKY_ADDRESSES and (_col(b, "contact_source") or "").startswith("listed with their phone")
                and (b["contact_email"] or "").lower().rsplit("@", 1)[-1] not in mailcheck.WEBMAIL)


def mix(first: list, follow: list, n: int = 5, m: int = 3) -> list:
    """First emails and follow-ups taking turns, n to m (2026-12-16). With hundreds of first emails waiting, follow-ups
    that only came after all of them never went out."""
    a, b, out = list(first), list(follow), []
    while a and b:
        out += a[:n] + b[:m]
        a, b = a[n:], b[m:]
    return out + a + b


def _comeback_start() -> str:
    """The moment the new last-email line takes over: the start of the day after LOCAL_COMEBACK_FROM, so emails that
    went out earlier on that day (with "this is my last email") are never counted as sent under the new line."""
    return db.iso(db.parse_iso(config.LOCAL_COMEBACK_FROM[:10] + "T00:00:00+00:00") + timedelta(days=1))


def comeback_on() -> bool:
    """Off while LOCAL_COMEBACK_FROM is empty, and until its own sentences passed the fact check (lane "comeback")."""
    return bool(config.LOCAL_COMEBACK_FROM) and db.iso() >= _comeback_start() and not emailer.wording_hold("comeback")


def first_order(rows) -> list:
    """First emails in send order: new businesses by need (queue_order), with one that comes back for a second round
    after every 8 (all the way at the end they would never be reached: new ones keep coming)."""
    rows = [b for b in rows if not risky_address(b)]
    return mix(queue_order(b for b in rows if _col(b, "email_round") != 2), [b for b in rows if _col(b, "email_round") == 2], 8, 1)


def bring_back(limit: int = 10) -> dict:
    """Businesses that got our emails and never opened their preview go back in the queue once, after a long rest
    (LOCAL_COMEBACK_DAYS). Never: anyone who answered, opted out, opened it, bought, bounced, or was told "this is my
    last email" (two emails before 2026-12-06, three emails before LOCAL_COMEBACK_FROM)."""
    if not comeback_on():
        return {"back": 0}
    cutoff = db.iso(db.now() - timedelta(days=config.LOCAL_COMEBACK_DAYS))
    back = 0
    waiting = db.q1("SELECT COUNT(*) n FROM businesses WHERE stage='approved' AND email_round=2 AND emails_sent=0")["n"]
    limit = min(limit, 20 - waiting)  # only as many as go out well before their preview expires
    if limit <= 0:
        return {"back": 0}
    for b in db.q("SELECT * FROM businesses WHERE stage='expired' AND emails_sent>0 AND COALESCE(email_round,1)=1 "
                  "AND contact_email IS NOT NULL AND paid_at IS NULL AND first_visit_at IS NULL AND replied_at IS NULL "
                  "AND hold_reason IS NULL AND last_emailed_at<=? AND id NOT IN (SELECT business_id FROM change_requests) "
                  "ORDER BY RANDOM() LIMIT 40", (cutoff,)):  # a few a day, so unreadable websites never block the rest
        if back >= limit:
            break
        started = db.q1("SELECT MIN(created_at) t FROM emails WHERE business_id=? AND status='sent'", (b["id"],))["t"] or ""
        promised = (b["emails_sent"] >= 2 and started < config.LOCAL_SEQUENCE_V2_FROM) or \
                   (b["emails_sent"] > config.LOCAL_MAX_FOLLOWUPS and (b["last_emailed_at"] or "") < _comeback_start())
        if promised or emailer.is_dnc(b["contact_email"], "place:" + b["place_id"]):
            db.update("businesses", b["id"], {"email_round": 0})  # done for good
            continue
        if risky_address(b):  # its first email would wait: leave it resting
            continue
        site_json = b["site_json"]
        if site_json:  # what we say about their website must be true today
            old = json.loads(site_json)
            site = sitecheck.safe_analyze(old.get("final_url") or old.get("url") or "", b["city"] or "")
            if not site:
                continue  # can't read it now: looked at again tomorrow
            site_json = json.dumps(site)
        now = db.iso()
        db.update("businesses", b["id"], {
            "stage": "approved", "approved_at": now, "emails_sent": 0, "email_round": 2, "site_json": site_json,
            "expires_at": db.iso(db.now() + timedelta(days=config.MOCK_EXPIRY_DAYS)), "shot_key": None, "shots_at": None,
            # the price its emails stated stays: $299 after the offer's end day (no end day was ever stated: $249)
            "price_cents": b["price_cents"] or (config.PRICE_WEBSITE if b["offer_ends_at"] else None),
            "offer_ends_at": None, "copy_reviewed": 0, "updated_at": now})
        back += 1
    return {"back": back}


def _comeback_pitch(b, d: dict, link: str) -> tuple[str, list[tuple]]:
    """The one email that opens a second round. True as sent: the old preview was taken down, and this one is built
    from their details as they are now."""
    wrote = db.parse_iso(b["last_emailed_at"])
    when = f"{wrote:%B}" if wrote else "a while back"
    return f"{_possessive(d['name'])} website, updated", [
        ("p", f"Hi {d['name']} team,"),
        ("p", f"I wrote {'in ' if wrote else ''}{when} about a website I made for you, then took it down. I've updated it "
              "and put it back up:"),
        ("link", "", link, ""),
        ("p", "Want me to put it live for you? If not, just reply \"no\" and I won't write again."), ("sig", [SIGN])]


def server_answers() -> bool:
    """2026-12-26: when the free server hours of a month are used up, every link in our emails is dead until the 1st.
    A sleeping server needs up to a minute, so it is asked twice."""
    import requests
    for _ in range(2):
        try:
            if requests.get(config.ADMIN_URL + "/healthz", timeout=70).status_code == 200:
                return True
        except requests.RequestException:
            pass
    return False


def send_emails(weekdays_only: bool = False) -> dict:
    from .outreach import _sent_today
    res = {"sent": 0, "followups": 0, "blocked": 0, "held": 0}
    room = config.OUTREACH_DAILY_SEND_LIMIT - _sent_today()
    cutoff = db.iso(db.now() - timedelta(days=config.LOCAL_FOLLOWUP_DAYS))
    first = db.q("SELECT * FROM businesses WHERE stage IN ('approved','contacted') AND contact_email IS NOT NULL "
                 "AND approved_at IS NOT NULL AND emails_sent=0 AND hold_reason IS NULL ORDER BY approved_at")
    follow = db.q("SELECT * FROM businesses WHERE stage='contacted' AND emails_sent BETWEEN 1 AND ? AND last_emailed_at<=? "
                  "AND first_visit_at IS NULL AND hold_reason IS NULL AND replied_at IS NULL "
                  "AND COALESCE(email_round,1)<>2 "  # coming back is one email, no follow-ups
                  "AND id NOT IN (SELECT business_id FROM change_requests) "
                  # businesses first emailed before 2026-12-06 were promised one follow-up at most: keep that promise
                  "AND (emails_sent < 2 OR id IN (SELECT business_id FROM emails WHERE business_id IS NOT NULL "
                  "GROUP BY business_id HAVING MIN(created_at) >= ?))",
                  (config.LOCAL_MAX_FOLLOWUPS, cutoff, config.LOCAL_SEQUENCE_V2_FROM))
    # 2026-12-08: businesses that opened their preview get one "how it goes live" email (they used to get nothing)
    visitors = db.q("SELECT * FROM businesses WHERE stage IN ('visited','consult') AND contact_email IS NOT NULL "
                    "AND emails_sent>=1 AND visit_followup_at IS NULL AND paid_at IS NULL AND hold_reason IS NULL AND COALESCE(email_round,1)<>2 "
                    "AND replied_at IS NULL AND id NOT IN (SELECT business_id FROM change_requests) "
                    # the last email says "This is my last email about it": a visit after that one gets no note
                    "AND emails_sent<=? AND first_visit_at<=? ORDER BY first_visit_at",
                    (config.LOCAL_MAX_FOLLOWUPS, db.iso(db.now() - timedelta(hours=config.VISITOR_FOLLOWUP_HOURS)))) \
        if config.LOCAL_VISITOR_FOLLOWUP else []
    res["visitor"] = 0
    # Preview visitors' one note first (they opened their preview). 2026-12-14: first emails went before follow-ups, so
    # with a full queue nobody got a second email. 2026-12-16 (Nikko: give people who didn't click another try): they
    # take turns, at most LOCAL_FOLLOWUP_DAILY follow-ups a day, owners most in need first, longest wait first.
    risky = [b for b in first if risky_address(b)]
    if risky:
        res["risky_address"] = len(risky)
    first = first_order(first)  # most in need first, rating bands in turn
    follow = sorted(follow, key=lambda b: (_tier(b), b["last_emailed_at"]))
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    fu = db.q("SELECT COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND kind='outreach_followup' "
              "AND status IN ('sent','pending') AND created_at>=?", (start,))
    follow_left = config.LOCAL_FOLLOWUP_DAILY - (fu[0]["n"] if fu else 0)
    # small start for addresses from open data; 0 when too many bounced
    pool_left = leadpool.left_today() if any(_col(b, "contact_source") == leadpool.SOURCE for b in first) else 0
    queue = [(b, "visitor") for b in visitors] + mix([(b, "first") for b in first], [(b, "follow") for b in follow])
    left = shares_left()
    paused_at = 0  # emails out at the last pause: one pause between two emails, none for a business that gets skipped
    for b, kind in queue:
        is_follow = kind == "follow"
        if room <= 0:
            break
        if is_follow and follow_left - res["followups"] <= 0:
            continue
        if kind == "first" and _picture_first(b):
            res["waits_for_picture"] = res.get("waits_for_picture", 0) + 1
            continue
        pooled = kind == "first" and _col(b, "contact_source") == leadpool.SOURCE
        if pooled and pool_left <= 0:
            continue
        done = res["sent"] + res["followups"] + res["visitor"]
        if config.PITCH_MAX_PER_PASS and done >= config.PITCH_MAX_PER_PASS:
            break
        if not in_local_send_hours(b["city"]) or (weekdays_only and (local_weekday(b["city"]) >= 5 or day_off(b["city"]))):
            continue  # nationwide: wait for business hours in the business's own time zone
        if not any(left):  # both mailboxes' shares for today are used: the rest wait for tomorrow
            res["zoho_cap"] = True
            break
        sender = pitch_sender(b["contact_email"], left)
        if sender is None:  # the mailbox for this address is done for today (Google inboxes: Resend, the others: Zoho)
            res["waits_for_mailbox"] = res.get("waits_for_mailbox", 0) + 1
            continue
        if emailer.block_dead_domain(b["contact_email"]):  # would only bounce, and bounces hold the daily sends down
            if kind == "first":
                db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
            res["dead_domain"] = res.get("dead_domain", 0) + 1
            continue
        if kind == "first" and _col(b, "email_round") != 2 and db.q1(
                "SELECT 1 FROM emails WHERE lower(to_email)=lower(?) AND kind IN ('outreach','outreach_followup') AND "
                "status='sent' AND business_id IS NOT NULL AND business_id<>?", (b["contact_email"], b["id"])):
            # this address already had our emails, about an earlier preview (deleted since) or their other location
            db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
            res["emailed_before"] = res.get("emailed_before", 0) + 1
            continue
        if done and config.PITCH_PAUSE_S[1] > 0:  # spaced out: bursts of cold email hurt delivery
            if done > paused_at:  # 2026-12-29: 47 skipped listings each cost a pause and a pass ran into its 60 minutes
                time.sleep(random.uniform(*config.PITCH_PAUSE_S))
                paused_at = done
            now_b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))  # may have visited, opted out or been emailed meanwhile
            if not now_b or now_b["stage"] != b["stage"] or now_b["emails_sent"] != b["emails_sent"]:
                continue
            if (now_b["paid_at"] or now_b["visit_followup_at"]) if kind == "visitor" else now_b["first_visit_at"]:
                continue
        if emailer.is_dnc(b["contact_email"], "place:" + b["place_id"]) or is_expired(b):
            res["blocked"] += 1
            continue
        built = db.parse_iso(_col(b, "created_at"))
        scanned_today = bool(built) and built >= db.now() - timedelta(days=LISTING_FRESH_DAYS)
        d, full = _email_details(b, must_look=kind == "first" and not _col(b, "site_json") and not scanned_today)
        if not d:
            continue
        if d.get("status", "OPERATIONAL") != "OPERATIONAL":  # closed since the scan: never pitch it
            db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
            res["blocked"] += 1
            continue
        if kind == "first" and not _col(b, "site_json"):  # this email says "no website on your listing"
            if full and d.get("website"):  # they have added one since the scan
                db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
                res["has_website_now"] = res.get("has_website_now", 0) + 1
                continue
            if not full and not scanned_today:
                res["listing_too_old"] = res.get("listing_too_old", 0) + 1  # waits for a full look at the listing
                continue
        if full and d.get("rating") is not None:
            if kind == "first" and d["rating"] < config.LOCAL_MIN_RATING:  # built before the 2.5-star floor
                db.ex("UPDATE businesses SET stage='skipped', updated_at=? WHERE id=?", (db.iso(), b["id"]))
                res["blocked"] += 1
                continue
            fill_band(b, d)  # built before bands: fill it in from today's details
        if not b["copy_reviewed"] or sitecheck.bad_email(b["contact_email"]):
            # lite details: only the address check (the wording passed on full details when it was built)
            problems = copy_problems(b, d) if full or sitecheck.bad_email(b["contact_email"]) else []
            if problems:  # wording isn't right for this business: hold for a human, never send
                hold(b, problems)
                res["held"] += 1
                continue
        if config.CHECK_SERVER and not res.get("server_ok"):
            res["server_ok"] = server_answers()
            if not res["server_ok"]:
                break
        from_addr, smtp = sender
        offer = _offer_for_email(b, kind == "first")  # the holiday price and its real end day, as this email states it
        quote = None
        # no offer in it: the full price is stored (a price test: its half's), so the page and checkout never fall back to the old "$249, no end"
        if kind == "first" and not _col(b, "price_cents") and (price_test_on() or not offer) and _col(b, "email_round") != 2:
            quote = website_price(b, assign=True)
            b = dict(b, price_cents=quote)
        half = scenes.at_send(b, d) if kind == "first" else None  # 3D websites test (off: always None)
        if half == "other":  # today's page and no picture now (it may show the other design); email 2 gets a new one
            b = dict(b, shot_key=None, shots_at=None)
            db.update("businesses", b["id"], {"shot_key": None, "shots_at": None})
        if half:
            b = dict(b, design=half)
        thread_subject, thread_id = (None, None) if kind == "first" else _thread(b)
        if kind == "visitor":
            subject, html, text = _visitor_email(b, d, preview_context(b, d), offer, thread_subject)
        else:
            step = b["emails_sent"] if is_follow else 0
            ctx = preview_context(b, d)
            if step == 1:                                # the one with a tip about their website
                ctx["site"] = site_today(ctx["site"], b["city"])
            subject, html, text = _business_email(b, d, ctx, step, offer, full,
                                                  shot_url(b, step), thread_subject)
        mail_kind = "outreach" if kind == "first" else "outreach_followup"  # visitor note = a follow-up (DNC, unsubscribe, cap)
        ends = offer["ends"] if offer else None
        mark = "UPDATE businesses SET emails_sent=emails_sent+1, last_emailed_at=?" + \
               (", visit_followup_at=?" if kind == "visitor" else "") + (", offer_ends_at=?" if ends else "") + \
               (", price_cents=?" if quote else "") + (", design=?" if half else "") + " WHERE id=?"
        args = tuple([db.iso()] + ([db.iso()] if kind == "visitor" else []) + ([db.iso(ends)] if ends else [])
                     + ([quote] if quote else []) + ([half] if half else []) + [b["id"]])
        try:
            eid = emailer.send(mail_kind, b["contact_email"], subject, html, text,
                               channel_id="place:" + b["place_id"], business=True, from_addr=from_addr, smtp=smtp,
                               reply_to=pitch_reply_to(smtp), in_reply_to=thread_id, msgid_domain=config.PITCH_MSGID_DOMAIN)
        except emailer.AlreadySent:   # it already went out once: record it, never send it again
            db.ex(mark, args)
            res["duplicate_blocked"] = res.get("duplicate_blocked", 0) + 1
            continue
        except emailer.SendBlocked:
            res["blocked"] += 1
            continue
        db.update("emails", eid, {"business_id": b["id"]})
        db.ex(mark, args)
        left = shares_left()
        if kind == "visitor":
            res["visitor"] += 1
        else:
            # the last email names the take-down day: keep that day (an email no longer pushes it back)
            _mark_contacted(b, "email", extend=not (is_follow and b["emails_sent"] >= config.LOCAL_MAX_FOLLOWUPS))
            res["followups" if is_follow else "sent"] += 1
            pool_left -= pooled
        room -= 1
    return res


def _utc_offset(city: str | None) -> int:
    """Hours from UTC where the business is (standard-time offset from its state; US Eastern if unknown)."""
    from .seenplan import STATE_NAMES
    from .us_cities import STATE_UTC
    state = (city or "").strip().split(" ")[-1].upper()
    if state not in STATE_UTC:  # stored as "Springfield Missouri" until 2026-12-16
        low = " " + (city or "").strip().lower()
        state = next((k for k, v in sorted(STATE_NAMES.items(), key=lambda x: -len(x[1])) if low.endswith(" " + v.lower())), state)
    off = STATE_UTC.get(state, -5)
    if 3 <= db.now().month <= 10:  # rough daylight saving (Mar-Oct); AZ and HI don't change
        off += 0 if state in ("AZ", "HI") else 1
    return off


def local_hour(city: str | None) -> int:
    return (db.now().hour + _utc_offset(city)) % 24


def local_weekday(city: str | None) -> int:
    """Monday = 0 ... Sunday = 6, where the business is."""
    return (db.now() + timedelta(hours=_utc_offset(city))).weekday()


def day_off(city: str | None) -> bool:
    """A holiday where the business is: no first email and no follow-up in any lane."""
    return (db.now() + timedelta(hours=_utc_offset(city))).strftime("%Y-%m-%d") in config.NO_PITCH_DAYS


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
    why = emailer.wording_hold(*emailer.COLD_LANES["website"])
    if why:
        return {"emails": f"waiting for the fact check: {why}"}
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
    db.ex("UPDATE lead_pool SET phone=NULL WHERE phone IS NOT NULL AND status<>'new' AND business_id NOT IN "
          "(SELECT id FROM businesses WHERE stage NOT IN ('expired','optout'))")
    cutoff = db.iso(db.now() - timedelta(days=30))
    # An emailed business that could come back (bring_back) is kept until then, then deleted like the rest. Without the
    # row a later scan would "find" it again and send it a first email as if we had never written (2026-12-16).
    rested = db.iso(db.now() - timedelta(days=config.LOCAL_COMEBACK_DAYS + 30))
    cur = db.conn().execute("DELETE FROM businesses WHERE stage='expired' AND updated_at<? "
                            "AND (emails_sent=0 OR last_emailed_at IS NULL OR last_emailed_at<?)", (cutoff, rested))
    # preview searches keep the visitor's IP address for the daily limit only (2026-12-15: they were kept for good)
    if config.OLD_DATA_CLEANUP:
        db.conn().execute("DELETE FROM lookups WHERE created_at<?", (cutoff,))
    db.conn().commit()
    if config.OLD_DATA_CLEANUP:
        _empty_previews()  # opted out with the link in an email (outreach.unsubscribe), or before 2026-12-15
    return {"deleted": cur.rowcount}


RATING_MAX_AGE_DAYS = 7  # a paid site shows Google's rating only while we read it this recently


def refresh_site_ratings(limit: int = 10) -> dict:
    """Paid sites show the Google rating and review count: read again once a day (one details call per site, oldest
    first), so the page never shows the day they bought it all year. When Google can't be read for a week, the site goes
    without the numbers until it can."""
    rows = db.q("SELECT s.id, s.content_json, b.place_id, s.live_at FROM sites s JOIN businesses b ON b.id=s.business_id "
                "WHERE s.status='live' AND s.content_json IS NOT NULL")
    sites = sorted(((json.loads(r["content_json"]), r) for r in rows), key=lambda x: x[0].get("rating_at") or "")
    limit = max(limit, len(sites) // (RATING_MAX_AGE_DAYS - 2) + 1)
    today, out = db.now(), {"read": 0, "changed": 0, "hidden": 0}
    for c, r in sites:
        read_at = db.parse_iso(c.get("rating_at") or r["live_at"])
        if c.get("rating_at") and read_at and today - read_at < timedelta(hours=20):
            continue
        d = None
        if out["read"] < limit and details_left() > config.DETAILS_VISIT_RESERVE:
            out["read"] += 1
            d = live_details(r)
        was = (c.get("rating"), c.get("reviews") or 0)
        if d:
            c.update({"rating": d.get("rating"), "reviews": d.get("reviews") or 0, "rating_at": db.iso()})
        elif was != (None, 0) and read_at and today - read_at > timedelta(days=RATING_MAX_AGE_DAYS):
            c.update({"rating": None, "reviews": 0})
            out["hidden"] += 1
        else:
            continue
        changed = was != (c["rating"], c["reviews"])
        out["changed"] += changed
        # published_at empty = sitepub.publish_pending puts the new page up on its next pass
        db.ex("UPDATE sites SET content_json=?" + (", published_at=NULL" if changed else "") + " WHERE id=? AND content_json=?",
              (json.dumps(c), r["id"], r["content_json"]))  # an owner's edit made meanwhile wins
    return out


# ------------------------------------------------------------------ self-serve preview
class LookupLimited(Exception):
    pass


def _lookups_since(hours: int, ip: str | None = None) -> int:
    since = db.iso(db.now() - timedelta(hours=hours))
    if ip:
        return db.q1("SELECT COUNT(*) n FROM lookups WHERE created_at>=? AND ip=?", (since, ip))["n"]
    return db.q1("SELECT COUNT(*) n FROM lookups WHERE created_at>=? AND (ip IS NULL OR ip<>'social')", (since,))["n"]  # /admin/messages has its own limit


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


# ------------------------------------------------------------------ 1-page "getting seen" plan (2026-12-14)
# Nikko: not a month of chores, an overall read of THEIR business: what exposure helps their kind of business and how
# to go about it. Fixed advice per trade + their own Google facts (fetched live, never stored). No invented numbers.
_SEEN = {
    "trades": ("Many people who need this kind of work search Google Maps, look at the top few and call. Word of "
               "mouth still matters, but now it happens online too.",
               [("Google Maps is where people compare", "Your profile, photos and reviews are what they see there. Keep them complete and fresh."),
                ("Neighbors recommend by name", "A free Nextdoor business page and local Facebook groups are where people ask 'who do you use?'. Be there so they can tag you."),
                ("Proof of work beats slogans", "Photos of finished jobs, before and after, show your quality faster than any words.")]),
    "food": ("Many people pick where to eat on their phone, from photos and the menu.",
             [("Photos sell the food", "Add clear, bright photos of your best dishes to Google Maps."),
              ("The menu has to be one tap away", "Put your menu on your website and on Google, with prices if you can."),
              ("Short videos travel", "A 10-second clip of food being made costs nothing to post on Instagram or TikTok.")]),
    "beauty": ("Many clients look at your work first, then your reviews and how easy it is to book.",
               [("Your work is your portfolio", "Photograph every great result. Many clients browse Instagram before they book."),
                ("Make booking easy", "Put your booking or call link on Google, your website and your Instagram bio."),
                ("Reviews build trust", "Ask every client for a Google review and reply to each one.")]),
    "barber": ("Many people pick a barber by the cuts they see and how easy it is to get in.",
               [("Show the cuts", "Post fresh cuts on Instagram and Google Maps every week."),
                ("Make it easy to get in", "Walk-in times or a booking link on Google, your website and your Instagram bio."),
                ("Regulars bring regulars", "Ask your regulars for a Google review. A short line from a real client goes a long way.")]),
    "auto": ("Many people are nervous about car repairs, so they look for a shop they can trust before they call.",
             [("Trust is the decision", "Reviews about honest prices and good communication help people choose you. Reply to every one."),
              ("Say what you fix", "List your main services clearly on Google and your website so searches match you."),
              ("Be easy to reach", "Correct hours and a tap-to-call number, so a stranded driver can reach you fast.")]),
    "carwash": ("Many customers look for a car wash on the way somewhere, so your spot on Google Maps, your hours and your prices matter.",
                [("Be on the map with the right hours", "Correct hours (holidays too) so Google shows you as open."),
                 ("Show the shine", "Before and after photos of cars on Google Maps and Instagram."),
                 ("Reward regulars", "Mention any membership or loyalty deal on your website and Google profile.")]),
    "health": ("Many patients compare a few practices on Google before they call, looking for reviews and clear information.",
               [("Reviews build confidence", "Ask every patient for a Google review and reply to each one, kindly."),
                ("Answer the first questions", "Services, new patient steps and hours on your website and Google profile."),
                ("Look current", "Recent photos of the office and team make you feel familiar before the first visit.")]),
    "default": ("Many people find a local business on Google Maps, then check the website and reviews before they call.",
                [("Google Maps first", "A complete Google Business Profile with photos and hours is your front door."),
                 ("Reviews build trust", "Ask every customer for a Google review and reply to each one."),
                 ("Be easy to reach", "Your website and phone number one tap away, everywhere you're listed.")]),
}
_SEEN_FIX = {  # failed check -> (priority, how to go about it)
    "Website": ("Put your new website everywhere", "Add the link as the Website on your Google Business Profile, Facebook and Instagram."),
    "Opening hours": ("Add your hours to Google", "So Google can show you as 'Open now'. Holiday hours too."),
    "Phone number": ("Add your phone number to Google", "So people on a phone can tap to call you."),
    "Photos": (f"Get to {PHOTO_TARGET}+ photos", "Storefront, inside, your work and your team. Add a few new ones every month."),
    "Reviews": (f"Grow to {REVIEW_TARGET}+ reviews", "Ask every customer: a QR code at the counter and a line on receipts."),
    "Rating": ("Lift your rating", "Reply to every review, good and bad, and fix what complaints point to."),
    "AI assistants": ("Get named by AI assistants", "They lean on your website, reviews and listings: keep your name, address and phone the same everywhere."),
}
_SEEN_HABITS = ["Once a month: post a Google update (an offer, a new service or a photo of recent work).",
                "Every review: reply within a few days, short and specific.",
                "Every quarter: check your hours, phone and photos on Google are still right."]


def seen_plan(theme: str, insights_list: list[dict], b=None, d: dict | None = None, site: dict | None = None) -> dict:
    """The 1-page plan: where they stand (their own checks), what exposure helps their kind of business, and their
    top 3 priorities in order (their failed checks first, then the trade's own channels)."""
    why, channels = _SEEN.get(theme) or _SEEN["default"]
    stand = [{"ok": i["passed"], "label": i["label"], "text": re.split(r"(?<=[.!?])\s", i["finding"], 1)[0]}
             for i in insights_list][:6]
    prio = [_SEEN_FIX[i["label"]] for i in insights_list if not i["passed"] and i["label"] in _SEEN_FIX]
    prio += [c for c in channels if c not in prio]
    plan = {"why": why, "channels": channels, "stand": stand, "priorities": prio[:3], "habits": _SEEN_HABITS,
            "noticed": [], "where": ""}
    if b is not None or d:  # 2026-12-14: written for them: reviews, hours, old site, socials, their area (seenplan.py)
        from . import seenplan
        plan = seenplan.build(theme, insights_list, b, d, site, plan)
    return plan


# ------------------------------------------------------------------ 30-day plan (paid website buyers)
_PLAN_STEPS = {
    # check key -> (week, task) used when that check failed; fixed text, no AI-written numbers
    "website": (1, "Add your new website as the 'Website' on your Google Business Profile (Edit profile > Contact)."),
    "hours": (1, "Fill in your regular hours and any holiday hours on your Google Business Profile."),
    "phone": (1, "Add your main phone number to your Google Business Profile so mobile searchers can tap to call."),
    "photos": (2, f"Upload at least {PHOTO_TARGET} clear photos: storefront, inside, your work and your team."),
    "rating": (3, "Reply to every review from the last 6 months, good and bad. Short, polite and specific."),
    "reviews": (3, f"Ask every customer this week for a Google review (counter QR code + a line on receipts). Goal: {REVIEW_TARGET}+ reviews."),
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
