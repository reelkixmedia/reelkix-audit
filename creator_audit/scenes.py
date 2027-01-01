"""The 3D websites (Nikko 2026-12-26: "do a sample version for a handful of different businesses ... Maybe do A/B testing", then
"Yes, build it"): a plumber's leaking house, a roof that lifts off, an electrical panel that lights a home, a yard through the year and
a car that comes apart. templates/site3d.html + scene_<trade>.html, pictures in static/scene/<trade> (our own renders).

The test (config.SCENE_TEST, on from config.SCENE_TEST_FROM; Nikko 2026-12-31 "Yes, switch it on"): businesses of these five trades that never had an email are split in two by id
(a fixed draw from the id, apart from the wording A/B on id % 2 and the short-email test on id // 4). businesses.design keeps the half from the first email on: "scene"
or "flat" (today's page). Same price, same wording. Both halves get the email with the picture, never the short one without, so the
design is the only difference. Once given, a design stays: in the emails, on the preview and on the paid site.

What the pictures say is general ("a breaker that keeps tripping"), never a promise or a service in the business's name: what they
offer comes from their own list, exactly as on today's page."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from . import config, copywriter, db

DIR = Path(__file__).parent / "static" / "scene"
TRADES = ("plumb", "roof", "electric", "landscap", "auto")
HOSTED = "/i/3d1"  # the same pictures on our picture host (emailshots.py), which never sleeps
_NOT_REPAIR = re.compile(r"\b(?:tires?|body|collision|glass|dealer\w*|parts|tow\w*|rental|upholster\w*|tint\w*|audio|detail\w*|salvage|transmission|"
                         r"muffler|radiator|rv|motorcycles?|boats?|accessories|painting|dent|restoration|truck|oil change|wash)\b")

# three looks a trade (button, its words, page, dark parts), so two plumbers don't get the same page; their own colour wins
LOOKS = {
    "plumb": [("#E8622C", "#1B0D05", "#FBF7F0", "#13263B"), ("#F2B632", "#1D1400", "#F7F6F1", "#1B2A33"), ("#58C3D6", "#06222A", "#F3F8F9", "#112A3A")],
    "roof": [("#B3261E", "#FFFFFF", "#FFFFFF", "#17202A"), ("#1D5FA8", "#FFFFFF", "#FFFFFF", "#1A2433"), ("#2A6A3B", "#FFFFFF", "#FFFFFF", "#1C2620")],
    "electric": [("#FFC247", "#1B1200", "#0A0F1C", "#05080F"), ("#FF9F5A", "#231000", "#100E1A", "#08070D"), ("#C8EE6A", "#141F00", "#0B1414", "#050A0A")],
    "landscap": [("#1C2A20", "#FFFFFF", "#D9D3C3", "#1C2A20"), ("#1D3A5C", "#FFFFFF", "#D9D3C3", "#17283B"), ("#5A2E1A", "#FFFFFF", "#D9D3C3", "#33211A")],
    "auto": [("#141414", "#FFFFFF", "#F6B91F", "#141414"), ("#141414", "#FFFFFF", "#FF9F78", "#1B1413"), ("#10243A", "#FFFFFF", "#AFD0EC", "#10243A")],
}
SCENES = {
    "plumb": {
        "heads": ["Where is your water going?", "Find the leak, room by room.", "Something leaking? Start here."],
        "lead": "Pick a room to see the problem, then the repair.",
        "title": "Seven places a house leaks", "end": "Something dripping?", "model": "The house on this page is a 3D model, not a photo of a real job. For what this business does, see Services.",
        "parts": [
            ["bath", "Toilets and showers", "A toilet that overflows or won't stop running.",
             ["The bowl fills too high", "Water keeps running after a flush", "The tub drains slowly", "The shower drips when it is off"]],
            ["bedroom", "Stains on the ceiling", "A brown stain can be water from somewhere else in the house.",
             ["A brown ring on the ceiling", "Paint that bubbles or peels", "A musty smell", "A water bill that jumps"]],
            ["kitchen", "Sinks and faucets", "A small drip under the sink can soak the cabinet before anyone sees it.",
             ["A damp cabinet floor", "Rust on the drain trap", "A faucet that drips", "Water that drains slowly"]],
            ["laundry", "Washer hoses and pipes", "The hoses behind a washer hold water pressure all the time while the valves are open.",
             ["A bulge or a crack in a hose", "Rust at the connections", "Water behind the washer", "A valve that won't turn"]],
            ["heater", "Water heaters", "Rust and a puddle at the base can mean the tank is failing.",
             ["No hot water", "Rusty hot water", "Water around the base", "Popping or rumbling sounds"]],
            ["sump", "Sump pumps", "When the pump quits, water can rise in the basement.",
             ["It hums but moves no water", "It runs all the time", "The float is stuck", "Water in the pit keeps rising"]],
            ["sewer", "Sewer lines", "Tree roots can grow into small cracks and joints in old pipes.",
             ["More than one drain is slow", "The toilet gurgles", "A sewage smell", "A wet spot in the yard"]]]},
    "roof": {
        "heads": ["See what is under your shingles.", "Lift the roof. See what a storm does.", "Is your roof still keeping water out?"],
        "lead": "Lift the roof off this house. Then see the same roof rebuilt.",
        "title": "Same house. Two roofs.", "end": "Water on the ceiling?", "model": "The house on this page is a 3D model, not a photo of a real job. For what this business does, see Services.",
        "parts": [
            ["caps", "Ridge and vents", 4, "When caps blow off, rain can get in at the top.", "New ridge caps, vents and pipe seals."],
            ["shingles", "Shingles", 3, "The wind tore some off. Others are loose and can go next.", "New shingles in straight, overlapping rows."],
            ["underlay", "Underlayment", 2, "The backup water layer under the shingles. Here it is torn.", "A new water barrier, with extra protection along the edge."],
            ["deck", "Roof deck", 1, "Water got in for a long time, so the wood is soft and rotten.", "Rotten boards out, sound wood in."],
            ["gutter", "Gutters", 0, "Pulled loose, so water runs down the wall.", "Straight, fixed firmly and draining away from the house."]]},
    "electric": {
        "heads": ["The power is out. Turn it back on.", "Which switch runs which room?", "Flip a breaker. See what it runs."],
        "lead": "Flip a breaker or tap a room.",
        "title": "What each switch can tell you", "end": "Something not working?", "model": "The house on this page is a 3D model, not a photo of a real job. For what this business does, see Services.",
        "parts": [
            ["panel", "Laundry", "The panel", "A breaker that keeps tripping is a warning. Don't keep resetting it."],
            ["garage", "Garage", "Car charger", "A fast charger at home needs its own circuit."],
            ["kitchen", "Kitchen", "Outlets near water", "They need ground-fault protection, often the kind with a test and a reset button."],
            ["living", "Living room", "Dead outlets", "A dead outlet or a light that flickers can mean a loose connection."],
            ["bedroom", "Bedroom", "Ceiling fans", "A fan needs a ceiling box made to hold one. Many light boxes aren't."],
            ["office", "Office", "Too much on one circuit", "A heater and a printer on the same circuit can trip the breaker."],
            ["outside", "Outside", "Power outside", "Outdoor outlets need weatherproof covers and ground-fault protection."]]},
    "landscap": {
        "heads": ["Your yard, all year.", "One yard. Four seasons.", "From bare dirt to this."],
        "lead": "Slide from a tired yard to a finished one, then through the seasons.",
        "title": "What a yard needs, season by season", "end": "Ready for a better yard?", "model": "The yard on this page is a 3D model, not a photo of a real job. For what this business does, see Services.",
        "parts": [
            ["bare", "Before", "#D9D3C3", "Where many yards start", ["Weeds and bare soil", "Broken fence boards", "A cracked patio"],
             "a yard before the work, with weeds, bare soil and a broken fence"],
            ["spring", "Spring", "#F5D3DC", "Spring in the yard", ["New mulch on the beds", "Planting", "Seed on bare spots", "Paths and patios"],
             "the finished yard in spring, with a tree in blossom and new flower beds"],
            ["summer", "Summer", "#BFDDF0", "Summer in the yard", ["Mowing and edging", "Deep watering", "Trimmed hedges", "A shady place to sit"],
             "the yard in summer, with a striped lawn and a running sprinkler"],
            ["fall", "Fall", "#F2BE77", "Fall in the yard", ["Leaves off the lawn", "Bulbs for spring", "Beds cut back", "Evenings by the fire"],
             "the yard in fall, with orange leaves and a lit fire pit"],
            ["winter", "Winter", "#BCCFE6", "Winter in the yard", ["A clear path", "Lights along the beds", "Pruning while trees rest", "Plans for spring"],
             "the yard under snow, with a cleared path and warm lights"]]},
    "auto": {
        "heads": ["What is your car doing?", "Strange noise? Take a look inside.", "Pick the symptom. See the part."],
        "lead": "Pick a problem. The car opens up and shows you a part that can cause it.",
        "title": "What it could be", "end": "Hear a new noise?", "model": "The car on this page is a 3D model, not a real customer's car. For what this business does, see Services.",
        "parts": [
            ["It squeals when I brake", ["brakes", "brakes_far"], "Brakes", "Worn pads are a common cause. Left too long, metal can rub on metal."],
            ["It won't start", ["battery"], "Battery and starting", "Often the battery, the starter or the alternator, but not always. Testing shows the cause."],
            ["The engine light is on", ["engine"], "Engine", "The car stores a code. It points to a system, not always to the broken part."],
            ["It is suddenly loud", ["exhaust"], "Exhaust", "Often a hole or a loose joint. Fumes can get into the car, so don't wait."],
            ["It bounces or pulls", ["suspension"], "Shocks and steering", "Worn shocks, a worn joint, bad alignment or a low tire can do this."],
            ["It runs hot", ["cooling"], "Cooling", "It can be low coolant, a leak or a dead fan. If the gauge hits red, pull over safely and switch it off. Don't open the cap while it is hot."],
            ["It shakes at speed", ["wheels", "wheels_far"], "Tires and wheels", "Often a tire out of balance, a worn tire or a bent wheel."]]},
}


def trade(category: str | None, type_label: str = "", place_type: str = "") -> str | None:
    """Which scene fits this business, or None. Google's words for it count before our search word, as everywhere else."""
    theme = copywriter.theme_of(category or "", type_label or "", place_type or "")
    if theme == "trades":
        sub = copywriter._subtrade(category or "", type_label or "")
        return sub if sub in TRADES else None
    if theme == "auto" and not _NOT_REPAIR.search(copywriter.kind_text(category or "", type_label or "")):
        return "auto"
    return None


def on() -> bool:
    """The test is switched on and its first day is here."""
    return bool(config.SCENE_TEST) and db.now().strftime("%Y-%m-%d") >= config.SCENE_TEST_FROM


def arm(b) -> str:
    """This business's half of the test: a fixed draw from its number. Until 2027-01-01 it was id // 8, so businesses found together (numbers in
    a row, often one trade in one city) all got the same design; who had their first email by then keeps the stored half."""
    return "scene" if hashlib.sha256(f"3d-test:{int(b['id'])}".encode()).digest()[0] % 2 else "flat"


def _col(b, key: str):
    try:
        return b[key]
    except (KeyError, IndexError, TypeError):
        return None


def design(b) -> str | None:
    """"scene" or "flat" for a business in the test, "other" for one that dropped out at its first email (at_send), None outside the test. Stored at the first email (local.send_emails); before that, the half it will get."""
    if _col(b, "design"):
        return _col(b, "design")
    if not on() or not b or _col(b, "emails_sent") or _col(b, "email_round") == 2 or _col(b, "first_visit_at") \
            or _col(b, "source") in ("self_serve", "social") or not trade(_col(b, "category")):
        return None
    return arm(b)


def at_send(b, d: dict) -> str | None:
    """What to store with the first email: the half, once Google's word for the business agrees it is one of the five trades."""
    got = None if _col(b, "design") else design(b)
    if got and (not trade(b["category"], d.get("type_label", ""), d.get("type", "")) or (config.EMAIL_SHOTS and not _col(b, "shot_key"))):
        return "other"  # not one of these trades after all, or its picture could not be made: out of the test, whichever half
    return got


def in_test(b, d: dict) -> bool:
    return design(b) in ("scene", "flat") and bool(trade(b["category"], d.get("type_label", ""), d.get("type", "")))


def scene_of(b, d: dict) -> str | None:
    """The scene this business's site is built with; None = today's page. Once emailed it stays, also if Google words them differently later."""
    if not b or design(b) != "scene":
        return None
    return trade(b["category"], d.get("type_label", ""), d.get("type", "")) or (trade(b["category"]) if _col(b, "design") else None)


def picture_mark(b) -> str:
    """Part of the email pictures' address: one design's picture never stands in an email about the other."""
    return "|3d1" if design(b) == "scene" else ""


def apply(c: dict, which: str | None, *, own_headline: bool = False, own_color: str | None = None) -> dict:
    """Give a site's content (copywriter.build) one of the five scenes. Their own headline and colour stay."""
    if which not in SCENES:
        return c
    n = int(hashlib.sha256(c["name"].lower().encode()).hexdigest(), 16)
    btn, ink, bg, deep = LOOKS[which][n % 3]
    if own_color and which != "electric" and copywriter._contrast(own_color, "#ffffff") >= 2.6:  # (as readable_accent)
        btn, ink = copywriter.readable_accent(own_color, btn)
    s = {k: v for k, v in SCENES[which].items() if k != "heads"}
    c = dict(c, scene={**s, "trade": which, "look": {"btn": btn, "btn_ink": ink, "bg": bg, "deep": deep}, "geo": _geo(which),
                       "base": f"/m/_scene/{which}", "backup": f"{hosted()}/{which}"})
    if c.get("photo_source") == "stock":  # the model is the picture: no stock photos on these pages
        c.update(photos=[], photo_source=None, hero_photo=None)
    if not own_headline:
        c["headline"] = SCENES[which]["heads"][n // 3 % 3]
    return c


@lru_cache(maxsize=8)
def _geo(which: str):
    """Where things are in the pictures (from Blender), for the parts that can be tapped or moved."""
    return json.loads((DIR / "geo.json").read_text(encoding="utf-8")).get(which)


def hosted() -> str:
    return f"https://{config.SHOTS_PAGES_PROJECT}.pages.dev{HOSTED}"


def template(c: dict) -> str:
    return f"scene_{c['scene']['trade']}.html" if c.get("scene") else "site2.html"


def away(c: dict) -> dict:
    """The same content for a page that must work while our own server sleeps: pictures from the picture host first."""
    if c.get("scene"):
        s = c["scene"]
        c = dict(c, scene={**s, "base": s["backup"], "backup": f"{config.BASE_URL}{s['base']}"})
    return c


def mail_bg(c: dict) -> str:
    """The colour behind the two phones in the email picture: black phones need something lighter than the electricians' night."""
    return "#3E4A6B" if c["scene"]["trade"] == "electric" else c["scene"]["look"]["bg"]


@lru_cache(maxsize=1)
def files() -> dict[str, Path]:
    """{address on the picture host: file}"""
    return {f"{HOSTED}/{f.parent.name}/{f.name}": f for f in sorted(DIR.glob("*/*.webp"))}


def results() -> list[dict]:
    """Counts only. One row per half; a visit or a sale counts for the half the business was in at its first email."""
    return [dict(r) for r in db.q(
        "SELECT design, COUNT(*) emailed, SUM(CASE WHEN shot_key IS NOT NULL THEN 1 ELSE 0 END) with_picture, "
        "SUM(CASE WHEN first_visit_at IS NOT NULL THEN 1 ELSE 0 END) visited, SUM(CASE WHEN price_seen_at IS NOT NULL THEN 1 ELSE 0 END) saw_price, "
        "SUM(CASE WHEN checkout_at IS NOT NULL THEN 1 ELSE 0 END) pressed_buy, SUM(CASE WHEN replied_at IS NOT NULL THEN 1 ELSE 0 END) replied, "
        "SUM(CASE WHEN paid_at IS NOT NULL THEN 1 ELSE 0 END) paid, SUM(CASE WHEN stage='optout' THEN 1 ELSE 0 END) opted_out "
        "FROM businesses WHERE design IN ('scene','flat') GROUP BY design ORDER BY design")]
