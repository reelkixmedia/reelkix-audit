"""PDF for paid website buyers (2026-12-14, Nikko): one page on getting their business seen online, written for them:
what we noticed about their business (reviews, customers, hours, old website, social pages, area), where they stand on
Google, their three priorities in order, what else helps their kind of business, and a monthly habit (fpdf2).
Always one page: if it runs long it is drawn again tighter, and the least specific part goes first.
Page 2 (2026-12-28, Nikko: the "show up on ChatGPT" help is part of the website, not a separate offer): their own
details written out, to copy into Google, ChatGPT, Bing, Apple Maps and review pages (listing_kit)."""
from __future__ import annotations

import re

from fpdf import FPDF

from . import config
from .report import _latin

INK, MUTED, ACCENT, GOOD, WORK = (20, 22, 28), (95, 100, 110), (194, 65, 12), (22, 128, 61), (180, 83, 9)
BOTTOM = 15  # mm kept free for the footer


class _PDF(FPDF):
    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", size=7.5)
        self.set_text_color(140)
        self.cell(0, 5, _latin(f"{config.BRAND} Websites - advice, not a guarantee of rankings or sales. "
                               f"Questions: {config.SUPPORT_EMAIL}"), align="C")


def _draw(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str, k: float,
          channels: bool, habits: bool) -> tuple[FPDF, float]:
    pdf = _PDF(format="Letter")
    pdf.set_margins(16, 13, 16)
    pdf.set_auto_page_break(False)
    pdf.add_page()
    W = pdf.w - 2 * pdf.l_margin

    def text(t, size=9.6, style="", color=INK, h=4.7, w=W):
        pdf.set_font("Helvetica", style, size * k)
        pdf.set_text_color(*color)
        pdf.multi_cell(w, h * k, _latin(t), align="L", new_x="LMARGIN", new_y="NEXT")

    def head(t):
        pdf.ln(3.0 * k)
        pdf.set_draw_color(*ACCENT)
        pdf.set_line_width(0.6)
        y = pdf.get_y()
        pdf.line(pdf.l_margin, y, pdf.l_margin + 10, y)
        pdf.ln(1.7 * k)
        text(t.upper(), 8.5, "B", ACCENT, 4.4)
        pdf.ln(0.6 * k)

    def labelled(tag, color, label, body, tag_w=19):
        y = pdf.get_y()
        x = pdf.l_margin
        if tag:
            pdf.set_font("Helvetica", "B", 8.2 * k)
            pdf.set_text_color(*color)
            pdf.cell(tag_w, 4.7 * k, tag)
            x += tag_w
        pdf.set_font("Helvetica", "B", 9.3 * k)
        pdf.set_text_color(*INK)
        lab = _latin(label + ":  ")
        lw = pdf.get_string_width(lab) + 1
        pdf.set_x(x)
        pdf.cell(lw, 4.7 * k, lab)
        pdf.set_font("Helvetica", "", 9.1 * k)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(W - (x - pdf.l_margin) - lw, 4.7 * k, _latin(body), align="L", new_x="LMARGIN", new_y="NEXT")
        pdf.set_y(max(pdf.get_y(), y + 4.7 * k) + 0.6 * k)

    text(f"How {name} gets seen online", 19, "B", INK, 8.3)
    sub = " - ".join(x for x in (kind.capitalize() if kind else "", address) if x)
    if sub:
        text(sub, 9, "", MUTED, 4.4)
    pdf.ln(1.3 * k)
    text(plan["why"], 10.3, "I", INK, 5.0)

    if site_url:
        head("Your website")
        text(site_url, 10.3, "B", INK, 4.9)
        text(("With done-for-you we polish the words and photos and connect your web address, and email you when it's done. "
              if pro else "") + "It stays online for a full year. Use this link everywhere you're listed.", 9.1, "", MUTED)

    if plan.get("noticed"):
        head(f"What we noticed about {name}")
        for t, body in plan["noticed"]:
            labelled("", INK, t, body)

    head("Where you stand on Google")
    stand = plan["stand"]
    if site_url:  # they just got their site: say so instead of "no website listed"
        stand = [{"ok": True, "label": "Website", "text": "Your new website is live."}] + \
            [x for x in stand if x["label"] != "Website"]
    for s in stand:
        labelled("STRONG" if s["ok"] else "WORK ON", GOOD if s["ok"] else WORK, s["label"], s["text"])

    head("Your three priorities, in this order")
    for n, (t, how) in enumerate(plan["priorities"], 1):
        y = pdf.get_y()
        pdf.set_fill_color(*ACCENT)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10 * k)
        pdf.set_xy(pdf.l_margin, y)
        pdf.cell(7 * k, 7 * k, str(n), align="C", fill=True)
        pdf.set_xy(pdf.l_margin + 10, y)
        text(t, 10.4, "B", INK, 4.9, W - 10)
        pdf.set_x(pdf.l_margin + 10)
        text(how, 9.3, "", MUTED, 4.5, W - 10)
        pdf.ln(1.4 * k)

    rest = [c for c in plan.get("channels") or [] if c not in plan["priorities"]]
    if channels and rest:
        head("What else helps a business like yours")
        for t, how in rest[:3]:
            labelled("", INK, t, how)

    if habits:
        head("Keep it going")
        for hb in plan["habits"]:
            text("-  " + hb, 9.1, "", INK, 4.5)
    return pdf, pdf.get_y()


def listing_kit(c: dict, url: str, domain: str = "") -> dict:
    """What page 2 shows. c = sites.content_json: what the owner sent in the setup form (or we wrote for done-for-you). domain = their own
    address once it is connected. The description leaves out links, prices and discounts: Google wants none there."""
    said = [x for x in re.split(r"(?<=[.!?])\s+", (c.get("blurb") or "").strip()) if x and not re.search(r"https?:|www\.|[$%@]|\b[\w-]+\.(?:com|net|org|biz|info|co|us|io|shop)\b", x, re.I)]
    names = [str(x).strip() for x in c.get("services") or [] if str(x).strip()]
    while len(" ".join(said)) > 750:  # whole sentences only
        said.pop()
    text = " ".join(said)
    for n in range(len(names), 0, -1):  # as many services as fit
        t = f"{text} Services: {', '.join(names[:n])}.".strip()
        if len(t) <= 750:
            text = t
            break
    rows = [("Name", c["name"]), ("Phone", c.get("phone")), ("Address", c.get("address")),
            ("Website", f"https://www.{domain}" if domain else f"{url}  (once your own web address opens your site, use that one)"),
            ("Hours", "\n".join(c.get("hours") or [])), ("Description", text), ("Services", "\n".join(names))]
    return {"name": c["name"], "rows": [(k, v) for k, v in rows if v]}


# where to put them: read on 2026-12-28 at support.google.com/business/answer/2911778, /7107242 and /3038177,
# help.openai.com/en/articles/20001635, blogs.bing.com (Bing Places, Oct 2025) and support.apple.com/guide/business (axm402206497)
_WHERE = [
    ("Google", "business.google.com/add", "Add or claim your business at no charge. Google asks you to confirm that it's yours. "
     "If customers don't come to your address, Google wants it left off your profile."),
    ("ChatGPT", "chatgpt.com/business-hub", "Sign in and search for your business. Not every kind of business can join. OpenAI asks you to confirm that it's yours."),
    ("Bing", "bing.com/forbusiness", "Free, and it can copy your listing from Google."),
    ("Apple Maps", "business.apple.com", "Add or claim your location. Apple asks you to verify your business in two ways, and its check can take up to five business days."),
]


def _kit(pdf: FPDF, kit: dict, k: float) -> float:
    pdf.add_page()
    W, L = pdf.w - 2 * pdf.l_margin, pdf.l_margin

    def text(t, size, style="", color=INK, h=4.7, w=W, x=None):
        pdf.set_x(L if x is None else x)
        pdf.set_font("Helvetica", style, size * k)
        pdf.set_text_color(*color)
        pdf.multi_cell(w, h * k, _latin(t), align="L", new_x="LMARGIN", new_y="NEXT")

    def head(t):
        pdf.ln(3.4 * k)
        pdf.set_draw_color(*ACCENT)
        pdf.set_line_width(0.6)
        pdf.line(L, pdf.get_y(), L + 10, pdf.get_y())
        pdf.ln(1.7 * k)
        text(t.upper(), 8.5, "B", ACCENT, 4.4)
        pdf.ln(0.8 * k)

    def row(label, body, w1=27, note=""):
        y = pdf.get_y()
        text(label, 9.3, "B", INK, 4.8, w1)
        y1 = pdf.get_y()
        pdf.set_y(y)
        text(body, 9.6, "", INK, 4.8, W - w1, L + w1)
        if note:
            text(note, 9.1, "", MUTED, 4.5, W - w1, L + w1)
        pdf.set_y(max(y1, pdf.get_y()) + 1.5 * k)

    text("Your details, ready to copy", 19, "B", INK, 8.3)
    text(kit["name"], 9, "", MUTED, 4.4)
    pdf.ln(1.3 * k)
    text("Use the same details everywhere your business is listed. Not every page asks for all of them. These are the "
         "details we have for your website. Check them before you copy them.", 10.3, "I", INK, 5.0)
    head("Copy these")
    for label, body in kit["rows"]:
        row(label, body)
    head("Where to put them")
    for label, where, how in _WHERE:
        row(label, where, note=how)
    row("Review pages", "Review and list pages for your kind of business",
        note="In our own small test in December 2026, an AI assistant (Claude) named a business 106 times in 25 answers. "
             "103 of those times it said it found the name on a review or list page. Ask what a page costs before you sign up.")
    head("What nobody can promise")
    text("A place in ChatGPT, Google or Bing. What you can do is give them the right details to read.", 9.6, "", INK, 4.8)
    return pdf.get_y()


def render(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str = "",
           kit: dict | None = None) -> bytes:
    limit = None
    for k, channels, habits in ((1.0, True, True), (0.95, True, True), (0.9, True, True), (0.9, False, True),
                                (0.85, False, True), (0.85, False, False), (0.8, False, False)):
        pdf, y = _draw(name, address, plan, site_url, pro, kind, k, channels, habits)
        limit = pdf.h - BOTTOM
        if y <= limit:
            break
    if kit:
        for k in (1.0, 0.92, 0.84, 0.76, 0.68):  # a dry run on an empty page first, then the real one at the size that fits
            dry = _PDF(format="Letter")
            dry.set_margins(16, 13, 16)
            dry.set_auto_page_break(False)
            if _kit(dry, kit, k) <= limit:
                break
        _kit(pdf, kit, k)
    return bytes(pdf.output())


def fits(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str = "") -> bool:
    """True when the plan fits the page at some size (tests)."""
    for k, channels, habits in ((1.0, True, True), (0.8, False, False)):
        pdf, y = _draw(name, address, plan, site_url, pro, kind, k, channels, habits)
        if y <= pdf.h - BOTTOM:
            return True
    return False
