"""Comment-to-DM bot for the Reelkix Instagram account and Facebook Page (official Meta Graph API, free).

Someone comments a keyword (e.g. MOCKUP) on one of our posts -> they get ONE private DM with the free
website-mockup link, plus a short public reply ("Sent! Check your DMs"). Meta rules: one private reply per
comment, within 7 days of the comment. Every comment is recorded before anything is sent, so nobody is
messaged twice even if a run crashes halfway.

    python -m creator_audit igbot

Off until IGBOT_ENABLED=true; while off it only records keyword matches (dry run) so detection can be checked.
Public repo + public Action logs: never print usernames, comment text or tokens, only counts.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

import requests

from . import config, db

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com/v21.0"
WINDOW = timedelta(days=7)  # Meta: private replies only within 7 days of the comment

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_comments (
    comment_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,          -- ig | fb
    media_id TEXT,
    keyword TEXT,                    -- matched keyword, NULL = no match (recorded so it is never re-checked)
    status TEXT NOT NULL,            -- skipped | dry_run | sending | sent | failed
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def keywords() -> list[str]:
    return [k.strip().upper() for k in config.IGBOT_KEYWORDS.split(",") if k.strip()]


def match(text: str | None) -> str | None:
    """The keyword a comment asks for, as a whole word, any case ("mockup please!" -> MOCKUP)."""
    up = (text or "").upper()
    for k in keywords():
        if re.search(rf"(?<![A-Z0-9]){re.escape(k)}(?![A-Z0-9])", up):
            return k
    return None


def dm_text() -> str:
    return config.IGBOT_DM_TEXT.replace("{link}", f"{config.BASE_URL}/website-preview")


def _get(path: str, **params) -> dict:
    r = requests.get(f"{GRAPH}/{path}", params={**params, "access_token": config.META_PAGE_TOKEN}, timeout=20)
    r.raise_for_status()
    return r.json()


def _post(path: str, json_body: dict | None = None, **params) -> dict:
    r = requests.post(f"{GRAPH}/{path}", params={**params, "access_token": config.META_PAGE_TOKEN},
                      json=json_body, timeout=20)
    if r.status_code >= 400:
        try:  # Graph error message only (no user data in it)
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = r.text[:200]
        raise RuntimeError(f"{r.status_code}: {msg[:200]}")
    return r.json()


def _recent_ig_comments() -> list[dict]:
    out = []
    media = _get(f"{config.IG_USER_ID}/media", fields="id,timestamp", limit=25).get("data", [])
    since = db.now() - WINDOW
    for m in media:
        data = _get(f"{m['id']}/comments", fields="id,text,username,timestamp", limit=50).get("data", [])
        for c in data:
            t = db.parse_iso((c.get("timestamp") or "").replace("+0000", "+00:00"))
            if t and t < since:
                continue
            if (c.get("username") or "").lower() == config.IG_USERNAME.lower():
                continue  # our own replies
            out.append({"id": c["id"], "platform": "ig", "media_id": m["id"], "text": c.get("text")})
    return out


def _recent_fb_comments() -> list[dict]:
    out = []
    posts = _get(f"{config.FB_PAGE_ID}/posts", fields="id,created_time", limit=25).get("data", [])
    since = db.now() - WINDOW
    for p in posts:
        data = _get(f"{p['id']}/comments", fields="id,message,from,created_time", limit=50).get("data", [])
        for c in data:
            t = db.parse_iso((c.get("created_time") or "").replace("+0000", "+00:00"))
            if t and t < since:
                continue
            if (c.get("from") or {}).get("id") == config.FB_PAGE_ID:
                continue  # the Page itself
            out.append({"id": c["id"], "platform": "fb", "media_id": p["id"], "text": c.get("message")})
    return out


def _send(c: dict) -> None:
    # private reply (DM) tied to the comment: same endpoint for Instagram and Facebook with a Page token
    _post(f"{config.FB_PAGE_ID}/messages", {"recipient": {"comment_id": c["id"]}, "message": {"text": dm_text()}})
    if config.IGBOT_PUBLIC_REPLY:
        try:
            if c["platform"] == "ig":
                _post(f"{c['id']}/replies", message=config.IGBOT_PUBLIC_REPLY)
            else:
                _post(f"{c['id']}/comments", message=config.IGBOT_PUBLIC_REPLY)
        except RuntimeError as e:  # the DM is what matters; a failed public reply is just logged
            log.warning("public reply failed: %s", e)


def run(max_sends: int = 50) -> dict:
    db.conn().executescript(SCHEMA)
    stats = {"enabled": config.IGBOT_ENABLED, "checked": 0, "matched": 0, "sent": 0, "failed": 0, "dry_run": 0}
    if not config.META_PAGE_TOKEN or not config.FB_PAGE_ID:
        stats["skipped"] = "no META_PAGE_TOKEN / FB_PAGE_ID"
        return stats
    comments = []
    if config.IG_USER_ID:
        comments += _recent_ig_comments()
    comments += _recent_fb_comments()
    for c in comments:
        if db.q1("SELECT 1 x FROM social_comments WHERE comment_id=?", (c["id"],)):
            continue
        stats["checked"] += 1
        k = match(c["text"])
        status = "skipped" if not k else ("sending" if config.IGBOT_ENABLED and stats["sent"] < max_sends else "dry_run")
        if k and status == "dry_run" and config.IGBOT_ENABLED:
            continue  # over this run's cap: leave unrecorded, next run picks it up
        db.ex("INSERT INTO social_comments (comment_id, platform, media_id, keyword, status, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?)", (c["id"], c["platform"], c["media_id"], k, status, db.iso(), db.iso()))
        db.conn().commit()
        if not k:
            continue
        stats["matched"] += 1
        if status == "dry_run":
            stats["dry_run"] += 1
            continue
        try:
            _send(c)
            db.ex("UPDATE social_comments SET status='sent', updated_at=? WHERE comment_id=?", (db.iso(), c["id"]))
            stats["sent"] += 1
        except Exception as e:  # noqa: BLE001 - record and move on, never retry a private reply
            db.ex("UPDATE social_comments SET status='failed', error=?, updated_at=? WHERE comment_id=?",
                  (str(e)[:300], db.iso(), c["id"]))
            stats["failed"] += 1
        db.conn().commit()
    return stats
