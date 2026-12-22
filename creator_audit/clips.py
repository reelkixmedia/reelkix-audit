"""Podcast clip outreach.

Flow (one row per show in clip_leads):
  new            -> lead uploaded by the PC lead finder (public RSS owner email + YouTube channel)
  sampling       -> the PC worker claimed it: downloads the latest episode, picks moments, cuts 3 clips,
                    publishes a private sample page, then posts the result back
  samples_ready  -> waiting for Nikko: watch the clips, edit the email, Approve or Skip
  approved       -> sent automatically on weekdays in business hours (CLIP_SEND_TZ), daily cap
  emailed        -> follow-ups on CLIP_FOLLOWUP_DAYS unless they reply or unsubscribe
  replied | won | lost | skipped | unsubscribed | bounced -> closed (no more email; bounced = Resend said the
                 address bounced or was marked as spam, resend_events.py)

The PC worker talks to /api/clips/* with the X-Worker-Key header (VIDEO_WORKER_KEY).
"""
from __future__ import annotations

import html
import json
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config, db, emailer

log = logging.getLogger("clips")

BOARD = [  # (tab key, label, stages)
    ("review", "Review", ("samples_ready",)),
    ("making", "Making samples", ("sampling",)),
    ("new", "New leads", ("new",)),
    ("queued", "Approved, sending soon", ("approved",)),
    ("pitched", "Pitched", ("emailed",)),
    ("replied", "Replied", ("replied", "won")),
    ("closed", "Closed", ("lost", "skipped", "unsubscribed", "bounced")),
]
OPEN = ("new", "sampling", "samples_ready", "approved", "emailed")
STALE_CLAIM = timedelta(hours=4)
URL = re.compile(r"https?://[^\s<]+")


def _now_iso() -> str:
    return db.iso()


def get(lid: int):
    return db.q1("SELECT * FROM clip_leads WHERE id=?", (lid,))


def _set(lid: int, **fields) -> None:
    fields["updated_at"] = _now_iso()
    db.update("clip_leads", lid, fields)


# ------------------------------------------------------------------ leads in (PC lead finder)
def upsert_leads(leads: list[dict]) -> dict:
    added = skipped = 0
    for l in leads:
        feed, show, email = (l.get("feed_url") or "").strip(), (l.get("show") or "").strip(), (l.get("email") or "").strip()
        if not feed or not show or not email or "@" not in email:
            skipped += 1
            continue
        if db.q1("SELECT 1 FROM clip_leads WHERE feed_url=? OR lower(email)=lower(?)", (feed, email)):
            skipped += 1
            continue
        stage = "unsubscribed" if emailer.is_dnc(email) else "new"
        db.insert("clip_leads", {
            "feed_url": feed, "show": show[:200], "host": (l.get("host") or "")[:200], "greeting": l.get("greeting"),
            "email": email, "niche": l.get("niche"), "youtube": l.get("youtube"), "subs": l.get("subs"),
            "shorts_recent": l.get("shorts_recent"), "priority": int(l.get("priority") or 0),
            "episode_title": l.get("episode_title"), "episode_url": l.get("episode_url"), "stage": stage,
            "reason": "do-not-contact list" if stage != "new" else None,
            "created_at": _now_iso(), "updated_at": _now_iso()})
        added += 1
    return {"added": added, "skipped": skipped}


# ------------------------------------------------------------------ PC worker
def claim(force_id: int | None = None):
    """Next lead to make samples for, or None while enough samples already wait for review."""
    cutoff = db.iso(db.now() - STALE_CLAIM)
    db.ex("UPDATE clip_leads SET stage='new', claimed_at=NULL WHERE stage='sampling' AND claimed_at<?", (cutoff,))
    if force_id is None:
        if not config.CLIP_LANE_ON:  # on hold: the PC worker finds nothing to do
            return None
        waiting = db.q1("SELECT COUNT(*) n FROM clip_leads WHERE stage IN ('samples_ready','sampling')")["n"]
        if waiting >= config.CLIP_REVIEW_BACKLOG:
            return None
        queued = db.q1("SELECT COUNT(*) n FROM clip_leads WHERE stage='approved'")["n"]
        if queued >= config.CLIP_APPROVED_BACKLOG:  # sending can't keep up: don't cut clips that would go stale
            return None
    pick = ("SELECT id FROM clip_leads WHERE stage='new' AND id=?" if force_id is not None else
            "SELECT id FROM clip_leads WHERE stage='new' AND COALESCE(shorts_recent,0)<=? "
            "AND NOT (youtube IS NOT NULL AND subs IS NOT NULL AND subs<?) "
            "ORDER BY CASE WHEN subs BETWEEN ? AND ? THEN 1 ELSE 0 END DESC, priority DESC, COALESCE(shorts_recent,0), id LIMIT 1")
    args = (force_id,) if force_id is not None else (config.CLIP_MAX_SHORTS, config.CLIP_MIN_SUBS, *config.CLIP_BEST_SUBS)
    row = db.q1(f"UPDATE clip_leads SET stage='sampling', claimed_at=?, error=NULL WHERE id=({pick}) AND stage='new' "
                "RETURNING *", (_now_iso(), *args))
    db.conn().commit()
    return dict(row) if row else None


def needs_eye(flags) -> bool:
    """Only "Check ..." notes need a person. "Clip 1 caption fixed: ..." / "Clip 2 title: a -> b" are fixes the
    wording check already made, logged for the record."""
    return any(str(f).lstrip().lower().startswith("check") for f in flags or [])


def samples_done(lid: int, data: dict) -> None:
    lead = get(lid)
    redo = bool(data.get("redo")) and lead is not None and lead["stage"] in ("samples_ready", "approved")
    if not lead or (lead["stage"] != "sampling" and not redo):
        raise ValueError("lead is not being sampled")
    clips = [{"title": str(c["title"])[:120], "url": c["url"], "start": c.get("start"), "end": c.get("end")}
             for c in data.get("clips") or []]
    if not clips or not data.get("page_url"):
        raise ValueError("clips and page_url are required")
    fields = {"stage": "samples_ready", "page_url": data["page_url"], "page_expires": data.get("page_expires"),
              "clips_json": json.dumps(clips), "episode_title": data.get("episode_title") or lead["episode_title"],
              "episode_url": data.get("episode_url") or lead["episode_url"], "error": None,
              "flags_json": json.dumps([str(f)[:300] for f in data.get("flags") or []][:20])}
    if data.get("niche"):
        fields["niche"] = str(data["niche"])[:80]
    merged = {**dict(lead), **fields}
    subject, body = draft(merged, data.get("note"))
    fields.update(subject=subject, body=body)
    if config.CLIP_AUTO_APPROVE and not needs_eye(data.get("flags")) and not redo:  # nothing to check: no human gate
        fields.update(stage="approved", approved_at=_now_iso(), reason="auto-approved: wording check clean")
    _set(lid, **fields)


def sample_failed(lid: int, reason: str, retry: bool = False) -> None:
    lead = get(lid)
    if not lead or lead["stage"] != "sampling":
        return
    if retry:
        _set(lid, stage="new", claimed_at=None, error=reason[:500])
    else:
        _set(lid, stage="skipped", reason=reason[:300])


# ------------------------------------------------------------------ email drafts
# Real numbers from our own channel (YouTube Studio, lifetime, checked 2026-12-01). Keep it true:
# 12 public Shorts, 14,000+ views total, lowest 702, best 2,542, channel started with 0 subscribers.
SHORTS_PROOF = ("For context on what clips can do: on my own YouTube channel, the first 12 Shorts, "
                "posted over 4 weeks, have about 14,000 views together (about 1,170 each), and every one passed 700.")

# Gaming creators (GTA 6 lane, 2026-12-08): the same proof is stronger for them, since it IS a gaming channel
# (A1Smokx). Same true numbers, no new claims.
SHORTS_PROOF_GAMING = ("For context on what clips can do: on my own gaming channel, the first 12 Shorts, posted over "
                       "4 weeks, have about 14,000 views together (about 1,170 each). Every one passed 700.")
GAMING = re.compile(r"\b(gaming|gamer|gameplay|gta|grand theft auto|let'?s play|playthrough|walkthrough)\b", re.I)


def is_gaming(lead) -> bool:
    lead = dict(lead)
    if "gam" in (lead.get("niche") or "").lower():
        return True
    return bool(GAMING.search(f"{lead.get('show') or ''} {lead.get('episode_title') or ''}"))


def is_stream(lead) -> bool:
    """Twitch/Kick streamer (GTA lane, 2026-12-10): the sample comes from a past broadcast, not an episode."""
    f = (dict(lead).get("feed_url") or "").lower()
    return "twitch.tv/" in f or "kick.com/" in f


def _greet(lead) -> str:
    g = (lead.get("greeting") or "").strip()
    return f"Hey {g}," if g else "Hey there,"


def _short(title: str | None, n: int = 48) -> str:
    t = (title or "your latest episode").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


# The line about their own channel. The PC worker picks which one applies; the words live here, so they go through the
# wording check like everything else we send. A note that isn't one of these is left out of the email.
_FROM_AUDIO = "I made these from the audio of the episode as captioned audiograms, sized for Shorts, Reels and TikTok."
NOTES = {
    "I made these from the audio": _FROM_AUDIO,
    # the worker only looks at one episode, so nothing about "your episodes" (2026-12-16)
    "Your episodes go up on YouTube as audio": _FROM_AUDIO,
    "I noticed the channel doesn't post Shorts": "I didn't see recent Shorts on your YouTube channel. These are sized for "
                                                 "Shorts and Reels and come straight from your video.",
    "I can see you already post Shorts": "I can see you already post Shorts. These are extra ones from the newest episode, in case it "
                                         "helps to have more ready to go.",
}


def checked_note(lead, note: str | None) -> str | None:
    """Twitch and Kick leads are stored with 0 Shorts because nobody looked (2026-12-15: at least 10 of 31 do post
    Shorts), so the "no Shorts yet" line is never for them."""
    text = next((v for k, v in NOTES.items() if (note or "").startswith(k)), None)
    return None if text and is_stream(lead) and "doesn't post Shorts" in (note or "") else text


def draft(lead: dict, note: str | None = None) -> tuple[str, str]:
    clips = json.loads(lead["clips_json"]) if isinstance(lead.get("clips_json"), str) else (lead.get("clips_json") or [])
    titles = "\n".join(f"- \"{c['title'].strip(chr(39) + chr(34))}\"" for c in clips)
    # reports/Cold email reply tactics.md: show name in a short subject, open with THEIR episode (never "I..."),
    # one link, one question, signed by a person, no tracking pixel or click redirect.
    subject = f"{len(clips)} clips for {_short(lead.get('show'), 40)}"
    opener = (f"Your stream \"{lead.get('episode_title')}\" had some strong moments" if is_stream(lead) and
              lead.get("episode_title") else
              f"\"{lead.get('episode_title') or 'Your latest episode'}\" had some strong moments")
    lines = [_greet(lead), "",
             f"{opener}, so I cut "
             f"{len(clips)} short vertical clips from it. They're yours to post, free:", "", lead["page_url"], "",
             titles, ""]
    note = checked_note(lead, note)
    if note:
        lines += [note, ""]
    gaming = is_gaming(lead)
    lines += [f"Want these every week? I do {config.CLIP_OFFER}. You can start right from that page "
              f"(checkout asks for your {'channel' if gaming else 'show'} link), or just reply \"yes\" and I'll start "
              f"on your next {'stream or video' if gaming else 'episode'}.",
              "", f"Nikko, {config.BRAND}"]
    return subject, "\n".join(lines)


def followup_body(lead, n: int) -> str:
    if n == 1:
        return "\n".join([_greet(dict(lead)), "",
                          f"Quick bump in case this got buried. The clips from "
                          f"{'your stream ' if is_stream(lead) else ''}\"{lead['episode_title']}\" are still here:",
                          "", lead["page_url"], "",
                          SHORTS_PROOF_GAMING if is_gaming(lead) else SHORTS_PROOF, "",
                          "If you want to test it first, the page has a one-week trial: 4 clips for $50.",
                          "", "Nikko"])
    exp = db.parse_iso(lead["page_expires"]) if lead["page_expires"] else None
    when = f"on {exp.strftime('%B %d').replace(' 0', ' ')}" if exp else "soon"
    return "\n".join([_greet(dict(lead)), "",
                      f"Last note from me. The sample page comes down {when}, so grab the clips if you want them: "
                      f"{lead['page_url']}", "",
                      "If clips ever become a priority, just reply and I'll pick it up.", "", "Nikko"])


def to_html(text: str) -> str:
    out = []
    for para in text.split("\n\n"):
        esc = html.escape(para)
        esc = URL.sub(lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', esc)
        out.append("<p>" + esc.replace("\n", "<br>") + "</p>")
    return "".join(out)


# ------------------------------------------------------------------ admin actions
def approve(lid: int, subject: str, body: str) -> None:
    lead = get(lid)
    if not lead or lead["stage"] != "samples_ready":
        raise ValueError("only leads with samples ready can be approved")
    if lead["page_url"] not in body:
        raise ValueError("the email body must still contain the sample page link")
    _set(lid, stage="approved", subject=subject.strip()[:200], body=body.strip(), approved_at=_now_iso())


def mark(lid: int, stage: str, reason: str | None = None) -> None:
    allowed = {"replied", "won", "lost", "skipped", "new"}
    if stage not in allowed:
        raise ValueError("bad stage")
    lead = get(lid)
    if not lead:
        raise ValueError("no such lead")
    fields = {"stage": stage}
    if stage in ("replied", "won", "lost"):
        fields["replied_at"] = lead["replied_at"] or _now_iso()
    if stage == "new":  # re-make samples
        fields.update(claimed_at=None, page_url=None, clips_json=None, subject=None, body=None, error=None)
    if reason:
        fields["reason"] = reason[:300]
    _set(lid, **fields)


def bump(lid: int) -> None:
    top = db.q1("SELECT MAX(priority) m FROM clip_leads")["m"] or 0
    _set(lid, priority=top + 1)


def retire(feed_urls: list[str], reason: str) -> int:
    """Close leads nobody has worked on yet (stage 'new'), e.g. an old lead list that targeted the wrong shows."""
    n = 0
    for f in feed_urls:
        row = db.q1("SELECT id FROM clip_leads WHERE feed_url=? AND stage='new'", (f,))
        if row:
            _set(row["id"], stage="skipped", reason=reason[:300])
            n += 1
    return n


# ------------------------------------------------------------------ sending (scheduler)
def in_send_window(now: datetime | None = None) -> bool:
    local = (now or db.now()).astimezone(ZoneInfo(config.CLIP_SEND_TZ))
    if local.strftime("%Y-%m-%d") in config.NO_PITCH_DAYS:
        return False
    return local.weekday() < 5 and config.OUTREACH_SEND_HOURS[0] <= local.hour < config.OUTREACH_SEND_HOURS[1]


def sent_today() -> int:
    start = db.now().astimezone(ZoneInfo(config.CLIP_SEND_TZ)).replace(hour=0, minute=0, second=0, microsecond=0)
    return db.q1("SELECT COUNT(*) n FROM emails WHERE kind IN ('clip_pitch','clip_followup') AND status='sent' "
                 "AND created_at>=?", (db.iso(start),))["n"]


# Pitches for streamers written before checked_note() still carry the "no Shorts yet" line.
NO_SHORTS_LINE = re.compile(r"(?:I noticed the channel doesn't post Shorts yet|I didn't see recent Shorts on your "
                            r"YouTube channel)\.[^\n]*\n*")
COVER_ART_LINE = re.compile(r"Your episodes go up on YouTube as audio with cover art[^\n]*")
OLD_NOTES = {  # pitches written before the fact check of 2026-12-15 are stored with these lines
    "I made these from the audio of the episode as captioned audiograms. That format works well for audio-first shows on "
    "Shorts, Reels and TikTok, and it's an easy way to get the show in front of new people.": "I made these from the audio",
    "I noticed the channel doesn't post Shorts yet. Moments like these travel well on Shorts and Reels and bring people "
    "back to the full episode.": "I noticed the channel doesn't post Shorts",
}


def checked_body(lead, body: str) -> str:
    if is_stream(lead):
        body = NO_SHORTS_LINE.sub("", body)
    body = COVER_ART_LINE.sub(_FROM_AUDIO, body)
    for old, key in OLD_NOTES.items():
        body = body.replace(old, NOTES[key])
    return body


def page_ends_soon(lead) -> bool:
    """The sample page is taken down on page_expires: no email that links to a page that is gone or nearly gone."""
    exp = db.parse_iso(lead["page_expires"]) if lead["page_expires"] else None
    return bool(exp) and exp < db.now() + timedelta(days=2)


def _send(lead, kind: str, subject: str, body: str) -> bool:
    if emailer.is_dnc(lead["email"]):
        _set(lead["id"], stage="unsubscribed", reason="do-not-contact list")
        return False
    if page_ends_soon(lead):
        _set(lead["id"], error="not sent: the sample page is gone or comes down within 2 days")
        return False
    body = checked_body(lead, body)
    try:
        emailer.send(kind, lead["email"], subject, to_html(body), body, clip_lead_id=lead["id"],
                     from_addr=config.CLIP_FROM, reply_to=config.CLIP_REPLY_TO or None,  # blank = emailer.reply_inbox
                     track=False)
    except emailer.AlreadySent:   # it already went out once: record it, never send it again
        _set(lead["id"], stage="emailed", emails_sent=lead["emails_sent"] + 1, last_email_at=_now_iso())
        return False
    _set(lead["id"], stage="emailed", emails_sent=lead["emails_sent"] + 1, last_email_at=_now_iso())
    return True


def due_followups() -> list:
    out = []
    for l in db.q("SELECT * FROM clip_leads WHERE stage='emailed' AND emails_sent BETWEEN 1 AND ?",
                  (config.CLIP_MAX_FOLLOWUPS,)):
        first = db.q1("SELECT MIN(created_at) t FROM emails WHERE clip_lead_id=? AND kind='clip_pitch' AND status='sent'",
                      (l["id"],))["t"]
        if not first:
            continue
        due = db.parse_iso(first) + timedelta(days=config.CLIP_FOLLOWUP_DAYS[l["emails_sent"] - 1])
        if db.now() >= due:
            out.append(l)
    return out


def release_clean_review() -> int:
    """Sets sitting in Review whose wording notes are all automatic fixes (no "Check ...") go out like clean ones."""
    if not config.CLIP_AUTO_APPROVE:
        return 0
    n = 0
    for r in db.q("SELECT id, flags_json FROM clip_leads WHERE stage='samples_ready'"):
        if not needs_eye(json.loads(r["flags_json"]) if r["flags_json"] else []):
            _set(r["id"], stage="approved", approved_at=_now_iso(), reason="auto-approved: only automatic wording fixes")
            n += 1
    return n


def send_due(ignore_hours: bool = False) -> dict:
    if not config.CLIP_LANE_ON:
        return {"skipped": "podcast clips on hold"}
    release_clean_review()
    if not ignore_hours and not in_send_window():
        return {"skipped": "outside send window"}
    why = emailer.wording_hold(*emailer.COLD_LANES["clips"])
    if why:
        return {"skipped": f"waiting for the fact check: {why}"}
    room = config.CLIP_DAILY_LIMIT - sent_today()
    res = {"pitches": 0, "followups": 0, "blocked": 0, "failed": 0}
    if room <= 0:
        return {**res, "skipped": "daily limit reached"}
    for l in due_followups():  # follow-ups first: they're time-sensitive and already warm
        if room <= 0:
            break
        n = l["emails_sent"]
        try:
            ok = _send(l, "clip_followup", "Re: " + (l["subject"] or "your clips"), followup_body(l, n))
            res["followups" if ok else "blocked"] += 1
            room -= ok
        except emailer.SendBlocked:
            res["blocked"] += 1
        except Exception as e:  # noqa: BLE001
            log.error("clip follow-up %s failed: %s", l["id"], e)
            res["failed"] += 1
    for l in db.q("SELECT * FROM clip_leads WHERE stage='approved' ORDER BY approved_at"):
        if room <= 0:
            break
        try:
            ok = _send(l, "clip_pitch", l["subject"], l["body"])
            res["pitches" if ok else "blocked"] += 1
            room -= ok
        except emailer.SendBlocked as e:
            _set(l["id"], error=str(e)[:300])
            res["blocked"] += 1
        except Exception as e:  # noqa: BLE001
            log.error("clip pitch %s failed: %s", l["id"], e)
            _set(l["id"], error=str(e)[:300])
            res["failed"] += 1
    return res


def on_unsubscribe(email_row, reason: str = "unsubscribe link") -> None:
    lid = email_row["clip_lead_id"] if "clip_lead_id" in email_row.keys() else None
    if lid:
        _set(lid, stage="unsubscribed", reason=reason)


# ------------------------------------------------------------------ dashboard data
def board(tab: str) -> tuple[list[dict], dict]:
    counts = {}
    for key, _, stages in BOARD:
        q = ",".join("?" * len(stages))
        counts[key] = db.q1(f"SELECT COUNT(*) n FROM clip_leads WHERE stage IN ({q})", stages)["n"]
    stages = next((s for k, _, s in BOARD if k == tab), BOARD[0][2])
    q = ",".join("?" * len(stages))
    order = "priority DESC, COALESCE(shorts_recent,0), id" if tab == "new" else "updated_at DESC"
    rows = db.q(f"SELECT * FROM clip_leads WHERE stage IN ({q}) ORDER BY {order} LIMIT 200", stages)
    items = []
    for r in rows:
        d = dict(r)
        d["clips"] = json.loads(r["clips_json"]) if r["clips_json"] else []
        d["flags"] = json.loads(r["flags_json"]) if r["flags_json"] else []
        ems = db.q("SELECT kind, created_at, opened_at, clicked_at, status FROM emails WHERE clip_lead_id=? ORDER BY id",
                   (r["id"],))
        d["emails"] = [dict(e) for e in ems]
        d["opened"] = any(e["opened_at"] for e in ems)
        d["clicked"] = any(e["clicked_at"] for e in ems)
        items.append(d)
    return items, counts


def stats() -> dict:
    s = db.q1("SELECT SUM(CASE WHEN stage IN ('emailed','replied','won','lost') THEN 1 ELSE 0 END) pitched, "
              "SUM(CASE WHEN stage IN ('replied','won','lost') THEN 1 ELSE 0 END) replied, "
              "SUM(CASE WHEN stage='won' THEN 1 ELSE 0 END) won, "
              "SUM(CASE WHEN stage='unsubscribed' THEN 1 ELSE 0 END) unsub FROM clip_leads")
    e = db.q1("SELECT COUNT(*) sent, SUM(opened_at IS NOT NULL) opened, SUM(clicked_at IS NOT NULL) clicked FROM emails "
              "WHERE kind='clip_pitch' AND status='sent'")
    return {**{k: s[k] or 0 for k in s.keys()}, **{k: e[k] or 0 for k in e.keys()}, "today": sent_today(),
            "window": in_send_window()}
