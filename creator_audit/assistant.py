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

from . import config, copywriter, db, emailer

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
    if services and c.get("services_sample"):  # 2026-12-15: a sample list is never told as "we offer"
        add("services", _kw("service", "offer", "provide", "what do you do", "menu", "option", "specialize",
                            "specialty", "kind of work", "type of work"),
            "The services on this preview are a sample list. You set the real one before your site goes live, and "
            "then I answer with that list.")
    elif services:
        names = [s["name"] for s in services]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + copywriter.low(names[-1])
        add("services", _kw("service", "offer", "provide", "what do you do", "menu", "option", "specialize",
                            "specialty", "kind of work", "type of work"),
            f"We offer {listed}. " + ("Call us for exact prices and availability." if phone else
                                       "Leave a message for exact prices and availability."), lead=True)
        for i, s in enumerate(services):
            words = _content_words(s["name"])
            if words:
                blurb = (s.get("blurb") or "").strip()
                said = (f"{s['name']}: yes, that's on our list." if not blurb or blurb in GENERIC_BLURBS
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
    # says which of the two their site states: never a "yes" to "are you bonded?" or "do you take my insurance?"
    add("licensed", _kw("license", "licensed", "insured"),
        f"Our website says we're {' and '.join(lic)}. For anything else, please ask the team{call}." if lic else ask,
        lead=not lic)
    add("warranty", _kw("warranty", "guarantee", "guaranteed"),
        f"Yes, our work is guaranteed. Ask us for the details{call}." if "Work guaranteed" in trust else ask,
        lead=True)
    rating, reviews = c.get("rating"), c.get("reviews") or 0
    if rating and reviews >= 5:
        add("reviews", _kw("review", "rating", "rated", "star", "reputation", "any good", "are you good", "trust",
                           "recommend"),
            f"We're rated {rating:.1f} stars from {reviews:,} Google reviews.",
            link=["Read the reviews", maps] if maps else None)
    since = f"Since {c['since']}" if c.get("since") else next((t for t in trust if re.fullmatch(r"Since \d{4}", t)), None)
    fam = "Family-owned" in trust
    if since or fam:
        add("story", _kw("how long", "since", "year", "experience", "established", "history", "family", "owned",
                         "who are you", "about you", "tell me about"),
            " ".join(x for x in [f"We've been in business since {since[6:]}." if since else "",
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
        "mode": mode, "post": post if mode != "staff" else "", "send": live, "inline": False, "style": None,
        "title": name, "sub": "Ask a quick question" if live else "Website assistant \u00b7 preview",
        "name": name, "phone": phone, "tel": tel, "hours": hours, "topics": topics,
        "form": {"intro": "Leave your name, the best number or email, and what you need.", "send": "Send",
                 "button_label": "Leave a message",
                 "fields": [{"k": "name", "ph": "Your name", "max": 80, "ac": "name", "check": "name"},
                            {"k": "contact", "ph": "Phone or email", "max": 120, "ac": "tel", "check": "contact"},
                            {"k": "message", "ph": "What do you need?", "max": 1000, "area": True}],
                 "err_name": "Please add your name.", "err_contact": "Please add a phone number or email."},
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


def _money(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def sales_knowledge(b, *, name: str, price: int, full_price: int, offer_until: str | None, pro_price: int | None,
                    expires: str | None, redesign: bool, staff: bool, holiday: str | None = None,
                    pictures: str = "") -> dict:
    """The Q&A on the offer page (/b/<token>), for the owner deciding whether to buy (Nikko 2026-12-09: "answer
    right then and there ... how much the website costs, what comes with it, can they make changes").
    Every answer comes from the real settings (config + this page). Questions we have no settled answer for
    (renewal after year one, who owns it) go to a person: the owner leaves an email, Nikko gets it.
    Refunds: none on websites (Nikko 2026-12-09: "there are no refunds, the amount of work ... is astronomical").
    pictures: what this preview shows (local.preview_pictures): own | logo | none (redesigns), listing (their Google
    photos while someone looks, else stock), "" (the same, but we have no stock photos for their kind of business)."""
    p, full, sup = _money(price), _money(full_price), config.SUPPORT_EMAIL
    off = full_price - price
    if holiday and off > 0:  # 2026-12-11: the email price is the holiday price through Dec 31
        deal = f"{p} one time, the holiday price through {holiday} ({full} after)"
    else:
        deal = f"{p} one time" + (f" ({_money(off)} off our {full} price, from our email" +
                                  (f", until {offer_until})" if offer_until else ")") if off > 0 else "")
    pro = _money(pro_price) if pro_price else None
    person = f"Leave your email and question here and a person will email you back, or write to {sup}."
    ask = f"That's a good one for a person. {person}"
    no_monthly = "There's no monthly fee: you pay once and your site stays online for a full year, hosting included."
    web = ("Your web address is included: we buy a new .com for you and connect it (the first year is included), or "
           "we put the site on the address you already have. For your own address there's a small change to make at "
           "the company where you bought it, and we send you the exact steps." if config.DOMAIN_INCLUDED else
           f"It can go on the web address you already have, or add a new .com at checkout "
           f"(+{_money(config.PRICE_DOMAIN_SETUP)}) and we buy and connect it for you." if config.DOMAIN_SETUP_ENABLED
           else "It can go on the web address you already have.")
    inc = ["the site you see here with your details, live in minutes once you confirm them"]
    if config.DOMAIN_INCLUDED:
        inc.append("your web address: a new .com we buy and connect for you (first year included), or the one you have")
    if config.FREE_EDITS:
        inc.append("one free round of changes after launch, done online")
    if config.ASSISTANT_ENABLED:
        inc.append("the 24/7 website assistant, which answers your customers and emails you their messages")
    inc.append("a 1-page plan (PDF) for getting your business seen more online")
    inc.append("your business details written out, ready to copy into Google and Bing, and into ChatGPT if it accepts your kind of business")
    # what a preview shows from Google can't be copied to the site (sitepub.site_content)
    stays = {"listing": " Photos and review quotes from Google stay on Google, so your site starts with stock photos.",
             "": " Photos and review quotes from Google stay on Google."}.get(
                 pictures, " Review quotes from Google stay on Google.")
    included = "It comes with " + "; ".join(inc) + "." + stays + " " + no_monthly
    check = "Before your site goes live you check your name, headline, text, services, hours and contact details."
    changes = ("For the headline, texts, services or colors, yes: tell me 1 or 2 changes in the box at the top of this page "
               f"and I'll update this preview before you decide. {check} "
               + ("After launch you get one free round of changes: a link in your confirmation email lets you change "
                  "the text, services or hours yourself, and the site updates. " if config.FREE_EDITS else "")
               + f"For more changes after that, email {sup}.")
    fast = ("It's live in minutes: tap \"Get my website\", pay, check your details and publish."
            + (" A new .com is bought and connected for you after that; your site works on its own reelkix.com link "
               "in the meantime." if config.DOMAIN_INCLUDED else "")
            + (f" Done-for-you ({pro}) is ready within {config.WEBSITE_PRO_DAYS} business days once we have your "
               "photos and access to your Google profile." if pro else ""))
    topics: list[dict] = []

    def add(tid, kw, answer, *, lead=False, link=None, form=False):
        topics.append({"id": tid, "kw": _kw(*kw), "a": answer, "lead": lead, "link": link, "form": form})

    add("stop", ["not interested", "no thanks", "unsubscribe", "stop emailing", "dont email", "remove me", "leave me"],
        "No problem. Tap \"Delete this preview\" at the bottom of this page and we won't email you about this website again.",
        link=["Delete this preview", f"/optout/{b['token']}"])
    add("refund", ["refund", "money back", "return", "dont like", "not happy", "unhappy", "satisfied", "final",
                   "guarantee", "risk"],
        f"All sales are final. That's why you see a preview first. {check} Want something else changed? Ask me "
        "before you buy, it's free." + (" After launch you get one free round of changes." if config.FREE_EDITS else ""))
    # Nikko 2026-12-14: the price is a year online; the web address is theirs. The next year's price isn't set yet,
    # so that part still goes to a person.
    add("renew", ["renew", "renewal", "second year", "next year", "after the first year", "after a year", "yearly",
                  "annual", "every year", "stay online", "how long online", "one year"],
        "Your site stays online for a full year from the day it goes live, web address included. Before the year is "
        "up, I'll email you about keeping it online for another year. Nothing is charged without your OK. "
        f"For the second-year price, {person[0].lower() + person[1:]}", lead=True)
    add("domain", ["domain", "web address", "url", "dot com", "com", "already have", "godaddy", "my own address"], web)
    add("own", ["ownership", "who own", "do i own", "belong", "transfer", "if i leave", "move it"],
        ("The web address is yours to keep. A new .com can move to another company after its first 60 days, and I "
         "send you what you need for that. " if config.DOMAIN_INCLUDED else "") + "Your own photos and logo stay yours. "
        + f"Anything else about it? {person}", lead=True)
    add("monthly", ["monthly", "month", "subscription", "recurring", "contract", "hosting", "host", "ongoing",
                    "hidden", "extra fee", "catch", "cancel"], no_monthly + " No contract, nothing to cancel.")
    add("price", ["price", "pricing", "cost", "how much", "charge", "fee", "pay", "expensive", "cheap", "discount",
                  "deal", "offer", "coupon", "total", "dollar"],
        f"The website is {deal}, with {('your web address and setup included' if config.DOMAIN_INCLUDED else 'setup included')}. "
        + no_monthly + (f" Or {pro} and we do all of it for you." if pro else ""))
    photos = {"own": "This preview uses photos from your current website.",
              "logo": "This preview uses the logo from your current website, and no photos yet.",
              "none": "This preview doesn't use photos yet.",
              "listing": "Photos on this preview come from your Google listing or are sample photos."}.get(
                  pictures, "Any photos on this preview come from your Google listing.")
    photos += " "
    if pro:
        add("pro", ["done for you", "do it for me", "you do it", "pro", "write it", "photo", "logo", "picture",
                    "image", "google profile", "google business"],
            f"{photos}With done-for-you ({pro}) we write the words and set up your logo and photos, connect your web "
            f"address and fix your Google profile (hours, photos, review link and QR code), ready within "
            f"{config.WEBSITE_PRO_DAYS} business days once we have your photos and access to your Google "
            "profile.")
    add("online", ["book online", "booking", "appointment", "online order", "ordering", "shop", "store", "sell",
                   "ecommerce", "e commerce", "cart", "take payment", "accept payment", "payment button",
                   "online payment", "pay online"],
        "This site is built to bring you calls and visits: tap-to-call, hours, directions and your services. It "
        f"doesn't take online bookings or payments. If you need that, {person[0].lower() + person[1:]}", lead=True)
    add("changes", ["change", "edit", "update", "revision", "modify", "different", "wrong", "add", "remove", "tweak",
                    "customize", "color", "colour"], changes)
    add("included", ["include", "included", "come with", "comes with", "what do i get", "what do you get", "whats in",
                     "package", "feature", "everything"], included)
    add("fast", ["how long", "how fast", "how soon", "quick", "ready", "live", "launch", "turnaround", "today",
                 "wait"], fast)
    add("buy", ["buy", "purchase", "order", "sign up", "get started", "start", "next step", "checkout", "card",
                "how do i get", "how do i pay", "proceed", "go ahead"],
        "Tap \"Get my website\" on this page and pay by card through Stripe's secure checkout. Then you check your "
        "details and publish.", link=["Go to Get my website", "#buy"])
    add("content", ["who wrote", "where did", "information", "detail", "correct", "accurate", "info", "wording",
                    "words", "text"],
        f"We built it from your Google listing{' and your current website' if redesign else ''}. {check}")
    add("seo", ["google", "seo", "rank", "ranking", "search", "first page", "traffic", "more customer", "more call",
                "lead", "found"],
        "We can't promise a ranking (nobody honest can), but the site covers the basics Google and customers look "
        "for: your name, services, hours, Google rating, a tap-to-call button and directions. Put its link on your Google "
        "Business Profile so customers find it.")
    add("access", ["ada", "ada compliant", "compliance", "compliant", "accessible", "accessibility", "wcag", "disability",
                   "disabled", "blind", "screen reader", "lawsuit", "sue", "sued"],
        "We build our designs around the WCAG 2.2 AA accessibility guidelines. Once your site is live, an automatic check looks "
        "for problems and we fix what it finds. "
        "No check catches everything, and there is no official ADA certificate for websites, so this isn't legal advice or a "
        "guarantee against claims.")
    add("mobile", ["mobile", "iphone", "android", "on my phone", "on phone", "responsive", "tablet", "cell"],
        "It's built for phones first, and your phone number is a tap-to-call button.")
    add("bizemail", ["business email", "email address", "inbox", "gmail", "outlook", "email account"], ask, lead=True)
    if config.ASSISTANT_ENABLED:
        add("assistant", ["assistant", "chat", "bot", "chatbot", "ai", "ask us"],
            "Every site comes with the 24/7 website assistant: it answers customers' questions about your hours, "
            "services and location, and emails you their name, number and message right away. To try it, "
            "open the preview full screen and tap the chat button.")
    add("who", ["who are you", "reelkix", "legit", "scam", "real", "trust", "company", "why me", "how did you find"],
        "Reelkix builds websites for local businesses. Your business details here come from Google Maps. This preview "
        "is free and hidden from search engines, and nothing is charged unless you choose to buy.")
    add("preview", ["expire", "take down", "deadline", "still be here", "how long is", "keep the preview",
                    "preview stay", "the preview stay", "this preview stay", "preview be up", "the preview be", "preview last",
                    "the preview last", "this preview last"],
        (f"This preview comes down {expires}." if expires else "This preview stays up for a few weeks.")
        + (f" The {p} price runs until {offer_until}." if off > 0 and offer_until else ""))
    add("person", ["talk", "person", "human", "someone", "call", "call me", "speak", "contact", "reach", "email you",
                   "phone number"], "", form=True)
    add("hello", ["hi", "hello", "hey", "good morning", "good afternoon", "yo"],
        "Hi! Ask me about the price, what's included, changes or your web address.")
    add("thanks", ["thank", "thanks", "thx", "ok", "okay", "great", "cool", "perfect", "bye"],
        "You're welcome! Anything else?")
    return {
        "mode": "staff" if staff else "sales", "post": "" if staff else f"/b/{b['token']}/ask", "send": not staff,
        "inline": True, "title": "Questions? Ask here", "sub": "Answers right away \u00b7 a person for the rest",
        "style": ("--accent:#7C5CFF;--accent-ink:#fff;--deep:#151a2e;--soft:#f4f3fb;--ink:#15171c;--ink-2:#454b57;"
                  "--ink-3:#6b7280;--line:#e5e7eb;--body:system-ui,-apple-system,'Segoe UI',sans-serif;"
                  "--shadow-lg:0 24px 48px -12px rgba(0,0,0,.4)"),
        "name": name, "hours": [], "topics": topics,
        "greet": f"Hi! Ask me anything about getting this website for {name}: the price, what's included, changes "
                 "or your web address.",
        "tease": "", "chips": [["price", "Price"], ["included", "What's included"], ["changes", "Changes"],
                               ["domain", "Web address"], ["fast", "How fast"], ["person", "Ask a person"]],
        "fallback": f"I don't have that answer here. {person}",
        "consent": "We only use your email to answer you.",
        "form": {"intro": "Leave your email and your question. A person will email you back.", "send": "Send",
                 "button_label": "Ask a person",
                 "fields": [{"k": "email", "ph": "Your email", "max": 120, "ac": "email", "check": "email"},
                            {"k": "message", "ph": "Your question", "max": 1000, "area": True, "check": "text"}],
                 "err_email": "Please add your email so we can answer.", "err_text": "Please add your question."},
        "done": ("Staff view: nothing was sent." if staff else
                 "Thanks! Your question is with us, and we'll email you back as soon as we can."),
        "fail": f"Sorry, that didn't send. Please email {sup}.",
    }


def take_question(b, email: str, message: str, honeypot: str) -> tuple[dict, int]:
    """A question from the offer page: emailed to Nikko (Reply-To = their email) and pushed to his phone."""
    if not b:
        return {"ok": False, "error": "not found"}, 404
    email, message = email.strip()[:120], message.strip()[:1000]
    if honeypot.strip():
        return {"ok": True}, 200
    if not EMAIL_RE.match(email) or len(message) < 2:
        return {"ok": False, "error": "Please add your email and your question."}, 400
    day_ago = db.iso(db.now() - timedelta(days=1))
    if db.q1("SELECT COUNT(*) AS n FROM preview_questions WHERE business_id=? AND created_at>=?",
             (b["id"], day_ago))["n"] >= 5:
        return {"ok": False, "error": f"Too many questions today. Please email {config.SUPPORT_EMAIL}."}, 429
    db.insert("preview_questions", {"business_id": b["id"], "email": email, "message": message, "created_at": db.iso()})
    staff_link = config.link(f"/b/{b['token']}?staff=1")
    text = (f"Someone asked on the website preview for a {b['category']} in {b['city']}:\n\n{message}\n\n"
            f"Their email: {email} (reply to this email to answer them).\nPreview: {staff_link}")
    if config.ADMIN_EMAIL:
        try:
            emailer.send("alert", config.ADMIN_EMAIL, f"[{config.PRODUCT_NAME}] Question: {b['category']} in {b['city']}",
                         f"<pre>{escape(text)}</pre>", text, reply_to=email)
        except Exception:  # noqa: BLE001
            pass
    emailer.notify(f"Question: {b['category']} in {b['city']}",
                   f"A {b['category']} in {b['city']} asked a question on their preview. Answer by email.",
                   click=staff_link, priority="high", tags="question", actions=[("See their preview", staff_link)])
    return {"ok": True}, 200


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
    old = db.iso(db.now() - timedelta(days=config.ASSISTANT_KEEP_DAYS))
    # db.ex returns lastrowid (None for a DELETE on Postgres), so count first: adding two Nones failed this task on
    # every pass from 12-09 and the old messages were never deleted
    purged = sum(db.q1(f"SELECT COUNT(*) AS n FROM {t} WHERE created_at<?", (old,))["n"]
                 for t in ("site_leads", "preview_questions"))
    db.ex("DELETE FROM site_leads WHERE created_at<?", (old,))
    # the send log kept the visitor's name in the subject line
    db.ex("UPDATE emails SET subject='Website message' WHERE kind='site_lead' AND created_at<? AND subject<>'Website message'", (old,))
    db.ex("DELETE FROM preview_questions WHERE created_at<?", (old,))
    return {"reminded": sent, "purged": purged}
