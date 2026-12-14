"""Bounces, spam marks and suppressions read from Resend every pass (2026-12-13).

Podcast clip pitches (CLIP_FROM) and website pitches through Resend (PITCH_RESEND_ADDR) go out as
nikko@notify.reelkix.com. A bounce goes back to Resend, never to an inbox we read. The webhook (/webhooks/resend,
12-07) only works while Resend reaches the Render service and only for bounces after it was set up, so
podcast@/editor@ addresses that bounced on Nov 30 and Dec 1 got a follow-up three days later that bounced again
(found by the Recovery Engine's Resend check on 12-13).

Each pass now reads Resend's list of sent emails (GET /emails, newest first) the way the Recovery Engine does, and
for every email whose last event is

  bounced     -> the address goes on do-not-contact ("hard bounce (Resend)")
  complained  -> do-not-contact ("marked as spam (Resend)")
  suppressed  -> do-not-contact (Resend refused to send: the address bounced or complained before)

Do-not-contact is checked before every outreach send (clip pitches and follow-ups, website pitches and follow-ups,
product ads, creator outreach), so follow-ups stop. Open podcast leads with that address are closed (stage
"bounced"), so the PC worker doesn't make samples for them. Every email in the account counts (it is all Reelkix and
all one sending domain): an address that bounced for one lane is not pitched by another.

Reading needs a Resend key with full access: RESEND_READ_API_KEY (the same key the Recovery Engine uses). The
SMTP_PASSWORD key is sending-only, so without RESEND_READ_API_KEY the pass is skipped and says so.

The cron log of this repo is public: results are counts only, never addresses.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Callable, Iterable, Optional

from . import config, db, emailer

log = logging.getLogger("resend_events")

API = "https://api.resend.com/emails"
REASONS = {"bounced": "hard bounce (Resend)", "complained": "marked as spam (Resend)",
           "suppressed": "suppressed by Resend (earlier bounce or spam mark)"}
OPEN_CLIP_STAGES = ("new", "sampling", "samples_ready", "approved", "emailed")
BACKFILL_DONE = "resend_events_backfill"   # task_runs row: the first long look back went through
# Addresses that bounced before the webhook existed (Recovery Engine Resend check, 12-13), as sha256 of the lowercase
# address (this repo is public). Closed and put on do-not-contact even without a Resend read key.
KNOWN_BOUNCED_SHA = {"5f274d970a003fd554e8e85b", "6de3d2db23a103f89992b5ca", "20335d0910d785e5d6c083c8"}


class ResendReadError(Exception):
    pass


def read_key() -> str:
    key = os.environ.get("RESEND_READ_API_KEY", "").strip()
    if key:
        return key
    if "resend" in (config.SMTP_HOST or "").lower():   # usually sending-only: Resend then refuses with 401
        return config.SMTP_PASSWORD or ""
    return ""


def _when(raw: str) -> Optional[datetime]:
    """'2026-12-10 15:02:11.123456+00' (Resend) or ISO -> aware UTC."""
    raw = (raw or "").strip().replace(" ", "T", 1)
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    elif len(raw) > 3 and raw[-3] in "+-" and raw[-2:].isdigit():   # '+00' -> '+00:00'
        raw += ":00"
    try:
        d = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return d.astimezone(timezone.utc) if d.tzinfo else d.replace(tzinfo=timezone.utc)


def list_sent(api_key: str, since: datetime, get: Optional[Callable] = None, page: int = 100, max_pages: int = 40,
              sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Resend's sent emails back to `since` (aware UTC), newest first. `get(url, params, headers)` -> response."""
    if get is None:
        import requests

        def get(url, params, headers):
            return requests.get(url, params=params, headers=headers, timeout=30)
    out: list[dict] = []
    after = ""
    for n in range(max_pages):
        r = get(API, {"limit": page, **({"after": after} if after else {})}, {"Authorization": f"Bearer {api_key}"})
        if r.status_code in (401, 403):
            try:
                msg = r.json().get("message", "") or r.json().get("name", "")
            except ValueError:
                msg = ""
            raise ResendReadError(f"Resend refused reading emails ({r.status_code}): {msg or 'no message'}"[:300])
        if r.status_code == 429 and n < max_pages - 1:
            sleep(float(r.headers.get("retry-after") or 1))
            continue
        r.raise_for_status()
        body = r.json()
        data = body.get("data") or []
        out.extend(data)
        oldest = _when(data[-1].get("created_at", "")) if data else None
        if not data or not body.get("has_more") or (oldest is not None and oldest < since):
            break
        after = data[-1].get("id", "")
        sleep(0.6)                                   # Resend allows a few requests a second per team
    return out


def _addrs(item: dict) -> list[str]:
    to = item.get("to") or []
    return [a for a in (parseaddr(t)[1].strip().lower() for t in ([to] if isinstance(to, str) else to)) if "@" in a]


def _suppress(addr: str, reason: str) -> tuple[int, int]:
    """Do-not-contact + close open podcast leads with that address. Returns (dnc added, leads closed)."""
    added = 0
    if not emailer.is_dnc(addr):
        db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
              (addr, None, reason[:200], db.iso()))
        added = 1
    q = ",".join("?" * len(OPEN_CLIP_STAGES))
    closed = 0
    for r in db.q(f"SELECT id FROM clip_leads WHERE lower(email)=? AND stage IN ({q})", (addr, *OPEN_CLIP_STAGES)):
        db.update("clip_leads", r["id"], {"stage": "bounced", "reason": reason[:300], "updated_at": db.iso()})
        closed += 1
    return added, closed


def apply_events(items: Iterable[dict]) -> dict:
    stats = {"read": 0, "bounced": 0, "complained": 0, "suppressed": 0, "delayed": 0, "failed": 0,
             "dnc_added": 0, "clip_leads_closed": 0}
    for item in items:
        stats["read"] += 1
        ev = (item.get("last_event") or "").strip().lower()
        if ev == "delivery_delayed":
            stats["delayed"] += 1
            continue
        if ev == "failed":                           # Resend could not send it: not the address's fault
            stats["failed"] += 1
            continue
        if ev not in REASONS:
            continue
        stats[ev] += 1
        for addr in _addrs(item):
            added, closed = _suppress(addr, REASONS[ev])
            stats["dnc_added"] += added
            stats["clip_leads_closed"] += closed
    return stats


def known_bounces() -> dict:
    """The addresses in KNOWN_BOUNCED_SHA, found among podcast leads: do-not-contact + closed."""
    added = closed = 0
    for r in db.q("SELECT DISTINCT lower(email) e FROM clip_leads WHERE email IS NOT NULL"):
        addr = (r["e"] or "").strip()
        if addr and hashlib.sha256(addr.encode()).hexdigest()[:24] in KNOWN_BOUNCED_SHA:
            a, c = _suppress(addr, REASONS["bounced"])
            added, closed = added + a, closed + c
    return {"known_dnc_added": added, "known_leads_closed": closed}


def run(get: Optional[Callable] = None, sleep: Callable[[float], None] = time.sleep) -> dict:
    """One pass (scheduler): known bounces, then Resend's list. The first good read looks back
    RESEND_EVENTS_BACKFILL_DAYS, later ones RESEND_EVENTS_DAYS. Counts only (public log)."""
    res = known_bounces()
    key = read_key()
    if not key:
        return {**res, "skipped": "no Resend key (add the repo secret RESEND_READ_API_KEY)"}
    first = not db.q1("SELECT 1 FROM task_runs WHERE name=?", (BACKFILL_DONE,))
    days = config.RESEND_EVENTS_BACKFILL_DAYS if first else config.RESEND_EVENTS_DAYS
    try:
        items = list_sent(key, db.now() - timedelta(days=days), get=get, sleep=sleep)
    except ResendReadError as e:
        return {**res, "skipped": f"{e} - set RESEND_READ_API_KEY to a Resend key with full access"}
    except Exception as e:  # noqa: BLE001  (network, 5xx: try again next pass)
        return {**res, "skipped": f"Resend list failed: {type(e).__name__}"}
    out = {**res, "days": days, **apply_events(items)}
    if first:
        db.ex("INSERT INTO task_runs (name, last_run_at) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET "
              "last_run_at=excluded.last_run_at", (BACKFILL_DONE, db.iso()))
    return out
