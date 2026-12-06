"""Sales funnel counts for the public Actions log: totals only (no names, emails, links or tokens)."""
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
