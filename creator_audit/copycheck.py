"""Wording check for every preview site before it is emailed (free, no AI).

A preview that fails is HELD: it isn't emailed until someone looks at it in /admin/local and approves it by hand.
Checks the copy the business would read about itself:
- right trade: a car wash is never offered brakes, a locksmith never "painting";
- no promises their own site or Google doesn't make (same-day, free, licensed, guaranteed, since 1998...);
- real place names (no zip codes or bare state codes);
- clean sentences: no template leftovers, hype words, exclamation marks, cut-off or shouting text;
- their own quoted words aren't site furniture (forms, cookie banners, "follow us on").
"""
from __future__ import annotations

import re

from . import copywriter

# Words that must never appear in copy for this trade (checked on the parts WE write, not the business name).
FORBID = {
    "carwash": r"repair|brake|oil change|diagnos|engine|transmission|mechanic|alignment",
    "auto": r"haircut|manicure|roof|plumb|menu|dine in",
    "food": r"repair|install|brake|haircut|manicure|roof|plumb",
    "barber": r"repair|brake|oil change|roof|plumb|menu|manicure",
    "beauty": r"repair|brake|oil change|roof|plumb|menu",
    "health": r"repair|brake|haircut|roof|plumb|menu",
    "trades": r"haircut|manicure|brake|oil change|menu|dine in|patients?",
    "default": r"brake|oil change|haircut|manicure|roof",
}
# Claims that need a source: each one must also appear in their own site text or the owner's form.
PROMISES = re.compile(r"same[- ]day|24/7|24[- ]hours?|\bfree\b|guarantee|warrant|licensed|insured|certified|award|"
                      r"on time|family[- ]owned|veteran|woman[- ]owned|years of experience|walk[- ]ins? welcome|"
                      r"since (?:19|20)\d\d|emergency|best|cheapest|lowest price", re.I)
LEFTOVER = re.compile(r"[{}]|\bNone\b|\bnan\b|\bundefined\b|\bnull\b|TODO|\s{2,}|\s[,.]|\.\.(?!\.)|,\.")
DANGLING = re.compile(r"\b(the|and|or|of|with|a|an|our|your)[.?]$", re.I)  # "you can depend on." is fine
# copywriter.build swaps a broken quoted About for our own line (2026-12-10), so this only shows up on old holds
ABOUT_JUNK = "The About section quoted menu, form or cookie text from their site instead of a description"
SHOUT = re.compile(r"\b[A-Z]{3,}\b(?:\W+\b[A-Z]{3,}\b){2,}")


# a claim is backed when their text says it in so many words, or states the same fact another way
_FACT_FOR = [("free", "free_estimates"), ("24", "emergency"), ("emergency", "emergency"), ("licensed", "licensed"),
             ("insured", "insured"), ("guarantee", "warranty"), ("warrant", "warranty"), ("family", "family"),
             ("veteran", "veteran"), ("woman", "woman"), ("walk", "walk_ins"), ("since", "since")]


def _backed(claim: str, text: str, source: str, facts: dict) -> bool:
    """2026-12-15: the word alone in their text isn't enough ("24 hours notice", "we cannot guarantee"): either they
    say it clearly about themselves (copywriter._facts) or the whole caption is their own words."""
    if claim.startswith("since"):
        return facts["since"] == int(claim[-4:]) or text.lower().strip(" .") in source
    known = [f for k, f in _FACT_FOR if claim.startswith(k)]
    if known:
        return any(facts[f] for f in known) or text.lower().strip(" .") in source
    return claim.replace("-", " ") in source.replace("-", " ")


def _parts(c: dict) -> list[tuple[str, str, bool]]:
    """(where, text, written_by_us) for every caption on the page."""
    out = [("eyebrow", c["eyebrow"], True), ("headline", c["headline"], True), ("sub", c["sub"], True),
           ("about", c["about"], False), ("final", c["final_text"], True)]
    out += [("proof", p, True) for p in c["proof"]] + [("trust", t["text"], True) for t in c["trust"]]
    for s in c["services"]:
        out += [("service", s["name"], True), ("service", s["blurb"], True)]
    for w in c["why"]:
        out += [("why title", w["title"], True), ("why", w["text"], True)]
    for p in c["process"]:
        out += [("step title", p["title"], True), ("step", p["text"], True)]
    for f in c["faqs"]:
        out += [("faq", f["q"], True), ("faq", f["a"], True)]
    out += [("quote", q["text"], False) for q in c.get("quotes") or []]  # real Google reviews, word for word
    out += [("final title", c.get("final_title") or "", True)]
    return [(w, t or "", us) for w, t, us in out]


# 2026-12-13 filler limits. The template shows the rating in the hero line and the reviews section; the captions may
# carry it once (the hero line). The town, in the lines WE write: the line above the headline and at most one more
# (the About line and "Find us in <town>" on the page come on top).
MAX_RATING_IN_COPY = 1
MAX_TOWN_IN_COPY = 2


def rating_mentions(c: dict) -> int:
    r = c.get("rating")
    if not r:
        return 0
    pat = re.compile(rf"(?<![\d.]){re.escape(f'{r:.1f}')}(?![\d])")
    return sum(len(pat.findall(t)) for _, t, ours in _parts(c) if ours)


def town_mentions(c: dict) -> int:
    town = (c.get("city") or "").strip()
    if not town:
        return 0
    pat = re.compile(rf"\b{re.escape(town)}\b", re.I)
    name = c.get("name") or ""
    return sum(len(pat.findall(re.sub(re.escape(name), "", t, flags=re.I) if name else t))
               for _, t, ours in _parts(c) if ours)  # their own quoted words may name their town


# where each caption sits on the mock site, in plain words
SPOT = {"eyebrow": "The small line above the headline", "headline": "The headline", "sub": "The line under the headline",
        "about": "The About section", "final": "The closing line at the bottom", "proof": "A badge under the headline",
        "trust": "A badge under the headline", "service": "The services list", "why title": "The 'Why us' section",
        "why": "The 'Why us' section", "step title": "The 'How it works' steps", "step": "The 'How it works' steps",
        "faq": "The FAQ", "quote": "A Google review quoted on the page", "final title": "The closing heading"}


def check(c: dict) -> list[str]:
    """Problems with a preview's wording; empty list = fine to send."""
    probs: list[str] = []
    name = c["name"]
    source = (c.get("source_text") or "").lower()
    facts = copywriter._facts(source)
    forbid = re.compile(rf"\b({FORBID.get(c.get('theme'), FORBID['default'])})", re.I)
    for where, text, ours in _parts(c):
        t = re.sub(re.escape(name), "", text, flags=re.I)  # the business name is theirs, whatever it says
        if LEFTOVER.search(text):
            probs.append(f"{SPOT[where]} has a stray symbol or odd spacing: \"{text[:70]}\"")
        if "!" in text or copywriter.HYPE.search(t):
            probs.append(f"{SPOT[where]} sounds salesy (exclamation or hype word): \"{text[:70]}\"")
        if SHOUT.search(t):
            probs.append(f"{SPOT[where]} is in ALL CAPS: \"{text[:70]}\"")
        if ours and forbid.search(t) and text not in (c.get("own_services") or []):
            probs.append(f"{SPOT[where]} mentions something a {c.get('theme')} business doesn't do: \"{text[:70]}\"")
        if ours:
            for m in PROMISES.finditer(t):
                if m.group(0).lower() == "certified" and "certified" in (c.get("google_label") or "").lower():
                    continue  # "Certified public accountant" is what Google calls them
                if not _backed(m.group(0).lower(), text, source, facts):
                    probs.append(f"{SPOT[where]} says \"{m.group(0)}\", but their own website never says that")
        if where in ("sub", "about", "final", "why", "step") or (where == "faq" and not text.endswith("?")):
            if text and not re.search(r"[.?]$", text):
                probs.append(f"{SPOT[where]} ends mid-sentence: \"...{text[-60:]}\"")
            if DANGLING.search(text):
                probs.append(f"{SPOT[where]} ends mid-sentence: \"...{text[-60:]}\"")
        if text and not re.match(r"[A-Z0-9\"“'$]", text):
            probs.append(f"{SPOT[where]} doesn't start with a capital letter: \"{text[:50]}\"")
    if not c["about"].startswith(name) and not copywriter.usable_own(c["about"]):
        probs.append(ABOUT_JUNK)
    if re.search(r"\d", c.get("city") or "") or re.search(r"\b\d{5}\b|\b[A-Z]{2}$", c["eyebrow"]):
        probs.append(f"The town name looks wrong: \"{c.get('city') or c['eyebrow']}\"")
    if c.get("subtrade"):
        allowed = {n for _, n, _ in copywriter.SUBTRADES[c["subtrade"]]["services"]} | {"Our services"}
        wrong = [s["name"] for s in c["services"] if s["name"] not in allowed and s["name"] not in (c.get("own_services") or [])]
        if wrong and not c.get("owner_services"):
            probs.append(f"The services list shows {', '.join(wrong)}, which a {c['subtrade']} business may not offer")
    if rating_mentions(c) > MAX_RATING_IN_COPY:
        probs.append("The Google rating is repeated more than twice on the page")
    if town_mentions(c) > MAX_TOWN_IN_COPY:
        probs.append(f"The town name is repeated {town_mentions(c)} times in the captions (filler)")
    sents = [s.strip() for s in re.split(r"(?<=[.?])\s+", c["sub"] + " " + c["about"]) if len(s.strip()) > 25]
    if len(sents) != len(set(sents)):
        probs.append("The same sentence appears twice on the mock site")
    return list(dict.fromkeys(probs))
