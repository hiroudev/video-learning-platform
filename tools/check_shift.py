"""Find layout shifts on the running site, in both learner designs.

Windows shows classic scrollbars, so this forces 15px scrollbars and then checks:
  * the page width (clientWidth) is the same on every page, short or long;
  * the header (brand, menu, search, language, learner) keeps its x and width on every page;
  * the filter chips, the search filters and the watch-page tabs stay put when you pick one;
  * the layout-shift score while each page loads (CLS) stays under 0.02.

    VLP_ADMIN_PASSWORD=... uv run --with playwright python tools/check_shift.py [http://localhost:8000]

Prints only problems; a summary goes to stderr.
"""
import os
import sys

from playwright.sync_api import sync_playwright

B = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
PW = os.environ.get("VLP_ADMIN_PASSWORD", "")
SCROLLBAR = "::-webkit-scrollbar { width: 15px; height: 15px; } ::-webkit-scrollbar-thumb { background: #bbb; }"
INIT = """
window.__cls = 0; window.__shifts = [];
new PerformanceObserver(l => { for (const e of l.getEntries()) { if (e.hadRecentInput) continue; window.__cls += e.value;
  window.__shifts.push({v: +e.value.toFixed(4), src: (e.sources || []).map(s => s.node ? (s.node.nodeName + '.' + (s.node.className || '')).slice(0, 50) : '?')}); } })
  .observe({type: 'layout-shift', buffered: true});
document.addEventListener('DOMContentLoaded', () => { const s = document.createElement('style'); s.textContent = %r; document.head.appendChild(s); });
""" % SCROLLBAR
BOX = """sels => { const out = {}; for (const s of sels) { const e = document.querySelector(s); if (!e) continue;
  const r = e.getBoundingClientRect(); if (r.width) out[s] = [Math.round(r.left), Math.round(r.width)]; } return out; }"""
HEADER = [".brand", ".nav a:nth-child(1)", ".nav a:nth-child(2)", ".search", ".lang-switch", ".learner-chip"]
ALL = """sel => [...document.querySelectorAll(sel)].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top + scrollY), Math.round(r.width)]; })"""


def pages(pg):
    pg.goto(B + "/admin/")
    vids = list(dict.fromkeys(pg.eval_on_selector_all("a[href^='/admin/videos/']", "a => a.map(x => x.getAttribute('href'))")))
    pg.goto(B + "/admin/series")
    sers = list(dict.fromkeys(h for h in pg.eval_on_selector_all("a[href^='/admin/series/']", "a => a.map(x => x.getAttribute('href'))") if h.count("/") == 3))
    out = ["/", "/?kind=series", "/?kind=single", "/my", "/search?q=の", "/search?q=の&kind=series", "/search?q=の&kind=single",
           "/search?q=zzzzzz", "/learner", "/welcome"]
    out += [h.replace("/admin/series/", "/series/") for h in sers]
    out += [h.replace("/admin/videos/", "/watch/") + "?preview=1" for h in vids]
    return out


problems = []
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", ignore_default_args=["--hide-scrollbars"])
    for design in ("classic", "wide"):
        for w in (1280, 1920):
            ctx = b.new_context(viewport={"width": w, "height": 800})
            ctx.add_init_script(INIT)
            pg = ctx.new_page()
            pg.goto(B + "/?design=" + design)
            pg.goto(B + "/learner"); pg.fill("#lid", "A12345"); pg.fill("#dn", "山田 太郎"); pg.click("button[type=submit]")
            pg.goto(B + "/admin/login"); pg.fill("#pw", PW); pg.fill("#ed", "テスト"); pg.press("#ed", "Enter"); pg.wait_for_load_state()
            paths = pages(pg)
            first = None
            for path in paths:
                pg.goto(B + path); pg.wait_for_load_state("networkidle"); pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(300)
                cw = pg.evaluate("document.documentElement.clientWidth")
                head = pg.evaluate(BOX, HEADER)
                cls, shifts = pg.evaluate("[window.__cls, window.__shifts]")
                if first is None:
                    first = (path, cw, head)
                where = f"{design} {w} {path}"
                if cw != first[1]:
                    problems.append(f"{where}: page width {cw} differs from {first[1]} on {first[0]}")
                for k, v in head.items():
                    if k in first[2] and first[2][k] != v:
                        problems.append(f"{where}: header {k} at {v}, was {first[2][k]} on {first[0]}")
                if cls > 0.02:
                    problems.append(f"{where}: load CLS {cls:.3f} {shifts[:3]}")
                # chips and filters on the same page must not move when another one is picked
                for sel in (".chips .chip", ".w-filter a"):
                    links = pg.eval_on_selector_all(sel, "a => a.map(x => x.getAttribute('href'))")
                    if not links or path not in ("/", "/search?q=の"):
                        continue
                    base = pg.evaluate(ALL, sel)
                    for h in links:
                        pg.goto(B + h); pg.wait_for_load_state("networkidle"); pg.evaluate("document.fonts.ready")
                        now = pg.evaluate(ALL, sel)
                        if now != base:
                            problems.append(f"{design} {w} {h}: {sel} moved {base} -> {now}")
                    pg.goto(B + path)
                # watch-page tabs: switching tabs must not move the tab row or the header
                if path.startswith("/watch/"):
                    tabs = pg.query_selector_all(".tabs button")
                    base = pg.evaluate(ALL, ".tabs button")
                    for t in tabs:
                        if not t.is_visible():
                            continue
                        t.click(); pg.wait_for_timeout(100)
                        now = pg.evaluate(ALL, ".tabs button")
                        if now != base:
                            problems.append(f"{where}: tab row moved after '{t.inner_text()}' {base} -> {now}")
            ctx.close()
    b.close()
for line in dict.fromkeys(problems):
    print(line)
print(f"checked {len(paths)} pages x 2 widths x 2 designs", file=sys.stderr)
