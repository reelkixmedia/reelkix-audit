"""Which Overture categories hold our social-message audiences, and how many list a Facebook, Instagram or TikTok page.
PUBLIC log: category names and counts only."""
import re
import urllib.request

import duckdb

xml = urllib.request.urlopen("https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/",
                             timeout=60).read().decode()
release = sorted(re.findall(r"<Prefix>release/([\d.-]+)/</Prefix>", xml))[-1]
path = f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
con = duckdb.connect("pool.db")
con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
con.execute(f"""CREATE TABLE p AS SELECT taxonomy.primary tx, operating_status os, confidence c, brand.names.primary brand,
    coalesce(len(websites), 0) sites, coalesce(len(emails), 0) mails, coalesce(array_to_string(socials, ' '), '') s
    FROM read_parquet('{path}') WHERE bbox.xmin BETWEEN -170 AND -66 AND bbox.ymin BETWEEN 18 AND 72
    AND addresses[1].country = 'US' AND len(socials) > 0""")
for r in con.execute("""SELECT tx, count(*) n, sum((s ILIKE '%facebook.com%')::int) fb, sum((s ILIKE '%instagram.com%')::int) ig,
    sum((s ILIKE '%tiktok.com%')::int) tt, sum((sites = 0)::int) no_site, sum((c >= 0.9 AND os = 'open' AND brand IS NULL)::int) good
    FROM p WHERE regexp_matches(tx, 'real_estate|realt|rental|home_dev|builder|construction|contractor|property_man|lodg|cabin|cottage|developer')
    GROUP BY 1 ORDER BY 2 DESC LIMIT 40""").fetchall():
    print(*r, sep=" | ")
print("numeric page ids:", con.execute(
    "SELECT regexp_matches(s, 'facebook.com/[0-9]{5,}') numeric_page, count(*) FROM p GROUP BY 1").fetchall())
