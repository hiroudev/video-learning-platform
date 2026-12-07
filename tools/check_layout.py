"""Find unnatural line breaks on the running site, in both UI languages and at several PC widths.

Reports labels/buttons/badges that wrap, icons pushed away from their text, and a last line
holding only one or two characters.

    VLP_ADMIN_PASSWORD=... uv run --with playwright python tools/check_layout.py [http://localhost:8000]

Uses the system Chrome (channel="chrome"). Prints nothing when every page is clean.
"""
import os
import sys

from playwright.sync_api import sync_playwright

B = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
env = {"VLP_ADMIN_PASSWORD": os.environ.get("VLP_ADMIN_PASSWORD", "")}
JS = r"""
() => {
  const atomic = '.btn,.badge,.chip,.learner-chip,label,th,.state,.kind-badge,.reaction,nav a,.tabs button,.save-state,.ts,.d,.now,.count,.duration,.admin-bar a,.brand,.dir,.ctl,.no,.breadcrumb a,.anon-note a,.lang-switch a';
  const out = [];
  const textNodes = (el) => { const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); const a = []; let n; while ((n = w.nextNode())) if (n.textContent.trim() && !n.parentElement.closest('option,select')) a.push(n); return a; };
  const nodeLines = (n) => { const r = document.createRange(); r.selectNodeContents(n); const tops = []; [...r.getClientRects()].filter(x => x.width > 1).forEach(x => { if (!tops.some(t => Math.abs(t - x.top) < 4)) tops.push(x.top); }); return tops.length; };
  const vis = (el) => { const s = getComputedStyle(el); const b = el.getBoundingClientRect(); return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0; };
  document.querySelectorAll(atomic).forEach(el => {
    if (!vis(el) || el.closest('.transcript,.prompt-box')) return;
    const txt = el.innerText.trim(); if (!txt || txt.length > 40) return;
    const nodes = textNodes(el);
    if (nodes.some(n => nodeLines(n) > 1)) out.push({kind: 'wrap', sel: el.tagName.toLowerCase() + '.' + [...el.classList].join('.'), text: txt.replace(/\s+/g, ' ')});
    // pieces of one label on different lines (icon or text pushed down)
    const parts = [...el.querySelectorAll(':scope > svg.icon')].map(x => x.getBoundingClientRect());
    nodes.forEach(n => { const r = document.createRange(); r.selectNodeContents(n); const b = r.getClientRects()[0]; if (b) parts.push(b); });
    if (getComputedStyle(el).display.includes('flex') && getComputedStyle(el).flexDirection.startsWith('column')) return;
    if (parts.length > 1) { const mids = parts.map(b => (b.top + b.bottom) / 2); if (Math.max(...mids) - Math.min(...mids) > 14) out.push({kind: 'split', sel: el.tagName.toLowerCase() + '.' + [...el.classList].join('.'), text: txt.replace(/\s+/g, ' ')}); }
  });
  // orphans: block text whose last line holds 1-2 characters
  document.querySelectorAll('h1,h2,h3,p,.card-title,.t,span,a,div,li,td').forEach(el => {
    if (!vis(el) || el.children.length > 3) return;
    const tn = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()); if (!tn.length) return;
    const node = tn[tn.length - 1]; const text = node.textContent.trimEnd(); if (text.length < 6) return;
    const r = document.createRange(); r.setStart(node, 0); r.setEnd(node, text.length);
    const rects = [...r.getClientRects()].filter(x => x.width > 1); if (rects.length < 2) return;
    const last = rects[rects.length - 1]; const top = Math.round(last.top);
    // count characters on the last line
    let k = 0; for (let i = text.length - 1; i >= 0; i--) { const rr = document.createRange(); rr.setStart(node, i); rr.setEnd(node, i + 1); const b = rr.getClientRects()[0]; if (!b || Math.round(b.top) !== top) break; k++; }
    if (k <= 2) out.push({kind: 'orphan', sel: el.tagName.toLowerCase() + '.' + [...el.classList].join('.'), text: text.slice(-30)});
  });
  return out;
}
"""
# DESIGN=wide checks the wide learner design; "default" uses the site setting
DESIGN = os.environ.get("DESIGN", "default")
FIXED = ["/", "/welcome", "/my", "/search?q=a", "/learner", "/admin/", "/admin/series", "/admin/ingest", "/admin/login",
         "/admin/voices?status=all", "/admin/issues", "/admin/thanks", "/admin/reco", "/admin/site"]


def content_pages(pg):
    """Every series and video page that the admin list links to."""
    pg.goto(B + "/admin/")
    vids = pg.eval_on_selector_all("a[href^='/admin/videos/']", "a => a.map(x => x.getAttribute('href'))")
    pg.goto(B + "/admin/series")
    sers = pg.eval_on_selector_all("a[href^='/admin/series/']", "a => a.map(x => x.getAttribute('href'))")
    out = []
    for h in dict.fromkeys(vids):
        out += [h, h.replace("/admin/videos/", "/watch/") + "?preview=1"]
    pg.goto(B + "/admin/issues")
    out += list(dict.fromkeys(pg.eval_on_selector_all(
        "a[href^='/admin/issues/']", "a => a.map(x => x.getAttribute('href')).filter(h => !h.endsWith('.md'))")))[:3]
    for h in dict.fromkeys(sers):
        if h.count("/") == 3:
            out += [h, h.replace("/admin/series/", "/series/")]
    return out
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    seen = {}
    for w in (1024, 1280, 1440, 1920):
        for lang in ("ja", "zh-CN"):
            ctx = b.new_context(viewport={"width": w, "height": 900}); pg = ctx.new_page()
            pg.goto(B + "/?design=" + DESIGN)
            pg.goto(B + "/learner"); pg.fill("#lid", "A12345"); pg.fill("#dn", "山田 太郎"); pg.click("button[type=submit]")
            pg.goto(B + f"/lang/{lang}?next=/") if lang != "ja" else None
            pg.goto(B + "/admin/login"); pg.fill("#pw", env["VLP_ADMIN_PASSWORD"]); pg.fill("#ed", "テスト"); pg.press("#ed", "Enter"); pg.wait_for_load_state()
            paths = FIXED + content_pages(pg)
            for path in paths:
                pg.goto(B + path)
                for f in pg.evaluate(JS):
                    key = (path, f["kind"], f["sel"], f["text"])
                    seen.setdefault(key, []).append(f"{w}/{lang}")
            ctx.close()
    for (path, kind, sel, text), where in sorted(seen.items()):
        print(f"{path:28} {kind:6} {sel[:40]:40} {text[:40]!r:44} {','.join(where)}")
    print(f"checked {len(paths)} pages x 4 widths x 2 languages (design: {DESIGN})", file=sys.stderr)
    b.close()
