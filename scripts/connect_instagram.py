"""Connect the Reelkix Instagram to our Messages page (creator_audit/inbox.py) and the comment bot (igbot.py).

Nikko runs this once on his own PC (steps in INSTAGRAM_SETUP.md):

    py -3.11 scripts/connect_instagram.py

It asks for the app's id and secret and a short-lived token from Meta's Graph API Explorer (typed in, never shown),
turns the token into one that doesn't run out, finds the Reelkix Page and its Instagram, checks that the messages can
be read, and stores the three values as GitHub secrets with the gh tool. Nothing is printed or saved anywhere else.
Only Python's own library: nothing to install.
"""
from __future__ import annotations

import getpass
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

GRAPH = "https://graph.facebook.com/v21.0"
REPO = "reelkixmedia/reelkix-audit"


def get(path: str, **params) -> dict:
    url = f"{GRAPH}/{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e).get("error", {}).get("message", "")
        except ValueError:
            why = ""
        raise SystemExit(f"\nMeta said no: {why or e.code}\nNothing was saved. Check the step in INSTAGRAM_SETUP.md and run this again.") from None


def secret(name: str, value: str) -> None:
    r = subprocess.run(["gh", "secret", "set", name, "--repo", REPO], input=value, text=True, capture_output=True)
    if r.returncode:
        raise SystemExit(f"\nCouldn't save {name} on GitHub (is the gh tool signed in?). Nothing else was changed.")


def main() -> None:
    print("Connect the Reelkix Instagram. What you type here isn't shown.\n")
    app_id = input("1. App ID (a number from developers.facebook.com, top of your app's page): ").strip()
    app_secret = getpass.getpass("2. App secret (App settings > Basic > App secret > Show): ").strip()
    short = getpass.getpass("3. Access token from the Graph API Explorer: ").strip()
    if not (app_id.isdigit() and app_secret and short):
        raise SystemExit("One of the three is missing. Nothing was saved.")
    user = get("oauth/access_token", grant_type="fb_exchange_token", client_id=app_id, client_secret=app_secret,
               fb_exchange_token=short)["access_token"]
    pages = get("me/accounts", access_token=user, fields="id,name,access_token,instagram_business_account{id,username}",
                limit=100).get("data", [])
    with_ig = [p for p in pages if p.get("instagram_business_account")]
    if not with_ig:
        raise SystemExit("\nNone of your Facebook Pages has a business Instagram linked to it (step 1 in INSTAGRAM_SETUP.md). "
                         "Nothing was saved.")
    pick = next((p for p in with_ig if p["instagram_business_account"].get("username", "").lower() == "reelkixmedia"), None)
    if not pick:
        for i, p in enumerate(with_ig, 1):
            print(f"   {i}. {p['name']} (Instagram @{p['instagram_business_account'].get('username', '?')})")
        n = input("Which one is Reelkix? Number: ").strip()
        if not n.isdigit() or not 1 <= int(n) <= len(with_ig):
            raise SystemExit("Nothing was saved.")
        pick = with_ig[int(n) - 1]
    token, page_id, ig_id = pick["access_token"], pick["id"], pick["instagram_business_account"]["id"]
    get(f"{page_id}/conversations", access_token=token, platform="instagram", limit=1)  # can the messages be read?
    for name, value in (("META_PAGE_TOKEN", token), ("FB_PAGE_ID", page_id), ("IG_USER_ID", ig_id)):
        secret(name, value)
    print(f"\nDone: {pick['name']} and its Instagram are connected. Answers show up under Replies on the Messages page,")
    print("and your phone gets a notification for each one.")
    if input("\nAlso answer instantly from the page (instead of within 10 minutes)? Copies 3 lines for Render. y/n: ").strip().lower() == "y":
        lines = f"META_PAGE_TOKEN={token}\nFB_PAGE_ID={page_id}\nIG_USER_ID={ig_id}\n"
        subprocess.run(["clip"], input=lines, text=True, check=False) if sys.platform == "win32" else None
        print("Copied. In Render: reelkix-audit > Environment > Add from .env > paste > Save changes. Then copy something "
              "else, so the token doesn't stay on the clipboard.")
    subprocess.run(["gh", "workflow", "run", "igbot.yml", "--repo", REPO], capture_output=True)


if __name__ == "__main__":
    main()
