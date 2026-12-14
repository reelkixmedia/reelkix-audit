"""Website copy engine (free, no AI): turns a business's real facts + their own words into the content of a
high-converting local-business site.

What the research says and how each rule shows up here:
- Visitors decide to stay or leave in about the first 10 seconds (NN/G, from Microsoft Research dwell-time data),
  so the hero says WHAT you do, WHERE, and WHY you, in one short headline + one line of proof, with one obvious action.
- 97% of consumers read reviews for local businesses and 47% won't use one with fewer than 20 (BrightLocal Local
  Consumer Review Survey 2026), so real Google rating + count sits right under the headline and next to every call
  to action. Proof is only shown when it's real: nothing here invents years, licences or awards.
- Most local searches happen on phones and a 1s -> 3s load raises bounce probability 32% (Google/SOASTA), so the
  page is a single fast static file with a tap-to-call bar that never leaves the screen on mobile.
- People scan in an F-pattern when nothing guides the eye (NN/G), so every section opens with a plain heading that
  makes sense on its own, then 1-2 short sentences. Services read as customer outcomes, not jargon.
- Trust signals work best near the action (practitioner A/B testing), so proof is repeated beside the final call
  to action, plus clear service area, hours and directions that answer "can they help me, today, here?".
- Copy rules: second person ("you"), short sentences, specific verbs, no hype words ("best", "world-class",
  "#1"), no exclamation marks, every claim traceable to their site, Google, or a plain description of the trade.
"""
from __future__ import annotations

import functools
import hashlib
import re

# ------------------------------------------------------------------ trade packs
# Rule (2026-11-30): generic pack copy DESCRIBES the trade and invites a call. It never promises how THIS business
# works (on time, same-day, free, approval first, clean tools...). Promises only appear when their own site or
# Google says so (see _facts and why_items). copycheck.py enforces it before anything is emailed.
# services: (keywords to recognise it in their own site text, name, plain description of the service)
TRADES = {
    "barber": {
        "noun": "barbershop",
        "headlines": ["Fresh cuts, clean fades, sharp line-ups.", "Your next cut, close to home.", "Cuts, fades and beard work."],
        "promise": "Haircuts, fades and beard trims{in}.",
        "primary": ("Call to book", "Call us"),
        "services": [
            (("fade", "skin fade", "taper"), "Fades & tapers", "Blends from skin to length, shaped to your head."),
            (("haircut", "cut", "classic"), "Classic cuts", "Scissor and clipper cuts for every style."),
            (("beard", "trim", "line up", "line-up", "edge"), "Beard trims & line-ups", "Edges and beards shaped to your face."),
            (("shave", "hot towel", "razor"), "Hot towel shaves", "A straight-razor shave with hot towels."),
            (("kid", "child", "boys"), "Kids' cuts", "Cuts for younger clients."),
            (("design", "hard part"), "Designs & hard parts", "Parts and freehand designs."),
        ],
        "process": [("Pick a time", "Call ahead or stop by."), ("Show us the look", "Bring a photo or describe it."),
                    ("Walk out fresh", "Cut, styled and lined up.")],
        "faqs": [("Do you take walk-ins?", "Call ahead and ask about the current wait, or book a time."),
                 ("How much is a haircut?", "Prices depend on the service. Call us for an exact price.")],
    },
    "beauty": {
        "noun": "salon",
        "headlines": ["Look good. Leave relaxed.", "Your next appointment, close to home.", "Nails, hair and beauty care."],
        "promise": "Beauty services{in}. Call to book your appointment.",
        "primary": ("Call to book", "Call us"),
        "services": [
            (("manicure", "mani"), "Manicures", "Shaped, cleaned and polished nails."),
            (("pedicure", "pedi"), "Pedicures", "A soak, scrub and polish for your feet."),
            (("gel", "shellac"), "Gel polish", "Glossy color made to last."),
            (("acrylic", "full set", "fill", "extension", "dip"), "Acrylics, dip & fills", "Full sets and fills, shaped how you like them."),
            (("nail art",), "Nail art", "From simple lines to detailed custom designs."),
            (("color", "colour", "highlight", "balayage"), "Color & highlights", "Color chosen to suit you."),
            (("blowout", "styling", "updo"), "Styling & blowouts", "Styles for every day or a big event."),
            (("wax", "brow", "lash"), "Brows, lashes & waxing", "Shaping that frames your face."),
            (("facial",), "Facials", "Treatments for your skin type."),
        ],
        "process": [("Book your time", "Call us to pick a slot."), ("Talk it through", "Tell us what you'd like."),
                    ("Enjoy the result", "Leave looking and feeling good.")],
        "faqs": [("Do I need an appointment?", "Call us to check today's availability or book ahead."),
                 ("What are your prices?", "It depends on the service. Call us and ask for a price.")],
    },
    "food": {
        "noun": "restaurant",
        "headlines": ["Good food, close to home.", "Hungry? You know where to find us.", "Come hungry."],
        "promise": "Food made in our kitchen{in}.",
        "primary": ("Call us", "Call us"),
        "services": [
            (("dine in", "dining room", "eat in"), "Dine in", "Grab a table and settle in."),
            (("takeout", "take out", "to go", "pickup", "pick up"), "Takeout", "Call ahead and pick it up."),
            (("delivery", "we deliver", "doordash", "ubereats", "grubhub"), "Delivery", "Your favorites brought to your door."),
            (("cater",), "Catering", "Food for the office, the party or the family."),
            (("breakfast", "brunch"), "Breakfast & brunch", "Plates to start the day."),
            (("lunch special",), "Lunch specials", "A filling meal in the middle of your day."),
            (("dessert", "cake", "pastr"), "Desserts", "Something sweet to finish."),
        ],
        "process": [("See the menu", "Call us or stop by."), ("Order", "Tell us what you'd like."), ("Enjoy", "Here or wherever you are.")],
        "faqs": [("Can I order ahead?", "Call us and ask about ordering ahead."),
                 ("Do you have options for dietary needs?", "Tell us what you need when you order and we'll help you choose.")],
    },
    "auto": {
        "noun": "auto shop",
        "headlines": ["Car trouble? Let's get you back on the road.", "Repairs and maintenance for your car.",
                      "Keep your car running right."],
        "promise": "Your neighborhood auto shop{in}. Call for a quote.",
        "primary": ("Call for a quote", "Call the shop"),
        "services": [
            (("diagnos", "check engine"), "Diagnostics", "Warning lights and strange noises tracked down."),
            (("brake",), "Brakes", "Pads, rotors and fluid."),
            (("oil change", "lube"), "Oil changes", "Oil and filter service."),
            (("tire", "tyre", "alignment", "rotation"), "Tires & alignment", "Tires, rotation and alignment."),
            (("a/c", "air condition"), "A/C & heating", "Cold air in summer and heat in winter."),
            (("transmission",), "Transmission", "Transmission service and repair."),
            (("engine",), "Engine repair", "From misfires to major repairs."),
            (("battery", "alternator", "starter"), "Battery & electrical", "Batteries, starters and alternators."),
            (("inspection",), "Inspections", "Vehicle inspections."),
        ],
        "process": [("Call or drop by", "Tell us what the car is doing."), ("Get a quote", "Ask for the price before work starts."),
                    ("Back on the road", "Pick up your car when it's ready.")],
        "faqs": [("Can I get a quote first?", "Yes. Call and describe the problem, and ask for a price before any work."),
                 ("How long will it take?", "It depends on the job. Ask for a time estimate when you call.")],
    },
    "carwash": {
        "noun": "car wash",
        "headlines": ["A clean car, close to home.", "Bring it in dirty. Drive out clean.", "Your car, clean again."],
        "promise": "Your local car wash{in}.",
        "primary": ("Get directions", "Call us"),
        "services": [
            (("exterior", "wash", "tunnel", "touchless", "hand wash"), "Exterior wash", "Dirt, salt and grime washed off."),
            (("interior", "vacuum"), "Interior cleaning", "Seats, carpets and dash cleaned up."),
            (("detail",), "Detailing", "A deeper clean, inside and out."),
            (("wax", "ceramic", "polish", "sealant"), "Wax & protection", "A shine that helps protect the paint."),
            (("tire shine", "wheel"), "Wheels & tires", "Clean wheels and dressed tires."),
            (("membership", "unlimited", "monthly"), "Memberships", "Wash plans for regular visits."),
        ],
        "fallback": ["Exterior wash", "Interior cleaning", "Detailing"],
        "process": [("Pull in", "Come by during opening hours."), ("Pick your wash", "Choose the clean you want."),
                    ("Drive out clean", "Back on the road with a clean car.")],
        "faqs": [("Do I need an appointment?", "Call ahead and ask, especially for detailing."),
                 ("How much is a wash?", "Prices depend on the wash. Call us or see the options when you arrive.")],
    },
    "health": {
        "noun": "practice",
        "headlines": ["Care close to home.", "Your health, in local hands.", "Book your visit."],
        "promise": "Local care{in}. Call to book a visit.",
        "primary": ("Call to book", "Call us"),
        "services": [
            (("new patient",), "New patients", "First visits for new patients."),
            (("exam", "checkup", "check-up", "consult"), "Exams & consultations", "A thorough look and a clear plan."),
            (("cleaning", "hygien"), "Cleanings", "Routine care to prevent problems."),
            (("adjust", "chiro", "spine"), "Adjustments", "Care for pain and movement."),
            (("therapy", "rehab", "physio"), "Therapy & rehab", "Plans to help you recover."),
            (("same day", "same-day", "urgent"), "Same-day visits", "Call to ask about same-day availability."),
            (("insurance",), "Insurance", "Call to ask what your plan covers."),
        ],
        "process": [("Call to book", "Find a time that works."), ("Your visit", "Ask your questions."), ("Your plan", "Know your next steps.")],
        "faqs": [("Are you taking new patients?", "Call us to check availability."),
                 ("Do you take my insurance?", "Call with your plan details and ask before your visit.")],
    },
    "trades": {
        "noun": "company",
        "headlines": ["Need it fixed? Call us.", "Local help for your home.", "Repairs and installs, close to home."],
        "promise": "{services}{in}. Call for a quote.",
        "primary": ("Call for a quote", "Call us"),
        "services": [
            (("repair", "leak"), "Repairs", "Repairs for the problem you're dealing with."),
            (("install", "replacement"), "Installations", "New equipment installed and tested."),
            (("24/7", "24-hour", "24 hour", "emergency service"), "Emergency service", "Call to ask about urgent jobs."),
            (("maintenance", "tune-up", "tune up", "service plan"), "Maintenance", "Regular checks that prevent breakdowns."),
            (("free estimate", "free quote"), "Free estimates", "Ask for a free estimate."),
        ],
        "process": [("Call us", "Tell us what you need."), ("Get a price", "Ask for a quote before work starts."),
                    ("Get it done", "Book a time that works for you.")],
        "faqs": [("How do you price a job?", "Call us to describe the job and ask how it's priced."),
                 ("How soon can you come out?", "Call us and ask for the earliest time available."),
                 ("What areas do you serve?", "Call to confirm we cover your address.")],
    },
    "default": {
        "noun": "business",
        "headlines": ["Local and close to home.", "Here when you need us.", "Stop by or give us a call."],
        "promise": "A local business{in}.",
        "primary": ("Call us", "Call now"),
        "services": [],
        "process": [("Call or stop by", "Tell us what you need."), ("Ask us anything", "We'll point you the right way."),
                    ("Visit", "Directions are one tap away.")],
        "faqs": [("How do I get started?", "Call us and we'll take it from there.")],
    },
}
# Sub-trade packs, picked by the scan category / Google type: a roofer gets roofing, a locksmith gets locks.
# services as above; "headlines"/"promise" override the trade pack's generic lines.
SUBTRADES = {
    "roof": {"headlines": ["Roof repairs and replacements.", "A solid roof over your head.", "Roof trouble? Call us."],
             "promise": "Local roofers{in}. Call for a quote.",
             "services": [(("repair", "leak"), "Roof repairs", "Leaks and storm damage found and fixed."),
                          (("replace", "new roof", "reroof"), "Roof replacement", "A complete new roof."),
                          (("inspect",), "Roof inspections", "A report on your roof's condition."),
                          (("gutter",), "Gutters", "Gutters and downspouts that move water away."),
                          (("siding",), "Siding", "Siding that protects your home."),
                          (("storm", "insurance claim"), "Storm damage", "Help after a storm.")]},
    "plumb": {"headlines": ["Leaks, drains and water heaters.", "Plumbing problems? Call us.", "Local plumbing help."],
              "promise": "Local plumbers{in}. Call for a quote.",
              "services": [(("leak", "repair"), "Leak repairs", "Drips and leaks found and fixed."),
                           (("drain", "clog", "sewer"), "Drain cleaning", "Slow or blocked drains cleared."),
                           (("water heater", "tankless"), "Water heaters", "Repairs and new installs."),
                           (("toilet", "faucet", "fixture", "sink"), "Fixtures", "Toilets, faucets and sinks."),
                           (("repipe", "pipe"), "Pipe repairs", "Damaged or old pipes repaired or replaced."),
                           (("24/7", "emergency"), "Emergency plumbing", "Call to ask about urgent jobs.")]},
    "electric": {"headlines": ["Wiring, panels and lighting.", "Electrical problems? Call us.", "Local electrical work."],
                 "promise": "Local electricians{in}. Call for a quote.",
                 "services": [(("repair", "troubleshoot"), "Electrical repairs", "Flickering lights, dead outlets and tripping breakers."),
                              (("panel", "breaker"), "Panel upgrades", "More capacity for modern homes."),
                              (("lighting", "fixture", "ceiling fan"), "Lighting & fans", "Fixtures, recessed lights and fans installed."),
                              (("outlet", "switch", "wiring", "rewire"), "Outlets & wiring", "New outlets, switches and wiring."),
                              (("ev charger", "ev charging", "charger"), "EV chargers", "Home car chargers installed."),
                              (("generator",), "Generators", "Backup power for outages.")]},
    "hvac": {"headlines": ["Heating and cooling for your home.", "Too hot? Too cold? Call us.", "Local heating and air."],
             "promise": "Local heating and air conditioning service{in}. Call for a quote.",
             "services": [(("a/c", "air condition", "cooling"), "AC repair & install", "Cooling repairs and new systems."),
                          (("heating", "furnace", "boiler"), "Heating repair & install", "Heating repairs and new systems."),
                          (("heat pump",), "Heat pumps", "Heating and cooling in one system."),
                          (("maintenance", "tune-up", "tune up"), "Maintenance", "Seasonal tune-ups."),
                          (("duct", "air quality", "filter"), "Ducts & air quality", "Cleaner air and even temperatures."),
                          (("24/7", "emergency"), "Emergency service", "Call to ask about urgent jobs.")]},
    "paint": {"headlines": ["Interior and exterior painting.", "A fresh coat, close to home.", "Painting for homes and businesses."],
              "promise": "Local painters{in}. Call for a quote.",
              "services": [(("interior",), "Interior painting", "Walls, ceilings and trim."),
                           (("exterior",), "Exterior painting", "Finishes made for the weather."),
                           (("cabinet",), "Cabinet painting", "A new look for your kitchen."),
                           (("drywall",), "Drywall repair", "Holes and cracks repaired."),
                           (("commercial",), "Commercial painting", "Offices and storefronts.")]},
    "landscap": {"headlines": ["Lawns, gardens and yards.", "A yard you'll enjoy.", "Local lawn and landscape care."],
                 "promise": "Local lawn and landscape care{in}. Call for a quote.",
                 "services": [(("mow", "lawn"), "Lawn care", "Mowing, edging and lawn care."),
                              (("landscape design", "planting", "install"), "Landscape design", "Planting beds and layouts."),
                              (("tree", "trim", "prun"), "Tree & shrub care", "Trimming trees and shrubs."),
                              (("mulch", "cleanup", "clean-up"), "Seasonal cleanups", "Leaves, mulch and beds refreshed."),
                              (("irrigat", "sprinkler"), "Irrigation", "Sprinkler systems."),
                              (("paver", "hardscape", "patio"), "Patios & hardscapes", "Paver patios and walkways.")]},
    "clean": {"headlines": ["Cleaning for homes and offices.", "Come home to a clean place.", "Local cleaning help."],
              "promise": "Local cleaners{in}. Call for a quote.",
              "services": [(("house", "home", "residential", "maid"), "Home cleaning", "Regular home cleaning."),
                           (("deep clean",), "Deep cleaning", "Top-to-bottom cleaning."),
                           (("move-in", "move in", "move-out", "move out"), "Move-in / move-out", "Empty-home cleaning."),
                           (("office", "commercial", "janitorial"), "Office cleaning", "Cleaning for workplaces."),
                           (("carpet", "upholster"), "Carpet cleaning", "Carpets and furniture."),
                           (("window", "pressure wash"), "Windows & pressure washing", "Windows and outside surfaces.")]},
    "lock": {"headlines": ["Locked out? Call us.", "Locks, keys and security.", "Local locksmith help."],
             "promise": "Local locksmiths{in}. Call us when you need us.",
             "services": [(("lockout", "locked out"), "Lockouts", "Help getting back in."),
                          (("rekey",), "Rekeying", "New keys for your existing locks."),
                          (("install", "deadbolt", "smart lock"), "Lock installs", "Deadbolts and smart locks."),
                          (("car key", "key fob", "automotive"), "Car keys", "Replacement car keys and fobs."),
                          (("commercial", "master key", "access control"), "Business security", "Master keys and access control.")]},
    "hair": {"headlines": ["Cuts, color and styling.", "Your next hair appointment.", "Hair care close to home."],
             "promise": "Your local hair salon{in}. Call to book.",
             "services": [(("cut", "haircut"), "Haircuts", "Cuts for your hair type."),
                          (("color", "colour", "highlight", "balayage", "ombre"), "Color & highlights", "Color chosen to suit you."),
                          (("blowout", "styling", "updo"), "Styling & blowouts", "Styles for every day or a big event."),
                          (("keratin", "treatment", "smooth"), "Treatments", "Smoothing and strengthening treatments."),
                          (("extension",), "Extensions", "Added length and volume."),
                          (("bridal", "wedding"), "Bridal & events", "Hair for the big day.")]},
    "truck": {"headlines": ["Street food worth finding.", "Good food on wheels.", "Find the truck. Grab a bite."],
              "promise": "Food truck{in}. Call or check our socials for where we're parked.",
              "services": [(("menu",), "The menu", "Call us to ask what's cooking today."),
                           (("cater", "event", "party", "wedding"), "Catering & events", "Book the truck for your event."),
                           (("schedule", "location", "find us"), "Where to find us", "Call us or check our socials for today's spot.")]},
    # 2026-12-09: higher-ticket home services added to the scan. Plain descriptions of the trade only, no promises.
    "pest": {"headlines": ["Pest control for homes and businesses.", "Bugs or rodents? Call us.", "Local pest control."],
             "promise": "Local pest control{in}. Call for a quote.",
             "services": [(("ants", "roach", "spider", "general pest"), "General pests", "Ants, roaches and spiders."),
                          (("rodent", "mice", "rats"), "Rodents", "Mice and rats removed and kept out."),
                          (("termite",), "Termites", "Termite inspections and treatment."),
                          (("mosquito",), "Mosquitoes", "Yard treatments for mosquitoes."),
                          (("bed bug",), "Bed bugs", "Bed bug inspections and treatment."),
                          (("wildlife", "raccoon", "squirrel"), "Wildlife removal", "Animals removed from your home.")]},
    "garage": {"headlines": ["Garage door repair and installs.", "Garage door stuck? Call us.", "Local garage door service."],
               "promise": "Local garage door service{in}. Call for a quote.",
               "services": [(("repair", "broken"), "Garage door repair", "Doors that stick, sag or won't open."),
                            (("spring",), "Spring replacement", "Broken springs replaced."),
                            (("opener", "motor"), "Openers", "Openers repaired or installed."),
                            (("new door", "install", "replace"), "New garage doors", "New doors measured and installed."),
                            (("cable", "track", "roller"), "Cables & tracks", "Off-track doors put right.")]},
    "tree": {"headlines": ["Tree trimming and removal.", "Trees taken care of.", "Local tree service."],
             "promise": "Local tree service{in}. Call for a quote.",
             "services": [(("trim", "prun"), "Tree trimming", "Trimming and pruning."),
                          (("remov",), "Tree removal", "Trees taken down safely."),
                          (("stump",), "Stump grinding", "Stumps ground down."),
                          (("storm", "emergency"), "Storm cleanup", "Fallen trees and limbs cleared."),
                          (("land clear", "lot clear"), "Land clearing", "Lots cleared for building.")]},
    "fence": {"headlines": ["Fences built and repaired.", "A fence that fits your yard.", "Local fence company."],
              "promise": "Local fence installs and repairs{in}. Call for a quote.",
              "services": [(("install", "new fence"), "Fence installation", "New fences built to fit your property."),
                           (("repair",), "Fence repair", "Damaged sections and gates repaired."),
                           (("gate",), "Gates", "Gates installed and repaired."),
                           (("vinyl",), "Vinyl fences", "Low-upkeep vinyl fencing."),
                           (("wood", "privacy"), "Wood & privacy fences", "Wood fences for privacy."),
                           (("chain link", "chain-link"), "Chain link", "Chain link fencing.")]},
    "concrete": {"headlines": ["Driveways, patios and slabs.", "Concrete for your home.", "Local concrete contractor."],
                 "promise": "Local concrete work{in}. Call for a quote.",
                 "services": [(("driveway",), "Driveways", "New and replaced driveways."),
                              (("patio",), "Patios", "Concrete patios."),
                              (("sidewalk", "walkway"), "Sidewalks & walkways", "Paths poured and repaired."),
                              (("slab", "foundation"), "Slabs & foundations", "Slabs poured for building."),
                              (("stamp", "decorative"), "Stamped concrete", "Decorative finishes."),
                              (("repair", "crack"), "Concrete repair", "Cracks and damage repaired.")]},
    "floor": {"headlines": ["Floors installed and refinished.", "New floors for your home.", "Local flooring."],
              "promise": "Local flooring installs{in}. Call for a quote.",
              "services": [(("hardwood",), "Hardwood", "Hardwood installed and refinished."),
                           (("laminate", "vinyl", "lvp"), "Laminate & vinyl", "Laminate and vinyl plank floors."),
                           (("tile",), "Tile", "Tile floors installed."),
                           (("carpet",), "Carpet", "Carpet installed."),
                           (("refinish", "sanding"), "Refinishing", "Worn floors sanded and refinished.")]},
    "remodel": {"headlines": ["Kitchens, baths and more.", "Remodeling for your home.", "Local remodeling."],
                "promise": "Local home remodeling{in}. Call for a quote.",
                "services": [(("kitchen",), "Kitchen remodels", "Kitchens updated or rebuilt."),
                             (("bath",), "Bathroom remodels", "Bathrooms updated or rebuilt."),
                             (("addition",), "Additions", "More room for your home."),
                             (("basement",), "Basements", "Finished basements."),
                             (("deck", "porch"), "Decks & porches", "Outdoor living space."),
                             (("repair", "handyman"), "Repairs", "Smaller jobs around the house.")]},
    "pool": {"headlines": ["Pool cleaning and repair.", "A clean pool all season.", "Local pool service."],
             "promise": "Local pool service{in}. Call for a quote.",
             "services": [(("clean", "weekly", "maintenance"), "Pool cleaning", "Regular cleaning and chemicals."),
                          (("repair", "pump", "filter", "heater"), "Pool repairs", "Pumps, filters and heaters repaired."),
                          (("green", "algae"), "Green pool cleanup", "Green pools cleared."),
                          (("resurfac", "plaster"), "Resurfacing", "Pool surfaces redone."),
                          (("opening", "closing"), "Openings & closings", "Seasonal openings and closings.")]},
    "moving": {"headlines": ["Local and long-distance moves.", "Moving? Call us.", "Local movers."],
               "promise": "Local movers{in}. Call for a quote.",
               "services": [(("local",), "Local moves", "Moves across town."),
                            (("long distance", "long-distance", "interstate"), "Long-distance moves", "Moves out of the area."),
                            (("packing",), "Packing", "Packing and boxes."),
                            (("storage",), "Storage", "Room for your things between homes."),
                            (("office", "commercial"), "Office moves", "Business moves."),
                            (("piano",), "Piano moving", "Pianos moved with care.")]},
    "pressure": {"headlines": ["Pressure washing for homes and businesses.", "Clean driveways, siding and decks.",
                               "Local pressure washing."],
                 "promise": "Local pressure washing{in}. Call for a quote.",
                 "services": [(("house", "siding", "home"), "House washing", "Siding and outside walls."),
                              (("driveway", "concrete", "sidewalk"), "Driveways & concrete", "Driveways, sidewalks and patios."),
                              (("roof",), "Roof cleaning", "Roof stains and growth removed."),
                              (("deck", "fence"), "Decks & fences", "Wood and vinyl cleaned."),
                              (("commercial", "storefront"), "Commercial", "Storefronts and parking lots.")]},
    "junk": {"headlines": ["Junk removal and hauling.", "We haul it away.", "Local junk removal."],
             "promise": "Local junk removal{in}. Call for a quote.",
             "services": [(("furniture",), "Furniture removal", "Old furniture hauled away."),
                          (("appliance",), "Appliance removal", "Old appliances hauled away."),
                          (("cleanout", "clean out", "clean-out", "estate"), "Cleanouts", "Garages, homes and estates cleared."),
                          (("construction", "debris"), "Debris removal", "Construction and yard debris."),
                          (("hot tub", "shed", "demolition"), "Light demolition", "Sheds and hot tubs taken apart and hauled.")]},
    "appliance": {"headlines": ["Appliance repair at your home.", "Washer or fridge acting up? Call us.",
                                "Local appliance repair."],
                  "promise": "Local appliance repair{in}. Call for a quote.",
                  "services": [(("refrigerator", "fridge", "freezer"), "Refrigerators", "Fridges and freezers repaired."),
                               (("washer", "dryer", "laundry"), "Washers & dryers", "Laundry machines repaired."),
                               (("dishwasher",), "Dishwashers", "Dishwashers repaired."),
                               (("oven", "stove", "cooktop"), "Ovens & stoves", "Cooking appliances repaired."),
                               (("microwave",), "Microwaves", "Built-in microwaves repaired.")]},
    "carpet": {"headlines": ["Carpet and upholstery cleaning.", "Fresh carpets, close to home.", "Local carpet cleaning."],
               "promise": "Local carpet cleaning{in}. Call for a quote.",
               "services": [(("carpet",), "Carpet cleaning", "Carpets deep cleaned."),
                            (("upholster", "couch", "sofa"), "Upholstery", "Couches and chairs cleaned."),
                            (("stain", "pet", "odor"), "Stains & odors", "Spots and pet odors treated."),
                            (("rug",), "Rugs", "Area rugs cleaned."),
                            (("tile", "grout"), "Tile & grout", "Tile floors and grout cleaned.")]},
    "handyman": {"headlines": ["Small jobs around the house.", "A handyman when you need one.", "Local handyman help."],
                 "promise": "Local handyman service{in}. Call for a quote.",
                 "services": [(("repair",), "Home repairs", "Fixes around the house."),
                              (("drywall",), "Drywall", "Holes and cracks patched."),
                              (("assembl", "furniture"), "Assembly", "Furniture and equipment put together."),
                              (("mount", "tv"), "Mounting", "TVs, shelves and pictures hung."),
                              (("painting", "touch-up", "touch up"), "Painting", "Touch-ups and small painting jobs."),
                              (("door", "window"), "Doors & windows", "Sticking doors and windows fixed.")]},
}
SUBTRADE_WORDS = {"roof": ("roof",), "plumb": ("plumb",), "electric": ("electric",), "hvac": ("hvac", "heating", "air condition"),
                  "paint": ("painter", "painting"), "landscap": ("landscap", "lawn", "gardener"),
                  "clean": ("cleaning", "maid", "janitor"), "lock": ("locksmith",),
                  "hair": ("hair salon", "hair_salon", "hair care", "hair_care", "hairdresser"), "truck": ("food truck", "food_truck"),
                  "pest": ("pest",), "garage": ("garage door",), "tree": ("tree service", "tree_service", "arborist", "tree care"),
                  "fence": ("fence", "fencing"), "concrete": ("concrete",), "floor": ("flooring", "floor"),
                  "remodel": ("remodel", "renovat"), "pool": ("pool",), "moving": ("moving", "mover"),
                  "pressure": ("pressure wash", "power wash", "soft wash"), "junk": ("junk", "hauling"),
                  "appliance": ("appliance",), "handyman": ("handyman",)}
# carpet cleaners are "cleaning" too but get their own pack, so they're checked first
SUBTRADE_WORDS = {"carpet": ("carpet clean", "carpet_clean", "upholster"), **SUBTRADE_WORDS}


def _subtrade(category: str, type_label: str) -> str | None:
    text = f"{category} {type_label}".lower()
    return next((k for k, words in SUBTRADE_WORDS.items() if any(w in text for w in words)), None)


TRADES["barber"]["fallback"] = ["Classic cuts", "Fades & tapers", "Beard trims & line-ups"]
TRADES["beauty"]["fallback"] = ["Manicures", "Pedicures", "Gel polish"]
TRADES["food"]["fallback"] = ["Takeout", "Catering"]
TRADES["auto"]["fallback"] = ["Diagnostics", "Brakes", "Oil changes"]
TRADES["health"]["fallback"] = ["New patients", "Exams & consultations"]
TRADES["trades"]["fallback"] = ["Repairs", "Installations", "Maintenance"]
TRADES["default"]["fallback"] = []

ICONS = {  # tiny inline SVG paths (24x24, stroke) so the page needs no icon font
    "scissors": "M6 6a3 3 0 1 0 0 .01M6 18a3 3 0 1 0 0 .01M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12",
    "spark": "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6",
    "wrench": "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z",
    "plate": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
    "heart": "M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z",
    "home": "M3 11 12 4l9 7M5 10v10h14V10M10 20v-6h4v6",
    "check": "M4 12.5 9 17.5 20 6.5",
    "clock": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
    "shield": "M12 3 5 6v6c0 4.4 3 7.6 7 9 4-1.4 7-4.6 7-9V6z",
    "star": "M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.8l-5.2 2.8 1-5.8-4.3-4.1 5.9-.9z",
}
SOCIAL_SVG = {  # brand glyphs, 24x24
    "facebook": '<path fill="currentColor" d="M14 8.6V7c0-.8.5-1 .9-1H17V2.1L14 2C10.7 2 10 4.4 10 6v2.6H7.6V12H10v10h4V12h3l.5-3.4z"/>',
    "instagram": '<rect x="3" y="3" width="18" height="18" rx="5" fill="none" stroke="currentColor" stroke-width="1.9"/><circle cx="12" cy="12" r="4.1" fill="none" stroke="currentColor" stroke-width="1.9"/><circle cx="17.4" cy="6.6" r="1.2" fill="currentColor"/>',
    "youtube": '<path fill="currentColor" d="M22 8.2a3 3 0 0 0-2.1-2.1C18 5.6 12 5.6 12 5.6s-6 0-7.9.5A3 3 0 0 0 2 8.2 31 31 0 0 0 1.6 12a31 31 0 0 0 .4 3.8 3 3 0 0 0 2.1 2.1c1.9.5 7.9.5 7.9.5s6 0 7.9-.5a3 3 0 0 0 2.1-2.1 31 31 0 0 0 .4-3.8 31 31 0 0 0-.4-3.8zM10 15.2V8.8l5.2 3.2z"/>',
    "tiktok": '<path fill="currentColor" d="M16.5 3c.4 2.3 1.8 3.7 4 3.9v3.2c-1.5 0-2.9-.4-4-1.2v6.3A5.8 5.8 0 1 1 10.7 9.4v3.3a2.6 2.6 0 1 0 2.6 2.6V3z"/>',
}
TRADE_ICON = {"barber": "scissors", "beauty": "spark", "auto": "wrench", "carwash": "spark", "food": "plate", "health": "heart",
              "trades": "home", "default": "check"}
WHY_ICONS = ["check", "clock", "shield"]

PALETTES = {  # (accent, deep, soft background, display font, body font)
    "barber": ("#1f4e79", "#0e2238", "#f3f6fa", "Bricolage Grotesque", "Inter"),
    "beauty": ("#b8476f", "#3a1626", "#fbf4f6", "Instrument Serif", "Inter"),
    "food": ("#c0521c", "#3b1a08", "#fdf7f0", "Fraunces", "Inter"),
    "auto": ("#0f766e", "#0b2523", "#f1f8f7", "Space Grotesk", "Inter"),
    "carwash": ("#0369a1", "#082f49", "#f0f7fc", "Space Grotesk", "Inter"),
    "health": ("#2563eb", "#0f1f44", "#f4f7fe", "Manrope", "Inter"),
    "trades": ("#c2410c", "#2b1409", "#fdf6f1", "Archivo", "Inter"),
    "default": ("#1e5ac8", "#0f1b33", "#f5f8fd", "Manrope", "Inter"),
}

HYPE = re.compile(r"\b(best|world[- ]class|#1|number one|top[- ]rated|leading|premier|ultimate|amazing|awesome)\b", re.I)


def _lum(hexc: str) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_accent(hexc: str, fallback: str) -> tuple[str, str]:
    """Brand colour darkened until it reads as text on white (WCAG AA 4.5:1), plus the text colour for buttons."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", hexc or "") or _contrast(hexc, "#ffffff") < 2.6:
        hexc = fallback  # very light brand colours (yellows, pastels) turn muddy when darkened: use the trade palette
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    for _ in range(30):
        c = f"#{r:02x}{g:02x}{b:02x}"
        if _contrast(c, "#ffffff") >= 4.5:
            break
        r, g, b = int(r * 0.9), int(g * 0.9), int(b * 0.9)
    c = f"#{r:02x}{g:02x}{b:02x}"
    return c, "#ffffff" if _contrast(c, "#ffffff") >= _contrast(c, "#111111") else "#111111"


def _pick(options: list, seed: str):
    return options[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(options)] if options else None


def _facts(text: str) -> dict:
    """Real claims found in THEIR OWN site text (never invented)."""
    t = text.lower()
    since = re.search(r"\b(?:since|established|est\.?|founded in|serving .{0,30} since)\s*(19[5-9]\d|20[0-2]\d)\b", t)
    return {
        "since": int(since.group(1)) if since else None,
        "family": bool(re.search(r"family[- ](owned|run|operated)", t)),
        "licensed": bool(re.search(r"\blicensed\b", t)), "insured": bool(re.search(r"\binsured\b", t)),
        "free_estimates": bool(re.search(r"free (estimate|quote|consult)", t)),
        "emergency": bool(re.search(r"24/7|24 hours|emergency", t)),
        "walk_ins": bool(re.search(r"walk[- ]ins? (welcome|accepted)", t)),
        "warranty": bool(re.search(r"warrant(y|ied)|guarantee", t)),
        "veteran": bool(re.search(r"veteran[- ]owned", t)), "woman": bool(re.search(r"(woman|women)[- ]owned", t)),
    }


def _phone_href(phone: str | None) -> str | None:
    if not phone:
        return None
    d = re.sub(r"[^\d+]", "", phone)
    return "tel:" + (d if d.startswith("+") else ("+1" + d if len(d) == 10 else d))


def _sentence(s: str, limit: int = 220, whole: bool = False) -> str:
    """Their own words, cleaned: hype removed, whole sentences only, never cut mid-thought.
    whole=True: return "" when not even one full sentence fits (the caller uses other text)."""
    s = HYPE.sub("", re.sub(r"\s+", " ", s or "")).replace("!", ".").replace(" ,", ",").strip()
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"\s+([,.;:?])", r"\1", s)  # "Penny ." -> "Penny."
    parts = re.split(r"(?<=[.?])\s+", s)
    out = ""
    for part in parts:
        if len(out) + len(part) + 1 > limit:
            break
        out = (out + " " + part).strip()
    if not out and whole:
        return ""
    if not out:  # first sentence alone is too long: end at the last clause break
        out = re.split(r",\s", s[:limit])[0].rstrip(",;: ") + "."
    if not out.endswith((".", "?")):
        out += "."
    return out[0].upper() + out[1:] if out else out


def _services(pack: dict, site_text: str, owner_services: list[str] | None) -> list[dict]:
    icon = TRADE_ICON.get(pack.get("key", "default"), "check")
    if owner_services:  # the owner's own list (setup form) always wins
        bank = {name.lower(): blurb for _, name, blurb in pack["services"]}
        out = []
        for s in owner_services[:9]:
            blurb = bank.get(s.lower()) or next((b for kw, _, b in pack["services"] if any(k in s.lower() for k in kw)), "")
            out.append({"name": s, "blurb": blurb or "Call us for details and pricing.", "icon": icon})
        return out
    t = site_text.lower()
    hits = [{"name": n, "blurb": b, "icon": icon} for kw, n, b in pack["services"] if any(k in t for k in kw)]
    if len(hits) < 3:
        have = {h["name"] for h in hits}
        hits += [{"name": n, "blurb": b, "icon": icon} for _, n, b in pack["services"] if n in pack["fallback"] and n not in have]
    return hits[:6] or [{"name": "Our services", "blurb": "Call us and ask what we offer.", "icon": icon}]


GENERIC_LABELS = {"services", "service", "point of interest", "establishment", "store", "food court", "corporate office",
                  "business", "company", "local business", "contractor"}
_UPPER = {"hvac": "HVAC", "ac": "AC", "bbq": "BBQ", "diy": "DIY"}
# Scraped lines that are site furniture (forms, navigation, cookie banners), not a description of the business.
JUNK = re.compile(r"\b(forms?|submit|click|fill out|thank you for|location pages?|follow us|cookies?|subscribe|sign up|"
                  r"newsletter|privacy|copyright|log ?in|javascript|browser|scroll|read more|learn more|call us at|"
                  r"this page|web ?site|coming soon|under construction|lorem|placeholder|all rights)\b", re.I)


def _label(type_label: str, category: str, noun: str) -> str:
    """'Car Repair And Maintenance Service' -> 'Car repair and maintenance service'; generic Google labels -> our category."""
    lab = (type_label or "").replace("_", " ").strip()
    if not lab or lab.lower() in GENERIC_LABELS:
        lab = (category or noun).replace("_", " ").strip()
    words = [_UPPER.get(w.lower(), w if (w.isupper() and len(w) <= 4 and len(lab.split()) > 1) else w.lower())
             for w in lab.split()]
    s = " ".join(words)
    return s[:1].upper() + s[1:]


def _place(*cands: str) -> str:
    """A town name for copy: 'Medford OR' -> 'Medford'; never a zip code or a bare state."""
    for c in cands:
        c = re.sub(r",?\s+[A-Z]{2}$", "", (c or "").strip())
        if c and not re.search(r"\d", c) and len(c) <= 40 and not re.fullmatch(r"[A-Z]{2}", c):
            return c
    return ""


def usable_own(p: str) -> bool:
    """Is this paragraph from their site a real description of the business, fit to quote on the new site?"""
    p = (p or "").strip()
    if len(p) < 60 or JUNK.search(p) or HYPE.search(p) or "!" in p:
        return False
    if re.search(r"\s[:,.;]|\s{2,}|[{}]|\.\.|…|\||https?://|@|\bwww\.", p) or not re.match(r"[A-Z0-9\"“]", p):
        return False
    if not re.search(r"\b(we|our|us)\b", p, re.I):
        return False
    sents = [x for x in re.split(r"(?<=[.?])\s+", p) if x]
    if any(len(x.split()) > 40 for x in sents) or re.search(r", [A-Z][a-z]+ [a-z]", p):
        return False  # run-on or comma splice ("since 2015, Licensed locksmith ..."): their typos, not ours to quote
    letters = [c for c in p if c.isalpha()]
    return sum(c.isupper() for c in letters) / max(len(letters), 1) < 0.25


# ------------------------------------------------------------------ their Google reviews (2026-12-13)
# What customers keep saying, as a short phrase for copy. Counted over the reviews Google returns live (up to 5);
# a theme needs 2+ reviews saying it. No phrase here is a promise copycheck would hold (no "on time", "free", ...).
REVIEW_THEMES = [  # (phrase, words in a review, packs it fits; None = every trade)
    ("fair prices", r"fair price|fairly priced|reasonabl|affordab|good price|great price|fair quote|honest (?:price|quote)", None),
    ("friendly service", r"friendl|courteous|welcoming|polite|\bkind\b", None),
    ("honest advice", r"\bhonest|trustworth|transparen|upfront|up front", None),
    ("careful work", r"attention to detail|thorough|meticulous|careful|quality work|\bneat\b|clean(?:ed)? up", None),
    ("quick service", r"\bquick|\bfast\b|prompt|right away|in no time", None),
    ("clear answers", r"explain|walked (?:me|us) through|communicat|answered (?:all )?(?:my|our) questions", None),
    ("fresh food", r"\bfresh\b|delicious|tasty|flavou?r", ("food",)),
    ("generous portions", r"portion|generous", ("food",)),
]
QUOTE_BAD = re.compile(r"https?://|www\.|@|\b\d{3}[-. )]\d{3}|\b(?:fuck|shit|damn|hell|crap|sucks?)\b", re.I)


def review_themes(quotes: list[dict] | None, pack_key: str = "default") -> list[tuple[str, int]]:
    """[(phrase, how many reviews say it)], most-said first, from the live Google reviews (4-5 stars only)."""
    good = [q.get("text", "") for q in quotes or [] if (q.get("rating") or 0) >= 4]
    out = []
    for phrase, words, packs in REVIEW_THEMES:
        if packs and pack_key not in packs:
            continue
        n = sum(bool(re.search(words, t, re.I)) for t in good)
        if n >= 2:
            out.append((phrase, n))
    return sorted(out, key=lambda x: -x[1])


def quote_ok(text: str) -> bool:
    """A review short and clean enough to quote word for word (we never edit a review). Same rules copycheck uses on
    the page: no exclamation marks, hype words, shouting, links, phone numbers or swearing."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not 40 <= len(t) <= 220 or "!" in t or HYPE.search(t) or QUOTE_BAD.search(t) or "\n" in (text or "").strip():
        return False
    if re.search(r"\b[A-Z]{3,}\b(?:\W+\b[A-Z]{3,}\b){1,}", t) or not re.search(r"[.?]$", t):
        return False
    return bool(re.match(r"[A-Z0-9\"“']", t))


def first_name(display: str) -> str:
    w = re.sub(r"[^\w'’ -]", "", (display or "").strip()).split()
    return w[0][:1].upper() + w[0][1:] if w and len(w[0]) >= 2 and not w[0].isdigit() else ""


def pick_quotes(quotes: list[dict] | None, themes: list[tuple[str, int]] | None = None, n: int = 2) -> list[dict]:
    """1-2 short real reviews (4-5 stars, English), the ones naming what customers say most first. Text unchanged."""
    words = [w for p, _ in themes or [] for ph, w, _ in REVIEW_THEMES if ph == p]
    ok = [q for q in quotes or [] if (q.get("rating") or 0) >= 4 and quote_ok(q.get("text", ""))
          and first_name(q.get("author", "")) and (q.get("lang") or "en").startswith("en")]
    ok.sort(key=lambda q: (-sum(bool(re.search(w, q["text"], re.I)) for w in words), len(q["text"])))
    return [{"text": re.sub(r"\s+", " ", q["text"]).strip(), "name": first_name(q["author"]),
             "uri": q.get("author_uri") or "", "rating": q.get("rating") or 5, "when": q.get("when") or ""}
            for q in ok[:n]]


def why_items(facts: dict, rating, reviews: int, where: str, phone, hours,
              themes: list[tuple[str, int]] | None = None) -> list[dict]:
    """'Why choose us', built ONLY from facts their site or Google states, then plain facts about the page itself.
    2026-12-13: no rating here (the hero and the reviews section show it) and no "Based in <town>" filler."""
    items = []
    for phrase, n in (themes or [])[:2]:  # what their customers keep saying, from live Google reviews
        items.append(("star", f"Customers mention {phrase}", f"{n} recent Google reviews say so."))
    if facts["since"]:
        items.append(("clock", f"Here since {facts['since']}", f"In business since {facts['since']}."))
    if facts["licensed"] or facts["insured"]:
        both = facts["licensed"] and facts["insured"]
        items.append(("shield", "Licensed and insured" if both else ("Licensed" if facts["licensed"] else "Insured"),
                      "For your peace of mind."))
    for k, title, text in (("family", "Family-owned", "A local, family-owned business."),
                           ("veteran", "Veteran-owned", "A local, veteran-owned business."),
                           ("woman", "Woman-owned", "A local, woman-owned business."),
                           ("free_estimates", "Free estimates", "Ask for a free estimate."),
                           ("emergency", "Emergency service", "Call us when it can't wait."),
                           ("warranty", "Work guaranteed", "Ask us about our guarantee."),
                           ("walk_ins", "Walk-ins welcome", "Stop by, no appointment needed.")):
        if facts[k]:
            items.append(("check", title, text))
    if phone:
        items.append(("check", "Easy to reach", "Call, or get directions in one tap."))
    if hours:
        items.append(("clock", "Hours you can check", "Our opening hours are listed below."))
    items.append(("check", "Questions welcome", "Call us and ask. No question is too small."))
    return [{"icon": i, "title": t, "text": x} for i, t, x in items[:3]]


def build(*, name: str, theme_key: str, city: str = "", state: str = "", phone: str | None = None,
          email: str | None = None, address: str = "", maps_uri: str | None = None, hours: list[str] | None = None,
          rating: float | None = None, reviews: int = 0, site: dict | None = None, owner: dict | None = None,
          type_label: str = "", category: str = "", scan_city: str = "", photos: list[str] | None = None,
          photo_credits: list[list[dict]] | None = None, photo_source: str | None = None,
          review_quotes: list[dict] | None = None) -> dict:
    """photos: the preview's pictures when they aren't the owner's or their own site's (their Google photos, fetched
    when the page is viewed, with photo_credits; or our stock photos). review_quotes: live Google reviews, never stored."""
    # Everything the page template renders. owner = what the business confirmed in the setup form (wins).
    pack = dict(TRADES.get(theme_key) or TRADES["default"])
    pack["key"] = theme_key if theme_key in TRADES else "default"
    sub_key = _subtrade(category, type_label) if pack["key"] in ("trades", "beauty", "food", "default") else None
    if sub_key:  # trade-specific copy (a roofer is offered roofing, not "cleaning")
        sp = SUBTRADES[sub_key]
        pack["services"] = sp["services"]
        pack["fallback"] = [n for _, n, _ in sp["services"][:3]]
        pack["headlines"], pack["promise"] = sp["headlines"], sp["promise"]
    site, owner = site or {}, owner or {}
    seed = name + city
    own_paras = [p for p in site.get("paragraphs", []) if usable_own(p)]
    site_text = " ".join([site.get("title", ""), site.get("description", ""), site.get("headline", "")]
                         + site.get("subheads", []) + site.get("paragraphs", []) + site.get("services", []))
    source = site_text + " " + " ".join(str(v) for v in owner.values() if isinstance(v, str))
    facts = _facts(source)
    where = _place(city, address.split(",")[1] if address.count(",") >= 2 else "", scan_city)
    label = _label(type_label, category, pack["noun"])
    services = _services(pack, site_text, owner.get("services"))
    in_where = f" in {where}" if where else ""

    themes = review_themes(review_quotes, pack["key"])
    quotes = pick_quotes(review_quotes, themes)
    # 2026-12-13: the headline uses THEIR details first (the year their site says they started, then what their
    # Google reviews keep saying); the trade lines are the fallback.
    if facts["since"]:
        own_head = f"{label} since {facts['since']}."
    elif themes:
        own_head = f"{label} known for {' and '.join(p for p, _ in themes[:2])}."
    else:
        own_head = None
    headline = owner.get("tagline") or own_head or _pick(pack["headlines"], seed)
    head_since = bool(facts["since"]) and headline == own_head  # the year is in the headline: not again below it
    eyebrow = f"{label}{in_where}"
    proof = []
    if rating and reviews >= 5:
        proof.append(f"{rating:.1f} from {reviews:,} Google reviews")
    if facts["since"] and not head_since:
        proof.append(f"In business since {facts['since']}")
    elif facts["family"]:
        proof.append("Family-owned")
    svc_names = [s["name"] for s in services if s["name"] != "Our services"][:3]
    svc_line = (", ".join(svc_names[:-1]) + " and " + svc_names[-1].lower() if len(svc_names) > 1
                else (svc_names[0] if svc_names else label))
    # The hero line is OURS (clean, checked); their own words go in the About section. No town here: the line above
    # the headline already says it (2026-12-13: the town was on the page 6-8 times).
    sub = owner.get("blurb") or pack["promise"].format(**{"in": "", "services": svc_line})
    trust = []  # 2026-12-13: no rating badge (shown twice already) and no "Local to <town>"
    for k, lab in (("licensed", "Licensed"), ("insured", "Insured"), ("family", "Family-owned"),
                   ("veteran", "Veteran-owned"), ("woman", "Woman-owned"), ("free_estimates", "Free estimates"),
                   ("emergency", "Emergency service"), ("walk_ins", "Walk-ins welcome"), ("warranty", "Work guaranteed")):
        if facts[k]:
            trust.append({"icon": "shield" if k in ("licensed", "insured", "warranty") else "check", "text": lab})
    if facts["since"]:
        trust.append({"icon": "clock", "text": f"Since {facts['since']}"})

    primary_label = pack["primary"][0] if phone else "Get directions"
    if "free" in primary_label.lower() and not facts["free_estimates"]:
        primary_label = primary_label.replace("free ", "")
    our_about = f"{name} is a local {label.lower()}{in_where}. Call us with any questions."
    about = owner.get("about") or next((a for p in own_paras if len(p) >= 120
                                        for a in [_sentence(p, 180, whole=True)] if a and usable_own(a)), "")  # short quote; check what is SHOWN
    about = about or our_about
    faqs = [{"q": q, "a": a} for q, a in pack["faqs"]]
    if hours:
        faqs.append({"q": "When are you open?", "a": "Our regular hours are listed below. Call ahead on holidays."})
    title = f"{name}{' | ' + label + in_where if where else ''}"
    desc = _sentence(f"{name}: {sub}", 155)
    pal = PALETTES[pack["key"]]
    rated_proof = bool(rating and reviews >= 5)
    extra_proof = proof[1:] if rated_proof else proof  # everything but the rating (it's shown twice, no more)
    own_photos = owner.get("photos") or site.get("photos") or []
    pics = own_photos or photos or []
    accent, accent_ink = readable_accent(owner.get("color") or site.get("color") or pal[0], pal[0])
    c = tidy_content({
        "name": name, "eyebrow": eyebrow, "headline": _sentence(headline, 80), "sub": sub, "proof": proof,
        "city": where, "state": state, "phone": phone, "phone_href": _phone_href(phone), "email": email,
        "address": address, "maps_uri": maps_uri, "hours": hours or [], "rating": rating, "reviews": reviews,
        "primary": {"label": primary_label, "href": _phone_href(phone) or maps_uri or "#visit"},
        "secondary": {"label": "Get directions", "href": maps_uri} if maps_uri and phone else None,
        "trust": trust[:5], "services": services, "services_title": "What we offer",
        "why": why_items({**facts, "since": None} if head_since else facts, rating, reviews, where, phone, hours, themes),
        "process": [{"n": i + 1, "title": t, "text": x} for i, (t, x) in enumerate(pack["process"])],
        "about": about, "faqs": faqs[:5],
        "logo": owner.get("logo") or site.get("logo"),
        "photos": pics[:7],
        "hero_photo": (pics or [None])[0] or site.get("og_image"),
        "photo_source": None if own_photos else photo_source,  # "google" (credits shown), "stock", or theirs
        "photo_credits": [] if own_photos else (photo_credits or []),
        "quotes": quotes, "about_note": " · ".join(extra_proof),
        "socials": {**(site.get("socials") or {}), **(owner.get("socials") or {})},
        "accent": accent, "accent_ink": accent_ink, "deep": pal[1], "soft": pal[2], "font_display": pal[3], "font_body": pal[4],
        "icon": TRADE_ICON.get(pack["key"], "check"), "icons": ICONS, "social_svg": SOCIAL_SVG,
        "final_title": "Ready when you are.",
        "final_text": ("Give us a call. " if phone else "") + (extra_proof[0] + "." if extra_proof else "We'd love to hear from you."),
        "seo": {"title": title[:65], "description": desc, "type": "LocalBusiness"},
        "theme": pack["key"], "subtrade": sub_key, "source_text": source,
    })
    # A line quoted from their site that the clean-up left broken (form, cookie or menu text, cut off mid-sentence)
    # is swapped for our own About line instead of holding the whole preview (Nikko 2026-12-10: don't skip them).
    if not owner.get("about") and c["about"] != tidy(our_about) and not (usable_own(c["about"]) and re.search(r"[.?]$", c["about"])):
        c["about"] = tidy(our_about)
    return c


DANGLING_END = re.compile(r"\s+(?:the|and|or|of|with|a|an|our|your|to|for|in|at|on|by|from|that|which)\s*[.?]$", re.I)


@functools.lru_cache(maxsize=1)
def _pack_text() -> frozenset:
    """Every sentence we wrote ourselves in the packs. They're correct as written ("Call ahead or stop by."), so the
    dangling-word fix below (meant for text cut mid-sentence on THEIR site) must leave them alone (2026-12-09:
    it was turning six of them into "Call ahead or stop." and "Repairs for the problem you're dealing.")."""
    out: set[str] = set()

    def walk(o):
        if isinstance(o, str):
            out.add(re.sub(r"\s+", " ", o).strip())
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(TRADES)
    walk(SUBTRADES)
    return frozenset(out)


def tidy(t):
    """Mechanical clean-up of one caption: spacing, stray punctuation, a dangling last word, the first capital.
    Never changes meaning; copycheck.py still holds anything this can't fix."""
    if not isinstance(t, str) or not t:
        return t
    t = re.sub(r"\s+", " ", t).strip()
    if t in _pack_text():
        return t
    t = re.sub(r"\s+([,.;:?])", r"\1", t)          # "Service . is" -> "Service. is"
    t = re.sub(r"(\w)\. (is|are|has|was|offers|provides)\b", r"\1 \2", t)  # "Service. is a" -> "Service is a"
    t = t.replace(",.", ".")
    t = re.sub(r"(?<!\.)\.\.(?!\.)", ".", t)      # ".." -> "." (keeps "...")
    for _ in range(3):                               # "...remain fresh a." -> "...remain fresh."
        if not DANGLING_END.search(t):
            break
        t = DANGLING_END.sub(".", t)
    if t[0].islower():
        t = t[0].upper() + t[1:]
    return t


_TEXT_KEYS = ("eyebrow", "headline", "sub", "about", "final_text", "final_title")


def tidy_content(c: dict) -> dict:
    for k in _TEXT_KEYS:
        c[k] = tidy(c.get(k))
    c["proof"] = [tidy(x) for x in c["proof"]]
    for lst, keys in (("trust", ("text",)), ("services", ("name", "blurb")), ("why", ("title", "text")),
                      ("process", ("title", "text")), ("faqs", ("q", "a"))):
        for item in c.get(lst) or []:
            for k in keys:
                item[k] = tidy(item.get(k))
    return c
