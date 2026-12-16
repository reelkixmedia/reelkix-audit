"""Email sending: SMTP when configured, otherwise .eml files in data/outbox.

Every email gets a row in `emails` with a token used for the open pixel, click
redirects and (for outreach) the one-click unsubscribe link.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import smtplib
import time
import urllib.parse
from datetime import timedelta
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from . import config, db, wording_lock

CLIP_KINDS = {"clip_pitch", "clip_followup"}
OUTREACH_KINDS = {"outreach", "outreach_followup"} | CLIP_KINDS
UNTRACKED = {"weekly", "alert"}
INVITE_KINDS = {"followup"}   # the 30/60-day re-audit invitation: an offer to a customer, so it has an opt-out


class SendBlocked(Exception):
    pass


class AlreadySent(SendBlocked):
    """This exact email (same address, subject and text) already went out: never send it twice (2026-12-07)."""

    def __init__(self, to: str, prior_id: int):
        super().__init__(f"{to} already got this exact email (email #{prior_id})")
        self.prior_id = prior_id


FIRST_KINDS = {"outreach", "clip_pitch"}   # a first pitch is the same email if address + subject match


def body_hash(subject: str, text: str) -> str:
    norm = re.sub(r"\s+", " ", f"{subject}\n{text}").strip().lower()
    return hashlib.sha256(norm.encode()).hexdigest()[:32]


def prior_copy(kind: str, to: str, subject: str, bhash: str):
    """The earlier row for this exact email to this address, if any (sent, or pending = may have gone out)."""
    row = db.q1("SELECT id FROM emails WHERE lower(to_email)=lower(?) AND body_hash=? AND status IN ('sent','pending') "
                "ORDER BY id LIMIT 1", (to, bhash))
    if row is None and kind in FIRST_KINDS:   # rows from before body_hash existed: match a first pitch by subject
        row = db.q1("SELECT id FROM emails WHERE lower(to_email)=lower(?) AND kind=? AND subject=? "
                    "AND status IN ('sent','pending') ORDER BY id LIMIT 1", (to, kind, subject))
    return row


def duplicate_report(days: int = 7) -> list[dict]:
    """Outreach addresses that got the same exact email more than once in the last `days` (should always be [])."""
    since = db.iso(db.now() - timedelta(days=days))
    kinds = ",".join("?" * len(OUTREACH_KINDS))
    rows = db.q(f"SELECT lower(to_email) addr, subject, COUNT(*) n FROM emails WHERE status='sent' AND created_at>=? "
                f"AND kind IN ({kinds}) AND body_hash IS NOT NULL GROUP BY lower(to_email), subject, body_hash "
                f"HAVING COUNT(*)>1", (since, *sorted(OUTREACH_KINDS)))
    return [dict(r) for r in rows]


def duplicate_watch() -> dict:
    """Scheduler backstop: if any business/creator got the same email twice, alert the admin (once a day)."""
    dups = duplicate_report()
    if not dups:
        return {"duplicates": 0}
    today = db.now().date().isoformat()
    if not db.q1("SELECT 1 FROM emails WHERE kind='alert' AND subject LIKE ? AND created_at>=?",
                 ("%duplicate outreach emails%", today)):
        lines = "\n".join(f"{d['addr']}  x{d['n']}  {d['subject']}" for d in dups[:50])
        alert(f"ALERT: duplicate outreach emails ({len(dups)})",
              "These addresses got the same exact email more than once in the last 7 days:\n\n" + lines)
    return {"duplicates": len(dups)}


def wording_watch() -> dict:
    """Once a day: tell the admin which texts in this version nobody has fact-checked yet."""
    if not config.WORDING_GATE:
        return {"off": True}
    try:
        lanes = wording_lock.load()["lanes"]
    except Exception:  # noqa: BLE001
        lanes = {}
    open_ = {l: len(wording_lock.unchecked(l)) for l in lanes}
    open_ = {l: n for l, n in open_.items() if n}
    if open_ or not lanes:
        lines = "\n".join(f"{l}: {n} sentences ({'emails stopped' if lanes[l]['mode'] != 'report' else 'still going out'})"
                          for l, n in open_.items()) or "The list of checked wording is missing: all cold emails are stopped."
        if not db.q1("SELECT 1 FROM emails WHERE kind='alert' AND subject LIKE ? AND created_at>=?",
                     ("%not fact-checked%", db.now().date().isoformat())):
            alert("Wording not fact-checked yet", lines)
    return open_


def is_dnc(email: str | None, channel_id: str | None = None) -> bool:
    # "@smithhomes.com" on the list = nobody at that company (they said no to a message sent by hand, social.py)
    if email and db.q1("SELECT 1 FROM dnc WHERE lower(email) IN (?,?)", (email.lower(), "@" + email.lower().split("@")[-1])):
        return True
    if channel_id and db.q1("SELECT 1 FROM dnc WHERE channel_id=?", (channel_id,)):
        return True
    return False


def _track_links(html: str, tok: str) -> str:
    def sub(m):
        url = m.group(1)
        if url.startswith((f"{config.BASE_URL}/u/", config.link("/u/"))) or url.startswith("mailto:"):
            return m.group(0)
        target = urllib.parse.quote(url, safe="")
        return 'href="' + config.link(f"/c/{tok}?u={target}") + '"'
    return re.sub(r'href="([^"]+)"', sub, html)


def _address_from(tok: str) -> str:
    """Where we found the address this email goes to: twitch | kick | youtube | podcast | description | site | other."""
    e = db.q1("SELECT prospect_id, clip_lead_id FROM emails WHERE token=?", (tok,))
    if e and e["clip_lead_id"]:
        l = db.q1("SELECT feed_url FROM clip_leads WHERE id=?", (e["clip_lead_id"],))
        feed = (l["feed_url"] or "").lower() if l else ""
        m = re.search(r"(?:^|[/.])(twitch\.tv|kick\.com|youtube\.com)/", feed)
        return m.group(1).split(".")[0] if m else "podcast" if feed else "other"
    p = db.q1("SELECT contact_source FROM prospects WHERE id=?", (e["prospect_id"],)) if e and e["prospect_id"] else None
    src = ((p["contact_source"] if p else "") or "").lower()
    return "description" if "channel description" in src else "site" if src.startswith("published on their website") else "other"


def _footer_html(kind: str, tok: str) -> str:
    if kind in CLIP_KINDS:
        where = {"twitch": "on your Twitch page", "kick": "on your Kick page",
                 "youtube": "on your YouTube channel or a page linked there",
                 "podcast": "in your podcast's public feed or on its website"}.get(_address_from(tok), "online") \
            if config.CORRECTED_WORDING else "in your podcast's public feed"
        return (f'<hr style="border:none;border-top:1px solid #ddd;margin:28px 0 12px">'
                f'<p style="font-size:12px;color:#888;line-height:1.5">You got this because this address is listed '
                f'{where}. One email plus at most {config.CLIP_MAX_FOLLOWUPS} short follow-ups, then we stop.<br>'
                f'<a href="{config.link(f"/u/{tok}")}" style="color:#888">Unsubscribe</a> · {config.BRAND} · {config.BUSINESS_ADDRESS}</p>')
    if kind in OUTREACH_KINDS:
        where = {"description": "in your channel description",
                 "site": "on the website linked in your channel description"}.get(_address_from(tok), "online") \
            if config.CORRECTED_WORDING else "on your own site"
        return (f'<hr style="border:none;border-top:1px solid #ddd;margin:28px 0 12px">'
                f'<p style="font-size:12px;color:#888;line-height:1.5">You got this because your channel came up in our '
                f'scan of public YouTube channels and your email is published {where}. One email plus at most '
                f'{config.OUTREACH_MAX_FOLLOWUPS} short follow-up{"s" if config.OUTREACH_MAX_FOLLOWUPS != 1 else ""}, then we stop.<br>'
                f'<a href="{config.link(f"/u/{tok}")}" style="color:#888">Unsubscribe</a> · {config.BRAND} · {config.BUSINESS_ADDRESS}</p>')
    if kind in UNTRACKED:
        return ""
    stop = f'<a href="{config.link(f"/u/{tok}")}" style="color:#888">Unsubscribe</a> · ' if kind in INVITE_KINDS else ""
    return (f'<hr style="border:none;border-top:1px solid #ddd;margin:28px 0 12px">'
            f'<p style="font-size:12px;color:#888">{config.BRAND} · {config.BUSINESS_ADDRESS} · {stop}'
            f'<a href="{config.link("/delete-my-data")}" style="color:#888">Delete my data</a></p>')


def _footer_business_html(tok: str) -> str:
    """Approved by Nikko 2026-12-11 (Email_Signature_DRAFT_v1): no "This is a sales email" banner or gray rule. The
    three things CAN-SPAM needs stay, in plain words: it's an offer, a working opt-out, a postal address."""
    return ('<p style="margin-top:20px;font-size:12px;color:#8a8a8a;line-height:1.5">Not for you? Reply "no thanks" '
            "and I won't write again, or "
            f'<a href="{config.link(f"/u/{tok}")}" style="color:#8a8a8a">unsubscribe</a>.'
            f"<br>An offer from {config.BRAND} · {config.BUSINESS_ADDRESS}</p>")


def _footer_business_text(tok: str) -> str:
    return (f"\n\nNot for you? Reply \"no thanks\" and I won't write again, or unsubscribe: {config.BASE_URL}/u/{tok}\n"
            f"An offer from {config.BRAND} · {config.BUSINESS_ADDRESS}\n")


def _footer_text(kind: str, tok: str) -> str:
    if kind in CLIP_KINDS:
        where = {"twitch": "on your Twitch page", "kick": "on your Kick page",
                 "youtube": "on your YouTube channel or a page linked there",
                 "podcast": "in your podcast's public feed or on its website"}.get(_address_from(tok), "online") \
            if config.CORRECTED_WORDING else "in your podcast's public feed"
        return (f"\n\n--\nYou got this because this address is listed {where}.\n"
                f"Unsubscribe: {config.BASE_URL}/u/{tok}\n{config.BRAND}, {config.BUSINESS_ADDRESS}\n")
    if kind in OUTREACH_KINDS:
        return f"\n\n--\nUnsubscribe: {config.BASE_URL}/u/{tok}\n{config.BRAND}, {config.BUSINESS_ADDRESS}\n"
    if kind in UNTRACKED:
        return ""
    stop = f"Unsubscribe: {config.BASE_URL}/u/{tok}\n" if kind in INVITE_KINDS else ""
    return f"\n\n--\n{stop}{config.BRAND}, {config.BUSINESS_ADDRESS}\n"


def block_dead_domain(to: str) -> bool:
    """True when no mail can arrive at this address's domain; it goes on do-not-contact so no engine here tries it."""
    from . import mailcheck
    if not mailcheck.dead(to):
        return False
    db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
          (to.strip().lower(), None, mailcheck.REASON, db.iso()))
    return True


def wording_hold(*lanes: str) -> str:
    """Why emails of these lanes have to wait, or "" (Nikko 2026-12-15: nothing goes out that wasn't fact-checked).
    Only lanes set to "hold" in wording_approved.json stop; WORDING_GATE=false switches the stop off (tests)."""
    if not config.WORDING_GATE:
        return ""
    return next((w for w in map(wording_lock.hold, lanes) if w), "")


# what a cold email says, and the pages it leads to
COLD_LANES = {"website": ("website", "preview", "assistant"), "creator": ("creator",), "clips": ("clips",),
              "ads": ("ads",)}


def _cold_lane(kind: str, business: bool, channel_id: str | None) -> str | None:
    if kind not in OUTREACH_KINDS:
        return None
    if kind in CLIP_KINDS:
        return "clips"
    return ("ads" if (channel_id or "").startswith("ad:") else "website") if business else "creator"


def reply_inbox(kind: str) -> str | None:
    """Where answers to an email sent through Resend go. Cold emails: the Zoho mailbox replies.py reads, so a "no" opts
    them out by itself (2026-12-15). Customers' emails: SUPPORT_EMAIL, which Nikko reads."""
    if kind in OUTREACH_KINDS and config.ZOHO_APP_PASSWORD:
        return config.ZOHO_ADDR
    return config.SUPPORT_EMAIL or None


def send(kind: str, to: str, subject: str, html: str, text: str, *, attachments: list[Path] | None = None,
         prospect_id: int | None = None, job_id: int | None = None, order_id: int | None = None,
         channel_id: str | None = None, clip_lead_id: int | None = None, reply_to: str | None = None,
         from_addr: str | None = None, business: bool = False, track: bool = True, smtp: dict | None = None,
         in_reply_to: str | None = None, msgid_domain: str = "reelkix.com") -> int:
    """business=True: a local-business pitch. No open pixel and no click redirect (tracking lowers replies and the
    preview page records the visit anyway), and the short opt-out footer.
    smtp: another mailbox for this one email ({host, port, user, password, via}), e.g. the Zoho inbox.
    in_reply_to: the Message-ID of our earlier email, so a follow-up is a real reply in the same thread."""
    if kind in OUTREACH_KINDS and is_dnc(to, channel_id):
        raise SendBlocked(f"{to} is on the do-not-contact list")
    lane = _cold_lane(kind, business, channel_id)
    why = wording_hold(*COLD_LANES[lane]) if lane else ""
    if why:
        raise SendBlocked(f"waiting for the fact check: {why}")
    if not (smtp or config.SMTP_HOST) and not config.OUTBOX_ALLOWED:
        raise SendBlocked("Email is not set up yet (SMTP_HOST is blank)")
    if kind in OUTREACH_KINDS and block_dead_domain(to):
        raise SendBlocked("the address's domain can't receive mail")
    bhash = body_hash(subject, text)
    if kind in OUTREACH_KINDS:
        prior = prior_copy(kind, to, subject, bhash)
        if prior is not None:
            raise AlreadySent(to, prior["id"])
    tok = db.token(16)
    row = {"token": tok, "kind": kind, "to_email": to, "subject": subject, "prospect_id": prospect_id,
           "job_id": job_id, "order_id": order_id, "status": "pending", "created_at": db.iso(), "body_hash": bhash}
    if clip_lead_id is not None:
        row["clip_lead_id"] = clip_lead_id
    message_id = make_msgid(domain=msgid_domain)
    row["message_id"] = message_id
    if smtp and smtp.get("via"):
        row["via"] = smtp["via"]
    eid = db.insert("emails", row)
    body_html = html
    if kind not in UNTRACKED and not business and track:
        body_html = _track_links(body_html, tok)
        body_html += f'<img src="{config.BASE_URL}/o/{tok}.gif" width="1" height="1" alt="" style="display:none">'
    body_html = (f'<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;font-size:15px;'
                 f'line-height:1.6;color:#1a1a1a;max-width:560px">{body_html}'
                 f'{_footer_business_html(tok) if business else _footer_html(kind, tok)}</div>')

    msg = EmailMessage()
    msg["From"] = from_addr or (config.OUTREACH_FROM if kind in OUTREACH_KINDS else config.MAIL_FROM)
    msg["To"] = to
    if not reply_to and kind not in UNTRACKED and not smtp:  # another mailbox (Zoho) gets its own replies
        # the From domain (notify.reelkix.com) has no inbox: without this, "yes"/"no thanks" replies bounced (12-07),
        # and so did customers' answers to "reply to this email" (12-15)
        reply_to = reply_inbox(kind)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    if kind in OUTREACH_KINDS | INVITE_KINDS:
        msg["List-Unsubscribe"] = f"<{config.BASE_URL}/u/{tok}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(text + (_footer_business_text(tok) if business else _footer_text(kind, tok)))
    msg.add_alternative(body_html, subtype="html")
    for a in attachments or []:
        msg.add_attachment(Path(a).read_bytes(), maintype="application", subtype="pdf", filename=Path(a).name)

    try:
        if smtp:
            with smtplib.SMTP(smtp["host"], int(smtp.get("port") or 587), timeout=30) as s:
                s.starttls()
                s.login(smtp["user"], smtp["password"])
                s.send_message(msg)
        elif config.SMTP_HOST:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
                if config.SMTP_TLS:
                    s.starttls()
                if config.SMTP_USER:
                    s.login(config.SMTP_USER, config.SMTP_PASSWORD)
                s.send_message(msg)
        else:
            safe = re.sub(r"[^\w.@-]", "_", to)
            (config.OUTBOX_DIR / f"{eid:05d}_{kind}_{safe}.eml").write_bytes(bytes(msg))
        db.update("emails", eid, {"status": "sent"})
    except Exception as e:  # noqa: BLE001
        db.update("emails", eid, {"status": "failed", "error": str(e)[:500]})
        raise
    return eid


def alert(subject: str, text: str, push: str | None = None, click: str | None = None, *, priority: str = "default",
          tags: str = "bell", actions: list[tuple[str, str]] | None = None) -> None:
    """Email the admin; with `push`, also a phone notification on the ntfy topic (sign-ups, hot leads, sales).
    The push carries only the short `push` line (business name + what happened), never buyer emails.
    priority: min | low | default | high | urgent. actions: up to 3 (label, url) buttons on the notification."""
    if config.ADMIN_EMAIL:
        try:
            send("alert", config.ADMIN_EMAIL, f"[{config.PRODUCT_NAME}] {subject}", f"<pre>{text}</pre>", text)
        except Exception:  # noqa: BLE001
            pass
    if push:
        notify(subject, push, click=click, priority=priority, tags=tags, actions=actions)


def notify(title: str, line: str, *, click: str | None = None, priority: str = "default", tags: str = "bell",
           actions: list[tuple[str, str]] | None = None) -> bool:
    """Phone push through ntfy.sh (free; the ntfy app subscribed to NTFY_TOPIC). False when off or it failed."""
    if not config.NTFY_TOPIC:
        return False
    import requests

    def ascii_(s: str) -> str:
        return s.encode("ascii", "replace").decode()
    headers = {"Title": ascii_(title)[:200], "Tags": tags, "Priority": priority}
    if click:
        headers["Click"] = click
    if actions:  # ntfy "view" buttons: label, url (commas/semicolons would break the header format)
        headers["Actions"] = "; ".join(f"view, {ascii_(re.sub(r'[,;]', ' ', label))}, {url}, clear=true"
                                       for label, url in actions[:3])
    try:
        r = requests.post(f"https://ntfy.sh/{config.NTFY_TOPIC}", data=line[:1000].encode("utf-8"), headers=headers,
                          timeout=8)
        return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ bounces + complaints (Resend webhook)
def webhook_ok(secret: str, headers, body: bytes, tolerance: int = 300) -> bool:
    """Svix-style signature check used by Resend: HMAC-SHA256 of "id.timestamp.body" with the base64 secret."""
    mid, ts, sigs = headers.get("svix-id"), headers.get("svix-timestamp"), headers.get("svix-signature")
    if not (secret and mid and ts and sigs):
        return False
    try:
        if abs(time.time() - int(ts)) > tolerance:
            return False
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except (ValueError, TypeError):
        return False
    want = base64.b64encode(hmac.new(key, f"{mid}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(want, s.split(",", 1)[-1]) for s in sigs.split())


def on_mail_event(ev: dict) -> dict:
    """email.bounced (Permanent) / email.complained -> do-not-contact, so follow-ups and new pitches skip them.
    Transient bounces (full inbox, server busy) are left alone."""
    kind, data = ev.get("type"), ev.get("data") or {}
    if kind == "email.bounced":
        b = data.get("bounce") or {}
        if str(b.get("type", "")).lower() != "permanent":
            return {"ignored": f"bounce type {b.get('type')}"}
        reason = f"hard bounce: {(b.get('subType') or b.get('message') or '')}"[:200]
    elif kind == "email.complained":
        reason = "marked as spam"
    else:
        return {"ignored": kind}
    to = data.get("to") or []
    added = 0
    for addr in [to] if isinstance(to, str) else to:
        addr = (addr or "").strip().lower()
        if addr and not is_dnc(addr):
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (addr, None, reason, db.iso()))
            added += 1
    return {"dnc_added": added, "reason": reason}
