"""Fill lead_pool (creator_audit/leadpool.py) from the newest Overture Maps places release: open US businesses in our
trades with a Gmail address and no website. Runs on GitHub's servers (lead-pool.yml). PUBLIC log: counts only."""
import os
import re
import sys
import urllib.request

import duckdb

from creator_audit import db, leadpool

PER_TRADE = int(os.environ.get("PER_TRADE") or 40)
xml = urllib.request.urlopen("https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/",
                             timeout=60).read().decode()
release = sorted(re.findall(r"<Prefix>release/([\d.-]+)/</Prefix>", xml))[-1]
path = f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
print("release", release)
trades = ", ".join(f"('{k}', '{v}')" for k, v in leadpool.TRADES.items())
con = duckdb.connect("pool.db")
try:
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
    # every US place with an email: an address also used by a place that HAS a website, or by several places, is out
    con.execute(f"""CREATE TABLE p AS SELECT id, lower(trim(emails[1])) email, phones[1] phone, names.primary nm,
        addresses[1].locality town, right(addresses[1].region, 2) st, taxonomy.primary tx, operating_status os, confidence c,
        brand.names.primary brand, coalesce(len(websites), 0) sites
        FROM read_parquet('{path}') WHERE bbox.xmin BETWEEN -170 AND -66 AND bbox.ymin BETWEEN 18 AND 72
        AND len(emails) > 0 AND addresses[1].country = 'US'""")
    print("US places with an email:", con.execute("SELECT count(*) FROM p").fetchone()[0])
    rows = con.execute(f"""WITH t(tx, trade) AS (VALUES {trades}),
        one AS (SELECT email FROM p GROUP BY 1 HAVING count(*) = 1 AND max(sites) = 0),
        fit AS (SELECT p.id ref, nm, phone, p.email, trade, town || ' ' || st city,
                row_number() OVER (PARTITION BY trade ORDER BY hash(id || '{release}')) k
                FROM p JOIN t USING (tx) JOIN one USING (email)
                WHERE os = 'open' AND c >= 0.9 AND brand IS NULL AND p.email LIKE '%@gmail.com' AND length(nm) BETWEEN 3 AND 60
                AND regexp_matches(phone, '^\\+1[0-9]{{10}}$') AND town IS NOT NULL AND regexp_matches(st, '^[A-Z]{{2}}$'))
        SELECT ref, nm, phone, email, trade, city, k, count(*) OVER () FROM fit QUALIFY k <= {PER_TRADE}
        ORDER BY k, hash(ref)""").fetchall()
    total = con.execute(f"""WITH t(tx, trade) AS (VALUES {trades}), one AS (SELECT email FROM p GROUP BY 1
        HAVING count(*) = 1 AND max(sites) = 0) SELECT count(*) FROM p JOIN t USING (tx) JOIN one USING (email)
        WHERE os = 'open' AND c >= 0.9 AND brand IS NULL AND p.email LIKE '%@gmail.com'""").fetchone()[0]
except Exception as e:  # noqa: BLE001  the type only: a message could hold a row
    print("reading the open data failed:", type(e).__name__)
    sys.exit(1)
print("fit our trades, open, Gmail, no website:", total, "| picked:", len(rows))
db.init()
leadpool.drop_old()
n = leadpool.add([dict(zip(("ref", "name", "phone", "email", "trade", "city"), r)) for r in rows])
print("added:", n, "| waiting now:", db.q1("SELECT COUNT(*) n FROM lead_pool WHERE status='new'")["n"])
