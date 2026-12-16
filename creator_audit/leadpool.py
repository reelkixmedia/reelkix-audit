"""Owners with no website, from open data (2026-12-15).

Why: Google's category searches find ~35 businesses with no website a day, but a public email for only ~5 of them, so
the no-website emails ran out and the 40 sends a day went to businesses that already have a site. Overture Maps (open
data: CDLA-Permissive-2.0 and Apache-2.0, mostly the business details Meta shares) lists phone, email and website for US
businesses; scripts/fill_lead_pool.py (workflow lead-pool.yml) picks open ones in our trades with a Gmail address and no
website and puts a sample in the table lead_pool.

lookups() then finds each one on Google by name and town (one search each, inside the same daily search budget). Only a
listing with the SAME phone number, open, and with no website button is kept, so the email's "no website" line is true.
The name and email are wiped from lead_pool as soon as a row is used (the phone stays while there is a preview); unused rows go after POOL_KEEP_DAYS.

Nobody knows yet how many of these addresses are dead, so first emails to them start small and stop by themselves
(daily_cap). Never print a name, phone or address: the logs are public.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

from . import config, db, emailer, places, sitecheck

log = logging.getLogger("leadpool")
SOURCE = "open business directory (Overture Maps)"  # businesses.contact_source: also how the report counts them

# Overture's category -> the trade words our scans use (copywriter picks the design from Google's own type first)
TRADES = {
    "nail_salon": "nail salon", "barber": "barber shop", "hair_salon": "hair salon", "automotive_repair": "auto repair",
    "bakery": "bakery", "plumbing": "plumber", "electrician": "electrician", "roofing": "roofing contractor",
    "painting": "painter", "key_and_locksmith": "locksmith", "landscaping": "landscaping",
    "home_cleaning": "cleaning service", "hvac_service": "hvac contractor", "car_wash": "car wash",
    "food_truck_stand": "food truck", "pest_control_service": "pest control",
    "garage_door_service": "garage door repair", "tree_service": "tree service",
    "fence_and_gate_sales_service": "fence contractor", "masonry_concrete": "concrete contractor",
    "pool_cleaning": "pool service", "mover": "moving company", "appliance_repair_service": "appliance repair",
    "handyman": "handyman", "carpet_cleaning": "carpet cleaning", "restaurant": "restaurant",
    "mexican_restaurant": "restaurant", "barbecue_restaurant": "restaurant", "pizza_restaurant": "restaurant",
    "seafood_restaurant": "restaurant", "taco_restaurant": "restaurant", "caribbean_restaurant": "restaurant"}


def digits(phone: str | None) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def add(rows: list[dict]) -> int:
    """New rows only: never one we already hold or used, never an address we emailed or must not email."""
    n = 0
    for r in rows:
        email = (r.get("email") or "").strip().lower()
        if not (r.get("ref") and r.get("name") and len(digits(r.get("phone"))) == 10 and r.get("trade") in TRADES.values()
                and re.fullmatch(r"[a-z0-9._%+-]+@gmail\.com", email)) or sitecheck.bad_email(email):
            continue
        if db.q1("SELECT 1 FROM lead_pool WHERE ref=?", (r["ref"],)) or emailer.is_dnc(email) or _known(email):
            continue
        db.insert("lead_pool", {"ref": r["ref"], "name": r["name"][:80], "phone": digits(r["phone"]), "email": email,
                                "category": r["trade"], "city": r["city"][:60], "status": "new", "created_at": db.iso()})
        n += 1
    return n


def _known(email: str) -> bool:
    return bool(db.q1("SELECT 1 FROM businesses WHERE lower(contact_email)=?", (email,))
                or db.q1("SELECT 1 FROM emails WHERE lower(to_email)=?", (email,)))


def drop_old() -> None:
    db.ex("DELETE FROM lead_pool WHERE status='new' AND created_at<?",
          (db.iso(db.now() - timedelta(days=config.POOL_KEEP_DAYS)),))


def _used(row, status: str, place_id: str | None = None) -> None:
    """A row that became a preview keeps its phone (open data) for the Call button, until the preview goes
    (local.expire_and_purge); everything else is wiped."""
    b = db.q1("SELECT id FROM businesses WHERE place_id=?", (place_id,)) if place_id else None
    db.ex("UPDATE lead_pool SET status=?, name=NULL, phone=?, email=NULL, business_id=?, used_at=? WHERE id=?",
          (status, row["phone"] if b else None, b["id"] if b else None, db.iso(), row["id"]))


def _judge(row, results: list[dict]) -> tuple[str, dict | None]:
    """(what happened, the Google listing when it's one to keep)"""
    from . import local
    d = next((x for x in results if digits(x.get("phone")) == row["phone"]), None)
    if not d:
        return "not_on_google", None
    if d["status"] != "OPERATIONAL":
        return "closed", None
    if d["website"]:
        social = re.search(r"//(?:[\w-]+\.)*(?:facebook|fb|instagram)\.com(?:/|$)", d["website"].lower())
        return ("social_page_only" if social else "has_website"), None
    if (d.get("reviews") or 0) < config.LOCAL_MIN_REVIEWS:
        return "few_reviews", None
    if d.get("rating") is not None and d["rating"] < config.LOCAL_MIN_RATING:
        return "low_rating", None
    if local._is_dnc_place(d["place_id"]) or emailer.is_dnc(row["email"]) or _known(row["email"]):
        return "known", None
    old = db.q1("SELECT * FROM businesses WHERE place_id=?", (d["place_id"],))
    if old and not (old["kind"] == "no_website" and not old["contact_email"] and (old["stage"] == "built" or (
                        old["stage"] == "skipped" and (old["contact_source"] or "").startswith("no public email")))
                    and not old["emails_sent"] and not old["first_visit_at"] and old["source"] != "social"):
        return "known", None
    if old:  # scanned before, no website, and no email could be found for them until now
        return "email_found_for_old", d
    return "kept", d


def refresh(d: dict, found: dict) -> None:
    """An old no-website preview that never had an address: checked again today from Google, then it joins the queue."""
    from . import local
    b = db.q1("SELECT * FROM businesses WHERE place_id=?", (d["place_id"],))
    now = db.now()
    score, checks = local.run_checks(d, None)
    db.update("businesses", b["id"], {
        "stage": "built", "score": score, "checks_json": json.dumps(checks), "rating_band": local.rating_band(d),
        "top_rated": int(local.top_rated(d)), "hold_reason": None, "created_at": db.iso(now), "updated_at": db.iso(now),
        "expires_at": db.iso(now + timedelta(days=config.MOCK_EXPIRY_DAYS))})
    local._save_found(b["id"], found)
    b = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    problems = local.copy_problems(b, d)
    if problems:
        local.hold(b, problems)


def lookups(budget: int) -> dict:
    """Look up to `budget` waiting rows up on Google (one search each) and build a preview for each one that fits."""
    from . import local
    pc = places.client()
    stats: dict = {}
    if not pc or budget <= 0 or not daily_cap():
        return stats
    # trades take turns: the sample holds about the same number of each, in random order
    for row in db.q("SELECT * FROM lead_pool WHERE status='new' ORDER BY id LIMIT ?", (budget,)):
        try:
            results = pc.text_search(f"{row['name']} {row['city']}", 5)
        except places.PlacesError as e:
            log.error("places search failed: %s", type(e).__name__)  # no message: it could hold the search
            break
        what, d = _judge(row, results)
        if d:
            pa = d.get("postal") or {}
            city = f"{pa['city']} {pa['state']}" if pa.get("city") and pa.get("state") else row["city"]
            found = {"email": row["email"], "source": SOURCE, "facebook": None, "instagram": None, "method": "web"}
            if what == "kept":
                local.build_business(d, row["category"], city, found=found)
            else:
                refresh(d, found)
        db.insert("local_scan_log", {"category": row["category"], "city": row["city"], "query": "pool", "found": len(results),
                                     "no_website": int(what in ("kept", "email_found_for_old", "known", "few_reviews", "low_rating")),
                                     "kept": int(bool(d)), "created_at": db.iso()})
        _used(row, what, d["place_id"] if d else None)
        stats[what] = stats.get(what, 0) + 1
    log.info("lead pool lookups: %s", stats)
    return stats


def health() -> tuple[int, int]:
    """(businesses from this source emailed so far, how many of those addresses bounced)"""
    r = db.q1("SELECT COUNT(*) n, SUM(CASE WHEN lower(contact_email) IN (SELECT lower(email) FROM dnc WHERE email IS NOT "
              "NULL AND (lower(reason) LIKE '%bounce%' OR lower(reason) LIKE '%suppressed%')) THEN 1 ELSE 0 END) bad "
              "FROM businesses WHERE contact_source=? AND emails_sent>0", (SOURCE,))
    return int(r["n"] or 0), int(r["bad"] or 0)


def daily_cap() -> int:
    """First emails a day to this source: POOL_PILOT_DAILY until POOL_PILOT_SIZE were emailed, then POOL_DAILY; 0 once
    3 or more bounced and that is over POOL_MAX_BOUNCE (Resend pauses accounts that stay above 4%)."""
    sent, bad = health()
    if bad >= 3 and bad / sent > config.POOL_MAX_BOUNCE:
        return 0
    return config.POOL_PILOT_DAILY if sent < config.POOL_PILOT_SIZE else config.POOL_DAILY


def left_today() -> int:
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    r = db.q1("SELECT COUNT(*) n FROM emails e JOIN businesses b ON b.id=e.business_id WHERE e.kind='outreach' "
              "AND e.status IN ('sent','pending') AND e.created_at>=? AND b.contact_source=?", (start, SOURCE))
    return daily_cap() - r["n"]
