"""The 1-page getting-seen plan, written for one business (2026-12-14, Nikko: "thoroughly thought through based on
their business, their area, if they are online or not, what their menu looks like, or customer base, or what their
current website tells you").

Everything here is read live when the PDF is made and nothing is stored:
- their Google listing (local.insights: website, hours, phone, photos, rating, reviews),
- the reviews Google shows first: what customers praise, what they complain about, who they are, how recent,
  and which of their services come up,
- their opening hours (weekends, early/late, 24 hours) against what their kind of business gets searched for,
- their old website, when they had one (what our site check found wrong with it, the services it lists),
- the Facebook / Instagram pages they publish (or that we didn't find),
- their state and city: the busy season for their trade there, and the towns around them.

Fixed sentences filled with their facts (no AI-written claims), plain words, no promises."""
from __future__ import annotations

import json
import re

from . import copywriter, sitecheck

# ------------------------------------------------------------------ area
HOT = {"FL", "TX", "AZ", "NV", "LA", "MS", "AL", "GA", "SC", "HI", "NM"}
COLD = {"MN", "WI", "MI", "ND", "SD", "ME", "VT", "NH", "NY", "MA", "IA", "IL", "MT", "WY", "ID", "AK", "PA", "OH",
        "IN", "CT", "RI", "NE", "CO", "UT", "NJ"}
HURRICANE = {"FL", "TX", "LA", "MS", "AL", "GA", "SC", "NC"}
HAIL = {"TX", "CO", "OK", "KS", "NE", "SD", "MN", "MO", "IA", "WY"}
STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "DC", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine",
    "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming"}
# trades customers call to their home or business (they search "<trade> in <town>", so the towns served matter)
SERVICE_AREA = ("roof", "plumb", "electric", "hvac", "paint", "landscap", "clean", "lock", "pest", "garage", "tree",
                "fence", "concrete", "floor", "remodel", "pool", "moving", "pressure", "junk", "appliance", "handyman",
                "carpet")
EMERGENCY = ("plumb", "hvac", "electric", "roof", "lock", "garage", "tree")


def where(city_field: str) -> tuple[str, str]:
    """('Tampa', 'FL') from the stored 'Tampa FL'."""
    parts = (city_field or "").replace(",", " ").split()
    if len(parts) >= 2 and parts[-1].upper() in STATE_NAMES:
        return " ".join(parts[:-1]), parts[-1].upper()
    return (city_field or "").strip(), ""


def season(sub: str | None, theme: str, state: str) -> tuple[str, str] | None:
    """(title, how) for this trade's busy season in their state, or None when there isn't a clear one."""
    st = STATE_NAMES.get(state, "your area")
    hot, cold = state in HOT, state in COLD
    if sub == "hvac":
        if hot:
            return ("Get ahead of the cooling season", f"In {st} the hot months run from about May to September. Post AC tune-up "
                    "reminders on Google and Facebook in March and April, before the rush, and keep posting through summer.")
        if cold:
            return ("Post before each season starts", f"In {st} heating calls come in fall and winter and AC calls in "
                    "late spring. Post furnace check reminders in September and AC tune-ups in April.")
        return ("Post before each season starts", "Post furnace check reminders in September and AC tune-ups in April, "
                "so people have your name when the weather turns.")
    if sub == "roof":
        if state in HURRICANE:
            return ("Be ready for storm season", f"Hurricane season (June to November) brings roof calls in {st}. In May, "
                    "post what to check after a storm and how fast you can inspect, then post again right after storms.")
        if state in HAIL:
            return ("Be ready for hail season", f"Spring and early summer bring hail damage in {st}. Post what hail "
                    "damage looks like and that you'll inspect, in March and right after each storm.")
        if cold:
            return ("Get ahead of winter", "Ice dams and heavy snow can bring winter calls. In September and October, post "
                    "a short fall roof check offer and photos of recent jobs.")
        return None
    if sub in ("landscap", "tree"):
        if hot:
            return ("Spring is booking season", f"Even with work year-round in {st}, people plan their yards in spring. "
                    "Post before-and-after photos from February on, and a summer care reminder in May.")
        return ("Book the season early", "People sign up for the season in March and April. Post before-and-after photos "
                "in February and March, and offer fall cleanups in September.")
    if sub == "pool":
        if hot:
            return ("Pool season is most of the year", f"In {st} pools are in use most of the year: post weekly-service "
                    "openings in February and a storm or algae tip whenever the weather changes.")
        return ("Pool openings book in spring", "Post pool opening dates in March and April, and closing dates in "
                "August, so people book with you before the rush.")
    if sub == "pest":
        return ("Post before bugs show up", "Spring is when calls start. Post what you treat and a seasonal tip in "
                "February and March, and again before fall when pests move indoors.")
    if sub == "plumb" and cold:
        return ("Get ready for frozen pipes", f"Frozen and burst pipes bring winter calls in {st}. In November, post how to "
                "keep pipes from freezing and that you take emergency calls.")
    if sub in ("pressure", "carpet", "clean"):
        return ("Spring and the holidays", "People clean up for spring and before hosting the holidays. Post "
                "before-and-after photos in March and again in early November.")
    if theme in ("beauty", "barber"):
        return ("Fill the busy seasons early", "Prom (April and May), weddings (May to October) and the holidays "
                "(November and December) fill books fast. Post your openings 3 to 4 weeks before each one.")
    if theme == "carwash" and cold:
        return ("Winter salt is your season", f"Road salt in {st} winters sends people to the car wash. Post a "
                "reminder after each snow and mention any membership.")
    if theme == "food":
        return ("Holidays and events", "Post your holiday hours on Google before every holiday, and post catering or "
                "group orders in November and before graduation season.")
    if theme == "auto":
        return ("Before road trips and winter", "Post tire and brake check reminders in May before summer trips, and a "
                "winter check in October.")
    return None


# ------------------------------------------------------------------ reviews
COMPLAINTS = [  # (what, words in a 1-3 star review)
    ("waiting or late arrivals", r"\bwait|\blate\b|never showed|no[- ]show|took forever|slow"),
    ("prices or surprise charges", r"overcharg|expensive|overpriced|high price|hidden fee|charged me"),
    ("not calling back", r"call(?:ed)? (?:me )?back|never answered|no response|didn'?t return|voicemail"),
    ("staff attitude", r"\brude\b|unprofessional|attitude|disrespect"),
    ("work that had to be redone", r"redo|re-do|had to come back|still broken|didn'?t fix|sloppy|\bmess(?:y|ed)?\b"),
]
CUSTOMERS = [  # (who, words, what helps with them)
    ("families", r"\b(?:my|our) (?:kids?|son|daughter|family|children)\b|\bwhole family\b",
     "Show your team and your space in photos, so families know what to expect."),
    ("visitors from out of town", r"\bvisiting (?:from|the area|town)\b|\bon vacation\b|\b(?:road|business|our|my) trip\b|in town for|tourist|passing through",
     "People who don't live nearby often look on Google Maps: keep hours and photos current there."),
    ("older customers", r"\bmy (?:mom|dad|mother|father|parents|grandm\w*|grandp\w*)\b|senior|elderly",
     "Make the phone number easy to tap: some people would rather call than book online."),
    ("other businesses", r"\bour (?:office|business|store|restaurant|building)\b|commercial|property manag",
     "Say on your site and Google that you work for businesses too: they look for it."),
    ("regulars", r"\bfor (?:years|\d+ years)\b|\bregular (?:customer|client|here)\b|keep coming back|always go",
     "Regulars know you well: ask them for a Google review and to tell a friend."),
]


def _age_months(when: str) -> int | None:
    """'2 weeks ago' -> 0, 'a month ago' -> 1, '3 months ago' -> 3, 'a year ago' -> 12, '2 years ago' -> 24."""
    m = re.match(r"(a|an|\d+)\s+(minute|hour|day|week|month|year)s?\s+ago", (when or "").strip(), re.I)
    if not m:
        return None
    n = 1 if m.group(1).lower() in ("a", "an") else int(m.group(1))
    unit = m.group(2).lower()
    return n * 12 if unit == "year" else n if unit == "month" else 0


def _services_mentioned(quotes: list[dict], theme: str, sub: str | None, site: dict | None) -> list[str]:
    """Their services named in the reviews, most-mentioned first (their own site's service names, then the trade's).
    Whole words only (2026-12-15): "entire" is not a tire, "space" is not a spa."""
    text = "\n".join(s for q in quotes for s in copywriter._sentences(q.get("text") or ""))
    if not text:
        return []

    def times(phrases: tuple[str, ...]) -> int:
        return len(copywriter._words(phrases).findall(text))
    found: list[tuple[int, str]] = []
    for s in (site or {}).get("services") or []:
        w = " ".join(copywriter._sentences(s))  # written the way the review text is: no hyphens, "&" as "and"
        n = times((w,)) if 3 <= len(w) <= 30 else 0
        if n and s.strip() not in [f[1] for f in found]:
            found.append((n, s.strip()))
    pack = copywriter.TRADES.get(theme) or {}
    subpack = getattr(copywriter, "SUBTRADES", {}).get(sub) if sub else None
    for keys, label, _ in (subpack or {}).get("services", []) + pack.get("services", []):
        n = times(tuple(keys))
        if n and label not in [f[1] for f in found]:
            found.append((n, label))
    return [label for n, label in sorted(found, key=lambda x: -x[0])][:3]


# ------------------------------------------------------------------ hours
_DAY = re.compile(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday):\s*(.*)$")


def _hours(hours: list[str] | None) -> dict:
    out = {"open": set(), "closed": set(), "h24": False, "late": False, "early": False}
    for line in hours or []:
        m = _DAY.match(re.sub(r"[   ]", " ", line).strip())
        if not m:
            continue
        day, val = m.group(1), m.group(2).lower()
        if "closed" in val:
            out["closed"].add(day)
            continue
        out["open"].add(day)
        if "24 hours" in val:
            out["h24"] = True
        times = re.findall(r"(\d{1,2})(?::\d\d)?\s*([ap])\.?m", val)
        if times:
            h0 = int(times[0][0]) % 12 + (12 if times[0][1] == "p" else 0)
            h1 = int(times[-1][0]) % 12 + (12 if times[-1][1] == "p" else 0)
            out["early"] |= h0 <= 7
            out["late"] |= h1 >= 19 or (h1 <= 3 and times[-1][1] == "a")
    return out


# ------------------------------------------------------------------ socials
_SOCIAL_FIT = {  # theme -> (the platform that matters most, why)
    "beauty": ("Instagram", "many clients browse your work there before they book"),
    "barber": ("Instagram", "many clients look at your cuts there before they come in"),
    "food": ("Instagram", "many people pick where to eat from food photos there"),
    "carwash": ("Instagram", "before-and-after shine photos get shared there"),
    "trades": ("Facebook", "neighbors ask 'who do you use?' in local Facebook groups"),
    "auto": ("Facebook", "people ask for an honest mechanic in local Facebook groups"),
    "health": ("Facebook", "some patients check a practice's page to see that it's current"),
    "default": ("Facebook", "locals ask for recommendations in community groups there"),
}


def _clean_why(why: str) -> str:
    return why.rstrip(".")


def build(theme: str, insights_list: list[dict], b=None, d: dict | None = None, site: dict | None = None,
          base: dict | None = None) -> dict:
    """The plan for this business. `base` = local.seen_plan's trade-level plan (why, channels, stand, priorities,
    habits); this adds what we noticed about THEM and re-orders the priorities around it."""
    plan = dict(base or {})
    d = d or {}
    name = d.get("name") or "your business"
    category = ((b["category"] if b is not None else "") or "").lower()
    sub = copywriter._subtrade(category, d.get("type_label") or "")
    city, state = where(b["city"] if b is not None else "")
    quotes = d.get("review_quotes") or []
    from .local import _col
    kind = (_col(b, "kind") if b is not None else None) or ("redesign" if site else "no_website")
    noticed: list[tuple[str, str]] = []
    cands: list[tuple[int, str, str]] = []  # (weight, title, how)
    failed = {i["label"] for i in insights_list if not i["passed"]}

    # their Google listing first: what it's missing
    from .local import _SEEN_FIX
    weights = {"Website": 100, "Phone number": 90, "Opening hours": 80, "Reviews": 68, "Photos": 62, "Rating": 66,
               "AI assistants": 30}
    for label in failed:
        if label in _SEEN_FIX:
            cands.append((weights.get(label, 40), *_SEEN_FIX[label]))
    if kind == "no_website":
        noticed.append(("Online until now", f"Your Google listing had no website, so people who found {name} "
                        "there had no site to open. Now you have one: share its link everywhere."))
        if "Website" not in failed:
            cands.append((100, *_SEEN_FIX["Website"]))

    # their old website
    if site:
        bad = sitecheck.trusted_fails(site)
        if not d.get("phone"):  # no number: the new site has no call button either
            bad = [c for c in bad if c.get("key") != "call"]
        labels = {"mobile": "wasn't set up for phones", "https": "didn't open securely (no https)",
                  "call": "had no tap-to-call button", "headline": "had no main headline",
                  "modern": "was built with old code", "fresh": "showed an old year"}
        probs = [labels[c["key"]] for c in bad if c.get("key") in labels][:3]
        dom = site.get("domain") or "your old website"
        if probs:
            noticed.append(("Your old website", f"{dom} {', '.join(probs[:-1]) + ' and ' + probs[-1] if len(probs) > 1 else probs[0]}. "
                            "Your new site fixes that."))
        cands.append((85, "Point everything at your new site",
                      f"If {dom} isn't your new site's address, change the Website link on Google, Facebook and "
                      f"Instagram, and reply to our email if you'd like {dom} itself to show the new site."))

    # reviews: praise, complaints, who the customers are, how recent
    pack = theme if theme in copywriter.TRADES else "default"
    praise = copywriter.review_themes(quotes, pack)
    if praise:
        what = " and ".join(p for p, _ in praise[:2])
        noticed.append(("What customers say", f"The reviews Google shows first keep mentioning {what}."))
        cands.append((48, f"Say it the way customers do: {what}",
                      "Use those words in your Google profile description and your posts. It's what your customers praise."))
    low = [q.get("text") or "" for q in quotes if 0 < (q.get("rating") or 0) <= 3]
    issues = [w for w, rx in COMPLAINTS if any(re.search(rx, t, re.I) for t in low)]
    if issues:
        noticed.append(("What to watch", f"The lower reviews Google shows mention {' and '.join(issues[:2])}."))
        cands.append((88 if (d.get("rating") or 5) < 3.5 else 64, "Answer the complaints, then fix the cause",
                      f"Reply calmly to the reviews about {issues[0]}, say what you changed, and ask every customer "
                      "for a review, so people see how you work now."))
    elif (d.get("rating") or 5) < 3.5 and d.get("rating"):
        cands.append((88, "Turn your rating around", "Reply to every review, fix what the low ones point to, and "
                      "ask every customer for a review."))
    text = " ".join(q.get("text") or "" for q in quotes)
    who = [(w, tip) for w, rx, tip in CUSTOMERS if len(re.findall(rx, text, re.I)) >= 1]
    if who:
        noticed.append(("Who your customers are", f"Going by your reviews, your customers include {' and '.join(w for w, _ in who[:2])}. "
                        + who[0][1]))
    ages = [a for a in (_age_months(q.get("when", "")) for q in quotes) if a is not None]
    if ages and min(ages) >= 3:
        newest = next(q.get("when") for q in quotes if _age_months(q.get("when", "")) == min(ages))
        noticed.append(("Review freshness", f"Of the reviews Google shows first, the newest is from {newest}. "
                        "Recent reviews help people decide."))
        cands.append((72, "Get a few fresh reviews this month",
                      "Ask every customer this week, with your review link by text or a QR code at the counter."))
    svc = _services_mentioned(quotes, pack, sub, site)
    if svc:
        cands.append((44, f"Lead with {svc[0].lower()}",
                      "It comes up most in the reviews Google shows first. Put it first in your Google services and in your posts."))

    # hours against how their kind of business gets searched
    hrs = _hours(d.get("hours"))
    if hrs["open"]:
        weekend = [x for x in ("Saturday", "Sunday") if x in hrs["open"]]
        if hrs["h24"]:
            noticed.append(("Your hours", "You're listed as open 24 hours. Say it on every post: it's a reason to call "
                            "you first."))
        elif weekend:
            noticed.append(("Your hours", f"You're open {' and '.join(weekend)}s. Many people only have weekends: "
                            f"say 'Open {weekend[0]}s' in your Google posts and photo captions."))
        elif hrs["late"]:
            noticed.append(("Your hours", "You're open into the evening. Say so: after-work customers look for that."))
        if sub in EMERGENCY and not hrs["h24"]:
            cands.append((52, "Say whether you take emergency calls",
                          "If you answer after hours or on weekends, add it to your Google description and site: "
                          "emergencies don't keep office hours."))

    # Facebook / Instagram
    fb = _col(b, "facebook_url") if b is not None else None
    ig = _col(b, "instagram_url") if b is not None else None
    fb = fb or ((site or {}).get("socials") or {}).get("facebook")
    ig = ig or ((site or {}).get("socials") or {}).get("instagram")
    plat, why_plat = _SOCIAL_FIT.get(theme) or _SOCIAL_FIT["default"]
    have = {"Facebook": fb, "Instagram": ig}
    if have[plat]:
        noticed.append(("Social media", f"We found your {plat} page. Put your new website link in its "
                        f"{'bio' if plat == 'Instagram' else 'About section'} and pin a post with it."))
    else:
        others = [p for p in have if have[p]]
        noticed.append(("Social media", f"We didn't find {'an' if plat[0] in 'AEIOU' else 'a'} {plat} page for {name}"
                        + (f" (we did find your {others[0]})" if others else "") + f". For your kind of business, "
                        f"{why_plat}."))
        cands.append((50, f"Start {'an' if plat[0] in 'AEIOU' else 'a'} {plat} page", f"Use the same name, phone and hours as Google, link your new site, "
                      "and post one photo of real work a week."))

    # area: their season, and the towns they serve
    sea = season(sub, theme, state)
    if sea:
        cands.append((56, *sea))
        if city and STATE_NAMES.get(state, "?") in sea[1]:  # a season that really is about their state
            noticed.append(("Your area", f"{city}, {STATE_NAMES[state]}. {sea[1]}"))
    if sub in SERVICE_AREA and city:
        cands.append((46, f"Name the towns around {city} you serve",
                      f"Add them to your Google profile's service area and to your site: people search for "
                      f"'{category or 'your service'} in' their own town, not only {city}."))

    # food: the menu
    if theme == "food":
        dishes = [s for s in (site or {}).get("services") or [] if 3 <= len(s) <= 30][:3]
        if dishes:
            noticed.append(("Your menu", f"Your old site lists {', '.join(dishes)}. Add the same, with a photo "
                            "each, to your Google profile."))
        cands.append((58, "Put your menu one tap away", "Your menu belongs on your new site and on Google, with "
                      "prices if you can and a photo of your best dishes."))

    # strongest first, one per title, top 3; the trade's own channels fill in if there aren't 3
    seen, prio = set(), []
    for w, t, how in sorted(cands, key=lambda x: -x[0]):
        if t not in seen:
            seen.add(t)
            prio.append((t, how))
    for t, how in plan.get("channels") or []:
        if len(prio) >= 3:
            break
        if t not in seen:
            prio.append((t, how))
    plan["priorities"] = prio[:3]
    rank = {"Online until now": 0, "Your old website": 0, "Your area": 1, "What to watch": 2, "What customers say": 3,
            "Your menu": 3, "Review freshness": 4, "Social media": 5, "Who your customers are": 6, "Your hours": 7}
    plan["noticed"] = sorted(noticed, key=lambda x: rank.get(x[0], 9))[:6]
    plan["where"] = f"{city}, {STATE_NAMES.get(state, state)}".strip(", ") if city else ""
    return plan


def site_of(b) -> dict | None:
    try:
        return json.loads(b["site_json"]) if b is not None and b["site_json"] else None
    except (ValueError, TypeError, KeyError, IndexError):
        return None
