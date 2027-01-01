"""Sales funnel counts for the public Actions log: totals only (no names, emails, links or tokens)."""
import os
import re

from creator_audit import db

db.init()


def show(title, sql, params=()):
    print(f"\n== {title}")
    for r in db.q(sql, params):
        r = dict(r)
        line = " | ".join(f"{k}={v}" for k, v in r.items())
        print("  " + re.sub(r"\S+@\S+", "<email>", line))


show("Local businesses by kind", "SELECT COALESCE(kind,'none') kind, COUNT(*) total, SUM(emails_sent>0) emailed, "
     "SUM(first_visit_at IS NOT NULL) visited, SUM(visits) visits, SUM(consult_clicked_at IS NOT NULL) consult, "
     "SUM(paid_at IS NOT NULL) paid, SUM(stage='optout') optout FROM businesses GROUP BY kind")
show("Local businesses by stage", "SELECT stage, COUNT(*) n FROM businesses GROUP BY stage ORDER BY n DESC")
show("Emails sent by kind", "SELECT kind, status, COUNT(*) n, SUM(opened_at IS NOT NULL) opened, "
     "SUM(clicked_at IS NOT NULL) clicked, MIN(substr(created_at,1,10)) first_day, MAX(substr(created_at,1,10)) last_day "
     "FROM emails GROUP BY kind, status ORDER BY n DESC")
show("Local pitch emails by week", "SELECT substr(created_at,1,10) d, COUNT(*) n, SUM(opened_at IS NOT NULL) opened, "
     "SUM(clicked_at IS NOT NULL) clicked FROM emails WHERE business_id IS NOT NULL GROUP BY substr(created_at,1,10) ORDER BY d")
show("Emailed local businesses by number of emails", "SELECT emails_sent, COUNT(*) n, SUM(first_visit_at IS NOT NULL) visited "
     "FROM businesses WHERE emails_sent>0 GROUP BY emails_sent ORDER BY emails_sent")
show("Emailed local businesses by trade", "SELECT category, COUNT(*) n, SUM(first_visit_at IS NOT NULL) visited, "
     "SUM(consult_clicked_at IS NOT NULL) consult FROM businesses WHERE emails_sent>0 GROUP BY category ORDER BY n DESC LIMIT 25")
show("Orders", "SELECT tier, status, COUNT(*) n, SUM(price_cents)/100 dollars FROM orders GROUP BY tier, status")
show("Failed sends (error type only)", "SELECT substr(COALESCE(error,''),1,60) err, COUNT(*) n FROM emails "
     "WHERE status<>'sent' GROUP BY substr(COALESCE(error,''),1,60) ORDER BY n DESC LIMIT 10")
show("Creator prospects by stage", "SELECT stage, COUNT(*) n FROM prospects GROUP BY stage ORDER BY n DESC")
show("Creator pitch emails", "SELECT kind, COUNT(*) n, SUM(opened_at IS NOT NULL) opened, SUM(clicked_at IS NOT NULL) clicked "
     "FROM emails WHERE prospect_id IS NOT NULL GROUP BY kind")
show("Clip leads by stage", "SELECT stage, COUNT(*) n FROM clip_leads GROUP BY stage ORDER BY n DESC")
show("Website preview visits by kind", "SELECT COALESCE(source,'scan') src, COUNT(*) n, SUM(visits) visits, "
     "SUM(first_visit_at IS NOT NULL) visited FROM businesses GROUP BY COALESCE(source,'scan')")
show("Self-serve previews by day", "SELECT substr(created_at,1,10) d, COUNT(*) n FROM businesses WHERE source='self_serve' "
     "GROUP BY substr(created_at,1,10) ORDER BY d DESC LIMIT 10")
show("Creator prospects: audit age and email search", "SELECT CASE WHEN api_data_fetched_at IS NULL THEN 'none' "
     "WHEN api_data_fetched_at >= ? THEN 'fresh (<14 d)' ELSE 'older' END age, COALESCE(contact_checked,'not yet') checked, "
     "stage, COUNT(*) n FROM prospects GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
     (db.iso(db.now() - __import__('datetime').timedelta(days=14)),))

# 2026-12-10: why previews don't sell (totals only; quoted text in hold reasons is removed)
show("Visits by day (first visit)", "SELECT substr(first_visit_at,1,10) d, COUNT(*) n, SUM(visits) visits, "
     "SUM(assistant_tried_at IS NOT NULL) chat_tried FROM businesses WHERE first_visit_at IS NOT NULL "
     "GROUP BY substr(first_visit_at,1,10) ORDER BY d")
src: dict = {}
for r in db.q("SELECT contact_source, first_visit_at FROM businesses WHERE emails_sent>0"):
    r = dict(r)
    k = re.sub(r"\(.*|https?://\S+|\S+@\S+|\S+\.\w{2,}\S*", "", r["contact_source"] or "?").strip()
    k = " ".join(k.split()[:4]) or "?"
    a = src.setdefault(k, [0, 0])
    a[0] += 1
    a[1] += r["first_visit_at"] is not None
print("\n== Emailed businesses by contact source (no links)")
for k, (n, v) in sorted(src.items(), key=lambda x: -x[1][0]):
    print(f"  src={k} | n={n} | visited={v}")
show("Emailed businesses by inbox type", "SELECT CASE WHEN contact_email LIKE '%@gmail.com' OR contact_email LIKE '%@yahoo.com' "
     "OR contact_email LIKE '%@hotmail.com' OR contact_email LIKE '%@aol.com' OR contact_email LIKE '%@outlook.com' "
     "THEN 'free webmail' ELSE 'own domain' END inbox, COUNT(*) n, SUM(first_visit_at IS NOT NULL) visited "
     "FROM businesses WHERE emails_sent>0 GROUP BY 1")
show("Visit follow-ups and offer-page questions", "SELECT (SELECT COUNT(*) FROM businesses WHERE visit_followup_at IS NOT NULL) "
     "visit_followups, (SELECT COUNT(*) FROM preview_questions) questions, (SELECT COUNT(*) FROM businesses "
     "WHERE assistant_tried_at IS NOT NULL) chat_tried")
held = db.q("SELECT hold_reason FROM businesses WHERE hold_reason IS NOT NULL AND contact_email IS NOT NULL "
            "AND emails_sent=0 AND stage IN ('built','contact_found','approved')")
print(f"\n== Held for wording: {len(held)}")
reasons: dict = {}
for r in held:
    for p in (dict(r)["hold_reason"] or "").split("; "):
        p = re.sub(r"\"[^\"]*\"?", '"..."', re.sub(r"\S+@\S+", "<email>", p))
        reasons[p] = reasons.get(p, 0) + 1
for p, n in sorted(reasons.items(), key=lambda x: -x[1]):
    print(f"  {n} x {p}")

# 2026-12-13: why a pass sends no first email - the send queue, counted the way local.send_emails sees it
from datetime import timedelta  # noqa: E402

from creator_audit import config, emailer, emailshots, local, scenes  # noqa: E402

first = db.q("SELECT * FROM businesses WHERE stage IN ('approved','contacted') AND contact_email IS NOT NULL "
             "AND approved_at IS NOT NULL AND emails_sent=0 AND hold_reason IS NULL")
print(f"\n== First-email queue: {len(first)} waiting")
zones: dict = {}
for b in first:
    k = f"utc{local._utc_offset(b['city'])}"
    z = zones.setdefault(k, {"n": 0, "expired": 0, "dnc": 0})
    z["n"] += 1
    z["expired"] += bool(local.is_expired(b))
    z["dnc"] += bool(emailer.is_dnc(b["contact_email"], "place:" + b["place_id"]))
for k, z in sorted(zones.items()):
    print(f"  zone={k} | n={z['n']} | expired={z['expired']} | do_not_contact={z['dnc']}")
# 2026-12-15 (Nikko: no calls, so email has to reach the owners without a website): how many are waiting, and how many
# of them can't go out because the scan is older than LISTING_FRESH_DAYS while the month's full Google calls are short
old = db.iso(db.now() - timedelta(days=local.LISTING_FRESH_DAYS))
tiers: dict = {}
for b in first:
    t = tiers.setdefault(local._tier(b), {"n": 0, "old": 0, "webmail": 0})
    t["n"] += 1
    t["old"] += (b["created_at"] or "") < old
    t["webmail"] += bool(re.search(r"@(gmail|yahoo|hotmail|aol|outlook|icloud)\.", b["contact_email"].lower()))
for k, t in sorted(tiers.items()):
    print(f"  tier={k} (0 no website, 1 broken, 2 modern) | n={t['n']} | scanned_over_{local.LISTING_FRESH_DAYS}_days_ago="
          f"{t['old']} | webmail={t['webmail']}")
print(f"  full Google calls left this month: {local.details_left()} (emails use them above {config.DETAILS_VISIT_RESERVE})")
show("Owners with no website from open data, by what the Google look found", "SELECT status, COUNT(*) n FROM lead_pool "
     "GROUP BY 1 ORDER BY n DESC")
print(f"  emailed, bounced: {local.leadpool.health()} | first emails a day to them now: {local.leadpool.daily_cap()}")
show("No-website businesses found, by stage and age", "SELECT stage, contact_email IS NOT NULL has_email, "
     "created_at<? scanned_long_ago, COUNT(*) n FROM businesses WHERE kind='no_website' GROUP BY 1,2,3 ORDER BY n DESC", (old,))
show("Scans by day, last 10 days", "SELECT substr(created_at,1,10) d, COUNT(*) searches, SUM(found) found, "
     "SUM(no_website) no_website, SUM(kept) built FROM local_scan_log WHERE created_at>=? GROUP BY 1 ORDER BY 1",
     (db.iso(db.now() - timedelta(days=10)),))
show("New previews by day and kind, last 10 days", "SELECT substr(created_at,1,10) d, kind, COUNT(*) n, "
     "SUM(contact_email IS NOT NULL) with_email FROM businesses WHERE created_at>=? GROUP BY 1,2 ORDER BY 1,2",
     (db.iso(db.now() - timedelta(days=10)),))
show("Google calls this month", "SELECT sku, n FROM api_calls WHERE month=? ORDER BY sku", (db.now().strftime("%Y-%m"),))
show("Approved but never emailed, by what is missing", "SELECT stage, contact_email IS NULL no_email, "
     "approved_at IS NULL no_approved_at, hold_reason IS NOT NULL held, COUNT(*) n FROM businesses "
     "WHERE stage IN ('approved','contacted') AND emails_sent=0 GROUP BY 1,2,3,4 ORDER BY n DESC")
cutoff = db.iso(db.now() - timedelta(days=config.LOCAL_FOLLOWUP_DAYS))
show("Follow-ups due now", "SELECT emails_sent, COUNT(*) n FROM businesses WHERE stage='contacted' AND emails_sent "
     "BETWEEN 1 AND ? AND last_emailed_at<=? AND first_visit_at IS NULL AND hold_reason IS NULL AND replied_at IS NULL "
     "GROUP BY emails_sent", (config.LOCAL_MAX_FOLLOWUPS, cutoff))
show("Website pitch emails by day and sender", "SELECT substr(created_at,1,10) d, kind, COALESCE(via,'resend') via, "
     "COUNT(*) n FROM emails WHERE business_id IS NOT NULL AND created_at>=? GROUP BY 1,2,3 ORDER BY 1",
     (db.iso(db.now() - timedelta(days=8)),))
show("All outreach-cap sends by day (creators + websites share the cap)", "SELECT substr(created_at,1,10) d, "
     "SUM(business_id IS NOT NULL) websites, SUM(business_id IS NULL) creators, COUNT(*) n FROM emails "
     "WHERE kind IN ('outreach','outreach_followup') AND status='sent' AND created_at>=? GROUP BY 1 ORDER BY 1",
     (db.iso(db.now() - timedelta(days=8)),))
# 2026-12-13 upgrade check: today's website emails by sender and status, bounces/spam marks, and the order first
# emails went out in (top-rated big-ticket first). Counts only.
since = db.iso(db.now().replace(hour=0, minute=0, second=0, microsecond=0))
show("Website emails today by sender, kind and status", "SELECT COALESCE(via,'resend') via, kind, status, COUNT(*) n "
     "FROM emails WHERE business_id IS NOT NULL AND created_at>=? GROUP BY 1,2,3 ORDER BY 1,2", (since,))
show("Do-not-contact added in the last 2 days, by reason type", "SELECT CASE WHEN lower(reason) LIKE '%bounce%' THEN "
     "'bounce' WHEN lower(reason) LIKE '%spam%' THEN 'spam' ELSE 'other' END r, COUNT(*) n FROM dnc WHERE created_at>=? "
     "GROUP BY 1", (db.iso(db.now() - timedelta(days=2)),))
rows = db.q("SELECT b.category, b.top_rated, b.checks_json, b.site_json FROM emails e JOIN businesses b ON b.id=e.business_id "
            "WHERE e.kind='outreach' AND e.status='sent' AND e.created_at>=? ORDER BY e.id", (since,))
print(f"\n== First emails today, in send order (bucket 0 = top-rated big-ticket, 1 = one of the two, 2 = neither): {len(rows)}")
print("  " + " ".join(str(local.queue_key(r)[0]) for r in rows))
# 2026-12-14: from 12-15 the queue is most-in-need first with rating bands in turn: tier (0 no site, 1 broken site,
# 2 modern) and band of each first email today, in send order
rows = db.q("SELECT b.category, b.top_rated, b.rating_band, b.checks_json, b.site_json FROM emails e JOIN businesses b "
            "ON b.id=e.business_id WHERE e.kind='outreach' AND e.status='sent' AND e.created_at>=? ORDER BY e.id", (since,))
print(f"\n== First emails today as tier/band (tier 0 = no website, 1 = broken site, 2 = modern): {len(rows)}")
print("  " + " ".join(f"{local._tier(r)}{local._band(r)[0]}" for r in rows))
sent7, bounces7, spam7 = local._pitch_health()
print(f"\n== Website send caps today (Zoho, Resend): {local.pitch_caps()}; last 7 days: {sent7} sent, "
      f"{bounces7} hard bounces, {spam7} spam marks")
# 2026-12-15: bounced addresses among the businesses first emailed each day, by sender and by short/current arm
BOUNCED = ("COUNT(DISTINCT CASE WHEN lower(b.contact_email) IN (SELECT lower(email) FROM dnc WHERE email IS NOT NULL AND "
           "(lower(reason) LIKE '%bounce%' OR lower(reason) LIKE '%suppressed%')) THEN b.id END) bounced")
show("First emails since 2026-12-08 by day and sender, with bounces", "SELECT substr(e.created_at,1,10) d, "
     "COALESCE(e.via,'resend') via, COUNT(DISTINCT b.id) emailed, " + BOUNCED + " FROM emails e JOIN businesses b ON "
     "b.id=e.business_id WHERE e.kind='outreach' AND e.status='sent' AND e.created_at>=? GROUP BY 1,2 ORDER BY 1,2",
     ("2026-12-08",))
show("First emails since 2026-12-15 by arm, with bounces", "SELECT CASE WHEN (b.id/4)%2=1 THEN 'short' ELSE 'current' END "
     "arm, COUNT(DISTINCT b.id) emailed, " + BOUNCED + " FROM emails e JOIN businesses b ON b.id=e.business_id WHERE "
     "e.kind='outreach' AND e.status='sent' AND e.created_at>=? GROUP BY 1 ORDER BY 1", ("2026-12-15",))
show("First emails since 2026-12-15 by inbox type, with bounces", "SELECT CASE WHEN lower(b.contact_email) LIKE '%@gmail.%' OR "
     "lower(b.contact_email) LIKE '%@yahoo.%' OR lower(b.contact_email) LIKE '%@hotmail.%' OR lower(b.contact_email) LIKE "
     "'%@outlook.%' OR lower(b.contact_email) LIKE '%@aol.%' OR lower(b.contact_email) LIKE '%@icloud.%' THEN 'free webmail' "
     "ELSE 'own domain / other' END inbox, COUNT(DISTINCT b.id) emailed, " + BOUNCED + " FROM emails e JOIN businesses b ON "
     "b.id=e.business_id WHERE e.kind='outreach' AND e.status='sent' AND e.created_at>=? GROUP BY 1 ORDER BY 1",
     ("2026-12-15",))
# 2026-12-15 (Nikko: "check the emails sent today and if they were opened clicked or opted out")
show("Emailed businesses whose link was opened vs whose preview loaded (counted since 2026-12-16)", "SELECT "
     "SUM(CASE WHEN link_opened_at IS NOT NULL THEN 1 ELSE 0 END) link_opened, SUM(CASE WHEN link_opened_at IS NOT NULL AND "
     "first_visit_at IS NULL THEN 1 ELSE 0 END) left_before_it_loaded, SUM(CASE WHEN first_visit_at IS NOT NULL THEN 1 ELSE 0 "
     "END) previews_seen FROM businesses WHERE emails_sent>0")
show("Today's cold emails and what happened (website emails carry no open tracking: a visit = they clicked)",
     "SELECT CASE WHEN e.business_id IS NOT NULL THEN 'website' WHEN e.clip_lead_id IS NOT NULL THEN 'clips' WHEN "
     "e.prospect_id IS NOT NULL THEN 'creator' ELSE 'other' END engine, COUNT(*) sent, COUNT(DISTINCT CASE WHEN "
     "b.first_visit_at>=? OR p.clicked_at>=? OR e.clicked_at IS NOT NULL THEN e.id END) clicked, COUNT(DISTINCT CASE WHEN "
     "b.replied_at>=? OR p.replied_at>=? OR c.stage='replied' THEN e.id END) replied, COUNT(DISTINCT CASE WHEN lower(e.to_email) "
     "IN (SELECT lower(email) FROM dnc WHERE email IS NOT NULL AND (lower(reason) LIKE '%bounce%' OR lower(reason) LIKE "
     "'%suppressed%')) THEN e.id END) bounced, COUNT(DISTINCT CASE WHEN b.stage='optout' OR p.stage='unsubscribed' OR "
     "c.stage='unsubscribed' THEN e.id END) opted_out FROM emails e LEFT JOIN businesses b ON b.id=e.business_id LEFT JOIN "
     "prospects p ON p.id=e.prospect_id LEFT JOIN clip_leads c ON c.id=e.clip_lead_id WHERE e.kind IN ('outreach',"
     "'outreach_followup','clip_pitch','clip_followup') AND e.status='sent' AND e.created_at>=? GROUP BY 1 ORDER BY 1",
     (since,) * 5)
show("Do-not-contact added today, by how", "SELECT CASE WHEN lower(reason) LIKE '%bounce%' OR lower(reason) LIKE '%suppressed%' "
     "THEN 'bounce' WHEN lower(reason) LIKE '%spam%' THEN 'spam mark' WHEN lower(reason) LIKE '%unsubscribe%' THEN "
     "'unsubscribe link' WHEN lower(reason) LIKE '%opt-out%' THEN 'opt-out page' WHEN lower(reason) LIKE '%no thanks%' OR "
     "lower(reason) LIKE '%said stop%' THEN 'reply' ELSE 'other' END how, COUNT(*) n FROM dnc WHERE created_at>=? GROUP BY 1",
     (since,))
# 2026-12-30 (Nikko sees many stop notes): who really asked us to stop, by how, and how soon after our email. Our
# unsubscribe link worked on a single open until 12-30, so a mail filter that opens every link counted as a "stop".
print("\n== Stops ever, by engine, how, and time since our last email to that address")
stops: dict = {}
for d in db.q("SELECT email, reason, created_at FROM dnc WHERE email IS NOT NULL AND lower(reason) NOT LIKE '%bounce%' "
              "AND lower(reason) NOT LIKE '%suppressed%'"):
    at = db.parse_iso(d["created_at"])
    mails = [m for m in db.q("SELECT created_at, business_id, clip_lead_id, prospect_id FROM emails WHERE lower(to_email)=? "
                             "AND status='sent' AND kind<>'alert'", (d["email"].lower(),)) if db.parse_iso(m["created_at"]) <= at]
    if mails:
        m = max(mails, key=lambda x: x["created_at"])
        engine = "website" if m["business_id"] else "clips" if m["clip_lead_id"] else "creator" if m["prospect_id"] else "other"
        s = (at - db.parse_iso(m["created_at"])).total_seconds()
        gap = "a under 1 min" if s < 60 else "b 1-5 min" if s < 300 else "c 5-60 min" if s < 3600 else "d 1-24 h" if s < 86400 else "e over a day"
    else:
        engine, gap = "never emailed from here", "-"
    how = d["reason"] or ""
    k = (engine, how if how in ("unsubscribe link", "opt-out link", "replied no thanks", "said stop to our other emails",
                                "stop list of our other emails", "deleted their data") else "other", gap)
    stops[k] = stops.get(k, 0) + 1
for (engine, how, gap), n in sorted(stops.items()):
    print(f"  engine={engine} | how={how} | after={gap} | n={n}")
show("Stops from the website emails, by address type and trade group", "SELECT kind, CASE WHEN lower(contact_email) LIKE '%@gmail.%' "
     "OR lower(contact_email) LIKE '%@yahoo.%' OR lower(contact_email) LIKE '%@hotmail.%' OR lower(contact_email) LIKE '%@aol.%' OR "
     "lower(contact_email) LIKE '%@outlook.%' THEN 'webmail' ELSE 'company' END inbox, SUM(CASE WHEN robot_at IS NOT NULL THEN 1 "
     "ELSE 0 END) filter_seen, SUM(CASE WHEN first_visit_at IS NOT NULL THEN 1 ELSE 0 END) visited, COUNT(*) n FROM businesses "
     "WHERE stage='optout' GROUP BY 1, 2 ORDER BY 5 DESC")
show("Stop-list notes mailed to our own inbox", "SELECT COUNT(*) n, MIN(substr(created_at,1,10)) first_day, "
     "MAX(substr(created_at,1,10)) last_day FROM emails WHERE kind='alert' AND subject LIKE ?", ("Stop list%",))
# 2026-12-30: Gmail puts the Zoho address in spam (tests since 12-07), so an owner on Google who only ever got ours from
# there most likely never saw one. Did they open their site, by who runs their inbox and which address wrote to them?
print("\n== Emailed website businesses by inbox and sender (Google + only Zoho = most likely in spam)")
reach: dict = {}
for b in db.q("SELECT id, contact_email, first_visit_at, stage FROM businesses WHERE emails_sent>0 AND contact_email IS NOT NULL"):
    vias = {m["via"] or "unknown" for m in db.q("SELECT via FROM emails WHERE business_id=? AND status='sent'", (b["id"],))}
    k = ("google" if local.mailcheck.google(b["contact_email"]) else "other", "+".join(sorted(vias)) or "unknown")
    r = reach.setdefault(k, [0, 0, 0])
    r[0] += 1
    r[1] += bool(b["first_visit_at"])
    r[2] += b["stage"] == "optout"
for (inbox, via), (n, seen, stop) in sorted(reach.items()):
    print(f"  inbox={inbox} | from={via} | emailed={n} | visited={seen} | stopped={stop}")
# 2026-12-14 A/B: first emails from 12-15 on, odd business ids = "b" (plain words: a year online, nothing technical,
# new subject). Counts only: businesses emailed, previews opened, replies, buyers.
show("First-email A/B since 2026-12-15, long emails only (a = control, b = plain words)", "SELECT CASE WHEN b.id % 2 = 1 THEN 'b' ELSE "
     "'a' END variant, COUNT(DISTINCT b.id) emailed, COUNT(DISTINCT CASE WHEN b.first_visit_at IS NOT NULL THEN b.id END) "
     "visited, COUNT(DISTINCT CASE WHEN b.replied_at IS NOT NULL THEN b.id END) replied, COUNT(DISTINCT CASE WHEN "
     "b.paid_at IS NOT NULL THEN b.id END) paid FROM emails e JOIN businesses b ON b.id=e.business_id WHERE "
     "e.kind='outreach' AND e.status='sent' AND e.created_at>=? AND (b.id/4)%2=0 GROUP BY 1 ORDER BY 1", ("2026-12-15",))
# 2026-12-15 (Nikko: "Yes do the test"): short plain first email (id // 4 odd) vs the current one (either A/B half)
show("Short first-email test since 2026-12-15 (short = plain ~45 words, no picture/price; current = the A/B above)",
     "SELECT CASE WHEN (b.id/4)%2=1 THEN 'short' ELSE 'current' END arm, COUNT(DISTINCT b.id) emailed, "
     "COUNT(DISTINCT CASE WHEN b.first_visit_at IS NOT NULL THEN b.id END) visited, COUNT(DISTINCT CASE WHEN "
     "b.replied_at IS NOT NULL THEN b.id END) replied, COUNT(DISTINCT CASE WHEN b.paid_at IS NOT NULL THEN b.id END) "
     "paid FROM emails e JOIN businesses b ON b.id=e.business_id WHERE e.kind='outreach' AND e.status='sent' "
     "AND (b.design IS NULL OR b.design='other') AND e.created_at>=? GROUP BY 1 ORDER BY 1", ("2026-12-15",))
# 2026-12-27 (Nikko: "Yes, build it"): half of five trades get a 3D website (scenes.py), both halves the long email with a picture
print(f"\n== 3D websites test ({'ON' if config.SCENE_TEST else 'off'}): scene = 3D design, flat = today's")
for r in scenes.results():
    print("  " + " | ".join(f"{k}={v}" for k, v in r.items()))
# 2027-01-01: on the first day every email in the test went to the flat half. Where both halves of these trades stand, and why one may wait:
by_day, line, orders = {}, {}, []
for r in db.q("SELECT b.id, b.design, e.created_at c FROM emails e JOIN businesses b ON b.id=e.business_id WHERE e.kind='outreach' AND "
              "e.status='sent' AND b.design IN ('scene','flat','other') ORDER BY e.id"):
    k = (r["c"][:10], r["design"], scenes.arm(r))
    by_day[k] = by_day.get(k, 0) + 1
    orders.append((r["c"][:10], r["id"] // 8, scenes.arm(r)[0]))
print("\n== 3D test: first emails by day, stored design and half by number")
for k, n in sorted(by_day.items()):
    print("  d=%s | design=%s | half=%s | n=%d" % (*k, n))
for day in sorted({o[0] for o in orders}):
    row = [o for o in orders if o[0] == day]
    print(f"  d={day} | order={''.join(o[2] for o in row)} | groups_of_8={len({o[1] for o in row})}")
waiting = local.first_order(db.q("SELECT * FROM businesses WHERE stage IN ('approved','contacted') AND contact_email IS NOT NULL AND approved_at "
                                 "IS NOT NULL AND emails_sent=0 AND hold_reason IS NULL ORDER BY approved_at"))
mine = [b for b in waiting if scenes.design(b) in ("scene", "flat")]
for b in db.q("SELECT * FROM businesses WHERE emails_sent=0 AND approved_at IS NOT NULL"):
    if scenes.trade(b["category"]):
        k = (scenes.arm(b), b["stage"], "held" if b["hold_reason"] else "-", "picture" if b["shot_key"] and not emailshots._needs(b) else
             "no picture" if not emailshots._needs(b) else "picture to make", local._tier(b), "risky" if local.risky_address(b) else "-")
        line[k] = line.get(k, 0) + 1
print("\n== 3D test: businesses of these trades not emailed yet, by half")
for k, n in sorted(line.items()):
    print("  half=%s | stage=%s | %s | %s | tier=%s | %s | n=%d" % (*k, n))
print(f"\n== 3D test: next in line (s = 3D, f = flat): {''.join(scenes.arm(b)[0] for b in mine[:60])} ({len(mine)} waiting)")
# 2026-12-14 (Nikko: go down to 2.5 stars "and then keep track of who is actually buying"): every website business
# ever emailed, by Google rating band (unknown = built before bands and not emailed with full details since)
# 2026-12-14 (Nikko approved): price test for businesses first emailed from 2027-01-01, $399 vs $299 (the quote is
# stored on the business at its first email). Counts and revenue only.
show("Price test since 2027-01-01 (quoted price, cents)", "SELECT b.price_cents quoted, COUNT(*) emailed, "
     "SUM(b.first_visit_at IS NOT NULL) visited, SUM(b.replied_at IS NOT NULL) replied, SUM(b.paid_at IS NOT NULL) paid, "
     "COALESCE((SELECT SUM(o.price_cents) FROM orders o JOIN businesses x ON x.id=o.business_id WHERE o.status='paid' "
     "AND x.price_cents=b.price_cents), 0) revenue_cents FROM businesses b WHERE b.price_cents IS NOT NULL GROUP BY 1 "
     "ORDER BY 1")
show("Who buys, by Google rating band (low = 2.5-3.4, mid = 3.5-4.6, top = 4.7+)", "SELECT COALESCE(b.rating_band, "
     "CASE WHEN b.top_rated=1 THEN 'top' ELSE 'unknown' END) band, b.kind, COUNT(*) emailed, SUM(b.first_visit_at IS NOT "
     "NULL) visited, SUM(b.replied_at IS NOT NULL) replied, SUM(b.paid_at IS NOT NULL) paid FROM businesses b WHERE "
     "b.emails_sent>0 GROUP BY 1,2 ORDER BY 1,2")
# 2026-12-15: do the links in today's emails open? Two previews as staff (never counted as a visit); status codes only.
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
codes = []
# each preview opened costs about 2 full Google calls, so not while the month is nearly out of them
look = local.details_left() > config.DETAILS_VISIT_RESERVE
for r in (db.q("SELECT b.token FROM emails e JOIN businesses b ON b.id=e.business_id WHERE e.kind='outreach' AND "
               "e.status='sent' AND e.created_at>=? ORDER BY e.id DESC LIMIT 2", (since,)) if look else []):
    try:
        req = urllib.request.Request(f"https://reelkix.com/b/{r['token']}?staff=1", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            codes.append(str(resp.status))
    except urllib.error.HTTPError as e:
        codes.append(str(e.code))
    except Exception as e:  # noqa: BLE001  the type only: the message could hold the link
        codes.append(type(e).__name__)
print(f"\n== Previews from today's emails, opened as staff: {' '.join(codes) or ('none sent today' if look else 'skipped, Google calls are short')}")

if os.environ.get("LOOK_3D") == "true":  # one real business per trade in the 3D design, as staff (never a visit); the result only
    from creator_audit.app_local import scene_examples
    for x in scene_examples()[:5 if look else 2 if local.details_left() > 25 else 0]:  # two are enough to know it works
        try:
            with urllib.request.urlopen(urllib.request.Request("https://reelkix.com" + x["url"], headers={"User-Agent": "Mozilla/5.0"}), timeout=90) as resp:
                page = resp.read().decode()
                print(f"  3D look, {x['trade']}: {resp.status}, 3D design {'shown' if 'sceneShow' in page else 'NOT shown'}, call button {'yes' if 'tel:' in page else 'no'}")
        except Exception as e:  # noqa: BLE001
            print(f"  3D look, {x['trade']}: {getattr(e, 'code', type(e).__name__)}")

# 2026-12-15: the domain check (mailcheck.py) against what really happened, and what it would skip in the queue
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from creator_audit import mailcheck  # noqa: E402


def by_domain(title, sql, params=()):
    rows = db.q(sql, params)
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda r: mailcheck.status(r["e"]), rows))
    print(f"\n== {title}: {len(rows)}")
    for s in ("ok", "no_mx", "dead", "unknown"):
        hit = [r for r, g in zip(rows, got) if g == s]
        if hit:
            print(f"  domain={s} | addresses={len(hit)} | bounced={sum(r['bounced'] or 0 for r in hit)}")


B = ("MAX(CASE WHEN lower({c}) IN (SELECT lower(email) FROM dnc WHERE email IS NOT NULL AND (lower(reason) LIKE '%bounce%' "
     "OR lower(reason) LIKE '%suppressed%')) THEN 1 ELSE 0 END) bounced")
by_domain("Domain check on every address ever cold-emailed", "SELECT lower(to_email) e, " + B.format(c="to_email") +
          " FROM emails WHERE kind IN ('outreach','clip_pitch') AND status='sent' GROUP BY lower(to_email)")
by_domain("Domain check on the first-email queue", "SELECT lower(contact_email) e, " + B.format(c="contact_email") +
          " FROM businesses WHERE stage='approved' AND emails_sent=0 AND contact_email IS NOT NULL GROUP BY "
          "lower(contact_email)")
WEBMAIL = " OR ".join(f"lower(b.contact_email) LIKE '%@{d}.%'" for d in ("gmail", "yahoo", "hotmail", "outlook", "aol", "icloud"))
show("Bounces among emailed businesses by where the address came from", "SELECT CASE WHEN b.contact_source LIKE '%listed with%' "
     "THEN 'listed with their phone' WHEN b.contact_source IS NULL THEN 'unknown' ELSE 'their website' END src, "
     f"CASE WHEN {WEBMAIL} THEN 'webmail' ELSE 'own domain' END inbox, COUNT(DISTINCT b.id) emailed, " + BOUNCED +
     " FROM businesses b WHERE b.emails_sent>0 GROUP BY 1,2 ORDER BY 1,2")
show("Bounces by reason wording and engine", "SELECT CASE WHEN lower(reason) LIKE '%zoho%' THEN 'zoho' WHEN lower(reason) LIKE "
     "'%suppressed%' THEN 'suppressed' ELSE 'resend' END how, CASE WHEN lower(email) IN (SELECT lower(contact_email) FROM "
     "businesses WHERE emails_sent>0 AND contact_email IS NOT NULL) THEN 'website' WHEN lower(email) IN (SELECT "
     "lower(contact_email) FROM prospects WHERE emails_sent>0 AND contact_email IS NOT NULL) THEN 'creator' ELSE 'other' END "
     "engine, COUNT(*) n FROM dnc WHERE lower(reason) LIKE '%bounce%' OR lower(reason) LIKE '%suppressed%' GROUP BY 1,2 "
     "ORDER BY 1,2")

# 2026-12-16 (Nikko: what happens after the click, and do people who don't click get another try)
show("From click to sale, first emails since 2026-12-16 (later steps can also come from a second email)",
     "SELECT COUNT(*) emailed, SUM(link_opened_at IS NOT NULL) clicked, SUM(first_visit_at IS NOT NULL) saw_their_site, "
     "SUM(price_seen_at IS NOT NULL) reached_the_buy_button, SUM(checkout_at IS NOT NULL) opened_checkout, "
     "SUM(paid_at IS NOT NULL) paid FROM businesses WHERE id IN (SELECT business_id FROM emails WHERE kind='outreach' "
     "AND status='sent' AND business_id IS NOT NULL GROUP BY business_id HAVING MIN(created_at)>='2026-12-16')")
show("Website emails by day: first emails and second tries", "SELECT substr(created_at,1,10) d, SUM(kind='outreach') first_emails, "
     "SUM(kind='outreach_followup') second_tries FROM emails WHERE business_id IS NOT NULL AND status='sent' "
     "AND created_at>='2026-12-14' GROUP BY 1 ORDER BY d")
risky = [b for b in first if local.risky_address(b)]
print(f"\n== First emails held back because the address type bounces too often: {len(risky)} of {len(first)}")
show("Second round", "SELECT COALESCE(email_round,1) round, stage, COUNT(*) n FROM businesses WHERE emails_sent>0 OR "
     "email_round IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2")

# 2026-12-22: who opens their preview, and what the hand-sent messages and product ads did (counts only)
WEBMAIL_SQL = "(" + " OR ".join(f"lower(contact_email) LIKE '%@{d}'" for d in sorted(local.mailcheck.WEBMAIL)) + ")"
show("Who opens: site or not, address type, restaurant or not",
     f"SELECT kind, CASE WHEN {WEBMAIL_SQL} THEN 'webmail' ELSE 'company' END inbox, "
     "CASE WHEN lower(category) LIKE '%restaurant%' THEN 'restaurant' ELSE 'other' END trade, COUNT(*) emailed, "
     "SUM(first_visit_at IS NOT NULL) visited, SUM(price_seen_at IS NOT NULL) saw_price FROM businesses "
     "WHERE emails_sent>0 GROUP BY 1,2,3 ORDER BY visited DESC, emailed DESC")
show("Waiting for a first email: the same groups",
     f"SELECT kind, CASE WHEN {WEBMAIL_SQL} THEN 'webmail' ELSE 'company' END inbox, "
     "CASE WHEN lower(category) LIKE '%restaurant%' THEN 'restaurant' ELSE 'other' END trade, COUNT(*) waiting "
     "FROM businesses WHERE stage='approved' AND emails_sent=0 GROUP BY 1,2,3 ORDER BY waiting DESC")
show("Messages sent by hand, by kind", "SELECT lane, status, COUNT(*) n, SUM(business_id IS NOT NULL) site_ready "
     "FROM social_leads GROUP BY 1,2 ORDER BY 1,2")
show("Product ads", "SELECT stage, COUNT(*) n, SUM(emails_sent) emails, SUM(first_visit_at IS NOT NULL) visited, "
     "SUM(video_key IS NOT NULL) with_video, SUM(render_error IS NOT NULL) with_note FROM ad_brands GROUP BY 1 ORDER BY n DESC")
held = [b for b in db.q("SELECT * FROM ad_brands WHERE stage='rendered' AND emails_sent=0 AND video_key IS NOT NULL")]
print("  waiting ads: " + str([{"no_contact_wanted": bool(emailer.is_dnc(b["contact_email"], "ad:" + b["domain"])),
                               "expired": bool(b["expires_at"] and b["expires_at"] < db.iso()),
                               "fact_check_hold": bool(emailer.wording_hold("ads")),
                               "dead_address_domain": local.mailcheck.status(b["contact_email"]) if hasattr(local.mailcheck, "status") else "?"}
                              for b in held]))
