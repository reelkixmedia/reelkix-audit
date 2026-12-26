"""Accessibility check: tests/test_accessibility.py runs it on every design we sell, sitepub.check_access on every
finished customer site.

What it does on a page, at computer and phone size:
  axe       axe-core's WCAG 2.0/2.1/2.2 A and AA rules (the same engine most checkers and complaint letters use)
  contrast  every line of text against the real pixels behind it, so words over photos are measured too (axe can't)
  reflow    nothing sticks out sideways on a 320 px screen, also with the wider text spacing WCAG asks for
  keyboard  Tab reaches every link, button and field, the focus is visible, and no fixed bar covers it
  motion    nothing moves on its own for more than 5 seconds
Automatic checks find only part of what can be wrong: a person still has to look (what a photo shows, wording, a real
screen reader). So a pass here never means "guaranteed compliant"."""
from __future__ import annotations

import io
from pathlib import Path

AXE = (Path(__file__).parent / "vendor" / "axe-core-4.14.1.min.js").read_text(encoding="utf-8")
RULES = "WCAG 2.2 A and AA, automatic checks (axe-core 4.14.1, contrast, reflow, keyboard, motion)"
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]
DESK, PHONE = {"width": 1366, "height": 800}, {"width": 390, "height": 844}

_TEXTS = """() => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), r = document.createRange();
  for (let n; n = w.nextNode();) { const t = n.textContent.trim(), e = n.parentElement; if (!t || !e || /^(SCRIPT|STYLE|NOSCRIPT|OPTION)$/.test(e.tagName)) continue;
    if (e.closest('[aria-hidden=true]') || e.disabled || !e.checkVisibility({contentVisibilityAuto: true})) continue; const c = getComputedStyle(e); if (c.visibility !== 'visible') continue;
    let op = 1, fixed = false; for (let p = e; p; p = p.parentElement) { const s = getComputedStyle(p); op *= +s.opacity; if (s.position === 'fixed') fixed = true; }
    const m = c.color.match(/[\\d.]+/g); let col = m && m.map(Number); if (!col) continue; if (/^color\\(/.test(c.color)) col = [col[0]*255, col[1]*255, col[2]*255, col[3] ?? 1];
    r.selectNodeContents(n); for (const b of r.getClientRects()) if (b.width > 2 && b.height > 2)
      out.push({t: t.slice(0, 50), x: b.left + scrollX, y: b.top + scrollY, w: b.width, h: b.height, c: [col[0], col[1], col[2], (col[3] ?? 1) * op], px: parseFloat(c.fontSize), wt: +c.fontWeight, fixed}); }
  return out }"""


def _lum(c):
    v = [(x / 255) / 12.92 if x / 255 <= 0.03928 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in c[:3]]
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]


def _ratio(a, b):
    a, b = sorted((_lum(a), _lum(b)), reverse=True)
    return (a + .05) / (b + .05)


def contrast(pg) -> list[str]:
    from PIL import Image
    pg.evaluate("scrollTo(0,0)")
    st = pg.add_style_tag(content="*,*::placeholder{color:transparent!important;-webkit-text-fill-color:transparent!important;-webkit-text-stroke-color:transparent!important;text-decoration-color:transparent!important}"
                                  "[data-fixed-off]{visibility:hidden!important}")
    pg.evaluate("document.querySelectorAll('*').forEach(e=>{if(getComputedStyle(e).position==='fixed')e.setAttribute('data-fixed-off','')})")
    pg.wait_for_timeout(120)
    im = Image.open(io.BytesIO(pg.screenshot(full_page=True, type="png"))).convert("RGB")
    st.evaluate("e=>e.remove()")
    pg.evaluate("document.querySelectorAll('[data-fixed-off]').forEach(e=>e.removeAttribute('data-fixed-off'))")
    texts = [t for t in pg.evaluate(_TEXTS) if not t["fixed"]]  # after the picture: taking it can load a late font and move the lines
    bad = {}
    for t in texts:
        x0, y0, x1, y1 = max(0, int(t["x"])), max(0, int(t["y"])), min(im.width, int(t["x"] + t["w"])), min(im.height, int(t["y"] + t["h"]))
        if x1 - x0 < 2 or y1 - y0 < 2 or t["c"][3] == 0:
            continue
        box = im.crop((x0, y0, x1, y1))
        box = box.resize((min(box.width, 60), min(box.height, 12)))  # averages tiny grain, keeps light and dark patches
        worst = 99.0
        for n, bg in box.getcolors(100000):
            fg = [t["c"][i] * t["c"][3] + bg[i] * (1 - t["c"][3]) for i in range(3)]
            worst = min(worst, _ratio(fg, bg))
        need = 3.0 if t["px"] >= 24 or (t["px"] >= 18.66 and t["wt"] >= 700) else 4.5
        if worst < need - .02:
            k = f"contrast {worst:.2f} (needs {need}) \"{t['t']}\""
            bad[t["t"]] = min(bad.get(t["t"], k), k)
    return list(bad.values())


def axe(pg) -> list[str]:
    pg.evaluate(AXE)
    res = pg.evaluate("t=>axe.run(document,{runOnly:{type:'tag',values:t},resultTypes:['violations']})", TAGS)
    return [f"axe {v['id']} ({v['impact']}): {v['help']} | {n['html'][:110]}" for v in res["violations"] for n in v["nodes"][:3]]


def reflow(pg) -> list[str]:
    out = []
    keep = pg.viewport_size
    pg.set_viewport_size({"width": 320, "height": 700})
    pg.wait_for_timeout(150)
    for name, css in (("320 px", ""), ("wider text spacing", "*{line-height:1.5!important;letter-spacing:.12em!important;word-spacing:.16em!important}p{margin-bottom:2em!important}")):
        st = pg.add_style_tag(content=css or "x{}")
        pg.wait_for_timeout(120)
        wide = pg.evaluate("""() => { const W = document.documentElement.clientWidth, o = []; if (document.documentElement.scrollWidth > W + 1) o.push('page scrolls sideways: ' + document.documentElement.scrollWidth);
          const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), r = document.createRange();
          for (let n; n = w.nextNode();) { const e = n.parentElement; if (!n.textContent.trim() || e.closest('[aria-hidden=true],script,style')) continue; r.selectNodeContents(n); const b = r.getBoundingClientRect();
            if (!b.width || getComputedStyle(e).visibility !== 'visible' || b.right < 0) continue; let sc = false; for (let p = e; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX)) sc = true;
            if (!sc && b.right > W + 1) o.push('cut off: ' + n.textContent.trim().slice(0, 50));
            else if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === 'hidden') o.push('shortened: ' + n.textContent.trim().slice(0, 50)); }
          return o }""")
        out += [f"reflow {name}: {x}" for x in wide]
        st.evaluate("e=>e.remove()")
    pg.set_viewport_size(keep)
    return out


def keyboard(pg) -> list[str]:
    pg.evaluate("scrollTo(0,0);document.activeElement&&document.activeElement.blur()")
    want = pg.evaluate("""() => { let i = 0; document.querySelectorAll('a[href],button,input,textarea,select,summary,[tabindex]').forEach(e => { const b = e.getBoundingClientRect(), s = getComputedStyle(e);
        if (e.disabled || e.tabIndex < 0 || !b.width || s.visibility !== 'visible' || s.display === 'none' || !e.checkVisibility()) return;
        if (e.type === 'radio' && e.name && [...document.getElementsByName(e.name)].some(x => x !== e && x.form === e.form && (x.checked || (!e.checked && x.dataset.kb)))) return;  /* Tab stops once per radio group, the arrow keys do the rest */
        e.dataset.kb = i++; }); return i }""")
    seen, out, last = set(), [], None
    for _ in range(want * 2 + 40):
        pg.keyboard.press("Tab")
        pg.wait_for_timeout(50)
        r = pg.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return null; if (!e.dataset.kb) e.dataset.kb = 'x' + (window.__kb = (window.__kb || 0) + 1); /* a video or scrolling box: two of these must not look like the same one */ const b = e.getBoundingClientRect(), s = getComputedStyle(e);
          const pts = [[.5, .5], [.15, .5], [.85, .5], [.5, .2], [.5, .8]].map(p => [b.left + b.width * p[0], b.top + b.height * p[1]]).filter(p => p[0] >= 0 && p[1] >= 0 && p[0] < innerWidth && p[1] < innerHeight);
          const vis = pts.some(p => { const t = document.elementFromPoint(p[0], p[1]); return t && (e.contains(t) || t.contains(e)) });
          const ring = (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2) || (s.outlineStyle === 'auto')
            || e.tagName === 'IFRAME';  // the focus is inside the embedded page, which shows its own ring
          return {k: e.dataset.kb, n: (e.getAttribute('aria-label') || e.textContent || e.name || e.tagName).trim().slice(0, 40), vis, ring} }""")
        if not r:
            continue
        if r["k"] in seen:
            if r["k"] != last:  # a video or date field takes several Tabs
                break
            continue
        last = r["k"]
        seen.add(last)
        if not r["ring"]:
            out.append(f"keyboard: no focus ring on \"{r['n']}\"")
        if not r["vis"]:
            out.append(f"keyboard: focus hidden behind something: \"{r['n']}\"")
    left = pg.evaluate("s=>[...document.querySelectorAll('[data-kb]')].filter(e=>!s.includes(e.dataset.kb)&&e.checkVisibility()&&e.getBoundingClientRect().width).map(e=>(e.getAttribute('aria-label')||e.textContent).trim().slice(0,40))", list(seen))
    out += [f"keyboard: Tab never reached \"{x}\"" for x in left]  # a window that closes when you tab on is fine
    return out


def motion(pg) -> list[str]:
    a = pg.evaluate("""() => document.getAnimations().filter(a => a.timeline instanceof DocumentTimeline && a.effect).map(a => { const t = a.effect.getComputedTiming();
        return [(a.effect.target && (a.effect.target.className || a.effect.target.tagName)) + '', t.endTime === Infinity ? 1e9 : t.endTime] }).filter(x => x[1] > 5000)""")
    return [f"motion: {n} moves for {'ever' if t > 1e8 else str(round(t / 1000)) + ' s'} with no way to stop it" for n, t in a]


def check(browser, *, html: str | None = None, url: str | None = None, keys: bool = True, before=None) -> list[str]:
    """All problems on one page. before(page) opens something first (the chat window)."""
    out = []
    for name, view in (("computer", DESK), ("phone", PHONE)):
        for reduced in ("no-preference", "reduce"):
            ctx = browser.new_context(viewport=view, reduced_motion=reduced, bypass_csp=True)
            try:
                pg = ctx.new_page()
                if html is not None:
                    pg.set_content(html, wait_until="load")
                else:
                    r = pg.goto(url, wait_until="load", timeout=90_000)
                    if not r or not r.ok:  # never pass an error page off as the customer's site
                        raise RuntimeError(f"page answered {r.status if r else 'nothing'}")
                pg.wait_for_timeout(400)
                if reduced == "no-preference":
                    got = motion(pg)
                else:
                    if before:
                        before(pg)
                    got = axe(pg) + contrast(pg) + (keyboard(pg) if keys else []) + (reflow(pg) if name == "phone" else [])
                out += [f"[{name}] {g}" for g in got]
            finally:
                ctx.close()
    return out
