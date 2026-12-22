"""Outreach: daily scanner -> teaser audits -> contact review -> automatic sending.

Contact emails are NEVER pulled from YouTube (no API harvesting, no About-page scraping).
They come from a person or a lead source, each with a recorded source, via the admin
review queue or a lead CSV import. Everything after that is automatic: first email,
one follow-up, open/click tracking, unsubscribe -> do-not-contact, funnel logging.
"""
from __future__ import annotations

import csv
import html as htmllib
import io
import logging
import re
import statistics
import time
from datetime import timedelta
from urllib.parse import urlparse

from . import config, db, emailer, narrative, youtube

log = logging.getLogger("outreach")

QUERY_VARIANTS = ["{n}", "{n} tips", "{n} for beginners", "{n} vlog", "{n} challenge", "{n} routine",
                  "{n} review", "{n} tutorial", "{n} ideas", "{n} mistakes"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def _searches_today() -> int:
    start = db.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.q1("SELECT COUNT(*) n FROM search_log WHERE created_at>=?", (db.iso(start),))["n"]


def _new_prospect(ch: dict, niche: str, recent: float | None, earlier: float | None, last_upload) -> int:
    now = db.now()
    pid = db.insert("prospects", {
        "channel_id": ch["id"], "channel_title": ch["title"], "niche": niche, "subscribers": ch["subscribers"],
        "last_upload_at": last_upload, "recent_median": recent, "earlier_median": earlier, "stage": "scanned",
        "teaser_token": db.token(), "teaser_expires_at": db.iso(now + timedelta(days=config.TEASER_EXPIRY_DAYS)),
        "api_data_fetched_at": db.iso(now), "created_at": db.iso(now), "updated_at": db.iso(now)})
    jid = db.insert("jobs", {"kind": "teaser", "tier": "teaser", "teaser_id": pid, "channel_id": ch["id"],
                             "channel_title": ch["title"], "status": "queued", "created_at": db.iso()})
    db.update("prospects", pid, {"teaser_job_id": jid})
    return pid


def evaluate_channel(yt: youtube.YouTube, ch: dict) -> tuple[bool, dict]:
    """Starting filters (all adjustable in config): active in last N days, subscriber range,
    recent median views falling against the channel's own earlier median."""
    subs = ch.get("subscribers")
    if subs is None or not (config.OUTREACH_MIN_SUBS <= subs <= config.OUTREACH_MAX_SUBS):
        return False, {"reason": "subs"}
    vids = yt.videos(yt.upload_ids(ch["uploads_playlist"], limit=30))
    vids.sort(key=lambda v: v["published"], reverse=True)
    if len(vids) < 12:
        return False, {"reason": "few_videos"}
    last = db.parse_iso(vids[0]["published"])
    if (db.now() - last).days > config.OUTREACH_ACTIVE_DAYS:
        return False, {"reason": "inactive"}
    recent = statistics.median(v["views_public"] for v in vids[:10])
    earlier = statistics.median(v["views_public"] for v in vids[10:20])
    info = {"recent": recent, "earlier": earlier, "last_upload": vids[0]["published"]}
    if earlier <= 0 or recent >= config.OUTREACH_DECLINE_RATIO * earlier:
        return False, {"reason": "not_declining", **info}
    return True, info


def daily_scan(max_searches: int | None = None) -> dict:
    if not config.CREATOR_LANE_ON and max_searches is None:  # on hold; a scan started by hand still runs
        return {"skipped": "creator audits on hold"}
    yt = youtube.client()
    if not yt:
        log.warning("scanner skipped: YOUTUBE_API_KEY not set")
        return {"skipped": "no api key"}
    budget = min(max_searches or config.OUTREACH_SEARCHES_PER_DAY, config.OUTREACH_SEARCHES_PER_DAY) - _searches_today()
    stats = {"searches": 0, "channels_seen": 0, "kept": 0}
    niches = config.OUTREACH_NICHES
    if budget <= 0 or not niches:
        return stats
    per_niche = max(1, budget // len(niches))
    for niche in niches:
        done = db.q1("SELECT COUNT(*) n FROM search_log WHERE niche=?", (niche,))["n"]
        for i in range(per_niche):
            if stats["searches"] >= budget:
                break
            q =QUERY_VARIANTS[(done + i) % len(QUERY_VARIANTS)].format(n=niche)
            try:
                ids = yt.search_active_channels(q, config.OUTREACH_ACTIVE_DAYS, config.OUTREACH_RESULTS_PER_SEARCH)
            except youtube.YouTubeError as e:
                log.error("search failed: %s", e)
                return stats
            db.insert("search_log", {"niche": niche, "query": q, "results": len(ids), "created_at": db.iso()})
            stats["searches"] += 1
            known = {r["channel_id"] for r in db.q(
                f"SELECT channel_id FROM prospects WHERE channel_id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
            fresh = [c for c in ids if c not in known and not emailer.is_dnc(None, c)]
            for ch in yt.channels(fresh):
                stats["channels_seen"] += 1
                ok, info = evaluate_channel(yt, ch)
                if ok:
                    pid = _new_prospect(ch, niche, info["recent"], info["earlier"], info["last_upload"])
                    stats["kept"] += 1
                    if _save_creator_contact(pid, find_creator_email(ch["id"], ch.get("description", ""))):
                        stats["emails_found"] = stats.get("emails_found", 0) + 1
    stats["quota_units"] = yt.units_used
    log.info("scan done: %s", stats)
    return stats


def add_channel(channel_ref: str, niche: str = "manual") -> int:
    """Add one channel by URL/ID (e.g. from a lead source) and queue its teaser."""
    yt = youtube.client()
    if not yt:
        raise RuntimeError("YOUTUBE_API_KEY is not set")
    cid = yt.resolve_channel(channel_ref)
    row = db.q1("SELECT id FROM prospects WHERE channel_id=?", (cid,))
    if row:
        return row["id"]
    ch = yt.channels([cid])[0]
    return _new_prospect(ch, niche, None, None, None)


# ------------------------------------------------------------------ contacts
def set_contact(pid: int, email: str, source: str, approve: bool = False) -> None:
    email = email.strip()
    if not EMAIL_RE.match(email):
        raise ValueError("That doesn't look like an email address")
    if not source.strip():
        raise ValueError("Record where the email was published (their website, link-in-bio page, lead source)")
    if emailer.is_dnc(email):
        raise ValueError("That email is on the do-not-contact list")
    p = db.q1("SELECT * FROM prospects WHERE id=?", (pid,))
    stage = p["stage"]
    if stage in ("scanned", "teaser_built", "contact_found", "skipped"):
        stage = "approved" if approve else "contact_found"
    db.update("prospects", pid, {"contact_email": email, "contact_source": source.strip(), "stage": stage,
                                 "approved_at": db.iso() if approve else None, "updated_at": db.iso()})


def approve(pid: int) -> None:
    db.ex("UPDATE prospects SET stage='approved', approved_at=?, updated_at=? WHERE id=? AND contact_email IS NOT NULL "
          "AND stage IN ('contact_found','teaser_built')", (db.iso(), db.iso(), pid))


def skip(pid: int) -> None:
    db.ex("UPDATE prospects SET stage='skipped', updated_at=? WHERE id=? AND stage NOT IN ('emailed','opened','clicked','paid')",
          (db.iso(), pid))


def import_leads(raw: bytes, default_source: str) -> dict:
    """CSV columns: channel (URL or ID), email, source (optional). Each row's email must be one
    the creator published themselves; the source column records where."""
    text = raw.decode("utf-8-sig", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    res = {"added": 0, "updated": 0, "errors": []}
    for i, r in enumerate(rows, 2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        ch = r.get("channel") or r.get("channel_url") or r.get("channel_id")
        email = r.get("email", "")
        source = r.get("source") or default_source
        if not ch or not email:
            res["errors"].append(f"row {i}: needs channel and email")
            continue
        try:
            existed = bool(db.q1("SELECT 1 FROM prospects WHERE channel_id=?", (ch,)))
            pid = add_channel(ch, r.get("niche") or "import")
            set_contact(pid, email, source, approve=config.OUTREACH_AUTO_APPROVE_IMPORTS)
            res["updated" if existed else "added"] += 1
        except Exception as e:  # noqa: BLE001
            res["errors"].append(f"row {i}: {e}")
    return res


# ------------------------------------------------------------------ automatic creator contact (2026-12-05)
# Creators publish a business email on purpose ("business inquiries: ...") in their channel description, or on their
# own website linked there. We only use those two public places: never guessed addresses, never YouTube's hidden
# "view email address" button (it needs a sign-in and a CAPTCHA), never social sites that forbid automated reading.
_NOT_A_SITE = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com", "twitter.com", "x.com", "facebook.com",
               "fb.com", "twitch.tv", "patreon.com", "amazon.", "amzn.", "bit.ly", "goo.gl", "discord.", "spotify.com",
               "apple.com", "snapchat.com", "threads.net", "linkedin.com", "pinterest.", "reddit.com", "kick.com",
               "paypal.", "venmo.", "cash.app", "ko-fi.com", "buymeacoffee.com", "etsy.com", "ebay.", "geni.us",
               "tinyurl.com", "rebrand.ly", "shopify.com", "gofundme.com", "streamlabs.com", "onlyfans.com")
_BUSINESS_WORDS = re.compile(r"business|inquir|enquir|contact", re.I)
_OTHER_WORDS = re.compile(r"collab|booking|sponsor|partnership|email|e-mail|reach", re.I)


def find_creator_email(channel_id: str, description: str) -> dict:
    """{'email', 'source', 'method'} from what the creator published; email None if nothing usable."""
    from . import contactfind
    text = description or ""
    found = contactfind.emails_in_html(htmllib.escape(text))
    if found:
        # prefer the address written next to "business inquiries", "contact", "sponsorships"...
        def near_business(e):
            i = text.lower().find(e.split("@")[0].lower())
            before = text[max(0, i - 60):i] if i >= 0 else ""
            return 0 if _BUSINESS_WORDS.search(before) else 1 if _OTHER_WORDS.search(before) else 2
        email = sorted(found, key=near_business)[0]
        return {"email": email, "method": "description",
                "source": f"published in their YouTube channel description (youtube.com/channel/{channel_id})"}
    for url in re.findall(r"https?://[^\s)\]>\"']+", text):
        host = (urlparse(url).hostname or "").lower()
        if not host or any(b in host for b in _NOT_A_SITE):
            continue
        s = contactfind.site_emails(url.rstrip(".,;"), max_pages=6)
        if s["email"]:
            return {"email": s["email"], "method": "site", "source": s["source"]}
        break  # only their first own website: link lists further down are usually sponsors
    return {"email": None, "method": "none", "source": None}


def _save_creator_contact(pid: int, found: dict) -> bool:
    db.update("prospects", pid, {"contact_checked": found["method"], "updated_at": db.iso()})
    if not found["email"]:
        return False
    try:
        set_contact(pid, found["email"], found["source"], approve=config.CREATOR_AUTO_APPROVE)
        return True
    except ValueError:  # do-not-contact list or not a usable address
        return False


def creator_contact_backfill(limit: int | None = None) -> dict:
    """Audits built before contact finding existed: read each channel's description (1 YouTube unit per 50
    channels) and their own website, and approve any business email they published."""
    if not config.CREATOR_LANE_ON and limit is None:
        return {"skipped": "creator audits on hold"}
    yt = youtube.client()
    if not yt:
        return {"skipped": "no api key"}
    fresh = db.iso(db.now() - timedelta(days=config.OUTREACH_MAX_TEASER_AGE_DAYS))
    rows = db.q("SELECT id, channel_id FROM prospects WHERE contact_email IS NULL AND contact_checked IS NULL "
                "AND stage IN ('scanned','teaser_built') AND api_data_fetched_at>=? ORDER BY api_data_fetched_at DESC "
                "LIMIT ?", (fresh, limit or config.CREATOR_BACKFILL_PER_PASS))
    stats = {"checked": 0, "found": 0, "from_description": 0, "from_site": 0}
    if not rows:
        return stats
    t0 = time.monotonic()
    by_id = {r["channel_id"]: r["id"] for r in rows}
    try:
        chans = yt.channels(list(by_id))
    except youtube.YouTubeError as e:
        log.warning("creator contact backfill: YouTube unavailable (%s)", type(e).__name__)
        return stats
    for ch in chans:
        if time.monotonic() - t0 > config.CREATOR_BACKFILL_SECONDS:
            break
        found = find_creator_email(ch["id"], ch.get("description", ""))
        stats["checked"] += 1
        if _save_creator_contact(by_id[ch["id"]], found):
            stats["found"] += 1
            stats["from_description" if found["method"] == "description" else "from_site"] += 1
    gone = set(by_id) - {c["id"] for c in chans}  # deleted or hidden channels
    for cid in gone:
        db.update("prospects", by_id[cid], {"contact_checked": "gone", "updated_at": db.iso()})
    stats["quota_units"] = yt.units_used
    log.info("creator contact backfill: %s", stats)
    return stats

# ------------------------------------------------------------------ sending
def _teaser_bits(p) -> dict | None:
    if not p["teaser_job_id"]:
        return None
    job = db.q1("SELECT status FROM jobs WHERE id=?", (p["teaser_job_id"],))
    a = db.q1("SELECT * FROM audit_log WHERE job_id=? ORDER BY id DESC LIMIT 1", (p["teaser_job_id"],))
    if not job or job["status"] != "done" or not a or not a["narrative_json"]:
        return None
    import json
    nar = json.loads(a["narrative_json"])
    shaky = bool(a["metrics_json"]) and narrative.shaky_cadence(json.loads(a["metrics_json"]))
    if shaky or nar.get("v") != narrative.WORDING:  # written before the fact check: the same numbers in today's wording
        if not a["metrics_json"]:
            return None
        nar = narrative.current_teaser({"metrics": json.loads(a["metrics_json"]), "narrative": nar,
                                        "subscores": json.loads(a["subscores_json"]), "score": int(a["score"])})["narrative"]
    prob = nar["problems"][0] if nar.get("problems") else None
    return {"score": int(a["score"]), "problem": prob, "read_at": a["created_at"], "shaky": shaky}


def page_ends(p):
    """When the free page really goes: its own end date, or the day its YouTube numbers are wiped, whichever is first."""
    read = db.parse_iso(p["api_data_fetched_at"])
    days = [db.parse_iso(p["teaser_expires_at"]), read and read + timedelta(days=config.API_DATA_RETENTION_DAYS)]
    return min((d for d in days if d), default=None)


FRESH_LOOK_DAYS = 2  # the first email quotes numbers from the channel: look again when ours are older than this


def _still_true(yt, p) -> bool:
    """Has the channel uploaded since we read it? Then "your last upload was X days ago" and the medians are wrong:
    a new report is made first. 2 YouTube units (daily quota: 10,000)."""
    read = db.parse_iso(p["api_data_fetched_at"])
    if not yt or not read or read >= db.now() - timedelta(days=FRESH_LOOK_DAYS):
        return True
    try:
        ch = yt.channels([p["channel_id"]])
        new = yt.videos(yt.upload_ids(ch[0]["uploads_playlist"], limit=5)) if ch else []
    except youtube.YouTubeError as e:
        log.warning("fresh look skipped: %s", e)
        return False                                     # can't check it: not today
    newest = max((v["published"] for v in new), default=None)
    seen = db.parse_iso(p["last_upload_at"]) or read
    return bool(newest) and db.parse_iso(newest) <= seen


def _rebuild(p) -> None:
    """Queue a new free report from today's numbers; the email waits until it is done."""
    jid = db.insert("jobs", {"kind": "teaser", "tier": "teaser", "teaser_id": p["id"], "channel_id": p["channel_id"],
                             "channel_title": p["channel_title"], "status": "queued", "created_at": db.iso()})
    db.update("prospects", p["id"], {"teaser_job_id": jid, "last_upload_at": None, "api_data_fetched_at": db.iso(),
                                     "updated_at": db.iso()})


def _outreach_email(p, bits: dict, followup: bool | int) -> tuple[str, str, str]:
    """Creator pitch, per reports/Cold email reply tactics.md: name in a short subject, open with a fact from THEIR
    channel (never "I..."), under ~60 words, one link, one question, signed by a person. Three emails over ~8 days."""
    link = config.link(f"/t/{p['teaser_token']}")
    title = p["channel_title"]
    prob = bits["problem"]
    step = int(followup)
    fact = re.split(r"(?<=[.!?])\s", (prob.get("evidence") or "").strip())[0]
    subject = f"Idea for {title}"
    if step == 0:
        read = db.parse_iso(bits.get("read_at"))
        if config.CORRECTED_WORDING and read and read < db.now() - timedelta(days=1):  # the numbers are a few days old: say from when
            fact = fact.removesuffix(".") + f" (as of {read:%B} {read.day})."
        paras = [f"Hi {title},", fact,
                 "I put together a short free report from your channel's public stats, with the one fix I'd start "
                 "with. It's only on this link, hidden from search engines:", link, "Worth a look?", f"Nikko, {config.BRAND}"]
    elif step == 1:
        paras = ["Hi again,", f"The fix I'd start with for {title}: {prob['fix']}", "It's written out on your free page (the full audit is a paid extra):" if config.CORRECTED_WORDING
                 else "The rest is in your report:", link, "Nikko"]
    else:
        # send_due may just have moved the end date, so it is read again; US Eastern day
        exp = page_ends(db.q1("SELECT teaser_expires_at, api_data_fetched_at FROM prospects WHERE id=?", (p["id"],)) or p)
        day = exp and exp - timedelta(hours=5)
        when = f"on {day:%A, %B} {day.day}" if day else "soon"
        paras = ["Hi,", f"Your {title} report comes down {when}. Want it before then?", link,
                 "This is my last email about it.", "Nikko"]
    if step:
        subject = "Re: " + subject
    from markupsafe import escape
    html = "".join(f"<p><a href='{link}'>{link}</a></p>" if x == link else f"<p>{escape(x)}</p>" for x in paras)
    return subject, html.replace("'", '"'), "\n\n".join(paras)


def _sent_today() -> int:
    start = db.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.q1("SELECT COUNT(*) n FROM emails WHERE kind IN ('outreach','outreach_followup') AND status='sent' "
                 "AND created_at>=?", (db.iso(start),))["n"]


def send_due(ignore_hours: bool = False) -> dict:
    if not config.CREATOR_LANE_ON:
        return {"skipped": "creator audits on hold"}
    from .local import day_off, local_hour
    h = local_hour(None)  # US Eastern (the scheduler runs on UTC machines)
    if not ignore_hours and not (config.OUTREACH_SEND_HOURS[0] <= h < config.OUTREACH_SEND_HOURS[1]):
        return {"skipped": "outside send hours"}
    if not ignore_hours and day_off(None):
        return {"skipped": "holiday"}
    why = emailer.wording_hold(*emailer.COLD_LANES["creator"])
    if why:
        return {"waiting_fact_check": why}
    from .local import website_sends_held
    room = config.OUTREACH_DAILY_SEND_LIMIT - _sent_today() - website_sends_held()  # website emails' share first
    start = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
    creators = db.q1("SELECT COUNT(*) n FROM emails WHERE prospect_id IS NOT NULL AND kind IN ('outreach','outreach_followup') "
                     "AND status IN ('sent','pending') AND created_at>=?", (start,))
    room = min(room, config.OUTREACH_CREATOR_DAILY - (creators["n"] if creators else 0))  # the fewest emails (2026-12-14)
    res = {"sent": 0, "followups": 0, "blocked": 0, "waiting_on_teaser": 0}
    if room <= 0:
        return res
    cutoff = db.iso(db.now() - timedelta(days=config.OUTREACH_FOLLOWUP_DAYS))
    fresh = db.iso(db.now() - timedelta(days=config.OUTREACH_MAX_TEASER_AGE_DAYS))
    first = db.q("SELECT * FROM prospects WHERE stage='approved' AND contact_email IS NOT NULL AND emails_sent=0 "
                 "AND api_data_fetched_at>=? ORDER BY api_data_fetched_at", (fresh,))  # oldest first: they go stale first
    follow = db.q("SELECT * FROM prospects WHERE stage IN ('emailed','opened') AND emails_sent BETWEEN 1 AND ? "
                  "AND last_emailed_at<=? AND clicked_at IS NULL AND paid_at IS NULL AND replied_at IS NULL "
                  # creators first emailed before 2026-12-06 were promised one follow-up at most: keep that promise
                  "AND (emails_sent < 2 OR id IN (SELECT prospect_id FROM emails WHERE prospect_id IS NOT NULL "
                  "GROUP BY prospect_id HAVING MIN(created_at) >= ?)) ORDER BY last_emailed_at",
                  (config.OUTREACH_MAX_FOLLOWUPS, cutoff, config.LOCAL_SEQUENCE_V2_FROM))
    for p, is_follow in [(p, False) for p in first] + [(p, True) for p in follow]:
        if room <= 0:
            break
        if emailer.is_dnc(p["contact_email"], p["channel_id"]):  # checked before every send
            db.update("prospects", p["id"], {"stage": "unsubscribed", "updated_at": db.iso()})
            res["blocked"] += 1
            continue
        exp = db.parse_iso(p["teaser_expires_at"])
        if exp and exp < db.now() + timedelta(days=3):
            db.update("prospects", p["id"], {"teaser_expires_at": db.iso(db.now() + timedelta(days=config.TEASER_EXPIRY_DAYS))})
        bits = _teaser_bits(p)
        if bits and bits["shaky"] and not is_follow:  # old upload numbers of a young channel: a new report first. Later
            # emails use what the page they already have shows: the same report without those numbers (current_teaser)
            _rebuild(p)
            res["waiting_on_teaser"] += 1
            continue
        if not bits or not bits["problem"]:
            res["waiting_on_teaser"] += 1
            continue
        if bits["problem"].get("key", "").startswith("opportunity_"):  # nothing real found: no email about it
            res["nothing_to_say"] = res.get("nothing_to_say", 0) + 1
            continue
        read = db.parse_iso(p["api_data_fetched_at"])
        if is_follow and (not read or read < db.now() - timedelta(days=config.API_DATA_RETENTION_DAYS - 2)):
            res["report_gone"] = res.get("report_gone", 0) + 1      # its numbers are about to be wiped: no link to it
            continue
        if not is_follow and not _still_true(youtube.client(), p):
            _rebuild(p)
            res["waiting_on_teaser"] += 1
            continue
        subject, html, text = _outreach_email(p, bits, p["emails_sent"] if is_follow else 0)
        try:
            emailer.send("outreach_followup" if is_follow else "outreach", p["contact_email"], subject, html, text,
                         prospect_id=p["id"], channel_id=p["channel_id"], track=False)
        except emailer.AlreadySent:   # it already went out once: record it, never send it again
            db.ex("UPDATE prospects SET emails_sent=emails_sent+1, last_emailed_at=?, updated_at=?, "
                  "stage=CASE WHEN stage='approved' THEN 'emailed' ELSE stage END WHERE id=?",
                  (db.iso(), db.iso(), p["id"]))
            res["duplicate_blocked"] = res.get("duplicate_blocked", 0) + 1
            continue
        except emailer.SendBlocked:
            res["blocked"] += 1
            continue
        except Exception as e:  # noqa: BLE001
            log.error("send to prospect %s failed: %s", p["id"], type(e).__name__)  # no message: it can contain the address (public logs)
            continue
        db.ex("UPDATE prospects SET emails_sent=emails_sent+1, last_emailed_at=?, updated_at=?, "
              "stage=CASE WHEN stage='approved' THEN 'emailed' ELSE stage END WHERE id=?",
              (db.iso(), db.iso(), p["id"]))
        res["followups" if is_follow else "sent"] += 1
        room -= 1
    return res


# ------------------------------------------------------------------ events
STAGE_ORDER = ["scanned", "teaser_built", "contact_found", "approved", "emailed", "opened", "clicked", "paid"]


def advance(pid: int | None, stage: str, ts_field: str | None = None) -> None:
    if not pid:
        return
    p = db.q1("SELECT stage FROM prospects WHERE id=?", (pid,))
    if not p:
        return
    fields = {"updated_at": db.iso()}
    if ts_field:
        db.ex(f"UPDATE prospects SET {ts_field}=COALESCE({ts_field}, ?) WHERE id=?", (db.iso(), pid))
    if p["stage"] in STAGE_ORDER and STAGE_ORDER.index(stage) > STAGE_ORDER.index(p["stage"]):
        fields["stage"] = stage
    db.update("prospects", pid, fields)


def unsubscribe(email_token: str, reason: str = "unsubscribe link") -> str | None:
    e = db.q1("SELECT * FROM emails WHERE token=?", (email_token,))
    if not e:
        return None
    channel_id = None
    if e["prospect_id"]:
        p = db.q1("SELECT channel_id FROM prospects WHERE id=?", (e["prospect_id"],))
        channel_id = p["channel_id"] if p else None
        db.update("prospects", e["prospect_id"], {"stage": "unsubscribed", "updated_at": db.iso()})
    if "business_id" in e.keys() and e["business_id"]:
        b = db.q1("SELECT place_id FROM businesses WHERE id=?", (e["business_id"],))
        channel_id = "place:" + b["place_id"] if b else None
        db.update("businesses", e["business_id"], {"stage": "optout", "updated_at": db.iso()})
    db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
          (e["to_email"].lower(), channel_id, reason, db.iso()))
    from . import clips
    clips.on_unsubscribe(e, reason)
    return e["to_email"]


def funnel() -> list[dict]:
    rows = db.q("SELECT niche, "
                "COUNT(*) scanned, "
                "SUM(teaser_job_id IS NOT NULL AND stage!='scanned') teaser_built, "
                "SUM(contact_email IS NOT NULL) contact_found, "
                "SUM(emails_sent>0) emailed, SUM(opened_at IS NOT NULL) opened, "
                "SUM(clicked_at IS NOT NULL) clicked, SUM(paid_at IS NOT NULL) paid, "
                "SUM(stage='unsubscribed') unsubscribed "
                "FROM prospects GROUP BY niche ORDER BY scanned DESC")
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ data retention
def purge_stale_api_data() -> dict:
    """YouTube Developer Policies limit how long API data may be stored without refresh.
    Unengaged prospects are deleted outright; engaged ones keep only our own outreach log."""
    cutoff = db.iso(db.now() - timedelta(days=config.API_DATA_RETENTION_DAYS))
    stale = db.q("SELECT * FROM prospects WHERE api_data_fetched_at<?", (cutoff,))
    deleted = scrubbed = 0
    for p in stale:
        if p["stage"] in ("scanned", "teaser_built", "contact_found", "skipped") or (p["stage"] == "approved"
                                                                                   and not p["emails_sent"]):
            if p["teaser_job_id"]:
                db.ex("DELETE FROM audit_log WHERE job_id=?", (p["teaser_job_id"],))
                db.ex("DELETE FROM video_jobs WHERE job_id=?", (p["teaser_job_id"],))
                db.ex("DELETE FROM jobs WHERE id=?", (p["teaser_job_id"],))
            db.ex("DELETE FROM prospects WHERE id=?", (p["id"],))
            deleted += 1
        else:
            if p["teaser_job_id"]:
                db.ex("UPDATE audit_log SET metrics_json=NULL WHERE job_id=?", (p["teaser_job_id"],))
            db.update("prospects", p["id"], {"subscribers": None, "recent_median": None, "earlier_median": None,
                                             "last_upload_at": None, "api_data_fetched_at": None})
            scrubbed += 1
    return {"deleted": deleted, "scrubbed": scrubbed}
