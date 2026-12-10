"""The website assistant (Nikko 2026-12-09: "build it, fixed answers until first sale").

A chat button on every preview and every paid site. It answers from FIXED answers built from what the page already
says (hours, services, address, phone, the FAQ, the trust facts their own site or Google gave us), so it never
makes a claim the page doesn't, and it costs nothing to run: no AI, no per-message fees. Anything it can't answer
becomes a message: the visitor leaves their name, number and what they need, and on a paid site that lands in the
owner's inbox right away, with one reminder if it isn't marked handled.

On a preview (/m/<token>) nothing a visitor types is sent or stored: the first time someone tries it we only note
that it was tried and push that to Nikko's phone (an owner playing with their preview is a hot lead).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta

from markupsafe import escape

from . import config, db, emailer

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
STOP = set("a an the and or of for to in on at by is are am be do does did you your yours we our us i me my it its "
           "can could will would should may might what whats how when where which who why there any some get got "
           "have has need want with about from this that these those first ahead just please much many really also "
           "if so as up out than then into".split())


GENERIC_BLURBS = {"Call us for details and pricing.", "Call us and ask what we offer."}  # copywriter fallbacks
ORDER = ["hours", "price", "svc", "where", "area", "book", "urgent", "licensed", "warranty", "reviews", "story", "pay",
         "faq", "person", "services", "contact", "hello", "thanks"]


def norm(text: str) -> str:
    """Lowercase words with simple plurals removed: the same rule runs in the page's script (see site2.html)."""
    words = re.sub(r"[^a-z0-9/ ]+", " ", (text or "").lower().replace("'", "")).split()
    return " ".join(w[:-3] + "y" if len(w) > 4 and w.endswith("ies") else
                    w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def _kw(*words: str) -> list[str]:
    return sorted({norm(w) for w in words if norm(w)})


def _content_words(text: str) -> list[str]:
    return [w for w in norm(text).split() if len(w) >= 3 and w not in STOP]


def knowledge(c: dict, *, mode: str, post: str = "") -> dict:
    """Everything the chat button knows, from the page's own content `c` (copywriter.build output).
    mode: preview | staff | live. post: where a message (live) or the "tried it" note (preview) is sent."""
    name, phone, tel, maps = c["name"], c.get("phone"), c.get("phone_href"), c.get("maps_uri")
    trust = {t["text"] for t in c.get("trust") or []}
    call = f", or call {phone}" if phone else ""
    ask = (f"That's a good question for the team. Call {phone}, or leave a message and they'll get back to you."
           if phone else "That's a good question for the team. Leave a message and they'll get back to you.")
    leave = f"Leave your name and number and we'll get back to you{call}."
    call_link = ["Call now", tel] if tel else None
    services = [s for s in c.get("services") or [] if s.get("name") and s["name"] != "Our services"]
    topics: list[dict] = []

    def add(tid, kw, answer, *, lead=False, link=None, form=False):
        topics.append({"id": tid, "kw": kw, "a": answer, "lead": lead, "link": link, "form": form})

    hours = [h for h in c.get("hours") or [] if ":" in h]
    add("hours", _kw(*DAYS, "hour", "open", "opening", "close", "closing", "closed", "today", "tonight", "tomorrow",
                     "weekend", "holiday", "what time", "when are you", "late", "early"),
        "" if hours else (f"Call {phone} for today's hours." if phone else
                          "Leave a message and we'll get back to you with today's hours."), lead=not hours and not phone)
    if services:
        names = [s["name"] for s in services]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1].lower()
        add("services", _kw("service", "offer", "provide", "what do you do", "menu", "option", "specialize",
                            "specialty", "kind of work", "type of work"),
            f"We offer {listed}. " + ("Call us for exact prices and availability." if phone else
                                       "Leave a message for exact prices and availability."), lead=True)
        for i, s in enumerate(services):
            words = _content_words(s["name"])
            if words:
                blurb = (s.get("blurb") or "").strip()
                said = (f"Yes, we do {s['name'][0].lower() + s['name'][1:]}." if not blurb or blurb in GENERIC_BLURBS
                        else f"{s['name']}: {blurb if blurb.endswith(('.', '!', '?')) else blurb + '.'}")
                add(f"svc{i}", sorted(set(words) | {norm(s["name"])}), f"{said} {leave}", lead=True)
    free = "Free estimates" in trust
    add("price", _kw("price", "pricing", "cost", "how much", "quote", "estimate", "charge", "rate", "fee", "cheap",
                     "expensive", "afford", "budget", "discount", "deal", "special", "coupon"),
        ("We offer free estimates. " if free else "Prices depend on what you need. ")
        + f"Leave your name and number and we'll get back to you with a price{call}.", lead=True)
    addr = c.get("address")
    add("where", _kw("where", "address", "located", "location", "directions", "direction", "find you", "map",
                     "get there", "parking"),
        f"We're at {addr}." if addr else (f"Call {phone} for directions." if phone else ask),
        link=["Get directions", maps] if maps and addr else call_link)
    if c.get("city"):
        add("area", _kw("serve", "service area", "come to", "travel", "what area", "near me", "nearby", "my area",
                        "my town", "my city", "cover", "local"),
            f"We're local to {c['city']}. {leave.replace('get back to you', 'let you know if we cover your area')}",
            lead=True)
    email = c.get("email")
    add("contact", _kw("phone", "call", "number", "contact", "reach", "talk", "speak", "text", "email", "e mail"),
        " ".join(x for x in [f"Call us at {phone}." if phone else "", f"Email us at {email}." if email else "",
                             "" if phone or email else "Leave a message and we'll get back to you."] if x),
        link=call_link, lead=not phone)
    walk = "Walk-ins welcome" in trust
    add("book", _kw("appointment", "book", "booking", "schedule", "available", "availability", "reserve",
                    "reservation", "walk in", "walkin", "come in", "come out", "come by", "slot", "opening for",
                    "set up a time", "someone come", "send someone"),
        ("Walk-ins are welcome. " if walk else "")
        + (f"Call {phone} to check availability, or leave your name and number and we'll get back to you."
           if phone else "Leave your name and number and we'll get back to you to set a time."), lead=True,
        link=call_link)
    add("urgent", _kw("emergency", "urgent", "asap", "24/7", "right now", "immediately", "same day", "after hour",
                      "middle of the night", "flood", "leak", "broke down", "no heat", "no ac"),
        (f"Yes, we offer emergency service. Call {phone} now." if phone else
         "Yes, we offer emergency service. Leave your number and we'll call you back.")
        if "Emergency service" in trust else ask, link=call_link, lead=True)
    lic = [x.lower() for x in ("Licensed", "Insured") if x in trust]
    add("licensed", _kw("license", "licensed", "insured", "insurance", "bonded", "certified", "certification"),
        f"Yes, we're {' and '.join(lic)}." if lic else ask, lead=not lic)
    add("warranty", _kw("warranty", "guarantee", "guaranteed"),
        f"Yes, our work is guaranteed. Ask us for the details{call}." if "Work guaranteed" in trust else ask,
        lead=True)
    rating, reviews = c.get("rating"), c.get("reviews") or 0
    if rating and reviews >= 5:
        add("reviews", _kw("review", "rating", "rated", "star", "reputation", "any good", "are you good", "trust",
                           "recommend"),
            f"We're rated {rating:.1f} stars from {reviews:,} Google reviews.",
            link=["Read the reviews", maps] if maps else None)
    since = next((t for t in trust if re.fullmatch(r"Since \d{4}", t)), None)
    fam = "Family-owned" in trust
    if since or fam:
        add("story", _kw("how long", "since", "year", "experience", "established", "history", "family", "owned",
                         "who are you", "about you", "tell me about"),
            " ".join(x for x in [f"We've been serving the area since {since[6:]}." if since else "",
                                 "We're family-owned." if fam else ""] if x))
    add("pay", _kw("pay", "payment", "card", "cash", "credit", "debit", "venmo", "zelle", "financing", "finance",
                   "pay you"), ask, lead=True)
    for i, f in enumerate(c.get("faqs") or []):
        if "open" in f["q"].lower() and hours:
            continue  # the hours answer covers it, with today's hours
        words = _content_words(f["q"])
        if words:
            add(f"faq{i}", sorted(set(words)), f["a"])
    add("person", _kw("human", "person", "someone", "real person", "manager", "owner", "staff", "callback",
                      "call back", "call me", "contact me", "get back to me", "leave a message", "message"),
        "Sure. Leave your name, the best number or email, and what you need.", form=True)
    add("hello", _kw("hi", "hello", "hey", "good morning", "good afternoon", "good evening", "yo"),
        "Hi! Ask me about our hours, services or location, or leave a message for the team.")
    add("thanks", _kw("thank", "thanks", "thx", "ty", "ok", "okay", "great", "cool", "perfect", "bye"),
        "You're welcome! Anything else I can help with?")
    # ties go to the more specific answer ("emergency service?" is about emergencies, not the service list)
    topics.sort(key=lambda t: ORDER.index(re.sub(r"\d+$", "", t["id"])))
    live = mode == "live"
    return {
        "mode": mode, "post": post if mode != "staff" else "", "name": name, "phone": phone, "tel": tel,
        "hours": hours, "topics": topics,
        "greet": f"Hi! I can answer quick questions about {name}, or pass a message to the team.",
        "tease": f"Questions? Ask {name}.",
        "chips": [x for x in [["hours", "Hours"], ["services", "Services"] if services else None,
                              ["price", "Prices"], ["where", "Location"], ["person", "Leave a message"]] if x],
        "fallback": f"I don't have that answer here, but the team does. {leave}",
        "consent": f"By sending, you agree that {name} may contact you about your request.",
        "done": ("Thanks, {first}! Your message is with the team, and they'll get back to you as soon as they can."
                 + (f" If it's urgent, call {phone}." if phone else "")) if live else
                ("That's how it works! On your live site, this message goes straight to your inbox with the "
                 "customer's name and number. This is a preview, so nothing was sent."),
        "fail": "Sorry, that didn't send." + (f" Please call {phone}." if phone else " Please try again in a minute."),
    }


# ------------------------------------------------------------------ previews: note that the owner tried it
def record_try(b, kind: str) -> bool:
    """First use of the assistant on this business's preview: note it and push it. Nothing typed is sent here."""
    if b["assistant_tried_at"]:
        return False
    db.ex("UPDATE businesses SET assistant_tried_at=?, updated_at=? WHERE id=? AND assistant_tried_at IS NULL",
          (db.iso(), db.iso(), b["id"]))
    staff_link = config.link(f"/b/{b['token']}?staff=1")
    what = "left a test message with" if kind == "lead" else "asked a question on"
    emailer.alert(f"Assistant tried: {b['category']} in {b['city']}",
                  f"Someone {what} the website assistant on their preview ({b['category']}, {b['city']}).\n"
                  f"Emails sent so far: {b['emails_sent']}. Preview: {staff_link}",
                  push=f"Someone {what} the assistant on a {b['category']} preview in {b['city']}", click=staff_link,
                  priority="high", tags="speech_balloon", actions=[("See their preview", staff_link)])
    return True


# ------------------------------------------------------------------ paid sites: messages to the owner
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[a-z]{2,}$", re.I)


def enabled_for(site) -> bool:
    """Included with every website while config.ASSISTANT_ENABLED; the admin can switch it off per site."""
    return bool(config.ASSISTANT_ENABLED and (site["assistant"] is None or site["assistant"]))


def _owner_email(site) -> str | None:
    o = db.q1("SELECT email FROM orders WHERE id=?", (site["order_id"],)) if site["order_id"] else None
    return (o["email"] if o and o["email"] else None) or json.loads(site["content_json"] or "{}").get("owner_email")


def _ip_hash(ip: str) -> str:
    return hashlib.sha256(f"{config.ADMIN_PASSWORD}:{ip}".encode()).hexdigest()[:16]


def take_lead(site, name: str, contact: str, message: str, honeypot: str, ip: str) -> tuple[dict, int]:
    """A visitor's message from a paid site. Returns (json, status)."""
    if not site or site["status"] != "live" or not enabled_for(site):
        return {"ok": False, "error": "not found"}, 404
    name, contact, message = name.strip()[:80], contact.strip()[:120], message.strip()[:1000]
    if honeypot.strip():
        return {"ok": True}, 200  # a bot filled the hidden field: pretend it worked, keep nothing
    digits = re.sub(r"\D", "", contact)
    if len(name) < 2 or not (EMAIL_RE.match(contact) or 7 <= len(digits) <= 15):
        return {"ok": False, "error": "Please add your name and a phone number or email."}, 400
    iph = _ip_hash(ip)
    hour_ago = db.iso(db.now() - timedelta(hours=1))
    if db.q1("SELECT COUNT(*) AS n FROM site_leads WHERE ip_hash=? AND created_at>=?", (iph, hour_ago))["n"] >= 5 or \
            db.q1("SELECT COUNT(*) AS n FROM site_leads WHERE site_id=? AND created_at>=?",
                  (site["id"], db.iso(db.now() - timedelta(days=1))))["n"] >= config.ASSISTANT_MAX_LEADS_PER_DAY:
        return {"ok": False, "error": "Too many messages right now."}, 429
    tok = db.token(16)
    lid = db.insert("site_leads", {"site_id": site["id"], "token": tok, "name": name, "contact": contact,
                                   "message": message, "ip_hash": iph, "status": "new", "created_at": db.iso()})
    lead = db.q1("SELECT * FROM site_leads WHERE id=?", (lid,))
    _email_owner(site, lead)
    biz = json.loads(site["content_json"] or "{}").get("name") or site["slug"]
    emailer.notify(f"Website lead: {biz}", f"{biz} got a message through their website assistant.",
                   click=config.admin_link("/admin/local#sales"), priority="low", tags="incoming_envelope")
    return {"ok": True}, 200


def _lead_mail(site, lead, reminder: bool) -> tuple[str, str, str]:
    biz = json.loads(site["content_json"] or "{}").get("name") or "your business"
    is_email = bool(EMAIL_RE.match(lead["contact"]))
    reach = (f'<a href="mailto:{escape(lead["contact"])}">{escape(lead["contact"])}</a>' if is_email else
             f'<a href="tel:{re.sub(r"[^0-9+]", "", lead["contact"])}">{escape(lead["contact"])}</a>')
    done = config.link(f"/s/{site['slug']}/lead/{lead['token']}")
    msg = lead["message"] or "(no message, they'd like you to get in touch)"
    first = lead["name"].split()[0]
    if reminder:
        subject = f"Still waiting: {lead['name']} asked through your website"
        intro = (f"{first} sent a message through the {biz} website a few hours ago and it isn't marked as handled "
                 "yet. Getting back to them soon gives you the best chance of winning the job.")
    else:
        subject = f"New message from your website: {lead['name']}"
        intro = (f"{first} just sent a message through the {biz} website. The sooner you reply, the better your "
                 "chance of winning the job.")
    html = (f"<p>{escape(intro)}</p><p><b>Name:</b> {escape(lead['name'])}<br><b>{'Email' if is_email else 'Phone'}:</b> "
            f"{reach}<br><b>Message:</b> {escape(msg)}</p>"
            + (f"<p>Reply to this email to answer them.</p>" if is_email else "")
            + f'<p>Done? <a href="{done}">Mark it as handled</a> and we won\'t remind you.</p>')
    text = (f"{intro}\n\nName: {lead['name']}\n{'Email' if is_email else 'Phone'}: {lead['contact']}\n"
            f"Message: {msg}\n" + ("\nReply to this email to answer them.\n" if is_email else "")
            + f"\nDone? Mark it as handled and we won't remind you: {done}")
    return subject, html, text


def _email_owner(site, lead, reminder: bool = False) -> bool:
    to = _owner_email(site)
    if not to:
        emailer.alert("Website lead with no owner email", f"Site {site['slug']} got a message but has no owner email.")
        return False
    subject, html, text = _lead_mail(site, lead, reminder)
    try:
        emailer.send("site_lead", to, subject, html, text, order_id=site["order_id"], track=False,
                     reply_to=lead["contact"] if EMAIL_RE.match(lead["contact"]) else None)
        return True
    except Exception:  # noqa: BLE001  (the lead is kept; the reminder run tries again)
        return False


def mark_handled(tok: str):
    lead = db.q1("SELECT * FROM site_leads WHERE token=?", (tok,))
    if lead and lead["status"] != "handled":
        db.ex("UPDATE site_leads SET status='handled', handled_at=? WHERE id=?", (db.iso(), lead["id"]))
    return lead


def remind_owners() -> dict:
    """Scheduler task: one reminder per message not marked handled after ASSISTANT_REMIND_HOURS; old messages are
    deleted after ASSISTANT_KEEP_DAYS (the owner already has them by email)."""
    due = db.iso(db.now() - timedelta(hours=config.ASSISTANT_REMIND_HOURS))
    sent = 0
    for lead in db.q("SELECT * FROM site_leads WHERE status='new' AND reminded_at IS NULL AND created_at<=? "
                     "ORDER BY id LIMIT 50", (due,)):
        site = db.q1("SELECT * FROM sites WHERE id=?", (lead["site_id"],))
        if site and site["status"] == "live" and _email_owner(site, lead, reminder=True):
            sent += 1
        db.ex("UPDATE site_leads SET reminded_at=? WHERE id=?", (db.iso(), lead["id"]))
    purged = db.ex("DELETE FROM site_leads WHERE created_at<?",
                   (db.iso(db.now() - timedelta(days=config.ASSISTANT_KEEP_DAYS)),))
    return {"reminded": sent, "purged": purged}
