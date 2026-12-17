"""Comment-to-DM bot for the Reelkix Instagram account and Facebook Page (official Meta Graph API, free).

Someone comments a keyword (e.g. MOCKUP) on one of our posts and gets ONE private DM (Meta: one private reply
per comment, within 7 days of it). The DM should read like a person did the work for them (Nikko, 2026-12-09):
no instructions, no "type this", no mention of automation.

  - We already know their business (its Instagram link is on file): the DM is their finished preview link.
  - We don't: the DM asks one friendly question (business name + city). When they answer, we find the business
    on Google, build the preview and send it, again as a plain "here's your preview" message. If we can't tell
    which business it is, Nikko gets a phone alert instead of the person getting a wrong preview.

Every comment is recorded before anything is sent, so nobody is messaged twice even if a run crashes halfway.

    python -m creator_audit igbot

Off until IGBOT_ENABLED=true; while off it only records keyword matches (dry run) so detection can be checked.
Public repo + public Action logs: never print usernames, comment/DM text or tokens, only counts.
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
ANSWER_WINDOW = timedelta(hours=23)  # Meta: we may answer a DM within 24 h of their last message

SCHEMA = """
CREATE TABLE IF NOT EXISTS social_comments (
    comment_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,          -- ig | fb
    media_id TEXT,
    keyword TEXT,                    -- matched keyword, NULL = no match (recorded so it is never re-checked)
    status TEXT NOT NULL,            -- skipped | dry_run | sending | asked | preview_sent | needs_nikko | failed
    recipient_id TEXT,               -- their Instagram/Messenger id (from the private reply), to read their answer
    business_token TEXT,             -- the preview we sent them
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


def match_dm(text: str | None) -> str | None:
    """A DM asking for one: the comment keywords, or plain asks ("can you do a preview for me?")."""
    k = match(text)
    if k:
        return k
    low = (text or "").lower()
    return "ASK" if re.search(config.IGBOT_DM_ASK_PATTERN, low) else None


def preview_text(business_name: str, token: str) -> str:
    return (config.IGBOT_PREVIEW_TEXT.replace("{business}", business_name or "your business")
            .replace("{link}", config.link(f"/b/{token}")).replace("{days}", str(config.MOCK_EXPIRY_DAYS)))


# ------------------------------------------------------------------ Graph API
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


def _ts(s: str | None):
    return db.parse_iso((s or "").replace("+0000", "+00:00"))


def _recent_ig_comments() -> list[dict]:
    out = []
    since = db.now() - WINDOW
    for m in _get(f"{config.IG_USER_ID}/media", fields="id,timestamp", limit=25).get("data", []):
        for c in _get(f"{m['id']}/comments", fields="id,text,username,timestamp", limit=50).get("data", []):
            t = _ts(c.get("timestamp"))
            if t and t < since:
                continue
            if (c.get("username") or "").lower() == config.IG_USERNAME.lower():
                continue  # our own replies
            out.append({"id": c["id"], "platform": "ig", "media_id": m["id"], "text": c.get("text"),
                        "username": c.get("username") or ""})
    return out


def _recent_fb_comments() -> list[dict]:
    out = []
    since = db.now() - WINDOW
    for p in _get(f"{config.FB_PAGE_ID}/posts", fields="id,created_time", limit=25).get("data", []):
        for c in _get(f"{p['id']}/comments", fields="id,message,from,created_time", limit=50).get("data", []):
            t = _ts(c.get("created_time"))
            if t and t < since:
                continue
            if (c.get("from") or {}).get("id") == config.FB_PAGE_ID:
                continue  # the Page itself
            out.append({"id": c["id"], "platform": "fb", "media_id": p["id"], "text": c.get("message"), "username": ""})
    return out


def _private_reply(comment_id: str, text: str) -> str:
    """DM tied to the comment (same endpoint for Instagram and Facebook with a Page token). Returns their id."""
    r = _post(f"{config.FB_PAGE_ID}/messages", {"recipient": {"comment_id": comment_id}, "message": {"text": text}})
    return str(r.get("recipient_id") or "")


def _dm(recipient_id: str, text: str) -> None:
    _post(f"{config.FB_PAGE_ID}/messages", {"recipient": {"id": recipient_id}, "message": {"text": text}})


def _public_reply(c: dict) -> None:
    if not config.IGBOT_PUBLIC_REPLY:
        return
    try:
        _post(f"{c['id']}/replies" if c["platform"] == "ig" else f"{c['id']}/comments", message=config.IGBOT_PUBLIC_REPLY)
    except RuntimeError as e:  # the DM is what matters; a failed public reply is just logged
        log.warning("public reply failed: %s", e)


def _answer_since(platform: str, recipient_id: str, since) -> str | None:
    """Their newest DM to us after `since` (None = no answer yet)."""
    convs = _get(f"{config.FB_PAGE_ID}/conversations", platform="instagram" if platform == "ig" else "messenger",
                 user_id=recipient_id, fields="messages.limit(5){message,from,created_time}").get("data", [])
    for conv in convs:
        for msg in (conv.get("messages") or {}).get("data", []):  # newest first
            if str((msg.get("from") or {}).get("id")) != recipient_id:
                continue
            t = _ts(msg.get("created_time"))
            if t and t > since and (msg.get("message") or "").strip():
                return msg["message"].strip()
    return None


# ------------------------------------------------------------------ businesses
def _known_business(username: str):
    """A business we already have whose Instagram link is this account."""
    if not username:
        return None
    u = username.lower().strip("@")
    for b in db.q("SELECT * FROM businesses WHERE instagram_url IS NOT NULL AND stage NOT IN ('optout','paid') AND paid_at IS NULL"):
        m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", b["instagram_url"] or "")
        if m and m.group(1).lower() == u:
            return b
    return None


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 2} - {"the", "and", "llc", "inc"}


def _find_and_build(answer: str, who: str) -> tuple[str, str] | None:
    """Their answer ("Joe's Pizza, Tampa") -> (token, business name), only when the Google match is clear."""
    from . import local
    try:
        found = local.self_serve_search(answer, "", ip=f"igbot:{who}")
    except local.LookupLimited:
        return None
    asked = _words(answer)

    def fits(d: dict) -> bool:  # most of the business's name words are in what they wrote
        name = _words(d.get("name"))
        return bool(name) and len(name & asked) * 2 >= len(name) + 1 if len(name) > 1 else bool(name & asked)
    good = [d for d in found if fits(d)]
    if len({frozenset(_words(d["name"])) for d in good}) != 1:
        return None  # nothing fits, or two different businesses fit: a person checks instead of guessing
    near = [d for d in good if _words(d.get("address")) & asked]  # same name, several locations: their city
    pick = (near or good)[0]
    try:
        token = local.self_serve_build(pick["place_id"], ip=f"igbot:{who}")
    except local.LookupLimited:
        return None
    return token, pick["name"]


def _alert(title: str, line: str) -> None:
    from . import emailer
    try:
        emailer.notify(title, line, click=f"{config.ADMIN_URL}/admin/local", priority="high", tags="speech_balloon")
    except Exception:  # noqa: BLE001 - an alert must never break the bot
        log.warning("alert failed")


# ------------------------------------------------------------------ run
def _set(cid: str, **f) -> None:
    sets = ", ".join(f"{k}=?" for k in f)
    db.ex(f"UPDATE social_comments SET {sets}, updated_at=? WHERE comment_id=?", (*f.values(), db.iso(), cid))
    db.conn().commit()


def _handle_new(c: dict, stats: dict) -> None:
    b = _known_business(c["username"]) if c["platform"] == "ig" else None
    try:
        if b:
            from . import local
            if b["stage"] == "expired":  # a live link again, as when they look themselves up
                local.self_serve_build(b["place_id"], "igbot")
            name = ((local.lite_details(b) or {}).get("name") or "")  # names aren't stored (Google terms): fetched live
            rid = _private_reply(c["id"], preview_text(name, b["token"]))
            _set(c["id"], status="preview_sent", recipient_id=rid, business_token=b["token"])
            stats["preview_sent"] += 1
            _alert("Comment lead: preview sent", f"{name or 'A business on our list'} commented on our post and got their preview.")
        else:
            rid = _private_reply(c["id"], config.IGBOT_ASK_TEXT)
            _set(c["id"], status="asked", recipient_id=rid)
            stats["asked"] += 1
        _public_reply(c)
    except Exception as e:  # noqa: BLE001 - record and move on, never retry a private reply
        _set(c["id"], status="failed", error=str(e)[:300])
        stats["failed"] += 1


def _new_dm_requests() -> list[dict]:
    """People who messaged us first asking for one (no comment): newest message per conversation, last 23 h."""
    from .inbox import is_lead
    out = []
    ours = {str(config.FB_PAGE_ID), str(config.IG_USER_ID)}
    since = db.now() - ANSWER_WINDOW
    for platform, api in (("ig", "instagram"), ("fb", "messenger")):
        if platform == "ig" and not config.IG_USER_ID:
            continue
        convs = _get(f"{config.FB_PAGE_ID}/conversations", platform=api,
                     fields="messages.limit(3){id,message,from,created_time}", limit=25).get("data", [])
        for conv in convs:
            for msg in (conv.get("messages") or {}).get("data", []):  # newest first
                frm = msg.get("from") or {}
                if str(frm.get("id")) in ours:
                    break  # we spoke last: nothing new from them
                if platform == "ig" and is_lead(frm.get("username") or ""):
                    break  # a business Nikko wrote to: he answers them himself (inbox.py)
                t = _ts(msg.get("created_time"))
                if t and t >= since:
                    out.append({"id": f"dm:{msg.get('id')}", "platform": platform, "sender": str(frm.get("id")),
                                "username": frm.get("username") or "", "text": msg.get("message") or ""})
                break
    return out


def _handle_dm(m: dict, stats: dict) -> None:
    """Same as a comment, but answered as a normal DM (they messaged us, so we may reply within 24 h)."""
    b = _known_business(m["username"]) if m["platform"] == "ig" else None
    try:
        if b:
            from . import local
            if b["stage"] == "expired":  # a live link again, as when they look themselves up
                local.self_serve_build(b["place_id"], "igbot")
            name = ((local.lite_details(b) or {}).get("name") or "")
            _dm(m["sender"], preview_text(name, b["token"]))
            _set(m["id"], status="preview_sent", recipient_id=m["sender"], business_token=b["token"])
            stats["preview_sent"] += 1
            _alert("DM lead: preview sent", f"{name or 'A business on our list'} messaged us and got their preview.")
        else:
            _dm(m["sender"], config.IGBOT_ASK_TEXT)
            _set(m["id"], status="asked", recipient_id=m["sender"])
            stats["asked"] += 1
    except Exception as e:  # noqa: BLE001
        _set(m["id"], status="failed", error=str(e)[:300])
        stats["failed"] += 1


def _follow_up_answers(stats: dict) -> None:
    """People we asked: when they answer with their business, build + send their preview."""
    for r in db.q("SELECT * FROM social_comments WHERE status='asked' AND recipient_id IS NOT NULL AND recipient_id<>''"):
        asked_at = db.parse_iso(r["updated_at"])
        if asked_at and db.now() - asked_at > timedelta(days=8):
            _set(r["comment_id"], status="no_answer")
            continue
        try:
            answer = _answer_since(r["platform"], r["recipient_id"], asked_at)
        except Exception as e:  # noqa: BLE001
            log.warning("reading answers failed: %s", str(e)[:120])
            continue
        if not answer:
            continue
        built = _find_and_build(answer, r["recipient_id"])  # per-person limit, like a site visitor
        if not built:
            _set(r["comment_id"], status="needs_nikko")
            stats["needs_nikko"] += 1
            _alert("Comment lead: check this one", "Someone answered on Instagram/Facebook but the business wasn't clear. "
                   "Open the DMs and send their preview from /website-preview.")
            continue
        token, name = built
        try:
            _dm(r["recipient_id"], preview_text(name, token))
            _set(r["comment_id"], status="preview_sent", business_token=token)
            stats["preview_sent"] += 1
            _alert("Comment lead: preview sent", f"{name} asked on social and got their preview.")
        except Exception as e:  # noqa: BLE001
            _set(r["comment_id"], status="failed", error=str(e)[:300])
            stats["failed"] += 1


def run(max_sends: int = 50) -> dict:
    db.conn().executescript(SCHEMA)
    stats = {"enabled": config.IGBOT_ENABLED, "checked": 0, "matched": 0, "asked": 0, "preview_sent": 0,
             "needs_nikko": 0, "failed": 0, "dry_run": 0}
    if not config.META_PAGE_TOKEN or not config.FB_PAGE_ID:
        stats["skipped"] = "no META_PAGE_TOKEN / FB_PAGE_ID"
        return stats
    comments = _recent_ig_comments() if config.IG_USER_ID else []
    comments += _recent_fb_comments()
    sends = 0
    for c in comments:
        if db.q1("SELECT 1 x FROM social_comments WHERE comment_id=?", (c["id"],)):
            continue
        k = match(c["text"])
        if k and config.IGBOT_ENABLED and sends >= max_sends:
            continue  # over this run's cap: leave unrecorded, next run picks it up
        stats["checked"] += 1
        status = "skipped" if not k else ("sending" if config.IGBOT_ENABLED else "dry_run")
        db.ex("INSERT INTO social_comments (comment_id, platform, media_id, keyword, status, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?)", (c["id"], c["platform"], c["media_id"], k, status, db.iso(), db.iso()))
        db.conn().commit()
        if not k:
            continue
        stats["matched"] += 1
        if status == "dry_run":
            stats["dry_run"] += 1
            continue
        sends += 1
        _handle_new(c, stats)
    if config.IGBOT_ENABLED:
        _follow_up_answers(stats)  # before new DMs, so a fresh "MOCKUP" DM isn't read as someone's answer
        try:
            dms = _new_dm_requests()
        except Exception as e:  # noqa: BLE001
            log.warning("reading DMs failed: %s", str(e)[:120])
            dms = []
        for m in dms:
            if sends >= max_sends or not match_dm(m["text"]):
                continue
            if db.q1("SELECT 1 x FROM social_comments WHERE comment_id=? OR recipient_id=?", (m["id"], m["sender"])):
                continue  # already in a conversation with them (from a comment or an earlier DM)
            db.ex("INSERT INTO social_comments (comment_id, platform, keyword, status, recipient_id, created_at, updated_at) "
                  "VALUES (?,?,?,?,?,?,?)", (m["id"], m["platform"], match_dm(m["text"]), "sending", m["sender"],
                                             db.iso(), db.iso()))
            db.conn().commit()
            stats["dm_requests"] = stats.get("dm_requests", 0) + 1
            sends += 1
            _handle_dm(m, stats)
    return stats
