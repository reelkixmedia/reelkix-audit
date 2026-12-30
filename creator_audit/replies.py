"""Replies to every cold email (websites, ads, creators, clips), read from the Zoho mailbox they all answer to (only when
ZOHO_APP_PASSWORD is set). Creators and clips since 2026-12-15 (Nikko: "I shouldn't have to send you that information").

Nikko 2026-12-11: "a section in the email... if they want 1 or 2 changes right away". A form inside an email doesn't
work (Outlook can't send it, Gmail warns), so email 1 says "reply with 1 or 2 changes". Here each reply becomes:
  - "no thanks" / "stop" / "unsubscribe" / a polite no ("we'll have to pass")
                                           -> do-not-contact, preview taken down (what the footer promises)
  - an out-of-office or other robot answer -> ignored (the emails continue)
  - a bounce                               -> do-not-contact
  - anything else a person wrote           -> a change request in /admin/local/changes + a phone push; their
                                              email sequence stops (a reply ends it)
The other outreach engine reads the same inbox: it leaves replies to our Message-IDs (@websites.reelkix.com) alone.
Read-only IMAP (BODY.PEEK): nothing is marked read, moved or deleted. Logs and results carry counts only.
"""
from __future__ import annotations

import email
import email.policy
import html
import imaplib
import logging
import re
from datetime import timedelta
from email.utils import parseaddr

from . import clips, config, db, emailer, local, outreach

log = logging.getLogger("replies")
NO_THANKS = re.compile(r"^\W*(no,? thanks?|no thank you|not interested|unsubscribe|stop|remove( me| us)?|"
                       r"please remove|take (me|us) off|do not (contact|email)|don'?t (contact|email))\b", re.I)
# A polite no anywhere in their own words (2026-12-15: "we appreciate it, but we'll have to pass at this time" was not
# caught). Not used when they ask something: a question goes to Nikko as a reply (which stops the emails too).
DECLINE = re.compile(r"\b(have to|need to|going to|gonna|like to|decided to|(we|i)( will|'ll|'d)?( respectfully| kindly| just)?) "
                     r"pass\b(?! ((this|it|that|these)( \w+)? (along|on|to)|along|your|the|to|him|her|them)\b)|"
                     r"\bpass (on (this|the offer|your offer)|at this time|for now)\b|"
                     r"\b(not|no longer|aren't|isn't) (currently |really )?(interested|looking for|in need of|in the market)\b|"
                     r"\bno,? thank(s| you)\b|\b(respectfully|politely|must|have to|will|'ll) decline\b|"
                     r"\b(stop|quit) (emailing|contacting|sending)\b|\bunsubscribe\b|"
                     r"\b(remove|take) (me|us) (from|off)\b|\b(do not|don't) (contact|email) (me|us)\b", re.I)
OWN_DOMAINS = ("@reelkix.com", "@getreelkix.com", "@notify.reelkix.com")  # our own mail is never a business replying
AUTO_SUBJECT = re.compile(r"\b(out of (the )?office|automatic reply|auto(matic)?[- ]?reply|autoreply|away from|"
                          r"vacation|on leave|delivery status|undeliver|returned mail|mail delivery)\b", re.I)


BARE_NO = re.compile(r"^\W*(no|nope|nah)\W*$", re.I)
_SIGNED = re.compile(r"^(sent from|get outlook|--)|^(thanks|thank you|thx|((best|kind|warm) )?regards|best|sincerely)[\s,.!]*$", re.I)
_A_NAME = re.compile(r"^[-\u2013\u2014 ]*[A-Z][\w.'-]*$")


def bare_no(text: str) -> bool:
    """The whole reply is "No." (and at most a signature): "just reply no and I won't write again"."""
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    if not lines or "?" in text or not BARE_NO.match(lines[0]):
        return False
    return all(_SIGNED.match(x) for x in lines[1:]) or (len(lines) == 2 and bool(_A_NAME.match(lines[1])))


def said_no(text: str) -> bool:
    text = text.replace("\u2019", "'")
    return bool(NO_THANKS.search(text) or bare_no(text) or ("?" not in text and DECLINE.search(text)))


def _quoted_token(msg) -> str | None:
    """The preview token in the quoted email below a reply. Resend rewrites our Message-ID, and a colleague may answer
    from another address, so this link is often the only thing that says which business replied."""
    for part in msg.walk():
        if part.get_content_type() in ("text/plain", "text/html"):
            try:
                m = re.search(r"/b/([A-Za-z0-9_-]{20,})", part.get_content())
            except Exception:  # noqa: BLE001
                continue
            if m:
                return m.group(1)
    return None


def _quoted_email(msg):
    """The `emails` row a reply answers, by the unsubscribe link quoted below it: every cold email has its own."""
    for part in msg.walk():
        if part.get_content_type() in ("text/plain", "text/html"):
            try:
                toks = re.findall(r"/u/([A-Za-z0-9_-]{16,})", part.get_content())
            except Exception:  # noqa: BLE001
                continue
            for tok in dict.fromkeys(toks):
                e = db.q1("SELECT * FROM emails WHERE token=?", (tok,))
                if e:
                    return e
    return None


DELAYED = re.compile(r"action:\s*delayed|\bdelay(ed)?\b|\bwill (be )?(retr|keep|continue)", re.I)


def bounce_codes(body: str) -> set[str]:
    """The delivery status codes in a bounce mail: 5.1.1 = no such mailbox, 5.7.x = refused, 4.x.x = only delayed."""
    return set(re.findall(r"(?<![\d.])[45]\.\d\.\d{1,3}(?![\d.])", body))


def _text(msg) -> str:
    """The new part of a reply: plain text, without the quoted email below it."""
    part = msg.get_body(preferencelist=("plain", "html")) if msg.is_multipart() else msg
    try:
        raw = part.get_content() if part else ""
    except Exception:  # noqa: BLE001
        raw = ""
    if part is not None and part.get_content_type() == "text/html":
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", raw)
        raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    # the quote header may wrap over two lines; our own footer ('Reply "no thanks"') must never count as their words
    raw = re.split(r"(?m)^[>\s]*On [^\n]{5,160}(?:\n[^\n]{0,120})?\bwrote:|Not for you\? Reply", raw.replace("\r", ""), maxsplit=1)[0]
    raw = re.split(r"(?m)^[>\s]*You got this because ", raw, maxsplit=1)[0]   # the creator and clip footer
    out = []
    for line in raw.replace("\r", "").split("\n"):
        s = line.strip()
        if s.startswith(">") or re.match(r"^(On .{5,120} wrote:|-{2,} ?Original Message|_{5,}$|From: .+@)", s):
            break
        out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()[:1500]


def _business_for(refs: str, sender: str):
    kind, row = _target(refs, sender)
    return row if kind == "biz" else None


def _of_email(e):
    """The business, ad brand or creator/clip email an `emails` row was sent to."""
    if e["business_id"]:
        b = db.q1("SELECT * FROM businesses WHERE id=?", (e["business_id"],))
        return ("biz", b) if b else (None, None)
    if e["ad_brand_id"]:
        a = db.q1("SELECT * FROM ad_brands WHERE id=?", (e["ad_brand_id"],))
        return ("ad", a) if a else (None, None)
    if (e["prospect_id"] or e["clip_lead_id"]) and e["kind"] in emailer.OUTREACH_KINDS:
        return "mail", e
    return None, None


def _target(refs: str, sender: str, token: str | None = None, quoted=None):
    """("biz", business) | ("ad", ad_brand) | ("mail", creator or clip email) | (None, None): which of our pitches this
    message answers."""
    ids = re.findall(r"<[^>]+>", refs or "")
    ours = [i for i in ids if i.lower().endswith("@" + config.PITCH_MSGID_DOMAIN + ">")]
    if ours:
        marks = ",".join("?" * len(ours))
        r = db.q1(f"SELECT business_id, ad_brand_id FROM emails WHERE message_id IN ({marks}) "
                  "AND (business_id IS NOT NULL OR ad_brand_id IS NOT NULL) ORDER BY id LIMIT 1", tuple(ours))
        if r and r["business_id"]:
            return "biz", db.q1("SELECT * FROM businesses WHERE id=?", (r["business_id"],))
        if r and r["ad_brand_id"]:  # a spec product ad (adspec.py)
            return "ad", db.q1("SELECT * FROM ad_brands WHERE id=?", (r["ad_brand_id"],))
    if token and not sender.endswith(OWN_DOMAINS):
        b = db.q1("SELECT * FROM businesses WHERE token=? AND emails_sent>0", (token,))
        if b:
            return "biz", b
    if not sender.endswith(OWN_DOMAINS):
        e = quoted
        if not e and ids:
            e = db.q1(f"SELECT * FROM emails WHERE message_id IN ({','.join('?' * len(ids))}) ORDER BY id LIMIT 1", tuple(ids))
        if e:
            kind, row = _of_email(e)
            if row:
                return kind, row
    # a reply to some other email (the other engine's): not ours to handle. Resend puts its own amazonses.com ids on
    # our emails, so those are matched by sender below.
    if ids and not ours and not all(i.lower().endswith("amazonses.com>") for i in ids):
        return None, None
    if sender:
        b = db.q1("SELECT * FROM businesses WHERE lower(contact_email)=? AND emails_sent>0 ORDER BY id DESC LIMIT 1",
                  (sender,))
        if b:
            return "biz", b
        a = db.q1("SELECT * FROM ad_brands WHERE lower(contact_email)=? AND emails_sent>0 ORDER BY id DESC LIMIT 1",
                  (sender,))
        if a:
            return "ad", a
        e = db.q1("SELECT * FROM emails WHERE lower(to_email)=? AND status='sent' AND (prospect_id IS NOT NULL OR "
                  "clip_lead_id IS NOT NULL) AND kind IN ('outreach','outreach_followup','clip_pitch','clip_followup') "
                  "ORDER BY id DESC LIMIT 1", (sender,))
        if e:
            return "mail", e
    return None, None


def _creator_reply(e, sender: str, text: str) -> str:
    """A creator or a clip lead answered: a no opts them out, anything else stops their emails and goes to Nikko."""
    who = "clip pitch" if e["clip_lead_id"] else "channel audit email"
    if said_no(text):
        outreach.unsubscribe(e["token"], "replied no thanks")
        if sender and not emailer.is_dnc(sender):
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (sender, None, "replied no thanks", db.iso()))
        emailer.alert(f"A creator said no to a {who}", f"They won't be emailed again.\n\n{text}")
        return "optout"
    if e["clip_lead_id"]:
        l = db.q1("SELECT id, stage FROM clip_leads WHERE id=?", (e["clip_lead_id"],))
        if l and l["stage"] in ("approved", "emailed"):
            clips._set(l["id"], stage="replied", replied_at=db.iso(), reason="replied by email")
    if e["prospect_id"]:
        db.update("prospects", e["prospect_id"], {"replied_at": db.iso(), "updated_at": db.iso()})
    emailer.alert(f"A creator replied to a {who}", f"Their follow-ups are stopped. Answer them at {sender} (the reply is in "
                  f"the {config.ZOHO_ADDR} inbox).\n\n{text or '(empty reply)'}", push=f"A creator replied to a {who}")
    return "reply"


# An unsubscribe click reaches only the program whose link it was. Both programs read this mailbox, so each one mails
# the new addresses here under this subject, and the other one adds them to its own list (2026-12-16).
STOP_LIST = "Stop list"
SHARED = "stop list of our other emails"


def _read_stop_list(text: str) -> None:
    for addr in re.findall(r"(?m)^\s*([\w.+'-]*@[\w-]+\.[\w.-]+)\s*$", text):
        if not addr.lower().endswith(OWN_DOMAINS):
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (addr.lower(), None, SHARED, db.iso()))


def share_stops() -> int:
    """Mail the addresses that opted out here since the last list to the mailbox the outreach program reads too."""
    last = db.q1("SELECT MAX(created_at) t FROM emails WHERE kind='alert' AND status='sent' AND subject LIKE ?",
                 (STOP_LIST + "%",))["t"]
    rows = db.q("SELECT email FROM dnc WHERE email IS NOT NULL AND reason NOT LIKE 'hard bounce%' AND reason<>? "
                "AND created_at>=? ORDER BY id", (SHARED, last or ""))
    new = [r["email"] for r in rows if "@" in r["email"]]
    if not new:
        return 0
    text = ("Asked us to stop. The outreach program adds them to its own list by itself, nothing to do here.\n\n"
            + "\n".join(new) + "\n")
    emailer.send("alert", config.ZOHO_ADDR, f"{STOP_LIST} (websites): automatic, nothing to do", f"<pre>{html.escape(text)}</pre>", text)
    return len(new)


def handle(msg) -> str:
    """What one incoming message was: optout | auto | bounce | change | reply (a creator) | stop_list | other."""
    sender = parseaddr(msg.get("From", ""))[1].lower()
    subject = str(msg.get("Subject", ""))
    if sender.endswith(OWN_DOMAINS) and subject.startswith(STOP_LIST):
        part = msg.get_body(preferencelist=("plain",))
        _read_stop_list(part.get_content() if part else "")
        return "stop_list"
    refs = f"{msg.get('In-Reply-To', '')} {msg.get('References', '')}"
    if sender.startswith(("mailer-daemon", "postmaster")) or re.search(r"delivery status|undeliver", subject, re.I):
        body = str(msg)
        codes = bounce_codes(body)
        if codes and all(c.startswith("4") for c in codes) and DELAYED.search(f"{subject}\n{body}"):
            return "other"   # still being tried: not a bad address. Given up on (a full inbox) stays a bounce
        hit = 0
        for addr in set(a.lower() for a in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", body)):
            b = (db.q1("SELECT * FROM businesses WHERE lower(contact_email)=? AND emails_sent>0", (addr,))
                 or db.q1("SELECT * FROM ad_brands WHERE lower(contact_email)=? AND emails_sent>0", (addr,)))
            if b and not emailer.is_dnc(addr):
                db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                      (addr, None, "hard bounce (Zoho)", db.iso()))
                hit += 1
        return "bounce" if hit else "other"
    kind, b = _target(refs, sender, _quoted_token(msg), _quoted_email(msg))
    if not b:
        # the Recovery Engine's emails (same person, same mailbox): it reads its own replies, but a "stop" to one of
        # us holds for both lists (2026-12-15). Only a plain stop in a reply: newsletters talk about unsubscribing too.
        if (re.search(r"<[^>]+>", refs) and sender and not sender.endswith(OWN_DOMAINS) and not emailer.is_dnc(sender)
                and NO_THANKS.search(_text(msg))):
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (sender, None, "said stop to our other emails", db.iso()))
            return "optout"
        return "other"
    auto = (msg.get("Auto-Submitted", "no").lower() not in ("", "no") or msg.get("X-Autoreply")
            or msg.get("X-Autorespond") or AUTO_SUBJECT.search(subject))
    if auto:
        return "auto"
    text = _text(msg)
    if kind == "mail":
        return _creator_reply(b, sender, text)
    if kind == "ad":
        from . import adspec
        if said_no(text):
            adspec.optout(b, "replied no thanks")
            return "optout"
        db.update("ad_brands", b["id"], {"replied_at": db.iso(), "updated_at": db.iso()})
        adspec.add_request(b, "reply", text or "(empty reply)", from_email=sender,
                           msg_id=str(msg.get("Message-ID", ""))[:300] or None)
        return "change"
    # "No" to "Anything you'd change on it?" (the note after a visit, or a finished change) may mean they like it as it is.
    # Not in the second round: its one email asks for exactly that "no"
    unclear = bare_no(text) and local._col(b, "email_round") != 2 and (b["first_visit_at"] or db.q1("SELECT 1 FROM change_requests WHERE business_id=?", (b["id"],)))
    if said_no(text) and not unclear:
        local.optout(b, "replied no thanks")
        if sender and not emailer.is_dnc(sender):  # a colleague answered from another address: that one too
            db.ex("INSERT OR IGNORE INTO dnc (email, channel_id, reason, created_at) VALUES (?,?,?,?)",
                  (sender, None, "replied no thanks", db.iso()))
        emailer.alert("A business said no thanks", f"They won't be emailed again and their preview is down.\n\n{text}")
        return "optout"
    db.update("businesses", b["id"], {"replied_at": db.iso(), "updated_at": db.iso()})
    local.add_change_request(b, "reply", text or "(empty reply)", from_email=sender,
                             msg_id=str(msg.get("Message-ID", ""))[:300] or None)
    return "change"


def run(days: int = 14) -> dict:
    if not config.ZOHO_APP_PASSWORD:
        return {"skipped": "ZOHO_APP_PASSWORD not set (replies go to SUPPORT_EMAIL)"}
    stats: dict[str, int] = {}
    since = (db.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    conn = imaplib.IMAP4_SSL(config.ZOHO_IMAP_HOST, 993, timeout=30)
    try:
        conn.login(config.ZOHO_ADDR, config.ZOHO_APP_PASSWORD)
        for box in ("INBOX", "Spam"):   # a "no" the spam filter caught is still a no
            if conn.select(box, readonly=True)[0] == "OK":
                _read_box(conn, since, stats)
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    try:
        stats["stops_shared"] = share_stops()
    except Exception as e:  # noqa: BLE001  the replies are in; the list goes out with the next run
        log.warning("stop list not sent: %s", type(e).__name__)
    return stats


def _read_box(conn, since: str, stats: dict) -> None:
    _, data = conn.search(None, f'(SINCE "{since}")')
    for num in (data[0] or b"").split():
        _, hdr = conn.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
        head = email.message_from_bytes(hdr[0][1] if hdr and isinstance(hdr[0], tuple) else b"")
        mid = str(head.get("Message-ID", "")).strip()
        if not mid or db.q1("SELECT 1 FROM inbox_seen WHERE msg_id=?", (mid[:300],)):
            continue
        _, full = conn.fetch(num, "(BODY.PEEK[])")
        msg = email.message_from_bytes(full[0][1], policy=email.policy.default)
        try:
            kind = handle(msg)
        except Exception as e:  # noqa: BLE001  one odd message never stops the rest
            log.warning("reply not handled: %s", type(e).__name__)
            kind = "error"
        stats[kind] = stats.get(kind, 0) + 1
        if kind != "error":
            db.ex("INSERT OR IGNORE INTO inbox_seen (msg_id, created_at) VALUES (?,?)", (mid[:300], db.iso()))


def check() -> dict:
    """Go-live check for the pitch mailbox, sends nothing: logs in to Zoho SMTP (the sender) and IMAP (the reply
    reader), counts the inbox and the status codes in the last 3 days' bounce mails (codes only). (python -m creator_audit zoho-check)"""
    import smtplib
    if not config.ZOHO_APP_PASSWORD:
        return {"ok": False, "why": "ZOHO_APP_PASSWORD not set"}
    out = {"smtp": False, "imap": False}
    try:
        with smtplib.SMTP(config.ZOHO_SMTP_HOST, 587, timeout=30) as s:
            s.starttls()
            s.login(config.ZOHO_ADDR, config.ZOHO_APP_PASSWORD)
            out["smtp"] = True
    except Exception as e:  # noqa: BLE001
        out["smtp_error"] = type(e).__name__
    try:
        conn = imaplib.IMAP4_SSL(config.ZOHO_IMAP_HOST, 993, timeout=30)
        try:
            conn.login(config.ZOHO_ADDR, config.ZOHO_APP_PASSWORD)
            _, data = conn.select("INBOX", readonly=True)
            out["imap"], out["inbox_messages"] = True, int((data or [b"0"])[0] or 0)
            out["spam_folder"] = conn.select("Spam", readonly=True)[0] == "OK"
            conn.select("INBOX", readonly=True)
            since = (db.now() - timedelta(days=3)).strftime("%d-%b-%Y")
            _, got = conn.search(None, f'(SINCE "{since}" FROM "mailer-daemon")')
            out["bounce_codes"] = {}
            for num in (got[0] or b"").split():
                _, full = conn.fetch(num, "(BODY.PEEK[])")
                k = "+".join(sorted(bounce_codes(str(email.message_from_bytes(full[0][1], policy=email.policy.default))))) or "no code"
                out["bounce_codes"][k] = out["bounce_codes"].get(k, 0) + 1
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        out["imap_error"] = type(e).__name__
    from . import local
    out["sent_today_via_zoho"] = local._zoho_sent_today()
    out["ok"] = out["smtp"] and out["imap"]
    return out
