"""Why did Google show no clear match for a hand-message business (creator_audit/social.py)? Looks the already checked ones
up again and prints COUNTS ONLY: the log is public. Run by hand (social-match-check.yml)."""
import os
from collections import Counter

from creator_audit import db, places, social

db.init()
rows = db.q("SELECT * FROM social_leads WHERE lane='website' AND site_checked IS NOT NULL AND business_id IS NULL ORDER BY id LIMIT ?",
            (int(os.environ.get("LIMIT") or 4),))
pc, c = places.client(), Counter()
for r in rows:
    found = pc.text_search(f"{social.short_name(r['name'])} {r['city']}", page_size=5)
    town, _, state = (x.strip().lower() for x in (r["city"] or "").partition(","))
    name = social._words(r["name"])
    c["looked up"] += 1
    c["found nothing"] += not found

    def place(d):
        pa = d.get("postal") or {}
        return (pa.get("city") or "").strip().lower(), (pa.get("state") or "").strip().lower()
    eq = [d for d in found if social._words(d.get("name")) == name]
    part = [d for d in found if set(name) & set(social._words(d.get("name"))) and
            (set(name) <= set(social._words(d.get("name"))) or set(social._words(d.get("name"))) <= set(name))]
    c["same name, anywhere"] += bool(eq)
    c["same name, same state, other town"] += any(place(d)[1] == state and place(d)[0] != town for d in eq)
    c["same name, other state"] += any(place(d)[1] != state for d in eq)
    c["same name, no address shown"] += any(place(d) == ("", "") for d in eq)
    c["one name inside the other, same state"] += any(place(d)[1] == state for d in part)
    c["one name inside the other, same town"] += any(place(d) == (town, state) for d in part)
    c["a result in the same town"] += any(place(d) == (town, state) for d in found)
    c["one name inside the other, has a website"] += any(d.get("website") for d in part)
    for d in eq[:1]:
        c[f"shape: ours {len(town) > 0}/{len(state)} letters, theirs {len(place(d)[0]) > 0}/{len(place(d)[1])} letters"] += 1
        c["same name, same town word"] += place(d)[0] == town
        c["our town or state is in their address line"] += f"{town}, {state}" in (d.get("address") or "").lower()
for k, v in c.items():
    print(f"{k}: {v}")
