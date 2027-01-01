"""What a preview says about a business is backed by their own words or Google's (2026-12-15 fact check). Offline.

    python tests/test_preview_wording.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp(prefix="preview_wording_test_")
os.environ.update({"DATA_DIR": TMP, "CREATOR_LANE_ON": "true", "CLIP_LANE_ON": "true", "EMAIL_DOMAIN_CHECK": "false", "HOLD_RISKY_ADDRESSES": "false", "GOOGLE_PLACES_API_KEY": "fake", "YOUTUBE_API_KEY": "fake",
                   "ANTHROPIC_API_KEY": "", "STRIPE_SECRET_KEY": "", "SMTP_HOST": "", "ADMIN_PASSWORD": "pw",
                   "BASE_URL": "http://testserver", "WORDING_GATE": "false", "OLD_DATA_CLEANUP": "true", "DOMAIN_INCLUDED": "true", "FREE_EDITS": "1",
                   "WEBSITE_PRO_ENABLED": "true"})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from creator_audit import assistant, config, copycheck, copywriter, db, local, sitecheck, sitepub, tasks  # noqa: E402
from creator_audit.app import app  # noqa: E402
from creator_audit.report import env  # noqa: E402

THEME = {"nail salon": "beauty", "beauty salon": "beauty", "barber shop": "barber", "restaurant": "food", "bakery": "food",
         "auto repair": "auto", "tire shop": "auto", "auto body shop": "auto", "car wash": "carwash", "dentist": "health"}


def build(cat: str, text: str = "", label: str = "", **kw) -> dict:
    return copywriter.build(name="Blue Fox", theme_key=THEME.get(cat, "trades"), category=cat, type_label=label,
                            site={"paragraphs": [text]} if text else None, **kw)


def found(cat: str, text: str, label: str = "") -> set:
    """Services shown because of their own words (a sample list is not a claim about them)."""
    c = build(cat, text, label)
    with mock.patch.object(copywriter, "_fallback", return_value=[]):
        return {s["name"] for s in build(cat, text, label)["services"]} - {"Our services"} if c["services_sample"] else \
            {s["name"] for s in c["services"]}


def test_words_inside_other_words_are_not_services():
    for cat, text in (("auto repair", "We clean the entire vehicle."), ("auto repair", "You found us with a search engine."),
                      ("nail salon", "Browse our gallery."), ("nail salon", "We fulfill every order."),
                      ("hvac contractor", "We use quality products."), ("pest control", "We work with restaurants."),
                      ("barber shop", "Website design by Smith Media."), ("locksmith", "Commercial and residential."),
                      ("junk removal", "A well established company."), ("appliance repair", "Proven results."),
                      ("moving company", "Our office is open all week."), ("pool service", "Our opening hours are 9 to 5."),
                      ("tree service", "In an emergency dial 911."), ("carpet cleaning", "A versatile team."),
                      ("handyman", "Any amount of work."), ("restaurant", "We do not offer catering or delivery."),
                      ("restaurant", "Do you offer catering? Not at the moment."), ("hvac contractor", "We no longer repair heat pumps.")):
        assert found(cat, text) <= {"Carpet cleaning", "Home repairs"}, (text, found(cat, text))
    assert found("barber shop", "A clean razor fade.") == {"Fades & tapers"}  # no hot towel shave
    assert found("nail salon", "Manicures and pedicures.") == {"Manicures", "Pedicures"}
    # their own words count, plurals and hyphens too, and so does Google's type for them
    assert found("plumber", "Leak repairs, drain cleaning & tankless water heaters.") == {"Leak repairs", "Drain cleaning", "Water heaters"}
    assert "Move-in / move-out" in found("cleaning service", "Deep cleaning and move-out cleaning.")
    assert found("tire shop", "", "Tire shop") == {"Tires"}
    assert "Repairs" in found("general contractor", "No job too small: repairs and more. No obligation.")


def test_whole_phrases_for_look_alike_services():
    for cat, text, name in (("hair salon", "Haircuts, color and lash extensions.", "Extensions"),
                            ("flooring contractor", "We remove your old carpet and install new hardwood.", "Carpet"),
                            ("fence contractor", "We also install vinyl siding.", "Vinyl fences"),
                            ("moving company", "We sell boxes and packing supplies.", "Packing")):
        assert name not in found(cat, text), (text, found(cat, text))
    for cat, text, name in (("hair salon", "Tape-in extensions.", "Extensions"), ("flooring contractor", "Carpet installation.", "Carpet"),
                            ("fence contractor", "Vinyl fencing.", "Vinyl fences"), ("moving company", "Packing and unpacking.", "Packing")):
        assert name in found(cat, text), (text, found(cat, text))


def test_google_says_what_they_are():
    """Google's own name for a business picks its page and its trade line; our search word only when Google says nothing
    useful (2026-12-15: a barber shop and a Spanish restaurant got the beauty page, a paint store "Local painters.")."""
    def page(scan, label, place_type=""):
        key = local.theme_for(place_type, scan, label)["key"]
        c = copywriter.build(name="Blue Fox", theme_key=key, category=scan, type_label=label, city="Tampa", phone="(813) 555-0100")
        assert c["theme"] == key and copycheck.check(c) == [], (scan, label, key, c["theme"])
        # without the label (the emails) the page is never another trade's
        return key, c["subtrade"], c["sub"]
    assert page("barber shop", "Barber shop", "barber_shop")[0] == "barber" == local.theme_for("barber_shop", "hair salon")["key"]
    assert page("restaurant", "Spanish restaurant", "spanish_restaurant")[0] == "food" == local.theme_for("spanish_restaurant")["key"]
    for scan, label, t in (("painter", "Paint store", ""), ("moving company", "Self-storage facility", "storage"),
                           ("locksmith", "Hardware store", "hardware_store"), ("appliance repair", "Appliance store", ""),
                           ("pool hall", "Pool hall", ""), ("plumbing supply store", "Plumbing supply store", ""),
                           ("garage door repair", "Garage door supplier", ""), ("auto repair", "Used car dealer", "car_dealer"),
                           ("auto repair", "Towing service", ""), ("auto parts store", "Auto parts store", ""),
                           ("auto insurance agency", "Auto insurance agency", ""), ("retirement home", "Retirement home", ""),
                           ("student housing center", "Student housing center", ""), ("car wash", "Gas station", "gas_station"),
                           ("painter", "Store", "store"), ("moving company", "Truck rental agency", ""), ("hair salon", "Beauty school", ""),
                           ("landscaping", "Garden center", ""), ("cleaning service", "Laundry", "laundry"),
                           ("remodeling contractor", "Interior designer", ""), ("carpet cleaning", "Auto upholsterer", ""),
                           ("dentist", "Dental laboratory", ""), ("electrician", "Electrical engineer", ""),
                           ("landscaping", "Landscape architect", "")):
        assert page(scan, label, t) == ("default", None, "A local business."), (scan, label, page(scan, label, t))
    assert page("hair salon", "Nail salon", "nail_salon")[:2] == ("beauty", None)
    assert page("pressure washing service", "Car detailing service") == ("carwash", None, "A local business.")
    assert page("painter", "Contractor")[1] == page("painter", "")[1] == "paint"  # nothing useful from Google: our word
    assert page("painter", "General contractor") == ("trades", None, "A local company. Call for a quote.")
    assert "Your health, in local hands." not in {build("dentist", label="Veterinarian", city=x)["headline"] for x in "abcdefgh"}
    # every trade we search keeps its page, also under Google's usual name for it
    for scan, label, key, sub in (
            ("nail salon", "Nail salon", "beauty", None), ("hair salon", "Hair salon", "beauty", "hair"),
            ("auto repair", "Auto repair shop", "auto", None), ("restaurant", "Restaurant", "food", None),
            ("bakery", "Bakery", "food", None), ("plumber", "Plumber", "trades", "plumb"),
            ("electrician", "Electrician", "trades", "electric"), ("roofing contractor", "Roofing contractor", "trades", "roof"),
            ("painter", "Painter", "trades", "paint"), ("locksmith", "Locksmith", "trades", "lock"),
            ("landscaping", "Landscaper", "trades", "landscap"), ("cleaning service", "House cleaning service", "trades", "clean"),
            ("hvac contractor", "HVAC contractor", "trades", "hvac"), ("car wash", "Car wash", "carwash", None),
            ("food truck", "Food truck", "food", "truck"), ("pest control", "Pest control service", "trades", "pest"),
            ("garage door repair", "", "trades", "garage"), ("tree service", "Tree service", "trades", "tree"),
            ("fence contractor", "Fence contractor", "trades", "fence"), ("concrete contractor", "Concrete contractor", "trades", "concrete"),
            ("flooring contractor", "Flooring contractor", "trades", "floor"), ("remodeling contractor", "Kitchen remodeler", "trades", "remodel"),
            ("pool service", "Pool cleaning service", "trades", "pool"), ("moving company", "Moving company", "trades", "moving"),
            ("pressure washing service", "Pressure washing service", "trades", "pressure"),
            ("junk removal", "Junk removal service", "trades", "junk"), ("appliance repair", "Appliance repair service", "trades", "appliance"),
            ("handyman", "Handyman/Handywoman/Handyperson", "trades", "handyman"),
            ("carpet cleaning", "Carpet cleaning service", "trades", "carpet")):
        assert page(scan, "")[:2] == page(scan, label)[:2] == (key, sub), (scan, label, page(scan, ""), page(scan, label))


def test_pictures_are_credited_to_the_right_person():
    b = _business("photo")
    c = TestClient(app)
    name = "places/ChIJpreviewwordingphoto/photos/p0"
    src = f"/m/{b['token']}/photo?n={name}&s={local._photo_sig(b['token'], name)}"
    with mock.patch("creator_audit.places.FakePlaces.photo_uri", side_effect=local.places.PlacesError("busy")):
        assert c.get(src, follow_redirects=False).status_code == 404  # never our stock photo under their name
    # our stock photo isn't a picture of the business: no name on it, and not in the details search engines read
    def page(mock_, source, **kw):
        x = build("plumber", phone="(813) 555-0100", rating=4.6, reviews=40, photos=[f"/{i}.jpg" for i in range(6)],
                  photo_source=source, **kw)
        return env.get_template("site2.html").render(c=x, mock=mock_, preview_link=None, assist=None)
    paid = page(False, "stock")
    assert 'alt="Blue Fox' not in paid and paid.count('alt=""') == 6 and '"image": null' in paid
    theirs = page(False, None)
    assert theirs.count('alt="Blue Fox') == 6 and '"image": "/0.jpg"' in theirs
    # only the rating is shown: it is called that
    assert ">Google rating</a>" in paid and ">Reviews<" not in paid
    q = [{"rating": 5, "text": "They fixed our leak and explained every step.", "author": "Ann Lee", "lang": "en"}]
    assert ">Reviews</a>" in page(True, "stock", review_quotes=q)


def test_site_check_texts():
    html = "<html><head><title>Smith</title></head><body><p>Leave a review. Call us. 2012</p></body></html>"
    c = {x["key"]: x for x in sitecheck._checks(sitecheck._parse("https://a.test/", html), "https://a.test/", 1, 1, [], html, "Tampa FL")}
    text = " ".join(x["finding"] for x in c.values())
    for gone in ("scares", "most visitors have to", "32%", "random text", "97%", "show up in local", "no preview picture",
                 "can't tell", "10 seconds", "shows reviews", "looks current"):
        assert gone not in text, gone
    assert c["reviews"]["passed"] and c["reviews"]["finding"] == "" and c["fresh"]["passed"] and c["fresh"]["finding"] == ""
    assert "Tampa" in c["local"]["finding"] and "some phone visitors" in c["call"]["finding"]


def test_page_per_trade_2026_12_23():
    """Colours per trade are readable, their own service names are used only when they are service names, no filler."""
    for k, (accent, deep, soft) in copywriter.SUB_PALETTES.items():
        assert k in copywriter.SUBTRADES, k
        assert copywriter._contrast(accent, "#ffffff") >= 4.5 and copywriter._contrast(deep, "#ffffff") >= 10, k
    pack = dict(copywriter.TRADES["trades"], key="trades", subtrade="plumb", services=copywriter.SUBTRADES["plumb"]["services"])
    names = [s["name"] for s in copywriter.own_services({"services": [
        "Water Heater Replacement", "Sewer line repair", "SLAB LEAK DETECTION", "Repiping", "5 signs you need a plumber",
        "Why choose us", "Drain Cleaning Dayton", "Best plumbing repair", "Meet the team", "We fix leaks", "Contact us"]}, pack, "Dayton")]
    assert names == ["Water Heater Replacement", "Sewer line repair", "Slab leak detection", "Repiping"], names
    junk = ["No Water Heater Installation", "Website Design", "Phone Lines", "Water Heater Myths Debunked", "Frozen Pipe Prevention",
            "Pipe Repair Made Easy", "Plumbing Apprentice Wanted - Repairs", "Drain Cleaning Technician Hiring", "Drain Cleaning Coupons",
            "Recent Drain Cleaning", "Free Drain Cleaning", "Our Services", "Service Areas", "General", "Home", "Emergency", "Clogged Drains", "Broken Pipes", "Gas Leaks"]
    assert copywriter.own_services({"services": junk}, pack, "Dayton") == []
    food = dict(copywriter.TRADES["food"], key="food")
    assert copywriter.own_services({"services": ["DoorDash", "Uber Eats", "Grubhub", "Dining Room", "Order To Go"]}, food) == []
    two = copywriter.own_services({"services": ["DRAIN CLEANING", "Drain Cleaning Services", "Commercial Drain Cleaning"]}, pack)
    assert [s["name"] for s in two] == ["Drain cleaning"], two
    assert copywriter.own_services({"services": ["Services we do not offer", "Septic Tank Repair", "Gas Line Installation"]}, pack) == []
    for cat, names, main in (("barber shop", ["Haircuts", "Beard Trims", "Hot Towel Shaves", "Buzz Cut"], "haircut|cuts"),
                             ("hair salon", ["Women's Haircut", "Men's Haircut", "Hair Color", "Balayage & Highlights", "Hair Extensions"], "haircut"),
                             ("pest control", ["Ants", "Roaches", "Spiders", "Termites", "Bed Bugs", "Rodents"], "general pests"),
                             ("accountant", ["Individual Tax Returns", "Business Tax Returns", "Bookkeeping", "Payroll", "Tax Planning"], "tax returns"),
                             ("dog groomer", ["Haircuts", "Baths", "Nail Trims", "Ear Cleaning"], "haircut|coat trims"),
                             ("catering service", ["Weddings", "Corporate Events", "Private Parties", "Buffets"], "office meals|corporate")):
        p = copywriter.build(name="Blue Fox", theme_key=copywriter.theme_of(cat), category=cat, site={"services": names})
        got = [s["name"] for s in p["services"]]
        assert not p["services_sample"] and re.search(main, " ".join(got).lower()) and not copycheck.check(p), (cat, got, copycheck.check(p))
    p = copywriter.build(name="Blue Fox", theme_key="default", category="campground", site={"subheads": ["Coming in 2027"], "services": ["Cabins", "Playground", "Hot Showers"]})
    assert p["services_sample"] and "Call" not in p["sub"] + p["about"], p["services"]
    for cat in ("plumber", "roofing contractor", "accountant", "catering service", "dog boarding", "restaurant"):
        for n in "abcdefgh":  # the headline is picked by name and town
            assert "call" not in copywriter.build(name="Blue Fox " + n, theme_key=copywriter.theme_of(cat), category=cat, city=n)["headline"].lower(), cat
    assert {"Baths", "Coat trims", "Nail trims"} <= {s["name"] for s in build("dog groomer", "All breed dog grooming with baths, haircuts, nail trims and ear cleaning.")["services"]}
    h = copywriter.build(name="Blue Fox", theme_key="trades", category="hvac contractor", site={"services": ["AC REPAIR", "hvac maintenance", "Furnace Repair", "AC Installation"]})
    assert [s["name"] for s in h["services"]][:2] == ["AC repair", "HVAC maintenance"] and not copycheck.check(h), h["services"]
    a = {t["id"]: t["a"] for t in assistant.knowledge(h, mode="preview")["topics"]}
    assert "aC" not in str(a) and "hvac" not in str(a) and "AC repair: yes, that's on our list." in a["svc0"], a["svc0"]
    c = build("campground", "We have 12 cabins and 40 RV sites on the lake. Playground at the city park nearby.")
    assert "Cabins" in [s["name"] for s in c["services"]] and "Playground" not in [s["name"] for s in c["services"] ] and not copycheck.check(c)
    assert copywriter._subtrade("dog boarding", "Dog day care center") is None and copywriter._subtrade("dog boarding", "Kennel club") is None
    site = {"services": ["Water heater replacement", "Sewer line repair", "Repiping"], "photos": [], "paragraphs": []}
    c = copywriter.build(name="Benton Plumbing", theme_key="trades", city="Dayton", type_label="Plumber", category="plumber", site=site)
    assert [s["name"] for s in c["services"]] == site["services"] and not c["services_sample"] and not copycheck.check(c), copycheck.check(c)
    assert c["layout"] == "work" and not c["why_real"]  # no reasons of their own: that part is left out


def test_sample_list_says_so():
    for cat in ("nail salon", "restaurant", "auto repair", "pest control", "moving company", "pool service", "general contractor",
                "electrician", "roofing contractor", "barber shop", "dentist", "remodeling contractor", "appliance repair"):
        c = build(cat)
        names = {s["name"] for s in c["services"]}
        assert c["services_sample"] and c["services_title"] == "Sample list, you set the real one.", cat
        # nothing in a sample list needs a licence or permit of its own
        assert not names & {"Termites", "Long-distance moves", "Pool repairs", "Green pool cleanup", "Panel upgrades", "Additions",
                            "Refrigerators", "Catering", "Emergency service"}, (cat, names)
        assert copycheck.check(c) == [], (cat, copycheck.check(c))
        page = env.get_template("site2.html").render(c=c, mock=True, preview_link=None, assist=None)
        assert "Sample list, you set the real" in page and "What we" not in page and 'class="marquee"' not in page, cat
        # no headline that names services nobody told us about, and no service in the line under it
        assert not copywriter.HEADLINE_NEEDS.get(c["headline"]), (cat, c["headline"])
    c = build("plumber", "We fix leaks, clogged drains and water heaters.")
    assert not c["services_sample"] and c["services_title"] == "What we offer" and len(c["services"]) == 3
    assert build("pest control", "Termite inspections.")["services"][0]["name"] == "Termites"  # theirs when they say it
    assert {s["name"] for s in build("beauty salon")["services"]} == {"Facials", "Waxing", "Brows"}  # nails: nail salons only
    assert "Diagnostics" not in {s["name"] for s in build("tire shop")["services"]}
    assert [s["name"] for s in build("auto body shop")["services"]] == ["Our services"]
    assert build("general contractor", phone="(813) 555-0100")["sub"] == "A local company. Call for a quote."
    # the owner's list is theirs: our description only under our exact name, and never a sample
    o = build("tree service", owner={"services": ["Tree removal quotes", "Tree trimming", "Engine wash"]})
    assert not o["services_sample"] and o["owner_services"] and copycheck.check(o) == []
    assert [s["blurb"] for s in o["services"]] == ["Call us for details and pricing.", "Trimming and pruning.", "Call us for details and pricing."]
    # a paid site with no services left on the form never shows "you set the real one" to their customers
    assert not build("tree service", owner={"services": []})["services_sample"]


def test_facts_only_from_clear_words_about_themselves():
    f = copywriter._facts
    for text in ("Give us 24 hours notice if you need to cancel.", "In an emergency dial 911.", "Call emergency services first.",
                 "We cannot guarantee a walk-in spot on Saturdays.", "No warranty on parts.", "10 year manufacturer warranty.",
                 "Our technician has been ASE certified since 2009.", "At this address since 2011.", "BBB member since 2009.",
                 "Free consultation.", "Hassle-free quotes.", "We sell licensed products.", "We are not licensed for gas work.",
                 "Always hire a licensed and insured roofer.", "Are you licensed and insured?", "Support family-owned businesses.",
                 "Emergency lights and brakes.", "Online booking is available 24/7, so pick the time that suits you.",
                 # a year that isn't the year they started
                 "We have been offering lash extensions since 2019.", "We have been roofing homes since 1998.",
                 "We have been serving breakfast since 2020.", "Our second shop has been serving Brandon since 2018.",
                 "The building, established in 1905, is listed."):
        assert not any(f(text).values()), (text, f(text))
    for text, key, val in (("We have been in business since 1998.", "since", 1998), ("Established 1987.", "since", 1987),
                           ("We've been serving Tampa since 2004.", "since", 2004), ("Our plumbers are on call 24/7.", "emergency", True),
                           ("Family-owned and operated since 1975.", "since", 1975), ("Serving St. Petersburg since 2009.", "since", 2009),
                           ("24/7 emergency service.", "emergency", True), ("24-hour plumbing.", "emergency", True),
                           ("Satisfaction guaranteed.", "warranty", True), ("We guarantee our work.", "warranty", True),
                           ("Licensed, bonded and insured.", "insured", True), ("We are fully licensed.", "licensed", True),
                           ("Lic. #CFC1428641", "licensed", True), ("Free, no-obligation estimates.", "free_estimates", True),
                           ("Walk-ins welcome, no appointment needed.", "walk_ins", True), ("A family-owned shop.", "family", True)):
        assert f(text)[key] == val, (text, f(text))
    # the wording check holds a claim their text doesn't clearly make, even when the word is in it
    c = build("nail salon", "Give us 24 hours notice if you need to cancel, we cannot guarantee your spot.")
    assert not c["trust"] and "Emergency" not in json.dumps(c["why"])
    bad = dict(c, trust=[{"icon": "check", "text": "Emergency service"}, {"icon": "check", "text": "Work guaranteed"}])
    assert len(copycheck.check(bad)) == 2, copycheck.check(bad)


def test_known_for_needs_three_clear_reviews():
    def themes(*texts, pack="default"):
        return dict(copywriter.review_themes([{"rating": 5, "text": t} for t in texts], pack))
    assert not themes("This kind of repair takes time.", "Honestly, it was a kind of mess.", "Honestly fine.", "To be honest, ok.")
    assert not themes("Friendly staff.", "Very friendly crew.")  # two are not enough
    assert not themes("Not the fastest crew, and not quick to call back.", "It was not a fast job.", "Never quick service.")
    assert not themes("Family-friendly place.", "Kid friendly.", "Pet friendly patio.")
    assert not themes("Eco-friendly products.", "Vegan friendly menu.", "Friendly staff.", "User-friendly website.")
    assert not themes("I thoroughly enjoyed it.", "Thoroughly enjoyed my visit.", "Careful crew.")
    assert not themes("My polish chipped quickly.", "It chipped in no time.", "Quick service.")
    assert themes("They came out quickly.", "Fixed it very promptly.", "Fast service.") == {"quick service": 3}
    assert themes("Very thorough.", "Careful crew.", "Thoroughly cleaned it.") == {"careful work": 3}
    assert not themes("Asked for the money upfront.", "Paid upfront.", "Upfront payment.")
    assert themes("Friendly staff.", "So friendly and kind.", "Polite, quick.") == {"friendly service": 3}
    assert themes("Delicious pizza.", "Tasty wings.", "Great food.", pack="food") == {"good food": 3}
    q = [{"rating": 5, "text": t, "author": "Ann", "lang": "en"} for t in ("Fair price.", "Great prices!", "Very fair pricing.")]
    c = build("roofing contractor", review_quotes=q)
    assert c["headline"].endswith("known for fair prices.") and c["why"][0]["text"] == "3 Google reviews say so."


def _pick(data: dict, text: str):
    """The topic the page's own script picks (templates/_assist.html best()), in Python."""
    n = assistant.norm(text)
    pad, words, top, score = f" {n} ", set(n.split()), None, 0
    for t in data["topics"]:
        s = sum(((2 if f" {k} " in pad else 0) if " " in k else (1 if k in words else 0)) for k in t["kw"])
        if s > score:
            top, score = t, s
    return top["id"] if top else None


def test_chat_says_only_what_the_page_backs():
    a = {t["id"]: t["a"] for t in assistant.knowledge(build("pest control", phone="(813) 555-0100"), mode="preview")["topics"]}
    assert "sample list" in a["services"] and not any(k.startswith("svc") for k in a)
    assert "Yes" not in a["urgent"] + a["licensed"] + a["warranty"]
    a = {t["id"]: t["a"] for t in assistant.knowledge(
        build("plumber", "Drain cleaning, leak repairs and water heaters. In business since 1998."), mode="preview")["topics"]}
    assert a["services"].startswith("We offer Leak repairs") and "svc0" in a and "in business since 1998" in a["story"]
    assert "serving the area" not in a["story"]
    # "licensed" says what their site says; it's no answer to other questions
    kb = assistant.knowledge(build("plumber", "We are fully licensed.", phone="(813) 555-0100"), mode="live")
    lic = next(t for t in kb["topics"] if t["id"] == "licensed")["a"]
    assert lic.startswith("Our website says we're licensed. For anything else, please ask the team") and "insured" not in lic
    assert _pick(kb, "are you licensed") == _pick(kb, "are you insured") == "licensed"
    for q in ("are you bonded", "are your technicians certified", "do you work with my insurance"):
        assert _pick(kb, q) != "licensed", q


def _place(n: str, **kw) -> dict:
    d = {"place_id": f"ChIJpreviewwording{n}", "name": "Blue Fox", "address": "1 Main St, Tampa, FL 33601, USA",
         "postal": {"city": "Tampa", "state": "FL"}, "phone": "(813) 555-0100", "rating": 4.6, "reviews": 40,
         "hours": ["Monday: 9:00 AM – 5:00 PM"], "photos": 3, "maps_uri": "https://maps.google.com/?cid=1", "type": "plumber",
         "type_label": "Plumber", "status": "OPERATIONAL", "website": None, "photo_refs": [], "review_quotes": []}
    return {**d, **kw}


def _business(n: str, site: dict | None = None, source: str | None = None):
    with mock.patch.object(local, "ai_mention_check", return_value=None):
        bid = local.build_business(_place(n), "plumber", "Tampa FL", site, auto_send=False)
    db.update("businesses", bid, {"source": source, "contact_email": f"{n}@shop.test"})
    return db.q1("SELECT * FROM businesses WHERE id=?", (bid,))


SITE = {"score": 40, "checks": [], "paragraphs": ["We fix leaks."], "photos": ["https://their.test/a.jpg"],
        "final_url": "https://their.test/", "domain": "their.test"}


def test_offer_page_and_qa():
    c = TestClient(app)
    b, mine = _business("offer", SITE), _business("selfserve", source="self_serve")
    with mock.patch.object(local, "live_details", return_value=_place("offer")):
        page, own = c.get(f"/b/{b['token']}?staff=1").text, c.get(f"/b/{mine['token']}?staff=1").text
        mock_page = c.get(f"/m/{mine['token']}?staff=1").text
    for p in (page, own, mock_page):
        assert "only you have this link" not in p and "Private preview" not in p and "private preview" not in p
        assert "Hidden from search engines" in p
    assert "before reaching out" in page and "before reaching out" not in own
    assert "here on reelkix.com" not in page and "secure checkout page" in page
    assert "On a reelkix.com link, usually within minutes" in page and "small change to make at the company" in page
    assert "yours goes here" not in mock_page
    free = c.get("/website-preview").text
    assert "score out of 100" not in free and "only keep the Google place ID" not in free
    assert "IP address are stored for the daily limit" in free and "30 days" not in free  # OLD_DATA_CLEANUP is off
    # the Q&A
    def qa(x, redesign, pictures):
        kb = assistant.sales_knowledge(x, name="Blue Fox", price=24900, full_price=29900, offer_until=None, pro_price=74900,
                                       expires="Thursday, January 14", redesign=redesign, staff=False, pictures=pictures)
        # the preview's last day, not the paid year
        for q in ("When does this preview expire?", "How long does the preview stay online?", "How long will the preview be up?",
                  "How long does this preview last?"):
            assert _pick(kb, q) == "preview", (q, _pick(kb, q))
        assert _pick(kb, "When does the offer expire?") in ("preview", "price") and _pick(kb, "what about renewal next year") == "renew"
        assert _pick(kb, "what is the price") == "price" and _pick(kb, "can you change the preview") == "changes"
        for q in ("can you add online booking", "can you add a store?", "can you add online ordering", "can you add a payment button"):
            assert _pick(kb, q) == "online", (q, _pick(kb, q))  # the site can't do these: never "Yes. Tell me"
        return {t["id"]: t["a"] for t in kb["topics"]}
    assert local.preview_pictures(b, _place("offer")) == "own" and local.preview_pictures(mine, _place("selfserve")) == "listing"
    assert local.preview_pictures(dict(b, site_json=json.dumps({"logo": "x"})), {}) == "logo"
    a, n = qa(b, True, "own"), qa(mine, False, "listing")
    assert a["refund"].startswith("All sales are final. That's why") and "start building" not in a["refund"]
    assert "every detail" not in " ".join(a.values()) and "anything you like" not in " ".join(a.values())
    assert "small change to make" in a["domain"] and "exact steps" in a["domain"]
    assert "first 60 days" in a["own"] and "yours to keep" in a["own"] and "The words" not in a["own"]
    assert "photos from your current website" in a["pro"] and "Google listing or are sample photos" in n["pro"]
    assert "once we have your photos and access to your Google profile" in a["pro"] and "once we have your photos" in a["fast"]
    assert "starts with stock photos" in n["included"] and "stock photos" not in a["included"]
    assert "private" not in a["who"] and "found your business" not in a["who"]
    assert "Google rating" in a["seo"] and "reviews" not in a["seo"] and "on every screen" not in a["mobile"]
    assert "we won't email you about this website again" in a["stop"]
    assert not any("—" in x for x in [*a.values(), *n.values()])


def test_opt_out_empties_the_website_copy():
    c = TestClient(app)
    b = _business("optout", SITE)
    db.update("businesses", b["id"], {"preview_json": json.dumps({"tagline": "Hi."}), "shot_key": "abc", "shots_at": db.iso()})
    ask, page = c.get(f"/optout/{b['token']}").text, c.post(f"/optout/{b['token']}").text
    assert "deleted the preview" in page and "stopped our emails about this website" in page
    for p in (ask, page):  # another Reelkix program has its own list: promise only what this one does
        assert "hear from us" not in p and "mailing" not in p and "contact us again" not in p
    r = db.q1("SELECT * FROM businesses WHERE id=?", (b["id"],))
    assert r["stage"] == "optout" and r["site_json"] is None and r["preview_json"] is None and r["shot_key"] is None
    assert r["site_url"] and db.q1("SELECT 1 AS x FROM dnc WHERE email='optout@shop.test'")  # what keeps us away stays
    # the unsubscribe link in an email sets the stage elsewhere: the daily clean-up empties those too
    b2, kept = _business("unsub", SITE), _business("stays", SITE)
    db.update("businesses", b2["id"], {"stage": "optout"})
    local.expire_and_purge()
    assert db.q1("SELECT site_json FROM businesses WHERE id=?", (b2["id"],))["site_json"] is None
    assert db.q1("SELECT site_json FROM businesses WHERE id=?", (kept["id"],))["site_json"]


def test_paid_sites_show_todays_rating():
    b = _business("rating")
    db.update("businesses", b["id"], {"paid_at": db.iso(), "stage": "paid"})
    content = {"name": "Blue Fox", "type": "plumber", "theme": "trades", "services": ["Leak repairs"], "tagline": "Dry.",
               "blurb": "Plumbers.", "rating": 4.1, "reviews": 20, "category": "plumber"}
    old = db.iso(db.now() - timedelta(days=100))
    sid = db.insert("sites", {"business_id": b["id"], "slug": "blue-fox", "status": "live", "content_json": json.dumps(content),
                              "created_at": old, "live_at": old, "first_live_at": old, "published_at": db.iso()})

    def site():
        return db.q1("SELECT * FROM sites WHERE id=?", (sid,))
    with mock.patch.object(local, "live_details", return_value=_place("rating")) as ld:
        assert local.refresh_site_ratings() == {"read": 1, "changed": 1, "hidden": 0}
        assert local.refresh_site_ratings()["read"] == 0 and ld.call_count == 1  # once a day
    s = site()
    assert s["published_at"] is None and s["live_at"] == old  # published again; the paid year doesn't move
    assert "4.6 from 40 Google reviews" in json.dumps(sitepub.site_content(s)["proof"])
    # not readable: yesterday's number stays a few days, then the numbers go until Google answers again
    for days, rating in ((3, 4.6), (9, None)):
        c = {**json.loads(site()["content_json"]), "rating_at": db.iso(db.now() - timedelta(days=days))}
        db.update("sites", sid, {"content_json": json.dumps(c)})
        with mock.patch.object(local, "live_details", return_value=None):
            local.refresh_site_ratings()
        assert json.loads(site()["content_json"])["rating"] == rating, days
    with mock.patch.object(local, "details_left", return_value=0), mock.patch.object(local, "live_details") as ld:
        local.refresh_site_ratings()
        assert not ld.called  # calls kept for preview visits
    with mock.patch.object(local, "live_details", return_value=_place("rating", rating=4.7, reviews=41)):
        assert local.refresh_site_ratings()["changed"] == 1
    assert any(t[0] == "site_ratings" for t in tasks.TASKS)


def test_headline_is_not_said_twice():
    """2026-12-28: the line under the headline never starts with the headline itself."""
    seen = 0
    for cat in ("garage door repair", "pest control", "tree service", "concrete contractor", "pressure washing service", "junk removal", "fence contractor", "plumber", "roofing contractor"):
        for name in "abcdefghij":
            c = copywriter.build(name=f"Test {name}", theme_key="trades", city="Dayton", state="OH", phone="(937) 555-0142", category=cat)
            assert not c["sub"].lower().startswith(c["headline"].rstrip(".").lower() + "."), (cat, c["headline"], c["sub"])
            seen += c["sub"] == "Call for a quote."
    assert seen

def test_trade_outline_2026_12_24():
    """No picture of a painter on a fence, tree or pest company's page: without photos of their own they get their trade's outline."""
    for cat in ("fence contractor", "tree service", "pest control", "junk removal", "garage door repair", "concrete contractor", "pressure washing service",
                "locksmith", "pool service", "moving company", "appliance repair", "carpet cleaning", "flooring contractor"):
        assert local.stock_photos("trades", cat) == [], cat
        c = copywriter.build(name="Test Place", theme_key="trades", city="Dayton", state="OH", phone="(937) 555-0142", category=cat)
        assert c["icon"] in copywriter.SUB_ICON and c["icons"][c["icon"]], (cat, c["icon"])
    assert local.stock_photos("trades", "roofing contractor") and local.stock_photos("trades", "handyman")


def test_no_em_dashes_in_our_own_words():
    texts = list(copywriter._pack_text()) + [x for k in ("biz_preview", "self_serve", "optout", "site", "site2")
                                             for x in re.sub(r"\{[#%].*?[#%]\}|<style.*?</style>|<script.*?</script>", " ", (
                                                 Path(copywriter.__file__).parent / "templates" / f"{k}.html").read_text("utf-8"),
                                                             flags=re.S).split("\n")]
    assert not [t for t in texts if "—" in t]


if __name__ == "__main__":
    db.init()
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(name, "OK")
    print("PREVIEW WORDING PASSED")
