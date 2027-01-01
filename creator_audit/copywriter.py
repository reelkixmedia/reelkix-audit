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
# services: (name, plain description). The words that show a business offers one are in SERVICE_WORDS below.
TRADES = {
    "barber": {
        "noun": "barbershop",
        "headlines": ["Fresh cuts, clean fades, sharp line-ups.", "Your next cut, close to home.", "Cuts, fades and beard work."],
        "promise": "Your local barbershop{in}. Call to book.",
        "primary": ("Call to book", "Call us"),
        "services": [
            ("Fades & tapers", "Blends from skin to length, shaped to your head."),
            ("Classic cuts", "Scissor and clipper cuts for every style."),
            ("Beard trims", "Beards shaped to your face."),
            ("Line-ups", "Edges cleaned up around your hairline."),
            ("Shaves", "A shave in the barber's chair."),
            ("Kids' cuts", "Cuts for younger clients."),
            ("Hair designs", "Parts and designs cut into your hair."),
        ],
        "process": [("Pick a time", "Call ahead or stop by."), ("Show us the look", "Bring a photo or describe it."),
                    ("Walk out fresh", "Cut, styled and lined up.")],
        "faqs": [("Do you take walk-ins?", "Call ahead and ask about the current wait, or book a time."),
                 ("How much is a haircut?", "Prices depend on the service. Call us for an exact price.")],
    },
    "beauty": {
        "noun": "salon",
        "headlines": ["Look good. Leave relaxed.", "Your next appointment, close to home."],
        "promise": "Beauty services{in}. Call to book your appointment.",
        "primary": ("Call to book", "Call us"),
        "services": [
            ("Manicures", "Shaped, cleaned and polished nails."),
            ("Pedicures", "A soak, scrub and polish for your feet."),
            ("Gel polish", "Glossy gel color."),
            ("Acrylic nails", "Full sets and fills, shaped how you like them."),
            ("Dip powder", "Dip powder color for your nails."),
            ("Nail art", "From simple lines to detailed custom designs."),
            ("Color & highlights", "Color chosen to suit you."),
            ("Hair styling", "Styles for every day or a big event."),
            ("Waxing", "Hair removed with wax."),
            ("Brows", "Shaping that frames your face."),
            ("Lashes", "Eyelash services."),
            ("Facials", "Treatments for your skin type."),
        ],
        "process": [("Book your time", "Call us to pick a slot."), ("Talk it through", "Tell us what you'd like."),
                    ("Enjoy the result", "Leave looking and feeling good.")],
        "faqs": [("Do I need an appointment?", "Call us to check today's availability or book ahead."),
                 ("What are your prices?", "It depends on the service. Call us and ask for a price.")],
    },
    "food": {
        "noun": "restaurant",
        "headlines": ["Good food, close to home.", "Hungry? You know where to find us.", "Come hungry."],
        "promise": "Stop by{in} or call ahead.",
        "primary": ("Call us", "Call us"),
        "services": [
            ("Dine in", "Grab a table and settle in."),
            ("Takeout", "Call ahead and pick it up."),
            ("Delivery", "Your favorites brought to your door."),
            ("Catering", "Food for the office, the party or the family."),
            ("Breakfast", "Plates to start the day."),
            ("Brunch", "Breakfast and lunch in one."),
            ("Lunch specials", "A filling meal in the middle of your day."),
            ("Desserts", "Something sweet to finish."),
        ],
        "process": [("See the menu", "Call us or stop by."), ("Order", "Tell us what you'd like."), ("Enjoy", "Here or wherever you are.")],
        "faqs": [("Can I order ahead?", "Call us and ask about ordering ahead."),
                 ("Do you have options for dietary needs?", "Call us and ask before you order.")],
    },
    "auto": {
        "noun": "auto shop",
        "headlines": ["Car trouble? Let's get you back on the road.", "Repairs and maintenance for your car.",
                      "Keep your car running right."],
        "promise": "Your neighborhood auto shop{in}. Call for a quote.",
        "primary": ("Call for a quote", "Call the shop"),
        "services": [
            ("Diagnostics", "Warning lights and strange noises tracked down."),
            ("Brakes", "Pads, rotors and fluid."),
            ("Oil changes", "Oil and filter service."),
            ("Tires", "Tire service for your car."),
            ("Wheel alignment", "Wheels set to the right angles."),
            ("Air conditioning", "Your car's A/C checked and repaired."),
            ("Transmission", "Transmission service and repair."),
            ("Engine repair", "From misfires to major repairs."),
            ("Battery & electrical", "Batteries, starters and alternators."),
            ("Inspections", "Vehicle inspections."),
        ],
        "process": [("Call or drop by", "Tell us what the car is doing."), ("Get a quote", "Ask for the price before work starts."),
                    ("Back on the road", "Pick up your car when it's ready.")],
        "faqs": [("Can I get a quote first?", "Call and describe the problem, and ask for a price before any work."),
                 ("How long will it take?", "It depends on the job. Ask for a time estimate when you call.")],
    },
    "carwash": {
        "noun": "car wash",
        "headlines": ["A clean car, close to home.", "Bring it in dirty. Drive out clean.", "Your car, clean again."],
        "promise": "Your local car wash{in}.",
        "primary": ("Get directions", "Call us"),
        "services": [
            ("Exterior wash", "Dirt, salt and grime washed off."),
            ("Interior cleaning", "Seats, carpets and dash cleaned up."),
            ("Detailing", "A deeper clean, inside and out."),
            ("Wax & protection", "Wax, sealant or coating for the paint."),
            ("Wheels & tires", "Clean wheels and dressed tires."),
            ("Memberships", "Wash plans for regular visits."),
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
            ("New patients", "Call to ask about a first visit."),
            ("Exams & consultations", "Come in for an exam or a consultation."),
            ("Cleanings", "Regular teeth cleanings."),
            ("Adjustments", "Chiropractic adjustments."),
            ("Therapy & rehab", "Physical therapy and rehab visits."),
            ("Same-day visits", "Call to ask about same-day availability."),
            ("Insurance", "Call to ask what your plan covers."),
        ],
        "process": [("Call to book", "Find a time that works."), ("Your visit", "Ask your questions."), ("Your plan", "Know your next steps.")],
        "faqs": [("Are you taking new patients?", "Call us to check availability."),
                 ("Do you take my insurance?", "Call with your plan details and ask before your visit.")],
    },
    "trades": {
        "noun": "company",
        "headlines": ["Need it fixed? Call us.", "Local help for your home.", "Repairs and installs, close to home."],
        "promise": "{services}{in}. Call for a quote.",
        "promise_sample": "A local company{in}. Call for a quote.",  # their services aren't known: name none
        "primary": ("Call for a quote", "Call us"),
        "services": [
            ("Repairs", "Repairs for the problem you're dealing with."),
            ("Installations", "New installs. Call us with the details."),
            ("Emergency service", "Call to ask about urgent jobs."),
            ("Maintenance", "Regular checks that help prevent breakdowns."),
            ("Free estimates", "Ask for a free estimate."),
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
# services as above; "headlines"/"promise" override the trade pack's generic lines. "fallback" = the sample list shown
# (labelled as a sample) when their own text names fewer than 3 services: never anything that needs a licence or permit
# of its own on top of the trade's (termites, long-distance moves, pool repairs, panel work, additions, refrigerant).
SUBTRADES = {
    "roof": {"headlines": ["Roof repairs and replacements.", "A solid roof over your head.", "Roof trouble? Call us."],
             "promise": "Local roofers{in}. Call for a quote.",
             "fallback": ["Roof repairs", "Roof replacement", "Roof inspections"],
             "services": [("Roof repairs", "Leaks and damage found and fixed."),
                          ("Roof replacement", "A complete new roof."),
                          ("Roof inspections", "Roofs checked for damage and wear."),
                          ("Gutters", "Gutters and downspouts that move water away."),
                          ("Siding", "Siding that protects your home."),
                          ("Storm damage", "Help after a storm.")]},
    "plumb": {"headlines": ["Leaks, drains and water heaters.", "Plumbing problems? Call us.", "Local plumbing help."],
              "promise": "Local plumbers{in}. Call for a quote.",
              "fallback": ["Leak repairs", "Drain cleaning", "Fixtures"],
              "services": [("Leak repairs", "Drips and leaks found and fixed."),
                           ("Drain cleaning", "Slow or blocked drains cleared."),
                           ("Water heaters", "Repairs and new installs."),
                           ("Fixtures", "Toilets, faucets and sinks."),
                           ("Pipe repairs", "Damaged or old pipes repaired or replaced."),
                           ("Emergency plumbing", "Call to ask about urgent jobs.")]},
    "electric": {"headlines": ["Wiring, panels and lighting.", "Electrical problems? Call us.", "Local electrical work."],
                 "promise": "Local electricians{in}. Call for a quote.",
                 "fallback": ["Electrical repairs", "Outlets & wiring", "Lighting"],
                 "services": [("Electrical repairs", "Flickering lights, dead outlets and tripping breakers."),
                              ("Panel upgrades", "More capacity for modern homes."),
                              ("Lighting", "Light fixtures installed."),
                              ("Ceiling fans", "Ceiling fans installed."),
                              ("Outlets & wiring", "New outlets, switches and wiring."),
                              ("EV chargers", "Home car chargers installed."),
                              ("Generators", "Backup power for outages.")]},
    "hvac": {"headlines": ["Heating and cooling for your home.", "Too hot? Too cold? Call us.", "Local heating and air."],
             "promise": "Local heating and air conditioning service{in}. Call for a quote.",
             "fallback": ["Air conditioning", "Heating", "Maintenance"],
             "services": [("Air conditioning", "Call us about cooling repairs or a new system."),
                          ("Heating", "Call us about heating repairs or a new system."),
                          ("Heat pumps", "Heating and cooling in one system."),
                          ("Maintenance", "Seasonal tune-ups."),
                          ("Ductwork", "Call us about your air ducts."),
                          ("Indoor air quality", "Filters and air cleaning equipment."),
                          ("Emergency service", "Call to ask about urgent jobs.")]},
    "paint": {"headlines": ["Interior and exterior painting.", "A fresh coat, close to home.", "Local painting."],
              "promise": "Local painters{in}. Call for a quote.",
              "fallback": ["Interior painting", "Exterior painting", "Cabinet painting"],
              "services": [("Interior painting", "Walls, ceilings and trim."),
                           ("Exterior painting", "Finishes made for the weather."),
                           ("Cabinet painting", "A new look for your kitchen."),
                           ("Drywall repair", "Holes and cracks repaired."),
                           ("Commercial painting", "Offices and storefronts.")]},
    "landscap": {"headlines": ["A yard you'll enjoy.", "Local lawn and landscape care."],
                 "promise": "Local lawn and landscape care{in}. Call for a quote.",
                 "fallback": ["Lawn care", "Seasonal cleanups", "Landscape design"],
                 "services": [("Lawn care", "Mowing, edging and lawn care."),
                              ("Landscape design", "Planting beds and layouts."),
                              ("Trimming & pruning", "Call us with what needs trimming."),
                              ("Seasonal cleanups", "Leaves, mulch and beds refreshed."),
                              ("Irrigation", "Sprinkler systems."),
                              ("Patios & hardscapes", "Paver patios and walkways.")]},
    "clean": {"headlines": ["Cleaning for homes and offices.", "Come home to a clean place.", "Local cleaning help."],
              "promise": "Local cleaners{in}. Call for a quote.",
              "fallback": ["Home cleaning", "Deep cleaning", "Move-in / move-out"],
              "services": [("Home cleaning", "Regular home cleaning."),
                           ("Deep cleaning", "Top-to-bottom cleaning."),
                           ("Move-in / move-out", "Empty-home cleaning."),
                           ("Office cleaning", "Cleaning for workplaces."),
                           ("Carpet cleaning", "Carpets cleaned."),
                           ("Window cleaning", "Windows cleaned."),
                           ("Pressure washing", "Outside surfaces washed.")]},
    "lock": {"headlines": ["Locked out? Call us.", "Local locksmith help."],
             "promise": "Local locksmiths{in}. Call us when you need us.",
             "fallback": ["Lockouts", "Rekeying", "Lock installs"],
             "services": [("Lockouts", "Help getting back in."),
                          ("Rekeying", "New keys for your existing locks."),
                          ("Lock installs", "New locks installed."),
                          ("Car keys", "Replacement car keys and fobs."),
                          ("Commercial locks", "Locks for shops and offices.")]},
    "hair": {"headlines": ["Cuts, color and styling.", "Your next hair appointment.", "Hair care close to home."],
             "promise": "Your local hair salon{in}. Call to book.",
             "fallback": ["Haircuts", "Color & highlights", "Hair styling"],
             "services": [("Haircuts", "Cuts for your hair type."),
                          ("Color & highlights", "Color chosen to suit you."),
                          ("Hair styling", "Styles for every day or a big event."),
                          ("Treatments", "Smoothing and conditioning treatments."),
                          ("Extensions", "Added length and volume."),
                          ("Bridal & events", "Hair for the big day.")]},
    "truck": {"headlines": ["Street food worth finding.", "Good food on wheels.", "Find the truck. Grab a bite."],
              "promise": "Food truck{in}. Call us to ask where we're parked today.",
              "fallback": ["The menu", "Where to find us"],
              "services": [("The menu", "Call us to ask what's cooking today."),
                           ("Catering & events", "Book the truck for your event."),
                           ("Where to find us", "Call us for today's spot.")]},
    # 2026-12-09: higher-ticket home services added to the scan. Plain descriptions of the trade only, no promises.
    "pest": {"headlines": ["Bugs or rodents? Call us.", "Local pest control."],
             "promise": "Local pest control{in}. Call for a quote.",
             "fallback": ["General pests", "Rodents", "Bed bugs"],
             "services": [("General pests", "Ants, roaches and spiders."),
                          ("Rodents", "Mice and rats removed."),
                          ("Termites", "Termite inspections and treatment."),
                          ("Mosquitoes", "Yard treatments for mosquitoes."),
                          ("Bed bugs", "Bed bug inspections and treatment."),
                          ("Wildlife removal", "Animals removed from your home.")]},
    "garage": {"headlines": ["Garage door repair and installs.", "Garage door stuck? Call us.", "Local garage door service."],
               "promise": "Local garage door service{in}. Call for a quote.",
               "fallback": ["Garage door repair", "Spring replacement", "Openers"],
               "services": [("Garage door repair", "Doors that stick, sag or won't open."),
                            ("Spring replacement", "Broken springs replaced."),
                            ("Openers", "Openers repaired or installed."),
                            ("New garage doors", "New doors measured and installed."),
                            ("Cables & tracks", "Off-track doors put right.")]},
    "tree": {"headlines": ["Tree trimming and removal.", "Trees taken care of.", "Local tree service."],
             "promise": "Local tree service{in}. Call for a quote.",
             "fallback": ["Tree trimming", "Tree removal", "Stump grinding"],
             "services": [("Tree trimming", "Trimming and pruning."),
                          ("Tree removal", "Trees and large limbs taken down."),
                          ("Stump grinding", "Stumps ground down."),
                          ("Storm cleanup", "Fallen trees and limbs cleared."),
                          ("Land clearing", "Lots cleared for building.")]},
    "fence": {"headlines": ["Fences built and repaired.", "A fence that fits your yard.", "Local fence company."],
              "promise": "Local fence company{in}. Call for a quote.",
              "fallback": ["Fence installation", "Fence repair", "Gates"],
              "services": [("Fence installation", "New fences built to fit your property."),
                           ("Fence repair", "Damaged sections repaired."),
                           ("Gates", "Gates for yards and driveways."),
                           ("Vinyl fences", "Low-upkeep vinyl fencing."),
                           ("Wood fences", "Wood fencing for your yard."),
                           ("Privacy fences", "Fences that block the view."),
                           ("Chain link", "Chain link fencing.")]},
    "concrete": {"headlines": ["Driveways, patios and slabs.", "Concrete for your home.", "Local concrete contractor."],
                 "promise": "Local concrete work{in}. Call for a quote.",
                 "fallback": ["Driveways", "Patios", "Sidewalks & walkways"],
                 "services": [("Driveways", "New and replaced driveways."),
                              ("Patios", "Concrete patios."),
                              ("Sidewalks & walkways", "Concrete paths and walks."),
                              ("Slabs & foundations", "Slabs poured for building."),
                              ("Stamped concrete", "Decorative finishes."),
                              ("Concrete repair", "Cracks and damage repaired.")]},
    "floor": {"headlines": ["New floors for your home.", "Local flooring."],
              "promise": "Local flooring installs{in}. Call for a quote.",
              "fallback": ["Hardwood", "Laminate", "Tile"],
              "services": [("Hardwood", "Hardwood floors."),
                           ("Laminate", "Laminate floors."),
                           ("Vinyl plank", "Vinyl plank floors."),
                           ("Tile", "Tile floors."),
                           ("Carpet", "Carpet installed."),
                           ("Refinishing", "Worn floors sanded and refinished.")]},
    "remodel": {"headlines": ["Kitchens, baths and more.", "Remodeling for your home.", "Local remodeling."],
                "promise": "Local home remodeling{in}. Call for a quote.",
                "fallback": ["Kitchen remodels", "Bathroom remodels", "Repairs"],
                "services": [("Kitchen remodels", "Kitchens updated or rebuilt."),
                             ("Bathroom remodels", "Bathrooms updated or rebuilt."),
                             ("Additions", "More room for your home."),
                             ("Basements", "Finished basements."),
                             ("Decks & porches", "Outdoor living space."),
                             ("Repairs", "Smaller jobs around the house.")]},
    "pool": {"headlines": ["Pool cleaning and repair.", "A clean pool all season.", "Local pool service."],
             "promise": "Local pool service{in}. Call for a quote.",
             "fallback": ["Pool cleaning", "Water testing"],
             "services": [("Pool cleaning", "Regular cleaning and chemicals."),
                          ("Pool repairs", "Pool equipment repaired."),
                          ("Water testing", "Pool water tested and balanced."),
                          ("Green pool cleanup", "Green pools cleared."),
                          ("Resurfacing", "Pool surfaces redone."),
                          ("Openings & closings", "Seasonal openings and closings.")]},
    "moving": {"headlines": ["Local and long-distance moves.", "Moving? Call us.", "Local movers."],
               "promise": "Local movers{in}. Call for a quote.",
               "fallback": ["Local moves", "Packing", "Office moves"],
               "services": [("Local moves", "Moves across town."),
                            ("Long-distance moves", "Moves out of the area."),
                            ("Packing", "Help packing your things."),
                            ("Storage", "Room for your things between homes."),
                            ("Office moves", "Business moves."),
                            ("Piano moving", "Pianos moved with care.")]},
    "pressure": {"headlines": ["Clean driveways, siding and decks.", "Local pressure washing."],
                 "promise": "Local pressure washing{in}. Call for a quote.",
                 "fallback": ["House washing", "Driveways & concrete", "Decks & fences"],
                 "services": [("House washing", "Siding and outside walls."),
                              ("Driveways & concrete", "Driveways, sidewalks and patios."),
                              ("Roof cleaning", "Roof stains and growth removed."),
                              ("Decks & fences", "Wood and vinyl cleaned."),
                              ("Commercial", "Storefronts and parking lots.")]},
    "junk": {"headlines": ["Junk removal and hauling.", "We haul it away.", "Local junk removal."],
             "promise": "Local junk removal{in}. Call for a quote.",
             "fallback": ["Furniture removal", "Appliance removal", "Cleanouts"],
             "services": [("Furniture removal", "Old furniture hauled away."),
                          ("Appliance removal", "Old appliances hauled away."),
                          ("Cleanouts", "Garages, homes and estates cleared."),
                          ("Debris removal", "Construction and yard debris."),
                          ("Light demolition", "Sheds and hot tubs taken apart and hauled.")]},
    "appliance": {"headlines": ["Washer or fridge acting up? Call us.", "Local appliance repair."],
                  "promise": "Local appliance repair{in}. Call for a quote.",
                  "fallback": ["Washers & dryers", "Dishwashers", "Ovens & stoves"],
                  "services": [("Refrigerators", "Fridges and freezers repaired."),
                               ("Washers & dryers", "Laundry machines repaired."),
                               ("Dishwashers", "Dishwashers repaired."),
                               ("Ovens & stoves", "Cooking appliances repaired."),
                               ("Microwaves", "Microwaves repaired.")]},
    "carpet": {"headlines": ["Carpet and upholstery cleaning.", "Fresh carpets, close to home.", "Local carpet cleaning."],
               "promise": "Local carpet cleaning{in}. Call for a quote.",
               "fallback": ["Carpet cleaning", "Upholstery", "Stains & odors"],
               "services": [("Carpet cleaning", "Carpets deep cleaned."),
                            ("Upholstery", "Couches and chairs cleaned."),
                            ("Stains & odors", "Spots and pet odors treated."),
                            ("Rugs", "Area rugs cleaned."),
                            ("Tile & grout", "Tile floors and grout cleaned.")]},
    "handyman": {"headlines": ["Small jobs around the house.", "A handyman when you need one.", "Local handyman help."],
                 "promise": "Local handyman service{in}. Call for a quote.",
                 "fallback": ["Home repairs", "Drywall", "Assembly"],
                 "services": [("Home repairs", "Fixes around the house."),
                              ("Drywall", "Holes and cracks patched."),
                              ("Assembly", "Furniture and equipment put together."),
                              ("Mounting", "TVs, shelves and pictures hung."),
                              ("Painting", "Touch-ups and small painting jobs."),
                              ("Doors & windows", "Sticking doors and windows fixed.")]},
    # 2026-12-23: kinds added after the study of business websites
    "cater": {"headlines": ["Food for your next event.", "Planning an event? Call us."],
              "promise": "Local catering{in}. Call about your date.",
              "fallback": ["Weddings", "Office meals", "Private parties"],
              "services": [("Weddings", "Food for the wedding day."), ("Office meals", "Meals for meetings and teams."),
                           ("Private parties", "Birthdays, showers and family events."),
                           ("Buffets", "Guests serve themselves."), ("Drop-off catering", "Food brought to your place.")]},
    "camp": {"headlines": ["A place to camp.", "Plan your next stay.", "Pack up and come stay."],
             "promise": "Camping and overnight stays{in}. Call about your dates.",
             "fallback": ["RV sites", "Tent sites"],
             "services": [("RV sites", "Room to park and stay."), ("Tent sites", "A spot for your tent."),
                          ("Cabins", "Sleep indoors."), ("Full hookups", "Water, power and sewer at the site."),
                          ("Showers", "Showers for guests."), ("Playground", "A place for kids to play.")]},
    "groom": {"headlines": ["Baths, trims and nail care.", "Time for a groom?"],
              "promise": "Local pet grooming{in}. Call for a time.",
              "fallback": ["Baths", "Coat trims", "Nail trims"],
              "services": [("Baths", "Washed, dried and brushed."), ("Coat trims", "A trim that suits your pet."),
                           ("Nail trims", "Nails cut to a comfortable length."), ("Ear cleaning", "Ears gently cleaned."),
                           ("Cat grooming", "Grooming for cats.")]},
    "kennel": {"headlines": ["A place for your dog to stay.", "Going away? Call us."],
               "promise": "Local dog boarding{in}. Call about your dates.",
               "fallback": ["Dog boarding", "Dog daycare"],
               "services": [("Dog boarding", "Overnight stays while you're away."), ("Dog daycare", "Daytime care for your dog."),
                            ("Cat boarding", "Overnight stays for cats."), ("Dog training", "Help with everyday manners."),
                            ("Baths", "A wash before they go home.")]},
    "account": {"headlines": ["Taxes and bookkeeping.", "Tax questions? Call us.", "Help with the numbers."],
                "promise": "Local accounting help{in}. Call for a time.",
                "fallback": ["Tax returns", "Bookkeeping"],
                "services": [("Tax returns", "Personal and business returns."), ("Bookkeeping", "Your books kept in order."),
                             ("Payroll", "Paychecks and payroll records."), ("Tax planning", "Look ahead before the year ends."),
                             ("New businesses", "Help with setting up your books.")]},
}
# The words that show a business offers a service, in its own text or in Google's type for it. Never shown to anyone.
# Whole words or phrases only ("entire" is not a tire), and each one by itself has to back the service's name AND the
# description next to it, so no words that also mean something else (design, engine, commercial, opening, office).
SERVICE_WORDS = {
    "barber": {
        "Fades & tapers": ("fade", "taper"),
        "Classic cuts": (
            "haircut", "hair cut", "mens cut", "classic cut", "scissor cut", "clipper cut", "buzz cut", "crew cut"),
        "Beard trims": (
            "beard trim", "beard trimming", "beard shaping", "beard shape up", "beard grooming", "beard work",
            "beard line up"),
        "Line-ups": ("line ups", "lineups", "beard line up", "hair line up", "edge up", "shape up"),
        "Shaves": (
            "hot towel shave", "hot shave", "straight razor shave", "hot lather shave", "wet shave", "face shave",
            "head shave"),
        "Kids' cuts": (
            "kids cut", "kids haircut", "kids hair cut", "childrens haircut", "childrens cut", "boys cut",
            "boys haircut", "haircuts for kids"),
        "Hair designs": ("hard parts", "freehand design", "haircut design", "hair tattoo", "designs in your hair"),
    },
    "beauty": {
        "Manicures": ("manicure", "mani pedi", "mani and pedi"),
        "Pedicures": ("pedicure", "mani pedi", "mani and pedi"),
        "Gel polish": ("gel polish", "gel manicure", "gel mani", "gel nails", "gel pedicure", "shellac"),
        "Acrylic nails": ("acrylic nail", "acrylics", "acrylic set", "acrylic full set", "acrylic fill"),
        "Dip powder": ("dip powder", "dipping powder", "powder dip", "dip nails", "sns nails"),
        "Nail art": ("nail art", "nail design"),
        "Color & highlights": (
            "hair color", "hair colour", "hair coloring", "balayage", "ombre", "root touch up", "color correction",
            "hair highlights", "partial highlights", "full highlights", "color and highlights"),
        "Hair styling": (
            "blowouts", "blow outs", "blow dry", "hair blowout", "updo", "hair styling", "special occasion hair"),
        "Waxing": ("waxing", "brazilian wax", "body wax", "bikini wax", "leg wax", "eyebrow wax", "lip wax"),
        "Brows": ("eyebrow", "brows", "brow shaping", "brow tint", "brow lamination", "brow wax", "microblading"),
        "Lashes": ("eyelash", "lashes", "lash extension", "lash lift", "lash tint"),
        "Facials": (
            "facials", "facial treatment", "hydrafacial", "classic facial", "signature facial", "custom facial",
            "deluxe facial", "european facial", "cleansing facial", "express facial"),
    },
    "food": {
        "Dine in": (
            "dine in", "dining room", "eat in", "indoor dining", "outdoor dining", "indoor seating",
            "patio seating"),
        "Takeout": (
            "takeout", "carryout", "take out menu", "take out orders", "or take out", "for take out",
            "take out and delivery", "to go orders", "order to go", "orders to go", "curbside pickup",
            "order for pickup", "pickup orders", "carry out orders", "for carry out", "carry out and delivery"),
        "Delivery": (
            "we deliver to", "food delivery", "delivery available", "order delivery", "delivery orders",
            "takeout and delivery", "pickup and delivery", "take out and delivery", "carry out and delivery",
            "doordash", "ubereats", "uber eats", "grubhub"),
        "Catering": ("catering", "cater your", "catered event"),
        "Breakfast": ("breakfast",),
        "Brunch": ("brunch",),
        "Lunch specials": ("lunch special",),
        "Desserts": (
            "dessert", "pastry", "pastries", "birthday cake", "wedding cake", "custom cake", "cheesecake",
            "cupcake", "chocolate cake", "tiramisu"),
    },
    "auto": {
        "Diagnostics": ("diagnostic", "check engine", "check engine light"),
        "Brakes": ("brake",),
        "Oil changes": ("oil change", "oil and filter", "lube service"),
        "Tires": ("tire", "tyre"),
        "Wheel alignment": (
            "wheel alignment", "front end alignment", "tire alignment", "laser alignment", "alignments",
            "alignment service", "tires and alignment", "brakes and alignment"),
        "Air conditioning": (
            "a/c", "ac repair", "ac service", "ac recharge", "auto ac", "air conditioning repair",
            "air conditioning service", "auto air conditioning", "heating and air conditioning"),
        "Transmission": ("transmission",),
        "Engine repair": (
            "engine repair", "engine rebuild", "engine rebuilding", "engine replacement", "engine service",
            "engine work", "engine swap", "engine overhaul"),
        "Battery & electrical": (
            "alternator", "starter repair", "starter replacement", "battery replacement", "battery and electrical",
            "auto electrical", "electrical repair", "electrical system"),
        "Inspections": (
            "state inspection", "vehicle inspection", "safety inspection", "emissions inspection",
            "emissions test", "emissions testing", "smog check", "pre purchase inspection"),
    },
    "carwash": {
        "Exterior wash": ("car wash", "exterior wash", "hand wash", "touchless", "express wash", "tunnel wash"),
        "Interior cleaning": (
            "interior cleaning", "interior detail", "interior detailing", "interior wash", "seat cleaning",
            "carpet shampoo"),
        "Detailing": ("detailing", "full detail", "auto detail", "car detail", "detail package", "detail service"),
        "Wax & protection": (
            "hand wax", "car wax", "hot wax", "wash and wax", "wax and polish", "ceramic coating", "paint sealant",
            "paint protection"),
        "Wheels & tires": ("tire shine", "tire dressing", "wheel cleaning", "wheel cleaner", "wheels and tires"),
        "Memberships": (
            "membership", "unlimited wash", "unlimited washes", "unlimited plan", "monthly plan", "wash club"),
    },
    "health": {
        "New patients": ("new patient",),
        "Exams & consultations": ("exam", "checkup", "check up", "consultation"),
        "Cleanings": ("teeth cleaning", "dental cleaning", "dental hygiene", "hygienist", "cleanings"),
        "Adjustments": ("chiropractic", "chiropractor", "spinal adjustment", "spinal manipulation"),
        "Therapy & rehab": (
            "physical therapy", "physical therapist", "physiotherapy", "physiotherapist",
            "physical rehabilitation", "physical rehab"),
        "Same-day visits": ("same day appointment", "same day visit", "same day care"),
        "Insurance": ("insurance",),
    },
    "trades": {
        "Repairs": ("repair",),
        "Installations": ("installation", "we install", "installs"),
        "Emergency service": ("emergency service", "emergency repair", "24/7 service"),
        "Maintenance": (
            "maintenance plan", "maintenance service", "maintenance program", "maintenance agreement",
            "preventive maintenance", "preventative maintenance", "routine maintenance", "regular maintenance",
            "annual maintenance", "home maintenance", "repair and maintenance", "repairs and maintenance",
            "maintenance and repair", "tune up", "service plan"),
        "Free estimates": ("free estimate", "free quote"),
    },
    "roof": {
        "Roof repairs": ("roof repair", "roofing repair", "roof leak", "leaky roof", "repair your roof"),
        "Roof replacement": (
            "roof replacement", "new roof", "reroof", "reroofing", "re roof", "re roofing", "roof installation",
            "replace your roof"),
        "Roof inspections": ("roof inspection", "roofing inspection", "inspect your roof"),
        "Gutters": ("gutter",),
        "Siding": ("siding",),
        "Storm damage": ("storm damage", "storm repair", "hail damage", "wind damage", "hurricane damage"),
    },
    "plumb": {
        "Leak repairs": (
            "leak repair", "leak detection", "leaks", "water leak", "slab leak", "leaky faucet", "leaky pipe",
            "leaking pipe"),
        "Drain cleaning": (
            "drain cleaning", "drain clearing", "drain service", "clogged drain", "blocked drain",
            "sewer cleaning", "hydro jetting", "rooter"),
        "Water heaters": ("water heater", "tankless"),
        "Fixtures": ("toilet", "faucet", "plumbing fixture", "fixture installation"),
        "Pipe repairs": (
            "pipe repair", "pipe replacement", "repipe", "repiping", "re pipe", "burst pipe", "broken pipe",
            "frozen pipe"),
        "Emergency plumbing": ("emergency plumbing", "emergency plumber", "emergency service"),
    },
    "electric": {
        "Electrical repairs": ("electrical repair", "electrical troubleshooting", "troubleshooting"),
        "Panel upgrades": (
            "panel upgrade", "panel replacement", "electrical panel", "breaker panel", "breaker box",
            "service upgrade"),
        "Lighting": ("lighting", "light fixture", "recessed lights"),
        "Ceiling fans": ("ceiling fan",),
        "Outlets & wiring": ("outlets", "new outlet", "outlet installation", "wiring", "rewire", "rewiring"),
        "EV chargers": (
            "ev charger", "ev charging", "car charger", "electric vehicle charger", "electric vehicle charging"),
        "Generators": ("generator",),
    },
    "hvac": {
        "Air conditioning": (
            "a/c", "air conditioning", "air conditioner", "ac repair", "ac service", "ac installation",
            "ac replacement", "ac unit", "cooling", "hvac"),
        "Heating": ("heating", "furnace", "boiler", "hvac"),
        "Heat pumps": ("heat pump",),
        "Maintenance": (
            "maintenance plan", "maintenance service", "maintenance agreement", "preventive maintenance",
            "preventative maintenance", "routine maintenance", "regular maintenance", "annual maintenance",
            "seasonal maintenance", "repair and maintenance", "maintenance and repair", "tune up"),
        "Ductwork": ("ductwork", "duct work", "air duct", "duct cleaning", "duct repair", "duct sealing"),
        "Indoor air quality": ("indoor air quality", "air purifier", "air purification", "air filtration"),
        "Emergency service": ("emergency service", "emergency repair", "24/7 service"),
    },
    "paint": {
        "Interior painting": (
            "interior painting", "interior paint", "interior house painting", "interior painter",
            "interior and exterior", "interior/exterior"),
        "Exterior painting": (
            "exterior painting", "exterior paint", "exterior house painting", "exterior painter",
            "interior and exterior", "interior/exterior"),
        "Cabinet painting": ("cabinet painting", "cabinet refinishing", "painting cabinets", "cabinets painted"),
        "Drywall repair": ("drywall repair", "drywall patching", "sheetrock repair"),
        "Commercial painting": ("commercial painting", "commercial painter", "commercial and residential painting"),
    },
    "landscap": {
        "Lawn care": ("lawn care", "lawn mowing", "mowing", "lawn maintenance", "lawn service", "grass cutting"),
        "Landscape design": (
            "landscape design", "garden design", "landscape installation", "landscape designer", "planting"),
        "Trimming & pruning": (
            "tree trimming", "tree pruning", "shrub trimming", "shrub pruning", "bush trimming", "hedge trimming",
            "trimming and pruning"),
        "Seasonal cleanups": (
            "spring cleanup", "fall cleanup", "spring clean up", "fall clean up", "yard cleanup", "yard clean up",
            "seasonal cleanup", "spring and fall cleanup", "leaf removal", "mulch", "mulching"),
        "Irrigation": ("irrigation", "sprinkler"),
        "Patios & hardscapes": (
            "paver", "hardscape", "hardscaping", "patios", "patio installation", "retaining wall"),
    },
    "clean": {
        "Home cleaning": (
            "house cleaning", "home cleaning", "residential cleaning", "apartment cleaning", "house cleaner",
            "maid", "housekeeping"),
        "Deep cleaning": ("deep clean", "deep cleaning"),
        "Move-in / move-out": ("move out", "move in cleaning", "move in clean", "move in/move out", "move in/out"),
        "Office cleaning": ("office cleaning", "office cleaner", "commercial cleaning", "janitorial"),
        "Carpet cleaning": ("carpet cleaning", "carpet shampoo"),
        "Window cleaning": ("window cleaning", "window washing"),
        "Pressure washing": ("pressure washing", "pressure wash", "power washing", "power wash"),
    },
    "lock": {
        "Lockouts": ("lockout", "locked out", "lock out service"),
        "Rekeying": ("rekey", "rekeying", "rekeyed", "re key", "re keying"),
        "Lock installs": (
            "lock installation", "lock replacement", "lock change", "change locks", "new locks", "install locks",
            "deadbolt", "smart lock"),
        "Car keys": ("car key", "key fob", "transponder key", "automotive locksmith", "auto locksmith"),
        "Commercial locks": ("commercial locksmith", "commercial lock", "master key"),
    },
    "hair": {
        "Haircuts": ("haircut", "hair cut", "womens cut", "mens cut", "cut and style", "cut and color"),
        "Color & highlights": (
            "hair color", "hair colour", "hair coloring", "cut and color", "color and highlights", "balayage",
            "ombre", "hair highlights", "partial highlights", "full highlights", "root touch up",
            "color correction", "colorist"),
        "Hair styling": (
            "blowouts", "blow outs", "blow dry", "hair blowout", "updo", "hair styling", "cut and style"),
        "Treatments": (
            "keratin", "hair treatment", "smoothing treatment", "conditioning treatment", "deep conditioning"),
        "Extensions": ("hair extension", "tape in extension", "sew in extension", "hand tied extension"),
        "Bridal & events": ("bridal", "wedding hair", "special occasion hair"),
    },
    "truck": {
        "The menu": ("menu",),
        "Catering & events": ("catering", "private event", "book the truck", "book our truck", "book our food truck"),
        "Where to find us": ("schedule", "find us", "our location"),
    },
    "pest": {
        "General pests": (
            "ants", "roach", "roaches", "cockroach", "cockroaches", "spiders", "general pest", "household pest"),
        "Rodents": ("rodent", "mice", "rats", "mouse control", "rat control"),
        "Termites": ("termite",),
        "Mosquitoes": ("mosquito", "mosquitoes"),
        "Bed bugs": ("bed bug", "bedbug"),
        "Wildlife removal": ("wildlife removal", "wildlife control", "animal removal", "raccoon", "squirrel"),
    },
    "garage": {
        "Garage door repair": (
            "garage door repair", "broken garage door", "repair your garage door", "repair garage doors"),
        "Spring replacement": ("spring replacement", "spring repair", "broken spring", "torsion spring"),
        "Openers": ("garage door opener", "door opener", "opener repair", "opener installation", "openers"),
        "New garage doors": ("new garage door", "garage door installation", "garage door replacement"),
        "Cables & tracks": (
            "off track", "off its track", "garage door track", "cables and tracks", "tracks and rollers"),
    },
    "tree": {
        "Tree trimming": ("tree trimming", "tree pruning", "trimming", "pruning", "trim trees"),
        "Tree removal": ("tree removal", "tree and stump removal", "remove trees", "removal of trees"),
        "Stump grinding": ("stump grinding", "stump removal", "stumps"),
        "Storm cleanup": ("storm cleanup", "storm clean up", "storm damage", "storm debris", "fallen tree"),
        "Land clearing": ("land clearing", "lot clearing"),
    },
    "fence": {
        "Fence installation": (
            "fence installation", "fence installer", "fence contractor", "fence builder", "fencing installation",
            "new fence", "custom fence", "install fences"),
        "Fence repair": ("fence repair", "fencing repair", "repair fences", "repair your fence"),
        "Gates": ("gates", "driveway gate", "automatic gate", "gate installation", "gate repair"),
        "Vinyl fences": ("vinyl fence", "vinyl fencing", "vinyl privacy", "wood and vinyl", "vinyl and wood"),
        "Wood fences": ("wood fence", "wood fencing", "wooden fence", "cedar fence"),
        "Privacy fences": ("privacy fence", "privacy fencing"),
        "Chain link": ("chain link",),
    },
    "concrete": {
        "Driveways": ("driveway",),
        "Patios": ("patio",),
        "Sidewalks & walkways": ("sidewalk", "walkway"),
        "Slabs & foundations": ("slab", "concrete foundation", "house foundation", "foundation work"),
        "Stamped concrete": ("stamped concrete", "decorative concrete"),
        "Concrete repair": ("concrete repair", "crack repair"),
    },
    "floor": {
        "Hardwood": ("hardwood", "wood floor", "wood flooring"),
        "Laminate": ("laminate",),
        "Vinyl plank": ("vinyl plank", "vinyl flooring", "luxury vinyl", "lvp"),
        "Tile": ("tile",),
        "Carpet": (
            "carpet installation", "carpet installer", "carpet install", "install carpet", "installing carpet", "new carpet",
            "carpet flooring", "hardwood and carpet", "laminate and carpet", "vinyl and carpet", "tile and carpet"),
        "Refinishing": ("refinish", "refinishing", "floor sanding"),
    },
    "remodel": {
        "Kitchen remodels": (
            "kitchen remodel", "kitchen remodeling", "kitchen renovation", "kitchen and bath",
            "kitchen and bathroom", "kitchens"),
        "Bathroom remodels": (
            "bathroom remodel", "bathroom remodeling", "bathroom renovation", "bath remodel", "bath remodeling",
            "kitchen and bath", "kitchen and bathroom", "bathrooms"),
        "Additions": ("home addition", "room addition", "house addition"),
        "Basements": (
            "basement finishing", "finished basement", "finish your basement", "basement remodel",
            "basement remodeling", "basement renovation"),
        "Decks & porches": ("decks", "porches", "deck building", "deck builder", "custom deck", "new deck"),
        "Repairs": ("home repair", "small repairs", "handyman"),
    },
    "pool": {
        "Pool cleaning": (
            "pool cleaning", "pool maintenance", "weekly pool", "weekly service", "weekly maintenance",
            "clean pools"),
        "Pool repairs": (
            "pool repair", "pump repair", "filter repair", "heater repair", "pool equipment repair",
            "equipment repair"),
        "Water testing": ("water testing", "water test", "water chemistry", "water balancing", "chemical balancing"),
        "Green pool cleanup": ("green pool", "green to clean", "algae removal", "algae treatment"),
        "Resurfacing": (
            "pool resurfacing", "resurfacing", "replaster", "replastering", "pool plaster", "pool plastering"),
        "Openings & closings": ("pool opening", "pool closing", "openings and closings", "seasonal opening"),
    },
    "moving": {
        "Local moves": ("local move", "local moving", "local mover", "local and long distance"),
        "Long-distance moves": (
            "long distance move", "long distance moving", "long distance mover", "local and long distance",
            "interstate move", "interstate moving", "interstate mover", "cross country move",
            "cross country moving", "out of state move", "out of state moving"),
        "Packing": (
            "packing service", "packing and unpacking", "packing and moving", "packing and loading", "moving and packing",
            "we pack", "full packing", "packing help", "pack and move"),
        "Storage": ("storage",),
        "Office moves": (
            "office move", "office moving", "office relocation", "commercial move", "commercial moving",
            "commercial mover", "business relocation"),
        "Piano moving": ("piano moving", "piano mover", "piano move", "pianos"),
    },
    "pressure": {
        "House washing": ("house washing", "house wash", "siding"),
        "Driveways & concrete": ("driveway", "concrete cleaning", "sidewalk"),
        "Roof cleaning": ("roof cleaning", "roof washing", "roof wash"),
        "Decks & fences": ("deck", "fence"),
        "Commercial": ("commercial pressure washing", "commercial power washing", "storefront", "parking lot"),
    },
    "junk": {
        "Furniture removal": ("furniture",),
        "Appliance removal": ("appliance",),
        "Cleanouts": ("cleanout", "clean out"),
        "Debris removal": ("construction debris", "yard debris", "yard waste", "debris removal", "debris hauling"),
        "Light demolition": (
            "light demolition", "demolition", "shed removal", "hot tub removal", "hot tubs", "sheds"),
    },
    "appliance": {
        "Refrigerators": ("refrigerator", "fridge", "freezer"),
        "Washers & dryers": ("washer", "dryer", "washing machine"),
        "Dishwashers": ("dishwasher",),
        "Ovens & stoves": ("oven", "stove", "cooktop"),
        "Microwaves": ("microwave",),
    },
    "carpet": {
        "Carpet cleaning": ("carpet cleaning", "carpet cleaner", "clean carpets"),
        "Upholstery": ("upholstery", "couch cleaning", "sofa cleaning", "furniture cleaning"),
        "Stains & odors": ("stain removal", "pet stain", "pet odor", "odor removal", "pet urine"),
        "Rugs": ("rug cleaning", "area rug", "oriental rug"),
        "Tile & grout": ("tile and grout", "tile cleaning", "grout cleaning"),
    },
    "handyman": {
        "Home repairs": ("home repair", "house repair", "repairs", "handyman"),
        "Drywall": ("drywall", "sheetrock"),
        "Assembly": ("furniture assembly", "equipment assembly", "assemble furniture", "ikea"),
        "Mounting": (
            "tv mounting", "tv mount", "tv installation", "picture hanging", "shelf installation", "hang shelves"),
        "Painting": ("painting", "paint touch up"),
        "Doors & windows": ("door repair", "window repair", "door and window", "doors and windows"),
    },
    "cater": {"Weddings": ("weddings", "wedding catering", "wedding reception", "wedding menu", "wedding package"), "Office meals": ("corporate catering", "office catering", "office lunch", "corporate event", "business lunch"),
              "Private parties": ("private party", "private parties", "private event", "birthday party", "birthday parties"),
              "Buffets": ("buffet catering", "buffet style", "buffet service", "buffet menu", "catered buffet", "buffets"), "Drop-off catering": ("drop off catering", "catering delivery", "delivered catering")},
    "camp": {"RV sites": ("rv site", "rv park", "rv camping", "rv spot"), "Tent sites": ("tent site", "tent camping", "tent spot"),
             "Cabins": ("cabin",), "Full hookups": ("full hookup", "full hook up"), "Showers": ("hot shower", "shower house", "bathhouse", "bath house", "restrooms and showers", "showers and restrooms"), "Playground": ("playground",)},
    "groom": {"Baths": ("baths", "bathing", "dog bath", "pet bath", "bath and brush", "bath and dry", "full bath"), "Coat trims": ("haircut", "full groom", "trim and style", "breed cut"),
              "Nail trims": ("nail trim", "nail trimming", "nail clipping"), "Ear cleaning": ("ear cleaning",),
              "Cat grooming": ("cat grooming",)},
    "kennel": {"Dog boarding": ("dog boarding", "overnight boarding", "pet boarding", "boarding kennel"),
               "Dog daycare": ("dog daycare", "doggie daycare", "doggy daycare", "dog day care"),
               "Cat boarding": ("cat boarding",), "Dog training": ("dog training", "obedience training"),
               "Baths": ("dog bath", "exit bath", "go home bath")},
    "account": {"Tax returns": ("tax return", "tax preparation", "tax filing"), "Bookkeeping": ("bookkeeping",),
                "Payroll": ("payroll",), "Tax planning": ("tax planning",),
                "New businesses": ("business formation", "new business setup", "start up accounting", "startup accounting")},
}
for _packs in (TRADES, SUBTRADES):  # services: (words that show it, name, plain description)
    for _k, _p in _packs.items():
        _p["services"] = [(SERVICE_WORDS[_k][_n], _n, _b) for _n, _b in _p["services"]]
# ------------------------------------------------------------------ which page a business gets
# Google's own name for a business ("Paint store") decides its page and its trade; the word WE searched ("painter")
# counts only when Google says nothing useful (2026-12-15: a paint store was called "Local painters."). Whole words:
# never "spa" in "spanish", "bar" in "barber", "tire" in "retirement" or "dent" in "student".
GENERIC_LABELS = {"services", "service", "point of interest", "establishment", "store", "food court", "corporate office",
                  "business", "company", "local business", "contractor"}
# sells, rents, teaches or insures the thing instead of doing it: no trade line and no trade page at all
_OTHER_KIND = re.compile(
    r"\b(?:stores?|supply|supplies|suppliers?|dealers?|dealership|rentals?|(?:self )?storage (?:facility|units?)|self storage|"
    r"schools?|college|university|academy|class(?:es)?|lessons|courses?|studios?|halls?|manufacturers?|wholesalers?|factory|"
    r"warehouse|museum|agency|insurance|association|union|utility|charging station|parts|salvage|junkyard|parking|laborator(?:y|ies)|engineers?|architects?|"
    r"dry clean\w*|food (?:bank|pantry|process\w*|produc\w*))\b|^(?:storage|(?:public )?swimming pool)$")
_PAGE_WORDS = [  # (page, words in Google's name for them or in our search word)
    ("barber", r"\bbarber(?:s|shop)?\b"),
    ("beauty", r"\b(?:nails?|beauty|beautician|salons?|spas?|lash(?:es)?|eyelash(?:es)?|brows?|eyebrows?|hair|hairdress\w*|"
               r"hairstyl\w*|blow ?dry|skin care|waxing|manicur\w*|pedicur\w*|makeup|facials?)\b"),
    ("food", r"\b(?:restaurants?|cafes?|bakery|bakeries|food|pizza|pizzeria|coffee|espresso|bar|grill|deli|diner|pub|gastropub|"
             r"bistro|brunch|ice cream|juice|sandwich(?:es)?|steak ?house|tea (?:house|room)|donuts?|doughnuts?|bagels?|buffet|"
             r"cafeteria|desserts?|taqueria|takeout|takeaway|meal (?:takeaway|delivery))\b"),
    ("carwash", r"\b(?:car|truck) wash\b|\bdetailing\b"),
    ("auto", r"\bauto(?:motive)? (?:repair|body|glass|electric\w*|tune|air|restoration|machine|painting|spring|radiator|dent|service|"
             r"shop|care|muffler)|\b(?:car|truck|vehicle|transmission|brake|muffler|radiator) (?:repair|service|shop|"
             r"inspection)|\bmechanics?\b|\btires?\b|\boil change\b|\bcollision\b|\bwheel alignment\b|\bbody shop\b"),
    ("health", r"\b(?:dent(?:ists?|istry|al|ures?)|doctors?|chiropract\w*|physio\w*|physical therap\w*|clinics?|veterinar\w*|"
               r"mental health|health cent(?:er|re)|\w*odontist|oral surgeon|podiatr\w*|optometr\w*|dermatolog\w*|pediatric\w*|"
               r"physicians?|medical (?:cent(?:er|re)|group|office)|acupunctur\w*|urgent care|animal hospital)\b"),
    ("trades", r"\b(?:plumb\w*|electricians?|electrical|roof(?:ing|ers?)|contractors?|painters?|painting|locksmiths?|landscap\w*|"
               r"lawn|gardeners?|clean(?:ing|ers?)|maid|janitor\w*|hvac|heating|furnace|air condition\w*|moving|movers?|"
               r"handyman|pest|exterminat\w*|pool (?:service|clean\w*|maintenance|repair|builder)|garage door|tree|arborist|"
               r"fenc(?:e|es|ing)|concrete|mason\w*|floor(?:ing|s)?|remodel\w*|renovat\w*|junk|haul\w*|(?:pressure|power) wash\w*|"
               r"appliances?|builders?|construction|carpent\w*|gutters?|siding|insulation|septic|drainage|upholstery clean\w*)\b"),
]
SUBTRADE_WORDS = {  # trade pack: words in Google's name for them; a special kind of cleaning comes before "cleaning"
    "carpet": r"\bcarpet clean|\bupholstery clean",
    "pressure": r"\b(?:pressure|power|soft) wash",
    "pool": r"\bpool (?:service|clean|maintenance|repair|contractor|company)",
    "roof": r"\broof(?:ing|ers?)\b|\broof (?:repair|replace)",
    "plumb": r"\bplumb",
    "electric": r"\belectricians?\b|\belectrical\b",
    "hvac": r"\bhvac\b|\bheating\b|\bfurnace\b|(?<!auto )\bair condition",
    "paint": r"(?<!auto )\b(?:painters?|painting)\b",
    "landscap": r"\blandscap|\blawn (?:care|service|maintenance|mowing)|\bgardeners?\b",
    "clean": r"^cleaners?$|\b(?:maid|janitor\w*|housekeep\w*)\b|^(?:(?:house|home|office|commercial|residential|local) )?"
             r"cleaning(?: (?:service|company)s?)?$",
    "lock": r"\blocksmith",
    "hair": r"\bhair (?:salon|care)|\bhairdress",
    "truck": r"\bfood truck",
    "pest": r"\bpest\b|\bexterminat",
    "garage": r"\bgarage door",
    "tree": r"\btree (?:service|care|trimming|removal)|\barborist",
    "fence": r"\bfenc(?:e|ing)\b",
    "concrete": r"\bconcrete\b",
    "floor": r"\bfloor(?:ing|s)?\b",
    "remodel": r"\bremodel|\brenovat",
    "moving": r"\bmov(?:ing|ers?)\b",
    "junk": r"\bjunk\b|\bhauling\b",
    "appliance": r"\bappliances? (?:repair|service)",
    "handyman": r"\bhandyman\b",
    "cater": r"^(?:mobile )?cater(?:er|ers|ing)\b",
    "camp": r"\bcampgrounds?\b|\brv park\b",
    "groom": r"\b(?:pet|dog|cat) groom",
    "kennel": r"\bkennels?\b(?! club)|\b(?:pet|dog) boarding\b",
    "account": r"\baccountants?\b|\baccounting(?: firm)?$|\btax preparation\b|\bbookkeeping\b",
}


def _kind(s: str | None) -> str:
    """'Barber_Shop' -> 'barber shop': a Google type, Google's label or our search word as plain words."""
    return re.sub(r"[^a-z0-9&]+", " ", (s or "").lower().replace("\u00e9", "e")).strip()


def _page_of(kind: str) -> str | None:
    return next((page for page, rx in _PAGE_WORDS if re.search(rx, kind)), None)


def kind_text(category: str, type_label: str) -> str:
    """What this business is, in plain words: Google's label, or our search word when Google's says nothing useful."""
    label = _kind(type_label)
    return label if label and (label not in GENERIC_LABELS or _OTHER_KIND.search(label)) else _kind(category)


def theme_of(category: str, type_label: str = "", place_type: str = "") -> str:
    """The page (design, words, stock photos) for a business: "barber", "food", "trades" ... or "default", which claims no
    trade. Our search word never makes a business a salon, a repair shop or a clinic when Google says something else."""
    google = [k for k in (_kind(type_label), _kind(place_type)) if k]
    if google and _OTHER_KIND.search(google[0]):
        return "default"
    google = [k for k in google if k not in GENERIC_LABELS]
    page = next((p for p in map(_page_of, google) if p), None)
    if page:
        return page
    word = _kind(category)
    page = None if _OTHER_KIND.search(word) else _page_of(word)
    if google:  # "Gas station" found with "car wash", "Garden center" found with "landscaper"
        return "default"
    return page or "default"


def _subtrade(category: str, type_label: str) -> str | None:
    kind = kind_text(category, type_label)
    if _OTHER_KIND.search(kind):
        return None
    return next((k for k, rx in SUBTRADE_WORDS.items() if re.search(rx, kind)), None)


TRADES["barber"]["fallback"] = ["Classic cuts", "Fades & tapers", "Beard trims"]
TRADES["beauty"]["fallback"] = ["Facials", "Waxing", "Brows"]
TRADES["food"]["fallback"] = ["Dine in", "Takeout"]
TRADES["auto"]["fallback"] = ["Diagnostics", "Brakes", "Oil changes"]
TRADES["health"]["fallback"] = ["New patients", "Exams & consultations"]
TRADES["trades"]["fallback"] = ["Repairs", "Installations", "Maintenance"]
TRADES["default"]["fallback"] = []
# the same theme, another kind of shop: (theme, words in Google's type or our category, its sample list)
_FALLBACK_BY_KIND = [
    ("beauty", r"\bnails?\b|manicur", ["Manicures", "Pedicures", "Gel polish"]),
    ("auto", r"\btires?\b", ["Tires", "Wheel alignment", "Brakes"]),
    ("auto", r"\b(?:body|collision|glass|dealer\w*|parts|tow\w*|rental|upholster\w*|tint\w*|audio|detail\w*|salvage|"
             r"transmission|muffler|rv|motorcycle|boat|accessories)\b", []),
    ("trades", r"\bclean", []),  # window or gutter cleaners: "Repairs, Installations" isn't their usual list
]


def _fallback(pack: dict, kind: str) -> list[str]:
    if pack.get("subtrade"):
        return pack["fallback"]
    return next((names for theme, rx, names in _FALLBACK_BY_KIND
                 if theme == pack.get("key") and re.search(rx, kind, re.I)), pack["fallback"])


# Headlines that don't fit every business on that page: not for these words in what they are.
HEADLINE_NOT = {"Your health, in local hands.": r"veterinar|animal|\bpets?\b", "Need it fixed? Call us.": r"\bclean",
                "Tax questions? Call us.": r"\bbookkeep"}
# Headlines that name services: only when all of these were found in their own words (else a neutral line).
HEADLINE_NEEDS = {
    "Fresh cuts, clean fades, sharp line-ups.": ("Classic cuts", "Fades & tapers", "Line-ups"),
    "Cuts, fades and beard work.": ("Classic cuts", "Fades & tapers", "Beard trims"),
    "Repairs and maintenance for your car.": ("Oil changes", "Brakes"),
    "Repairs and installs, close to home.": ("Repairs", "Installations"),
    "Roof repairs and replacements.": ("Roof repairs", "Roof replacement"),
    "Leaks, drains and water heaters.": ("Leak repairs", "Drain cleaning", "Water heaters"),
    "Wiring, panels and lighting.": ("Outlets & wiring", "Panel upgrades", "Lighting"),
    "Heating and cooling for your home.": ("Air conditioning", "Heating"),
    "Interior and exterior painting.": ("Interior painting", "Exterior painting"),
    "Cleaning for homes and offices.": ("Home cleaning", "Office cleaning"),
    "Cuts, color and styling.": ("Haircuts", "Color & highlights", "Hair styling"),
    "Garage door repair and installs.": ("Garage door repair", "New garage doors"),
    "Tree trimming and removal.": ("Tree trimming", "Tree removal"),
    "Fences built and repaired.": ("Fence installation", "Fence repair"),
    "Driveways, patios and slabs.": ("Driveways", "Patios", "Slabs & foundations"),
    "Kitchens, baths and more.": ("Kitchen remodels", "Bathroom remodels"),
    "Pool cleaning and repair.": ("Pool cleaning", "Pool repairs"),
    "Local and long-distance moves.": ("Local moves", "Long-distance moves"),
    "Clean driveways, siding and decks.": ("House washing", "Driveways & concrete", "Decks & fences"),
    "Washer or fridge acting up? Call us.": ("Washers & dryers", "Refrigerators"),
    "Carpet and upholstery cleaning.": ("Carpet cleaning", "Upholstery"),
    "Baths, trims and nail care.": ("Baths", "Coat trims", "Nail trims"),
    "Taxes and bookkeeping.": ("Tax returns", "Bookkeeping"),
    "Tax questions? Call us.": ("Tax returns",),
}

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
# 2026-12-24: the big outline behind a page without a photo shows the trade, not a house
SUB_ICON = {
    "tree": "M12 21v-7M12 17l3-2.5M12 3c-2 0-3.5 1.4-3.6 3.2C6.4 6.6 5 8 5 10c0 2.3 1.8 4 4 4h6c2.2 0 4-1.7 4-4 0-2-1.4-3.4-3.4-3.8C15.5 4.4 14 3 12 3M8 21h8",
    "fence": "M4 21V8l2-2.5L8 8v13zM10 21V8l2-2.5L14 8v13zM16 21V8l2-2.5L20 8v13zM2 11h2M8 11h2M14 11h2M20 11h2M2 17h2M8 17h2M14 17h2M20 17h2",
    "garage": "M3 21V9l9-5 9 5v12M6 21v-9h12v9M6 15h12M6 18h12",
    "pressure": "M12 3c3.5 4.4 6 7.4 6 11a6 6 0 0 1-12 0c0-3.6 2.5-6.6 6-11M9 14.5a3 3 0 0 0 3 3",
    "junk": "M2 6h11v11H8.5M4.5 17H2V6M13 10h5l4 4v3h-2.5M15.5 17H13M6.5 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4M17.5 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4",
    "pest": "M12 8a4 4 0 0 1 4 4v3a4 4 0 0 1-8 0v-3a4 4 0 0 1 4-4M9.5 8.5a2.5 2.5 0 0 1 5 0M12 8v11M8 12H4M8 15.5H4.5M16 12h4M16 15.5h3.5M8.5 10 6 7M15.5 10 18 7",
    "concrete": "M9 4h6l6 16H3zM7.1 9h9.8M5.3 14h13.4",
    "lock": "M6 11h12v10H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3M12 15v2.5",
    "pool": "M7 15V5.5a2 2 0 0 1 4 0M15 15V5.5a2 2 0 0 1 4 0M7 8.5h8M7 12h8M2 18c1.7 0 1.7-1 3.3-1s1.7 1 3.4 1 1.6-1 3.3-1 1.7 1 3.3 1 1.7-1 3.4-1 1.6 1 3.3 1",
    "appliance": "M5 3h14v18H5zM5 7.5h14M12 18a4 4 0 1 0 0-8 4 4 0 0 0 0 8M8 5.2h2",
    "floor": "M3 5h18v14H3zM3 9.7h18M3 14.3h18M9 5v4.7M15 9.7v4.6M8 14.3V19"}
SUB_ICON["moving"], SUB_ICON["carpet"] = SUB_ICON["junk"], SUB_ICON["pressure"]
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

SUB_PALETTES = {  # 2026-12-23: a plumber isn't brown. (accent, deep, soft) per sub-trade, contrast checked in the tests
    "roof": ("#b3401a", "#1d2126", "#f6f4f2"), "plumb": ("#0b63b0", "#0a2239", "#f1f6fb"), "electric": ("#a15c00", "#16191f", "#faf6ee"),
    "hvac": ("#0a6c8f", "#0b2430", "#f0f7f9"), "paint": ("#6246c4", "#1e1740", "#f6f4fc"), "landscap": ("#2f7a3b", "#12281a", "#f3f8f2"),
    "clean": ("#0b7a75", "#0b2928", "#f0f8f7"), "lock": ("#8a5a00", "#191a1d", "#f8f5ee"), "pest": ("#4d7a1f", "#1b2611", "#f5f8f0"),
    "garage": ("#a8412b", "#20242b", "#f6f4f3"), "tree": ("#3b7a2a", "#16260f", "#f4f8f1"), "fence": ("#8a5426", "#261a10", "#f9f5f0"),
    "concrete": ("#4f6272", "#1b2127", "#f3f5f6"), "floor": ("#8f5528", "#291a0f", "#faf5f0"), "remodel": ("#a1512c", "#231d1a", "#f8f4f1"),
    "pool": ("#0878a4", "#06283a", "#eff8fb"), "moving": ("#b04a12", "#1c2330", "#f8f5f2"), "pressure": ("#0a6fa8", "#0b2536", "#f0f7fb"),
    "junk": ("#3f7a34", "#1a231a", "#f4f7f3"), "appliance": ("#3b5fc0", "#141d38", "#f3f5fc"), "carpet": ("#8a4a78", "#2a1526", "#f9f4f8"),
    "cater": ("#a8461c", "#2b170d", "#fbf6f0"), "camp": ("#3a7440", "#152417", "#f4f8f2"), "groom": ("#0b7285", "#0c2a31", "#f0f8f9"),
    "kennel": ("#7a5a1e", "#231c10", "#f8f6ef"), "account": ("#1f5a8a", "#0f2233", "#f2f6fa"),
}
# which page a trade gets (site2.html): work = big photo, phone card, service cards; table = a restaurant's page, the name
# first, a menu-style list; salon = the name between their pictures
LAYOUTS = {"food": "table", "health": "table", "beauty": "salon", "barber": "salon"}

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
    """Brand colour darkened until it reads as text on our light page colours (WCAG AA 4.5:1), plus the text colour for buttons."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", hexc or "") or _contrast(hexc, "#ffffff") < 2.6:
        hexc = fallback  # very light brand colours (yellows, pastels) turn muddy when darkened: use the trade palette
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    for _ in range(30):
        c = f"#{r:02x}{g:02x}{b:02x}"
        if _contrast(c, "#ffffff") >= 5.15:  # 4.5 is the rule; paper, tints and soft shadows behind it are darker than white
            break
        r, g, b = int(r * 0.9), int(g * 0.9), int(b * 0.9)
    c = f"#{r:02x}{g:02x}{b:02x}"
    return c, "#ffffff" if _contrast(c, "#ffffff") >= _contrast(c, "#111111") else "#111111"


def _pick(options: list, seed: str):
    return options[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(options)] if options else None


# ------------------------------------------------------------------ reading their own text (2026-12-15)
# One sentence at a time, whole words only, and nothing counts with a "not", "no" or "cannot" around it.
_ABBR = re.compile(r"\b(st|ste|inc|co|est|mr|mrs|dr|ft|mt|jr|sr|lic|vs)\.(?=\s)")
# everyday phrases with a "no" in them that don't turn the sentence around
_NOT_A_NO = re.compile(
    r"\bno (?:obligation|hassle|surprises?|hidden \w+|mess|stress|problem|pressure|matter|contact|extra (?:cost|charge)|"
    r"cost|money down|appointments? (?:is |are )?(?:needed|necessary|required)|job (?:is )?too \w+(?: or (?:too )?\w+)?)\b|"
    r"\b(?:not (?:only|just|sure)|if not|dont (?:let|wait|hesitate|worry|forget|just)|cant wait)\b")
_NO = re.compile(r"\b(?:no|not|never|cannot|cant|dont|doesnt|didnt|wont|wouldnt|isnt|arent|wasnt|werent|couldnt|shouldnt|"
                 r"without|nor|neither|unable|except|excluding|unlike|instead of|rather than|used to)\b")
_ASKS = re.compile(r"^(?:do|does|did|are|is|can|could|will|should|what|whats|how|when|why|which|who|where)\b.*\?$")


@functools.lru_cache(maxsize=256)
def _sentences(text: str) -> tuple[str, ...]:
    """Their text as plain lower-case sentences: hyphens as spaces, "&" as "and", apostrophes out, questions dropped
    (a FAQ asks "Do you offer catering?" whatever the answer is)."""
    t = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'").replace("'", "")
    t = re.sub(r"\b(licen[sc]e|lic)\.? no\b\.?", r"\1 number", t)
    t = re.sub(r"\ba\.c\b\.?", "a/c", t)
    t = re.sub(r"\b24[-x ]7\b", "24/7", t)
    t = _ABBR.sub(r"\1", t).replace("&", " and ")
    t = re.sub(r"\s*[\u2013\u2014]\s*", ", ", t).replace("-", " ")
    out = []
    for part in re.split(r"[\n\r\u2022|]+|(?<=[.!?;:])\s+", t):
        part = re.sub(r"\s+", " ", _NOT_A_NO.sub(" ", part)).strip()
        if part and not _ASKS.match(part):
            out.append(part)
    return tuple(out)


def _said(rx: re.Pattern, sentences, skip: re.Pattern | None = None) -> re.Match | None:
    """The first place their own text says it, with no "not" before it in the sentence or right after it."""
    for sent in sentences:
        if skip and skip.search(sent):
            continue
        for m in rx.finditer(sent):
            after = re.split(r",| but | though | although ", sent[m.end():])[0]
            if not _NO.search(sent[:m.start()]) and not _NO.search(after):
                return m
    return None


@functools.lru_cache(maxsize=1024)
def _words(phrases: tuple[str, ...]) -> re.Pattern:
    """Whole words only, with a plural s: "brake" finds "brakes", never "tire" in "entire"."""
    body = "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{body})(?:s|es)?(?![a-z0-9])")


# advice to the reader, not a fact about themselves: "always hire a licensed and insured roofer"
_ADVICE = re.compile(r"\b(?:make sure|be sure|always (?:hire|use|choose|ask)|hire|choose|choosing|hiring|look for|ask (?:if|whether|for)|"
                     r"should|whether|if (?:you|your|they)|check (?:if|that)|find a)\b")
_NOT_US_YEAR = re.compile(r"\b(?:certif\w+|members?\w*|accredit\w*|bbb|chamber|address|locations?|award\w*|voted|partner\w*|"
                          r"sponsor\w*|using|supplier\w*|building|district|second|third|another|newest|"
                          r"new (?:shop|store|menu|owner\w*|management)|ownership|breakfast|brunch|lunch|dinner|delivery)\b")
_YEAR = r"(19[0-9]\d|20[0-2]\d)\b"
_SINCE = re.compile(
    rf"\b(?:established|founded|est|opened our doors|started (?:our|the|this) (?:business|company|shop))(?: back)?(?: in| since)? {_YEAR}|"
    rf"\b(?:in business|(?:family|locally|veteran|woman|women) (?:owned|run|operated)|serving)\b[^.]{{0,80}}?\bsince {_YEAR}|"
    rf"\b(?:we|weve|we have)(?: have)? (?:proudly )?been (?:in business|serving|open)\b[^.]{{0,60}}?\bsince {_YEAR}")
_TRADE_PRO = (r"(?:\w+ )?(?:contractors?|plumbers?|electricians?|roofers?|locksmiths?|technicians?|installers?|professionals?|"
              r"movers?|painters?|builders?|arborists?|pest control|team|company)")
_LICENSED = re.compile(
    rf"\blicensed,? (?:(?:and |or )?(?:bonded|certified),? )?(?:and )?insured\b|\blicensed and (?:bonded|certified)\b|\bfully licensed\b|"
    rf"\b(?:we|we are|were|our \w+ (?:is|are)) (?:all )?(?:fully |state )?licensed\b|^licensed {_TRADE_PRO}\b|"
    rf"\b(?:your (?:local )?|our )licensed {_TRADE_PRO}\b|\b(?:licen[sc]e|lic)(?: number| #|#)[ :#]*[a-z]{{0,4}} ?\d{{3,}}")
_INSURED = re.compile(
    r"\blicensed,? (?:(?:and )?(?:bonded|certified),? )?(?:and )?insured\b|\bfully insured\b|\bbonded,? (?:and )?insured\b|"
    r"\binsured,? (?:and )?(?:bonded|licensed)\b|\b(?:we are|were|our \w+ (?:is|are)) (?:all )?(?:fully )?insured\b")
_FREE_EST = re.compile(
    r"(?<!hassle )(?<!obligation )(?<!stress )(?<!worry )(?<!risk )(?<!toll )\bfree,? (?:[\w/]+,? ){0,2}(?:estimate|quote)s?\b|"
    r"\b(?:estimates|quotes) (?:are |is )?(?:always |given |provided )?(?:free|for free)\b")
_EMERGENCY = re.compile(
    r"(?<!call )(?<!dial )(?<!contact )(?<!local )\bemergency (?:services?|repairs?|plumb\w+|locksmiths?|electric(?:al|ians?)|"
    r"roof(?:ing| repairs?| tarp\w*)|hvac|heating|tree|board up|water (?:removal|damage)|calls?|jobs?|response|towing)\b|"
    r"\b24/7 (?:emergency|service|repairs?|response|locksmiths?|plumb\w+|towing|roadside)\b|"
    r"\b(?:technicians?|plumbers?|electricians?|locksmiths?|crews?|we) (?:is |are )?(?:always )?on call 24/7\b|"
    r"\b24 hours? (?:emergency|services?|repairs?|locksmiths?|plumb\w+|response|towing|roadside)\b")
_NOT_EMERGENCY = re.compile(r"\b911\b|\bemergency (?:room|contact|brake|exit|light\w*)\b")
_WORK = r"(?:work|workmanship|repairs?|installations?|installs?|services?|labor|jobs?)"
_WARRANTY = re.compile(
    rf"\bsatisfaction (?:is )?(?:100% |fully |always )?guaranteed?\b|\bmoney back guarantee\b|\bguaranteed {_WORK}\b|"
    rf"\bwe (?:fully |always |proudly )?guarantee (?:all |all of |every )?(?:our |the |your )?(?:satisfaction|{_WORK})\b|"
    rf"\b(?:our|all|all our|all of our) {_WORK} (?:is|are) (?:\w+ )?(?:guaranteed|warrantied)\b|"
    rf"\b(?:our|all|all our|all of our) {_WORK} (?:comes?|is backed|are backed) (?:with|by) (?:\w+ ){{0,4}}(?:warranty|guarantee)\b|"
    r"\b(?:workmanship|labor|parts and labor) (?:warranty|guarantee)\b|"
    rf"\b(?:warranty|guarantee) on (?:all |all of )?(?:our )?(?:parts and )?{_WORK}\b")
_NOT_WARRANTY = re.compile(r"\b(?:manufacturer\w*|maker\w*|factory)\b")
_FAMILY = re.compile(r"\bfamily (?:owned|run|operated)\b(?!(?: and operated)? (?:businesses|companies|shops|stores|restaurants|farms))")
_VETERAN = re.compile(r"\bveteran (?:owned|run|operated)\b(?!(?: and operated)? (?:businesses|companies|shops|stores|restaurants))")
_WOMAN = re.compile(r"\b(?:woman|women) (?:owned|run|operated)\b(?!(?: and operated)? (?:businesses|companies|shops|stores|restaurants))")
_WALK_INS = re.compile(r"\bwalk ?ins? (?:(?:are|is|always|gladly|also) )*(?:welcome|accepted)\b|"
                       r"\b(?:take|accept|welcome)s? (?:all )?walk ?ins?\b")


def _facts(text: str) -> dict:
    """Real claims found in THEIR OWN site text (never invented): only clear phrases about themselves. A cancellation
    rule ("24 hours notice"), "we cannot guarantee", "certified since" or "free consultation" is not one of them."""
    t = _sentences(text)
    since = _said(_SINCE, t, _NOT_US_YEAR)
    return {
        "since": int(next(g for g in since.groups() if g)) if since else None,
        "family": bool(_said(_FAMILY, t)),
        "licensed": bool(_said(_LICENSED, t, _ADVICE)), "insured": bool(_said(_INSURED, t, _ADVICE)),
        "free_estimates": bool(_said(_FREE_EST, t)),
        "emergency": bool(_said(_EMERGENCY, t, _NOT_EMERGENCY)),
        "walk_ins": bool(_said(_WALK_INS, t)),
        "warranty": bool(_said(_WARRANTY, t, _NOT_WARRANTY)),
        "veteran": bool(_said(_VETERAN, t)), "woman": bool(_said(_WOMAN, t)),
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


_FACT_SERVICES = {"Emergency service": "emergency", "Emergency plumbing": "emergency", "Free estimates": "free_estimates"}


# the kinds added on 2026-12-23: a sentence about something planned, closed, next door, somebody else's or a job opening
_NOT_HERE = re.compile(r"\b(?:coming (?:soon|in)|opening soon|planned|unavailable|closed|hiring|wanted|clerk|partners?|refer(?:ral|red)?s?|nearby|neighbou?rs?|next door|sister company|required|"
                       r"must be|due|certificates?|coordinators?|job openings?|seminars?|we breed|"
                       r"(?:minutes?|miles?) (?:away|from)|down the road|city park|congratulations|avenue|dont offer|not offer)\b")
_NEW_KINDS = {"cater", "camp", "groom", "kennel", "account"}


def _services(pack: dict, said: str, owner_services: list[str] | None, facts: dict, kind: str = "") -> tuple[list[dict], bool]:
    """(services, sample). said = their own site text plus Google's type for them. sample=True: fewer than 3 were
    found, so the trade's usual list is shown, and the page says it's a sample."""
    icon = TRADE_ICON.get(pack.get("key", "default"), "check")
    if owner_services:  # the owner's own list (setup form) always wins; our description only under our exact name
        bank = {name.lower(): blurb for _, name, blurb in pack["services"]}
        return [{"name": s, "blurb": bank.get(s.strip().lower()) or "Call us for details and pricing.", "icon": icon}
                for s in owner_services[:9]], False
    t = _sentences(said)
    hits = [{"name": n, "blurb": b, "icon": icon} for kw, n, b in pack["services"]
            if (facts[_FACT_SERVICES[n]] if n in _FACT_SERVICES else _said(_words(kw), t, _NOT_HERE if pack.get("subtrade") in _NEW_KINDS else None))]
    usual = _fallback(pack, kind) if owner_services is None and len(hits) < 3 else []
    have = {h["name"] for h in hits}
    more = [{"name": n, "blurb": b, "icon": icon} for _, n, b in pack["services"] if n in usual and n not in have]
    if more:
        return (hits + more)[:6], True
    return hits[:6] or [{"name": "Our services", "blurb": "Call us and ask what we offer.", "icon": icon}], False


# 2026-12-23: a name from their list counts only when EVERY word is one of the trade's own words or one of these plain
# work words (a list of what is allowed: headings like "Pipe repair made easy", "Now hiring" or "No water heater
# installation" can't slip through a list of what is not).
_NAME_WORDS = frozenset("""and & of for residential commercial home house office kitchen bathroom bath outdoor indoor interior
exterior emergency new full complete custom general water gas sewer line lines slab leak leaks drain drains pipe pipes faucet faucets
toilet toilets sink sinks shower showers tub tubs sump pump pumps septic tank tanks garbage disposal disposals tankless heater heaters
roof roofs metal shingle shingles tile flat gutter gutters siding attic insulation skylight skylights panel panels outlet outlets
switch switches lighting light lights ceiling fan fans generator generators ev charger chargers furnace boiler ac hvac air heat duct
ducts lawn yard tree trees stump stumps hedge hedges shrub shrubs mulch mulching sod irrigation sprinkler sprinklers patio patios
walkway walkways retaining wall walls deck decks fence fences gate gates driveway driveways concrete brick stone wood vinyl hardwood
laminate carpet rug rugs upholstery window windows door doors garage opener openers cabinet cabinets trim drywall basement kitchen
pool spa filter liner hair nail nails gel acrylic brow brows lash lashes facial facials beard color colour highlights balayage
dog cat pet puppy men's women's kids kids' children's individual business personal brake brakes engine oil tire tires wheel battery transmission suspension""".split())
_WORK_WORDS = frozenset("""repair repairs replacement replacements installation installations install installs cleaning removal
inspection inspections detection maintenance remodel remodels remodeling painting staining refinishing trimming grinding treatment
treatments washing hauling design upgrade upgrades service services tune-up tune-ups mowing care rewiring repiping renovation
renovations restoration sealing coating mounting pruning planting aeration edging cut cuts extensions waxing styling catering roofing
plumbing landscaping rotation haircut haircuts shave shaves""".split())


# a trouble or a place, not something they do ("Clogged drains", "Dining room"): only shown together with a work word
_TROUBLE = frozenset("""clogged broken frozen burst leaky leaking leak leaks damage damaged hail check squirrel squirrels slow running
smelly noisy dirty old room order""".split())
# a heading in their list that turns the rest of it around
_LIST_NOT_OURS = re.compile(r"\b(?:not|dont|don't|no longer) (?:offer|provide|do|service)|\bcoming (?:soon|in 20)|\battractions?\b", re.I)
_FILL = {"and", "&", "for", "service", "services", "residential", "commercial", "home", "house", "full", "complete", "general"}


def _tidy_case(s: str) -> str:
    """"AC REPAIR" and "ac repair" -> "AC repair"; a name they wrote in mixed case stays as they wrote it."""
    if not (s.isupper() or s.islower()):
        return s[0].upper() + s[1:]
    s = " ".join(_UPPER.get(w, w) for w in s.lower().split())
    return s[0].upper() + s[1:]


def low(s: str) -> str:
    """A name inside a sentence: "Drain cleaning" -> "drain cleaning", but "AC repair" and "Water Heater Repair" stay."""
    return s[:1].lower() + s[1:] if s[1:] == s[1:].lower() and s.split(" ")[0].lower() not in _UPPER else s


def own_services(site: dict, pack: dict, town: str = "") -> list[dict]:
    """2026-12-23: the services THEY list, under THEIR names ("Sewer line repair", not our "Pipe repairs"): short names
    from their own list or headings that clearly belong to the trade. Our own line goes under a name only when it is
    exactly the service that line describes ("Water heater repair" says nothing about new installs)."""
    icon, out, seen = TRADE_ICON.get(pack.get("key", "default"), "check"), [], []
    raws = [re.sub(r"\s+", " ", str(r)).strip(" .,-") for r in site.get("services", []) or []]
    if any(_LIST_NOT_OURS.search(r.replace("\u2019", "'")) for r in raws + list(site.get("subheads", []) or [])):
        return []  # we can't tell which names stand under that heading
    known = {w.rstrip("s") for _, n, _ in pack["services"] for w in n.lower().split() if len(w) > 2} - {"service", "menu", "new"}
    exact = {n.lower().rstrip("s") for _, n, _ in pack["services"]}
    jobs = pack.get("key") == "trades"
    for s in raws:
        k = s.lower()
        words = k.replace("/", " ").replace(",", " ").split()
        if len(s) < 5 or len(words) > 5 or len(s) > 38 or not words or words[0] in ("and", "&", "of", "for") \
                or words[-1] in ("and", "&", "of", "for", "new", "general", "full"):
            continue
        hit, rest = None, k
        for kw, n, b in pack["services"]:
            rx = _words(kw)
            m = rx.search(rest) or rx.search(k)
            if m:
                hit = hit or (n, b)
                rest = rx.sub(" ", rest)
        left = rest.replace("/", " ").replace(",", " ").split()
        if not all(w in _NAME_WORDS or w in _WORK_WORDS for w in left):
            continue
        if not hit and not (jobs and len(words) > 1 and (words[-1] in _WORK_WORDS or k in ("gas lines", "water lines", "sewer lines"))
                            and words[-1] not in ("service", "services", "design", "care") and any(w in _NAME_WORDS for w in words)):
            continue  # neither one of the trade's words nor plainly a job ("Sewer line repair")
        if words[-1] not in _WORK_WORDS and k.rstrip("s") not in exact and (
                set(words) & _TROUBLE or not known & {w.rstrip("s") for w in words}):
            continue  # "Clogged drains", "DoorDash", "Hygienist"
        core = {w.rstrip("s") for w in words if w not in _FILL}
        if not core or core in seen:
            continue  # "Drain cleaning services" next to "Drain cleaning"
        hit = hit or (None, "")
        seen.append(core)
        out.append({"name": _tidy_case(s), "blurb": hit[1] if hit[0] and k.rstrip("s") == hit[0].lower().rstrip("s") else "", "icon": icon})
    return out[:8]


_UPPER = {"hvac": "HVAC", "ac": "AC", "a/c": "A/C", "bbq": "BBQ", "diy": "DIY", "ev": "EV", "rv": "RV", "tv": "TV", "sns": "SNS",
          "cpa": "CPA"} | {w.lower(): w for w in ("American", "Mexican", "Italian", "Chinese", "Japanese", "Korean", "Thai",
                                                  "Vietnamese", "Indian", "Greek", "French", "Spanish", "Cuban", "Mediterranean", "Asian")}
# Scraped lines that are site furniture (forms, navigation, cookie banners), not a description of the business.
JUNK = re.compile(r"\b(forms?|submit|click|fill out|thank you for|location pages?|follow us|cookies?|subscribe|sign up|"
                  r"newsletter|privacy|copyright|log ?in|javascript|browser|scroll|read more|learn more|call us at|"
                  r"this page|web ?site|coming soon|under construction|lorem|placeholder|all rights)\b", re.I)


def _label(type_label: str, category: str, noun: str) -> str:
    """'Car Repair And Maintenance Service' -> 'Car repair and maintenance service'; generic Google labels -> our category."""
    lab = (type_label or "").replace("_", " ").strip()
    if not lab or (lab.lower() in GENERIC_LABELS and not _OTHER_KIND.search(lab.lower())):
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
# a theme needs 3+ reviews saying it in clear words ("this kind of repair" is not friendly service), and a "not" in
# the same part of the sentence doesn't count. No phrase here is a promise copycheck would hold (no "on time", "free").
_THEME_WORDS = {  # phrase: the words in a review that count for it
    "fair prices": r"\b(?:fair|reasonable|good|great|honest|affordable) (?:price|pricing|quote|rate)s?\b|\baffordable\b|"
        r"\b(?:fairly|reasonably) priced\b|\b(?:price|pricing|rate)s? (?:was|were|is|are) (?:\w+ )?"
        r"(?:fair|reasonable|good|great|affordable)\b",
    "friendly service": r"(?<![a-z]-)(?<!family )(?<!kid )(?<!child )(?<!pet )(?<!dog )(?<!budget )(?<!eco )(?<!vegan )"
        r"(?<!vegetarian )(?<!user )(?<!wheelchair )(?<!environmentally )\bfriendly\b|\bcourteous\b|\bwelcoming\b|\bpolite\b|\b(?:so|very|really|super|extremely) kind\b|"
        r"\bkind (?:and|staff|people)\b",
    "honesty": r"(?<!be )\bhonest\b(?! (?:review|opinion|mistake))|\bhonesty\b|\btrustworthy\b|\btransparent\b",
    "careful work": r"\battention to detail\b|\bthorough\b|\bthoroughly (?:clean|explain|inspect|check|wash|vacuum)\w*|"
        r"\bmeticulous(?:ly)?\b|(?<!be )\bcareful(?:ly)?\b|"
        r"\bquality (?:of )?(?:work|workmanship)\b|\bcleaned up (?:after|everything|the)\b",
    "quick service": r"\b(?:quick|fast|prompt|speedy) (?:service|response|work|repair|turnaround)\b|"
        r"\b(?:quick|fast|prompt) and \w+\b|\b(?:was|were|so|very|super|really) (?:quick|fast|prompt)\b|"
        r"\b(?:came|arrived|responded|replied|answered|fixed|repaired|finished|completed|done|showed up)(?: \w+){0,3} "
        r"(?:quickly|promptly)\b",
    "clear answers": r"\bexplained (?:everything|the|what|all|my|each|every|how)\b|\bwalked (?:me|us) through\b|"
        r"\b(?:great|good|excellent|clear) communication\b|\banswered (?:all )?(?:of )?(?:my|our) questions\b",
    "good food": r"\bdelicious\b|\btasty\b|\bflavou?rful\b|\b(?:great|good|amazing|excellent|fresh) food\b|"
        r"\bfood (?:was|is) (?:\w+ )?(?:great|good|amazing|excellent|fresh)\b",
    "generous portions": r"\b(?:generous|big|huge|large) portions?\b|\bportions? (?:was|were|is|are) (?:\w+ )?"
        r"(?:generous|big|huge|large)\b",
}
REVIEW_THEMES = [  # (phrase, words in a review, packs it fits; None = every trade)
    ("fair prices", _THEME_WORDS["fair prices"], None),
    ("friendly service", _THEME_WORDS["friendly service"], None),
    ("honesty", _THEME_WORDS["honesty"], None),
    ("careful work", _THEME_WORDS["careful work"], None),
    ("quick service", _THEME_WORDS["quick service"], None),
    ("clear answers", _THEME_WORDS["clear answers"], None),
    ("good food", _THEME_WORDS["good food"], ("food",)),
    ("generous portions", _THEME_WORDS["generous portions"], ("food",)),
]
THEME_MIN = 3  # reviews that must say it
_REVIEW_NO = re.compile(r"n['\u2019]t\b|\b(?:not|never|no|nothing|cannot|without|hardly|barely|far from|less|wish|should|could|would)\b",
                        re.I)
QUOTE_BAD = re.compile(r"https?://|www\.|@|\b\d{3}[-. )]\d{3}|\b(?:fuck|shit|damn|hell|crap|sucks?)\b", re.I)


def review_themes(quotes: list[dict] | None, pack_key: str = "default") -> list[tuple[str, int]]:
    """[(phrase, how many reviews say it)], most-said first, from the live Google reviews (4-5 stars only)."""
    good = [[p for p in re.split(r"[.!?;,\n]+|\bbut\b|\bnot (?:only|just)\b", q.get("text") or "") if not _REVIEW_NO.search(p)]
            for q in quotes or [] if (q.get("rating") or 0) >= 4]
    out = []
    for phrase, words, packs in REVIEW_THEMES:
        if packs and pack_key not in packs:
            continue
        n = sum(any(re.search(words, p, re.I) for p in parts) for parts in good)
        if n >= THEME_MIN:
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
        items.append(("star", f"Customers mention {phrase}", f"{n} Google reviews say so."))
    if facts["since"]:
        items.append(("clock", f"Since {facts['since']}", f"In business since {facts['since']}."))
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
    kind = kind_text(category, type_label)
    if kind and kind == _kind(type_label):  # Google says what they are: that decides, also for a theme stored earlier
        theme_key = theme_of(category, type_label)
    pack = dict(TRADES.get(theme_key) or TRADES["default"])
    pack["key"] = theme_key if theme_key in TRADES else "default"
    if pack["key"] == "carwash" and "wash" not in kind:
        pack["promise"] = TRADES["default"]["promise"]  # a car detailer isn't always a car wash
    sub_key = _subtrade(category, type_label) if pack["key"] in ("trades", "beauty", "food", "default") else None
    if sub_key:  # trade-specific copy (a roofer is offered roofing, not "cleaning")
        sp = SUBTRADES[sub_key]
        pack["services"], pack["fallback"], pack["subtrade"] = sp["services"], sp["fallback"], sub_key
        pack.pop("promise_sample", None)  # every sub-trade promise is neutral already
        pack["headlines"], pack["promise"] = sp["headlines"], sp["promise"]
    site, owner = site or {}, owner or {}
    seed = name + city
    own_paras = [p for p in site.get("paragraphs", []) if usable_own(p)]
    # one line per heading, paragraph or list item, so a "not" in one can't touch the next
    lists = site.get("subheads", []) + site.get("services", [])
    mixed = any(_LIST_NOT_OURS.search(str(x).replace("\u2019", "'")) for x in lists)
    plain = [site.get("title"), site.get("description"), site.get("headline")] + site.get("paragraphs", [])
    site_text = "\n".join(x for x in plain + lists if x)
    offered = "\n".join(x for x in plain if x) if mixed else site_text  # "Services we don't offer": that list isn't theirs
    source = "\n".join([site_text] + [str(v) for v in owner.values() if isinstance(v, str)])
    facts = _facts(source)
    if pack["key"] in ("barber", "beauty", "food", "carwash"):  # "emergency service" isn't a thing there
        facts["emergency"] = False
    where = _place(city, address.split(",")[1] if address.count(",") >= 2 else "", scan_city)
    label = _label(type_label, category, pack["noun"])
    # what they offer: their own text or Google's type for them (never our scan category, that's only a search word)
    services, sample = _services(pack, f"{offered}\n{(type_label or '').replace('_', ' ')}", owner.get("services"), facts,
                                 kind)
    theirs = own_services(site, pack, where) if not owner.get("services") else []
    if len(theirs) >= 3:  # their own list, under their own names
        # a service their own text shows, that none of those names covers ("Haircuts"), stays on the page
        said, rx = _sentences("\n".join(t["name"] for t in theirs)), {n: _words(kw) for kw, n, _ in pack["services"]}
        lost = [] if sample else [h for h in services if h["name"] in rx and not _said(rx[h["name"]], said)]
        services, sample = (theirs + lost)[:9], False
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
    named = set() if sample else {s["name"] for s in services}
    heads = [h for h in pack["headlines"] if named.issuperset(HEADLINE_NEEDS.get(h, ()))
             and not (h in HEADLINE_NOT and re.search(HEADLINE_NOT[h], kind))]
    if not phone:  # "Call us." above a page without a number
        heads = [h for h in heads if not re.search(r"\bcall\b", h, re.I)] or [f"{label}{in_where}."]
    headline = owner.get("tagline") or own_head or _pick(heads, seed)
    head_since = bool(facts["since"]) and headline == own_head  # the year is in the headline: not again below it
    eyebrow = f"{label}{in_where}"
    proof = []
    if rating and reviews >= 5:
        proof.append(f"{rating:.1f} from {reviews:,} Google reviews")
    if facts["since"] and not head_since:
        proof.append(f"In business since {facts['since']}")
    svc_names = [s["name"] for s in services if s["name"] != "Our services"][:3]
    svc_line = (", ".join(svc_names[:-1]) + " and " + low(svc_names[-1]) if len(svc_names) > 1
                else (svc_names[0] if svc_names else label))
    # The hero line is OURS (clean, checked); their own words go in the About section. No town here: the line above
    # the headline already says it (2026-12-13: the town was on the page 6-8 times).
    promise = pack["promise"] if svc_names and not sample else pack.get("promise_sample") or pack["promise"]
    sub = promise.format(**{"in": "", "services": svc_line})
    if not phone:  # nobody to call: leave those sentences out
        sub = " ".join(x for x in re.split(r"(?<=[.?])\s+", sub) if not re.search(r"\b[Cc]all\b", x)) or f"{label}{in_where}."
    first, _, rest = sub.partition(". ")
    if rest and re.sub(r"\W+", " ", first).strip().lower() == re.sub(r"\W+", " ", headline).strip().lower():
        sub = rest  # 2026-12-28: "Local garage door service." stood there twice, as the headline and right below it
    sub = owner.get("blurb") or sub
    trust = []  # 2026-12-13: no rating badge (shown twice already) and no "Local to <town>"
    for k, lab in (("licensed", "Licensed"), ("insured", "Insured"), ("family", "Family-owned"),
                   ("veteran", "Veteran-owned"), ("woman", "Woman-owned"), ("free_estimates", "Free estimates"),
                   ("emergency", "Emergency service"), ("walk_ins", "Walk-ins welcome"), ("warranty", "Work guaranteed")):
        if facts[k]:
            trust.append({"icon": "shield" if k in ("licensed", "insured", "warranty") else "check", "text": lab})
    if facts["since"] and not head_since:
        trust.append({"icon": "clock", "text": f"Since {facts['since']}"})

    primary_label = pack["primary"][0] if phone else "Get directions"
    if "free" in primary_label.lower() and not facts["free_estimates"]:
        primary_label = primary_label.replace("free ", "")
    what = " ".join(_UPPER.get(w.lower(), w.lower()) for w in label.split())
    what += " business" if what.endswith("ing") else ""  # "a local catering business"
    our_about = f"{name} is a local {what}{in_where}. {'Call us' if phone else 'Stop by'} with any questions."
    about = owner.get("about") or next((a for p in own_paras if len(p) >= 90
                                        for a in [_sentence(p, 340, whole=True)] if a and usable_own(a)), "")  # short quote; check what is SHOWN
    about = about or our_about
    faqs = [{"q": q, "a": a} for q, a in pack["faqs"]]
    if hours:
        faqs.append({"q": "When are you open?", "a": "Our regular hours are listed below. Call ahead on holidays."})
    title = f"{name}{' | ' + label + in_where if where else ''}"
    desc = _sentence(f"{name}: {sub}", 155)
    pal = PALETTES[pack["key"]]
    if sub_key in SUB_PALETTES:
        pal = SUB_PALETTES[sub_key] + pal[3:]
    real_why = len(themes[:2]) + sum(bool(facts[k]) for k in facts if k not in ("since", "licensed", "insured")) + bool(facts["licensed"] or facts["insured"]) + bool(facts["since"] and not head_since)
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
        "trust": trust[:5], "services": services,
        "services_title": "Sample list, you set the real one." if sample else "What we offer",
        "services_sample": sample, "owner_services": bool(owner.get("services")),
        "why": why_items({**facts, "since": None} if head_since else facts, rating, reviews, where, phone, hours, themes),
        "process": [{"n": i + 1, "title": t, "text": x} for i, (t, x) in enumerate(pack["process"])],
        "about": about, "faqs": faqs[:5],
        "logo": owner.get("logo") or site.get("logo"),
        "photos": pics[:7], "photo_alts": {u: tidy(a) for u, a in (site.get("photo_alts") or {}).items() if u in pics[:7]},
        "license_no": (owner.get("license_no") or "").strip()[:60],
        "hero_photo": (pics or [None])[0] or site.get("og_image"),
        "photo_source": None if own_photos else photo_source,  # "google" (credits shown), "stock", or theirs
        "photo_credits": [] if own_photos else (photo_credits or []),
        "quotes": quotes, "about_note": " · ".join(extra_proof),
        "socials": {**(site.get("socials") or {}), **(owner.get("socials") or {})},
        "accent": accent, "accent_ink": accent_ink, "deep": pal[1], "soft": pal[2], "font_display": pal[3], "font_body": pal[4],
        "icon": sub_key if sub_key in SUB_ICON else TRADE_ICON.get(pack["key"], "check"), "icons": {**ICONS, **SUB_ICON}, "social_svg": SOCIAL_SVG,
        "final_title": "Ready when you are.",
        "final_text": ("Give us a call. " if phone else "") + (extra_proof[0] + "." if extra_proof else "We'd love to hear from you."),
        "seo": {"title": title[:65], "description": desc, "type": "LocalBusiness"},
        "theme": pack["key"], "subtrade": sub_key, "source_text": source,
        "layout": LAYOUTS.get(pack["key"], "work") if pics else "work",
        "own_services": [t["name"] for t in theirs] if len(theirs) >= 3 else [],
        "google_label": type_label,
        "since": facts["since"],  # for the chat helper: the badge is left out when the headline says it
        "why_real": real_why >= 2,  # the "why us" part only when there are real reasons, no filler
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
