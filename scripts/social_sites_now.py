"""Make the waiting website owners' sites now (creator_audit/social.prepare), instead of at the next hourly pass. RETRY=yes
first gives the ones Google showed no clear match for another try. By hand only (social-sites.yml). PUBLIC log: counts only."""
import logging
import os

from creator_audit import config, db, social

logging.disable(logging.CRITICAL)  # a message could hold a name
db.init()
if os.environ.get("RETRY") == "yes":
    db.ex("UPDATE social_leads SET site_checked=NULL WHERE lane='website' AND status='new' AND business_id IS NULL")
config.SOCIAL_SITES_PER_DAY = int(os.environ.get("LIMIT") or config.SOCIAL_SITES_PER_DAY)
try:
    print(social.prepare())
except Exception as e:  # noqa: BLE001  the type only
    raise SystemExit("failed: " + type(e).__name__) from None
