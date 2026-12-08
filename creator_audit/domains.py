"""Customer domains on Cloudflare (2026-12-08), all automatic and free to run.

reelkix.com is the Cloudflare Pages project CF_PAGES_PROJECT. A customer's domain is added to that project as a
custom domain, and functions/_middleware.js on reelkix.com serves that customer's site for their host.

- connect(domain): add www (and the bare domain when its zone is in our account, with the DNS records) to the
  Pages project. Domains they already own: they point www at CUSTOM_DOMAIN_TARGET with one CNAME.
- buy(domain): the "new .com bought and connected for you" add-on. Registrar API (beta, April 2026):
  domain-check, then register only if it's a standard domain that costs <= DOMAIN_MAX_COST_CENTS, then connect.
  Runs only after the customer paid for the add-on.

Without CLOUDFLARE_API_TOKEN + CLOUDFLARE_ACCOUNT_ID nothing is called: the caller alerts the admin instead.
"""
from __future__ import annotations

import re

import requests

from . import config

API = "https://api.cloudflare.com/client/v4"
NAME_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")


class DomainError(Exception):
    pass


def enabled() -> bool:
    return bool(config.CLOUDFLARE_API_TOKEN and config.CLOUDFLARE_ACCOUNT_ID)


def clean(d: str | None) -> str:
    d = (d or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
    return d.removeprefix("www.")


def valid(d: str) -> bool:
    return bool(NAME_RE.fullmatch(d or "")) and len(d) <= 253


def suggest(name: str) -> str:
    """yourbusinessname.com from the business name, as a starting point the buyer can change."""
    base = re.sub(r"[^a-z0-9]+", "", (name or "").lower().replace("&", "and"))[:40]
    return f"{base}.com" if base else ""


def _call(method: str, path: str, **kw) -> tuple[object, int]:
    r = requests.request(method, API + path, timeout=40,
                         headers={"Authorization": f"Bearer {config.CLOUDFLARE_API_TOKEN}"}, **kw)
    try:
        data = r.json()
    except ValueError as e:
        raise DomainError(f"Cloudflare answered HTTP {r.status_code}") from e
    if not data.get("success"):
        errs = "; ".join(str(e.get("message", "")) for e in data.get("errors") or [])
        raise DomainError(errs or f"HTTP {r.status_code}")
    return data.get("result"), r.status_code


def _acct() -> str:
    return f"/accounts/{config.CLOUDFLARE_ACCOUNT_ID}"


def check(domain: str) -> dict:
    """{"ok": True, "cost_cents": n} or {"ok": False, "reason": plain English}."""
    res, _ = _call("POST", f"{_acct()}/registrar/domain-check", json={"domains": [domain]})
    d = ((res or {}).get("domains") or [{}])[0]
    if not d.get("registrable"):
        why = d.get("reason") or "not available"
        return {"ok": False, "reason": {"domain_unavailable": "already taken",
                                        "extension_not_supported_via_api": "that ending isn't available, try .com",
                                        "extension_not_supported": "that ending isn't available, try .com"}.get(why, why)}
    if (d.get("tier") or "standard") != "standard":
        return {"ok": False, "reason": "it's a premium name, try another"}
    cost = round(float((d.get("pricing") or {}).get("registration_cost") or 0) * 100)
    if cost <= 0 or cost > config.DOMAIN_MAX_COST_CENTS:
        return {"ok": False, "reason": "that one costs more than a normal .com, try another"}
    return {"ok": True, "cost_cents": cost}


def register(domain: str) -> str:
    """Start the registration (billed to the Cloudflare account). Returns 'succeeded' or 'in_progress'."""
    res, _ = _call("POST", f"{_acct()}/registrar/registrations",
                   json={"domain_name": domain, "auto_renew": config.DOMAIN_AUTO_RENEW})
    state = (res or {}).get("state") or "in_progress"
    if state not in ("succeeded", "in_progress"):
        raise DomainError(f"registration {state}")
    return state


def registration_state(domain: str) -> str:
    res, _ = _call("GET", f"{_acct()}/registrar/registrations/{domain}/registration-status")
    return (res or {}).get("state") or "in_progress"


def _zone_id(domain: str) -> str | None:
    res, _ = _call("GET", "/zones", params={"name": domain, "account.id": config.CLOUDFLARE_ACCOUNT_ID})
    return res[0]["id"] if res else None


def ensure_zone(domain: str) -> None:
    """A domain we registered at Cloudflare uses Cloudflare DNS; make sure its zone exists in our account."""
    if not _zone_id(domain):
        _call("POST", "/zones", json={"name": domain, "account": {"id": config.CLOUDFLARE_ACCOUNT_ID}, "type": "full"})


def connect(domain: str) -> str:
    """Point the domain at the Pages project. Returns 'connected' (our zone, DNS set) or 'waiting_dns'
    (their registrar: they add the www CNAME themselves)."""
    zone = _zone_id(domain)
    names = [domain, f"www.{domain}"] if zone else [f"www.{domain}"]
    if zone:
        for name in names:
            have, _ = _call("GET", f"/zones/{zone}/dns_records", params={"name": name})
            if not have:
                _call("POST", f"/zones/{zone}/dns_records", json={"type": "CNAME", "name": name, "ttl": 1,
                                                                  "content": config.CUSTOM_DOMAIN_TARGET, "proxied": True})
    for name in names:
        try:
            _call("POST", f"{_acct()}/pages/projects/{config.CF_PAGES_PROJECT}/domains", json={"name": name})
        except DomainError as e:
            if "already" not in str(e).lower():
                raise
    return "connected" if zone else "waiting_dns"


def buy(domain: str) -> str:
    """Check, register, connect. Returns the site's domain_status: connected | registering."""
    got = check(domain)
    if not got["ok"]:
        raise DomainError(got["reason"])
    if register(domain) != "succeeded":
        return "registering"
    ensure_zone(domain)
    return connect(domain)


def finish_pending() -> dict:
    """Scheduler task: registrations that were still running when the buyer submitted the form."""
    from . import db, emailer
    if not enabled():
        return {"skipped": "not configured"}
    out = {"connected": 0, "waiting": 0, "failed": 0}
    for s in db.q("SELECT * FROM sites WHERE domain_status='registering' AND domain IS NOT NULL"):
        try:
            state = registration_state(s["domain"])
            if state == "in_progress":
                out["waiting"] += 1
                continue
            if state != "succeeded":
                raise DomainError(f"registration {state}")
            ensure_zone(s["domain"])
            db.update("sites", s["id"], {"domain_status": connect(s["domain"]), "live_at": db.iso()})
            out["connected"] += 1
        except Exception as e:  # noqa: BLE001
            db.update("sites", s["id"], {"domain_status": f"failed: {str(e)[:150]}"})
            sales = config.admin_link("/admin/local#sales")
            emailer.alert(f"Domain needs you: {s['domain']}", f"Site {s['slug']}: {e}\nFix it in Cloudflare, then "
                          f"Approve or Deny it in Sales: {sales}", push=f"Domain needs you: {s['domain']}",
                          click=sales, priority="high", tags="warning", actions=[("Open sales", sales)])
            out["failed"] += 1
    return out
