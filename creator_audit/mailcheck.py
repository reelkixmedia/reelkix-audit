"""Free check before a cold email: can the address's domain receive mail at all? (2026-12-15, Nikko: "Yes, add it")

On 12-15, 4 of 40 first emails bounced, and more than 3% bounces in a week keeps the daily sends from growing. This
asks public DNS (Google, then Cloudflare) about the domain only: the address itself is never sent anywhere. It can't
tell whether a mailbox exists at a working domain (a closed Gmail still bounces).

  ok       mail servers are published and at least one of them exists
  no_mx    no mail server published, but the domain has a web address (allowed by the mail rules, rarely works)
  dead     the domain doesn't exist, says it takes no mail, or its mail servers don't exist
  unknown  DNS didn't answer: never treated as dead
"""
from __future__ import annotations

import requests

from . import config

RESOLVERS = ("https://dns.google/resolve", "https://cloudflare-dns.com/dns-query")
WEBMAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com", "icloud.com", "msn.com", "live.com",
           "comcast.net", "att.net", "bellsouth.net", "sbcglobal.net", "verizon.net", "me.com", "mac.com", "ymail.com"}
REASON = "email domain can't receive mail (checked before sending)"  # no "bounce" in it: nothing was sent
_cache: dict[str, str] = {}
_google: dict[str, bool] = {}


def _ask(resolver: str, name: str, rtype: str) -> tuple[int, list[str]] | None:
    """(DNS status, answers of that type), or None when the resolver didn't answer."""
    try:
        r = requests.get(resolver, params={"name": name, "type": rtype}, timeout=6,
                         headers={"Accept": "application/dns-json"})
        j = r.json() if r.status_code == 200 else None
        code = {"MX": 15, "A": 1, "AAAA": 28}[rtype]
        return (int(j["Status"]), [str(a.get("data", "")) for a in j.get("Answer") or [] if a.get("type") == code]) \
            if j else None
    except Exception:  # noqa: BLE001  (network, odd answer)
        return None


def _look(resolver: str, domain: str) -> str:
    mx = _ask(resolver, domain, "MX")
    if mx is None or mx[0] not in (0, 3):  # 0 = answered, 3 = no such domain, others = DNS trouble
        return "unknown"
    if mx[0] == 3:
        return "dead"

    def exists(host: str) -> bool | None:
        got = [_ask(resolver, host, t) for t in ("A", "AAAA")]
        if any(g and g[1] for g in got):
            return True
        return None if any(g is None or g[0] not in (0, 3) for g in got) else False
    if mx[1]:
        hosts = [h for h in (a.split()[-1].rstrip(".") for a in mx[1] if a.split()) if h]
        if not hosts:  # "0 ." = the domain says it takes no mail
            return "dead"
        found = [exists(h) for h in hosts[:4]]
        return "ok" if True in found else "unknown" if None in found or len(hosts) > 4 else "dead"
    web = exists(domain)
    return "no_mx" if web else "unknown" if web is None else "dead"


def status(email: str | None) -> str:
    domain = (email or "").strip().lower().rpartition("@")[2].rstrip(".")
    if not domain:
        return "dead"
    if domain in WEBMAIL:
        return "ok"
    try:
        domain = domain.encode("idna").decode()
    except UnicodeError:
        return "unknown"
    if domain not in _cache:
        got = _look(RESOLVERS[0], domain)
        if got != "ok":  # a second opinion before anyone is dropped: they must agree
            second = _look(RESOLVERS[1], domain)
            got = got if got == second else "ok" if second == "ok" else "unknown"
        if got == "unknown":
            return got
        _cache[domain] = got
    return _cache[domain]


def google(email: str | None) -> bool:
    """Is this inbox run by Google: Gmail, or a company address whose mail servers are Google's? Not known = no."""
    domain = (email or "").strip().lower().rpartition("@")[2].rstrip(".")
    if domain in ("gmail.com", "googlemail.com"):
        return True
    if not domain or domain in WEBMAIL or not config.EMAIL_DOMAIN_CHECK:
        return False
    if domain not in _google:
        try:
            name = domain.encode("idna").decode()
        except UnicodeError:
            return False
        got = next((m for m in (_ask(r, name, "MX") for r in RESOLVERS) if m is not None and m[0] in (0, 3)), None)
        if got is None:
            return False
        hosts = [a.split()[-1].rstrip(".").lower() for a in got[1] if a.split()]
        _google[domain] = any(h.endswith((".google.com", ".googlemail.com")) for h in hosts)
    return _google[domain]


def dead(email: str | None) -> bool:
    """True only when both resolvers agree no mail can arrive there. Off without a real mailbox to send from."""
    return bool(config.EMAIL_DOMAIN_CHECK and (config.SMTP_HOST or config.ZOHO_APP_PASSWORD)
                and status(email) == "dead")
