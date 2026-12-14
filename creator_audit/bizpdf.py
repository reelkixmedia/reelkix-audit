"""PDF for paid website buyers (2026-12-14, Nikko): one page on getting their business seen online: where they stand,
what exposure helps their kind of business, and how to go about it, in order (fpdf2)."""
from __future__ import annotations

from fpdf import FPDF

from . import config
from .report import _latin

INK, MUTED, ACCENT, GOOD, WORK = (20, 22, 28), (95, 100, 110), (194, 65, 12), (22, 128, 61), (180, 83, 9)


class _PDF(FPDF):
    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", size=7.5)
        self.set_text_color(140)
        self.cell(0, 5, _latin(f"{config.BRAND} Websites - advice, not a guarantee of rankings or sales. "
                               f"Questions: {config.SUPPORT_EMAIL}"), align="C")


def render(name: str, address: str, plan: dict, site_url: str | None, pro: bool, kind: str = "") -> bytes:
    pdf = _PDF(format="Letter")
    pdf.set_margins(16, 14, 16)
    pdf.set_auto_page_break(False)
    pdf.add_page()
    W = pdf.w - 2 * pdf.l_margin

    def text(t, size=9.6, style="", color=INK, h=4.7, w=W):
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)
        pdf.multi_cell(w, h, _latin(t), align="L", new_x="LMARGIN", new_y="NEXT")

    def head(t):
        pdf.ln(3.2)
        pdf.set_draw_color(*ACCENT)
        pdf.set_line_width(0.6)
        y = pdf.get_y()
        pdf.line(pdf.l_margin, y, pdf.l_margin + 10, y)
        pdf.ln(1.8)
        text(t.upper(), 8.5, "B", ACCENT, 4.5)
        pdf.ln(0.8)

    text(f"How {name} gets seen online", 19, "B", INK, 8.5)
    sub = " - ".join(x for x in (kind.capitalize() if kind else "", address) if x)
    if sub:
        text(sub, 9, "", MUTED, 4.5)
    pdf.ln(1.5)
    text(plan["why"], 10.5, "I", INK, 5.2)

    if site_url:
        head("Your website")
        text(site_url, 10.5, "B", INK, 5)
        text(("We're polishing the words and photos and connecting your web address; you'll get an email when it's done. "
              if pro else "") + f"It stays online for a full year. Use this link everywhere you're listed.", 9.2, "", MUTED)

    head("Where you stand today")
    stand = plan["stand"]
    if site_url:  # they just got their site: say so instead of "no website listed"
        stand = [{"ok": True, "label": "Website", "text": "Your new website is live."}] +             [x for x in stand if x["label"] != "Website"]
    for s in stand:
        y = pdf.get_y()
        pdf.set_font("Helvetica", "B", 8.4)
        pdf.set_text_color(*(GOOD if s["ok"] else WORK))
        pdf.cell(19, 4.8, "STRONG" if s["ok"] else "WORK ON")
        pdf.set_font("Helvetica", "B", 9.4)
        pdf.set_text_color(*INK)
        lab = _latin(s["label"] + ":  ")
        pdf.cell(pdf.get_string_width(lab) + 1, 4.8, lab)
        pdf.set_font("Helvetica", "", 9.2)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(W - 19 - pdf.get_string_width(lab) - 1, 4.8, _latin(s["text"]), align="L",
                       new_x="LMARGIN", new_y="NEXT")
        pdf.set_y(max(pdf.get_y(), y + 4.8) + 0.6)

    head("What gets customers to find a business like yours")
    for t, how in [c for c in plan["channels"] if c not in plan["priorities"]] or plan["channels"]:
        text(t, 10, "B", INK, 4.9)
        text(how, 9.2, "", MUTED, 4.5)
        pdf.ln(1)

    head("Your three priorities, in this order")
    for n, (t, how) in enumerate(plan["priorities"], 1):
        y = pdf.get_y()
        pdf.set_fill_color(*ACCENT)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_xy(pdf.l_margin, y)
        pdf.cell(7, 7, str(n), align="C", fill=True)
        pdf.set_xy(pdf.l_margin + 10, y)
        text(t, 10.5, "B", INK, 5, W - 10)
        pdf.set_x(pdf.l_margin + 10)
        text(how, 9.4, "", MUTED, 4.6, W - 10)
        pdf.ln(1.6)

    head("Keep it going (about an hour a month)")
    for hb in plan["habits"]:
        text("-  " + hb, 9.2, "", INK, 4.6)
    return bytes(pdf.output())
