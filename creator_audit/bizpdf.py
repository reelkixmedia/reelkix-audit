"""PDF for paid website buyers (2026-12-14, Nikko): one page on getting their business seen online, written for them:
what we noticed about their business (reviews, customers, hours, old website, social pages, area), where they stand on
Google, their three priorities in order, what else helps their kind of business, and a monthly habit (fpdf2).
Always one page: if it runs long it is drawn again tighter, and the least specific part goes first."""
from __future__ import annotations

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
        text(("We're polishing the words and photos and connecting your web address; you'll get an email when it's done. "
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
        head("Keep it going (about an hour a month)")
        for hb in plan["habits"]:
            text("-  " + hb, 9.1, "", INK, 4.5)
    return pdf, pdf.get_y()


def render(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str = "") -> bytes:
    limit = None
    for k, channels, habits in ((1.0, True, True), (0.95, True, True), (0.9, True, True), (0.9, False, True),
                                (0.85, False, True), (0.85, False, False), (0.8, False, False)):
        pdf, y = _draw(name, address, plan, site_url, pro, kind, k, channels, habits)
        limit = pdf.h - BOTTOM
        if y <= limit:
            break
    return bytes(pdf.output())


def fits(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str = "") -> bool:
    """True when the plan fits the page at some size (tests)."""
    for k, channels, habits in ((1.0, True, True), (0.8, False, False)):
        pdf, y = _draw(name, address, plan, site_url, pro, kind, k, channels, habits)
        if y <= pdf.h - BOTTOM:
            return True
    return False
