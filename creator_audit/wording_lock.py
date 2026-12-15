"""The wording of everything that goes out is fact-checked before it may be used (Nikko, 2026-12-15: "sender check should
be on anything going out the system entirely").

wording_approved.json next to this file holds, per lane (one kind of email, page or message):
  sources   which functions / constants in this package hold its wording
  mode      what an unchecked sentence does. "hold" = the program stops sending and the version can't be pushed;
            "push" = it can't be pushed, but mail to people who paid us is never stopped; "report" = only reported
  approved  {fingerprint: text} of every sentence that two different reviewers passed
A changed sentence has a new fingerprint, so the lane waits until that sentence has been checked. Nothing is lost: the
emails stay queued. The list is written by the PC's tool (reelkix_cast_expansion_v13/factgate/wording/wording_v1.py), never
by hand. Missing or broken list = hold.

  python wording_lock.py            (in this folder) lists what is not approved; exit code 1 if a "hold" lane has any
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, "wording_approved.json")
_cache: dict = {}


def _clean(t: str) -> str:
    t = re.sub(r"<(style|script)\b.*?</\1>", " ", t, flags=re.S | re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", t)).strip()


def is_wording(t: str) -> bool:
    """Two or more plain words in a row: a sentence or a label, not a key, a path, a query or a style."""
    if re.match(r"\s*(SELECT|UPDATE|INSERT|DELETE|CREATE|ALTER)\b", t) or re.search(r"[{;]\s*[\w-]+\s*:\s*[^;{}]+;", t):
        return False
    return bool(re.search(r"[A-Za-z][A-Za-z'’]+[ ,]+(?:\{\}[ ,]*)?[A-Za-z'’]{2,}", t))


def _flat(node) -> str | None:
    """A string or f-string as one text, every variable shown as {}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _flat(node.left), _flat(node.right)
        return None if a is None and b is None else (a if a is not None else "{}") + (b if b is not None else "{}")
    return None


def _walk(node, out: list) -> None:
    t = _flat(node)
    if t is not None:
        if is_wording(_clean(t)):
            out.append(_clean(t))
        inner = [node]                                  # choices inside an f-string: f"{'one' if x else 'two'}"
        while inner:
            n = inner.pop()
            if isinstance(n, ast.JoinedStr):
                inner += [v.value for v in n.values if isinstance(v, ast.FormattedValue)]
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) and n is not node:
                inner += [n.left, n.right]
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
                inner += [x for x in (n.left, n.right) if not isinstance(x, ast.Constant)]
            elif n is not node and not isinstance(n, ast.Constant):
                _walk_children(n, out)
        return
    _walk_children(node, out)


def _walk_children(node, out: list) -> None:
    body = getattr(node, "body", None)
    doc = body[0].value if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Module)) and body and \
        isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) else None
    for c in ast.iter_child_nodes(node):
        if doc is not None and isinstance(c, ast.Expr) and c.value is doc:
            continue
        _walk(c, out)


def texts(path: str, names) -> list[str]:
    """Every sentence in the named functions / constants of a file ("*" = the whole file). JSON files: every string."""
    with open(path, encoding="utf-8-sig") as fh:
        src = fh.read()
    out: list = []
    if path.endswith(".json"):
        def js(o):
            if isinstance(o, str):
                out.extend([_clean(o)] if is_wording(_clean(o)) else [])
            elif isinstance(o, dict):
                [js(v) for v in o.values()]
            elif isinstance(o, list):
                [js(v) for v in o]
        js(json.loads(src))
    elif path.endswith((".html", ".txt", ".md")):
        out += [_clean(x) for x in re.split(r"\n\s*\n|</(?:p|li|h\d|td|div)>", re.sub(r"\{[%#].*?[%#]\}", " ", re.sub(r"\{\{.*?\}\}", "{}", src)))]
        out = [x for x in out if is_wording(x)]
    else:
        found = set()
        for n in ast.parse(src).body:
            ids = [n.name] if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) else \
                [t.id for t in getattr(n, "targets", [getattr(n, "target", None)]) if isinstance(t, ast.Name)]
            if names == "*" or set(ids) & set(names):
                found |= set(ids)
                _walk(n, out)
            elif isinstance(getattr(n, "value", None), ast.Dict):      # "NAME.key" = one entry of a dict
                for k, v in zip(n.value.keys, n.value.values):
                    full = f"{ids[0]}.{getattr(k, 'value', '')}" if ids else ""
                    if full in names:
                        found.add(full)
                        _walk(v, out)
        missing = [] if names == "*" else sorted(set(names) - found)
        out += [f"MISSING FROM THE CODE: {m} in {os.path.basename(path)}" for m in missing]   # renamed = check again
    return list(dict.fromkeys(out))


def key(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()[:20]


def load() -> dict:
    with open(LIST, encoding="utf-8") as fh:
        return json.load(fh)


def unchecked(lane: str, data: dict | None = None) -> list[str]:
    """The sentences of a lane that nobody has checked. An unknown lane counts as unchecked."""
    if data is None and lane in _cache:
        return _cache[lane]
    try:
        d = (data or load())["lanes"][lane]
        got = [t for f, names in d["sources"].items() for t in texts(os.path.join(HERE, *f.split("/")), names)]
        bad = [t for t in got if key(t) not in d["approved"]]
    except Exception as exc:  # noqa: BLE001  - fail closed
        bad = [f"the list of checked wording could not be read for '{lane}' ({exc.__class__.__name__})"]
    if data is None:
        _cache[lane] = bad
    return bad


def hold(lane: str) -> str:
    """Why this lane has to wait, or "" when everything it says has been checked."""
    bad = unchecked(lane)
    if not bad:
        return ""
    try:
        if load()["lanes"][lane]["mode"] in ("report", "push"):
            return ""
    except Exception:  # noqa: BLE001
        pass
    return f"{len(bad)} sentence{'s' if len(bad) != 1 else ''} not fact-checked yet ({lane}): {bad[0][:120]}"


def main() -> int:
    d, stop = load(), 0
    for lane, L in d["lanes"].items():
        bad = unchecked(lane, d)
        stop += bool(bad) and L["mode"] != "report"
        print(f"{lane:12s} {L['mode']:7s} {len(bad)} not checked")
        for t in bad[:40]:
            print("    -", t[:200])
    return 1 if stop else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
