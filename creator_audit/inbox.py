"""Instagram replies from the businesses Nikko messaged by hand (social.py), answered from /admin/messages?tab=replies.

Nikko 2026-12-17: "is the bot built ready to reply? and will it also notify of a reply?" -> "Yes, set it up".
Only Instagram: his first Facebook messages go out from his personal profile (a Page may not write first), and no tool
may read a personal account's messages. On Instagram he writes from the Reelkix business account, whose messages Meta
lets an approved app read and answer (Graph API through the Facebook Page, same token as igbot.py).

  - every run (igbot.yml, every 10 minutes): new messages in the conversations with businesses he wrote to are saved,
    the business is marked "answered", and his phone gets a push (ntfy) that opens the conversation on our page;
    "no thanks" marks them "said no" (social.mark: stops every engine, like a no by email)
  - he answers on our page: sent right away when the token is on this server, otherwise by the next run
  - Meta: an app may answer only within 24 hours of their last message; after that, the page sends him to Instagram

Only conversations with businesses on our list are read into the database; nothing is ever sent first.
PUBLIC repo + Action logs: counts only, never names, usernames or message text.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from . import config, db

log = logging.getLogger(__name__)

WINDOW = timedelta(hours=23)  # Meta: 24 hours after their last message, with an hour to spare
NOTIFY_SINCE = timedelta(days=2)  # the first run doesn't push about old messages

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_dms (
    id INTEGER PRIMARY KEY,
    msg_id TEXT UNIQUE,              -- Meta's id (NULL while one of ours waits to go out)
    thread TEXT NOT NULL,            -- their Instagram id for our account (IGSID)
    lead_id INTEGER NOT NULL,        -- social_leads.id
    mine INTEGER NOT NULL DEFAULT 0, -- 1 = we wrote it (here or in the Instagram app)
    body TEXT NOT NULL,
    status TEXT NOT NULL,            -- in | sent | queued | failed
    error TEXT,
    at TEXT NOT NULL,                -- when it was written
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS social_dms_thread ON social_dms(thread, at);
"""


def ready() -> bool:
    return bool(config.META_PAGE_TOKEN and config.FB_PAGE_ID and config.IG_USER_ID)


def _init() -> None:
    db.conn().executescript(SCHEMA)


def _lead_for(username: str):
    """A business he already wrote to whose Instagram is this account."""
    u = (username or "").lower().lstrip("@")
    return db.q1("SELECT * FROM social_leads WHERE lower(instagram)=? AND status IN ('sent','answered','said_no','won')",
                 (u,)) if u else None


def is_lead(username: str) -> bool:
    """igbot.py leaves these conversations alone (a business answering "yes, send the preview" is Nikko's to answer)."""
    return bool(_lead_for(username))


def poll(stats: dict) -> None:
    from . import igbot, replies, social
    ours = {str(config.FB_PAGE_ID), str(config.IG_USER_ID)}
    me = config.IG_USERNAME.lower()
    convs = igbot._get(f"{config.FB_PAGE_ID}/conversations", platform="instagram", limit=50,
                       fields="participants,messages.limit(20){id,message,from,created_time}").get("data", [])
    for conv in convs:
        them = [p for p in (conv.get("participants") or {}).get("data", [])
                if str(p.get("id")) not in ours and (p.get("username") or "").lower() != me]
        if len(them) != 1:
            continue
        lead = _lead_for(them[0].get("username"))
        if not lead:
            continue  # not a business he wrote to: the conversation stays in Instagram only
        thread, fresh = str(them[0]["id"]), []
        for m in reversed((conv.get("messages") or {}).get("data", [])):  # oldest first
            text = (m.get("message") or "").strip()
            if not m.get("id") or not text or db.q1("SELECT 1 x FROM social_dms WHERE msg_id=?", (m["id"],)):
                continue
            frm = m.get("from") or {}
            mine = str(frm.get("id")) in ours or (frm.get("username") or "").lower() == me
            at = igbot._ts(m.get("created_time")) or db.now()
            ans = mine and db.q1("SELECT id FROM social_dms WHERE thread=? AND mine=1 AND status='sent' AND body=? AND "
                                 "(msg_id IS NULL OR msg_id='') AND at>=?", (thread, text[:1000], db.iso(at - timedelta(minutes=30))))
            if ans:  # his answer from our page, sent without an id coming back
                db.ex("UPDATE social_dms SET msg_id=? WHERE id=?", (m["id"], ans["id"]))
                continue
            db.insert("social_dms", {"msg_id": m["id"], "thread": thread, "lead_id": lead["id"], "mine": int(mine),
                                     "body": text[:4000], "status": "sent" if mine else "in", "at": db.iso(at),
                                     "created_at": db.iso()})
            stats["saved"] += 1
            if not mine:
                fresh.append((text, at))
        if not fresh:
            continue
        stats["new_replies"] += 1
        no = any(replies.said_no(t) for t, _ in fresh)
        if lead["status"] in ("sent", "answered"):
            social.mark(lead["id"], "said_no" if no else "answered")
        if max(a for _, a in fresh) >= db.now() - NOTIFY_SINCE:
            _push(lead, thread, no)


def _push(lead, thread: str, no: bool) -> None:
    from . import emailer
    name = social_name(lead)
    try:
        emailer.notify("Instagram: they said no" if no else "Instagram reply",
                       f"{name} {'said no, so they get nothing more from us.' if no else 'answered. Tap to read and answer.'}",
                       click=f"{config.ADMIN_URL}/admin/messages?tab=replies#t{thread}",
                       priority="default" if no else "high", tags="speech_balloon")
    except Exception:  # noqa: BLE001  a push must never stop the run
        log.warning("push failed")


def social_name(lead) -> str:
    from . import social
    return social.short_name(lead["name"])


def _send(row) -> None:
    from . import igbot
    try:
        r = igbot._post(f"{config.FB_PAGE_ID}/messages", {"recipient": {"id": row["thread"]}, "message": {"text": row["body"]}})
    except Exception as e:  # noqa: BLE001  Meta's error message only (no user data in it)
        db.ex("UPDATE social_dms SET status='failed', error=? WHERE id=?", (str(e)[:300], row["id"]))
        return
    db.ex("UPDATE social_dms SET status='sent', msg_id=?, at=?, error=NULL WHERE id=?",
          (str(r.get("message_id") or "") or None, db.iso(), row["id"]))


def open_until(thread: str):
    """Until when an answer may still be sent (None = never: they haven't written)."""
    last = db.q1("SELECT MAX(at) t FROM social_dms WHERE thread=? AND mine=0", (thread,))
    t = db.parse_iso(last["t"]) if last and last["t"] else None
    return t + WINDOW if t else None


def answer(thread: str, text: str) -> str:
    """His answer from our page. Returns "sent" or "queued"; ValueError = why not, in words for him."""
    _init()
    text = (text or "").replace("\r\n", "\n").strip()
    row = db.q1("SELECT lead_id FROM social_dms WHERE thread=? LIMIT 1", (thread,))
    if not row:
        raise ValueError("That conversation isn't here.")
    if not text:
        raise ValueError("Write your answer first.")
    until = open_until(thread)
    if not until or db.now() > until:
        raise ValueError("Instagram lets us answer here only within a day of their last message. Answer this one in the Instagram app.")
    rid = db.insert("social_dms", {"thread": thread, "lead_id": row["lead_id"], "mine": 1, "body": text[:1000],
                                   "status": "queued", "at": db.iso(), "created_at": db.iso()})
    if ready():
        _send(db.q1("SELECT * FROM social_dms WHERE id=?", (rid,)))
    return db.q1("SELECT status FROM social_dms WHERE id=?", (rid,))["status"]


def threads(limit: int = 50) -> list[dict]:
    """Conversations for the page, the ones waiting for his answer first."""
    _init()
    out = []
    for t in db.q("SELECT thread, MAX(at) last FROM social_dms GROUP BY thread ORDER BY last DESC LIMIT ?", (limit,)):
        msgs = db.q("SELECT * FROM social_dms WHERE thread=? ORDER BY at, id", (t["thread"],))
        lead = db.q1("SELECT * FROM social_leads WHERE id=?", (msgs[-1]["lead_id"],))
        if not lead:
            continue
        until = open_until(t["thread"])
        out.append({"thread": t["thread"], "lead": lead, "msgs": msgs[-12:], "waiting": not msgs[-1]["mine"] and lead["status"] != "said_no",
                    "open": bool(until and db.now() <= until), "until": db.iso(until) if until else None})
    out.sort(key=lambda x: not x["waiting"])
    return out


def waiting() -> int:
    return sum(t["waiting"] for t in threads())


def run() -> dict:
    """igbot.yml, every 10 minutes."""
    _init()
    stats = {"saved": 0, "new_replies": 0, "answers_sent": 0, "answers_failed": 0}
    if not ready():
        stats["skipped"] = "Instagram isn't connected (META_PAGE_TOKEN, FB_PAGE_ID, IG_USER_ID)"
        return stats
    for row in db.q("SELECT * FROM social_dms WHERE status='queued' ORDER BY id"):
        until = open_until(row["thread"])
        if not until or db.now() > until:
            db.ex("UPDATE social_dms SET status='failed', error='more than a day after their last message' WHERE id=?", (row["id"],))
            stats["answers_failed"] += 1
            continue
        _send(row)
        stats["answers_sent" if db.q1("SELECT status FROM social_dms WHERE id=?", (row["id"],))["status"] == "sent"
              else "answers_failed"] += 1
    try:
        poll(stats)
    except Exception as e:  # noqa: BLE001  the type only: a message could hold a name
        stats["read_failed"] = type(e).__name__
    return stats
