"""Fill social_leads (creator_audit/social.py) from the newest Overture Maps places release: open US businesses with a
public Facebook page, plus the Instagram and TikTok links on their own websites. Facebook, Instagram and TikTok
themselves are never read. Runs on GitHub's servers (social-leads.yml). PUBLIC log: counts only."""
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import duckdb

from creator_audit import db, leadpool, sitecheck, social

PER_LANE = int(os.environ.get("PER_LANE") or 150)
xml = urllib.request.urlopen("https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/",
                             timeout=60).read().decode()
release = sorted(re.findall(r"<Prefix>release/([\d.-]+)/</Prefix>", xml))[-1]
path = f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
print("release", release)
trades = ", ".join(f"'{k}'" for k in leadpool.TRADES)
# (kind, which places). Rentals: companies and owners with their own website, so there are photos to work from.
WHERE = {
    "rental": "tx IN ('holiday_rental_home', 'cabin', 'cottage', 'vacation_rental_agent') AND site IS NOT NULL "
              "AND regexp_matches(nm, '(?i)rental|vacation|cabin|cottage|villa|beach|lake|mountain|getaway|retreat|stay|propert')",
    "builder": "tx = 'home_developer' AND site IS NOT NULL AND regexp_matches(nm, '(?i)home|build|construct|develop|communit')",
    "realtor": "tx = 'real_estate_agent' AND site IS NOT NULL",
    "website": f"tx IN ({trades}) AND site IS NULL",
}
con = duckdb.connect("pool.db")
try:
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
    con.execute(f"""CREATE TABLE p AS SELECT id, names.primary nm, lower(trim(emails[1])) email, websites[1] site,
        list_filter(socials, x -> x ILIKE '%facebook.com/%')[1] fb, addresses[1].locality town,
        right(addresses[1].region, 2) st, taxonomy.primary tx
        FROM read_parquet('{path}') WHERE bbox.xmin BETWEEN -170 AND -66 AND bbox.ymin BETWEEN 18 AND 72
        AND addresses[1].country = 'US' AND operating_status = 'open' AND confidence >= 0.9 AND brand.names.primary IS NULL
        AND len(socials) > 0 AND length(names.primary) BETWEEN 3 AND 60""")
    rows = []
    for lane, where in WHERE.items():
        got = con.execute(f"""WITH f AS (SELECT *, count(*) OVER (PARTITION BY fb) same_page,
            row_number() OVER (PARTITION BY coalesce(regexp_extract(site, '^(?:https?://)?(?:www\\.)?([^/?]+)', 1), id) ORDER BY hash(id)) per_site
            FROM p WHERE fb IS NOT NULL AND town IS NOT NULL AND {where})
            SELECT id, nm, email, site, fb, town || ', ' || st FROM f WHERE same_page = 1 AND per_site = 1
            ORDER BY hash(id || '{release}' || '{db.iso()[:7]}') LIMIT {PER_LANE}""").fetchall()
        print(lane, "picked:", len(got))
        rows += [{"lane": lane, **dict(zip(("ref", "name", "email", "website", "facebook", "city"), r))} for r in got]
except Exception as e:  # noqa: BLE001  the type only: a message could hold a row
    print("reading the open data failed:", type(e).__name__)
    sys.exit(1)


def own_links(r: dict) -> dict:
    """The Instagram and TikTok links on their own home page (robots.txt respected)."""
    url = r["website"]
    if not url:
        return r
    url = url if url.startswith("http") else "https://" + url
    if re.search(r"//(?:[\w-]+\.)*(?:facebook|instagram|tiktok|airbnb|vrbo|booking|zillow|realtor)\.com(?:/|$)", url.lower()):
        return r
    try:
        if sitecheck.allowed(url):
            final, raw, _, _ = sitecheck.fetch(url, timeout=10)
            s = sitecheck._socials([sitecheck._parse(final, raw)])
            r["instagram"], r["tiktok"], r["alive"] = s.get("instagram"), s.get("tiktok"), True
    except Exception:  # noqa: BLE001  their site is down or refuses us: Facebook only
        pass
    return r


db.init()
social.drop_old()
with ThreadPoolExecutor(8) as pool:
    rows = list(pool.map(own_links, rows))
for lane in WHERE:
    mine = [r for r in rows if r["lane"] == lane]
    print(lane, "| websites read:", sum(bool(r.get("alive")) for r in mine),
          "| with Instagram:", sum(bool(social.handle(r.get("instagram"), "instagram")) for r in mine),
          "| with TikTok:", sum(bool(social.handle(r.get("tiktok"), "tiktok")) for r in mine), "| added:", social.add(mine))
print("waiting now:", {s["key"]: s["waiting"] for s in social.stats()})
