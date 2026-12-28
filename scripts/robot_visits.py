"""How many "visits" were mail filters? Counts only (public log). Read-only unless APPLY=yes.

A filter opens the link within a minute of our email (local.robot_click). Before 2026-12-22 that counted as the owner's visit,
which stopped their emails. APPLY=yes makes those businesses "not visited yet" again: only ones with a single visit, no
answer, no change request, no payment.
"""
import os
from collections import Counter

from creator_audit import config, db

db.init()
c, robots = Counter(), []
for b in db.q("SELECT * FROM businesses WHERE first_visit_at IS NOT NULL AND source IS DISTINCT FROM 'self_serve'" if config.DATABASE_URL else
              "SELECT * FROM businesses WHERE first_visit_at IS NOT NULL AND source IS NOT 'self_serve'"):
    seen = db.parse_iso(b["first_visit_at"])
    mails = [db.parse_iso(e["created_at"]) for e in db.q("SELECT created_at FROM emails WHERE business_id=?", (b["id"],))] + \
        ([db.parse_iso(b["last_emailed_at"])] if b["last_emailed_at"] else [])
    gaps = [(seen - m).total_seconds() for m in mails if m <= seen]
    g = min(gaps) if gaps else None
    k = "no email before it" if g is None else "under 20 s" if g < 20 else "20-60 s" if g < 60 else "1-5 min" if g < 300 else "5-60 min" if g < 3600 else "over an hour"
    c[k] += 1
    who = "restaurant" if "restaurant" in (b["category"] or "").lower() else "other trade"
    speed = "never emailed" if g is None else "mail filter (under 60 s)" if g < 60 else "could be a person"
    c[f"by trade: {who}, {speed}"] += 1
    if g is not None and g < config.ROBOT_CLICK_S:
        c["robots that also opened the checkout"] += bool(b["checkout_at"])
        if b["visits"] <= 1 and not b["replied_at"] and not b["paid_at"] and b["stage"] == "visited" and \
                not db.q1("SELECT 1 FROM change_requests WHERE business_id=?", (b["id"],)):
            robots.append(b["id"])
            c["  of the ones to set back: already got the visitor's note"] += bool(b["visit_followup_at"])
print("first visit after our last email:")
for k in ("under 20 s", "20-60 s", "1-5 min", "5-60 min", "over an hour", "no email before it"):
    print(f"  {k}: {c.pop(k, 0)}")
for k, v in c.items():
    print(f"{k}: {v}")
print("would be set back:", len(robots))
if os.environ.get("APPLY") == "yes":
    for i in robots:
        db.ex("UPDATE businesses SET robot_at=first_visit_at, first_visit_at=NULL, link_opened_at=NULL, price_seen_at=NULL, checkout_at=NULL, visits=0, stage='contacted' WHERE id=?", (i,))
    print("set back:", len(robots))
