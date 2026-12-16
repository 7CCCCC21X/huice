"""1.155.7 — the three pages' new skin (the owner: "优化下网页界面 / 美化下"). Looks alone changed; what must still hold:

- Read where it is painted. The top of each page has a wash of the accent behind it, and the review page's tiles a tint of their
  figure's colour. A gradient is no part of background-color, which the earlier contrast checks read — so here the pixels behind each
  piece of text are read off the screen (the text itself hidden) and the text's colour held against them: 4.5:1 or more for small
  text, 3:1 for large (24 px, or 18.66 px bold). Checked: every text that sits on the page's own background in its top 260 px, and
  every text of the review page's tiles; a phone and a desk, both themes.
- No worse than the plain page. The least contrast read on a page's own background is no lower than the same words give on the
  plain background in their plain colours (the wash is a band at the very top; the line under the title stands on it, and is a
  shade darker for it). Below its large figure a tile is the card's own colour: its small lines — in the live mode each strategy's
  own figure, in red or blue — stand where they did.
- Nothing see-through stays on top of the page: the bars that stick keep an opaque background (text over a blurred bar is read
  against whatever scrolls under it), and no style sheet has a backdrop-filter.
- Nothing the pages' content policy would block (img-src 'none': no url() in a style sheet); no :has() on the control page
  (UI-P1-12); the skin's tokens in the light theme and in both dark blocks of each page, the two dark blocks alike.
- The title's mark on the control and review pages (22 px, drawn by gradients alone), the board's live dot as it was (since 1.155.27
  its ring a layer of its own, grown and faded: no box-shadow animated, painted afresh each frame); the titles'
  words; no page wider than its window; the accent the links and buttons had; no line under the words of the board's link pills.
- On the control page nothing's colour is eased in: a switch thrown shows its new colour at once (its checks read the colours the
  moment after a click, and so does its user); a transition there is of a shadow or of a press alone.

Run: python tests/test_skin.py
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
NOW = int(dt.datetime(2026, 9, 28, 10, 5, tzinfo=m.BEIJING).timestamp() * 1000)  # Monday, the SSE session is open
SLUG = "sse-composite-index-up-or-down-on-september-28-2026"
KEY, TOKEN = "secret-key-12345", "s" * 20
PAGES = {"board": m.WEB_PAGE, "journal": m.JOURNAL_PAGE, "control": m.CONTROL_PAGE}
SKIN = ("--wash1:", "--wash2:", "--ring:", "--glow:", "--shadow:", "--shadow2:")
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")


# --- the style sheets as written -------------------------------------------------------------------------------------------------
def tokens(block: str) -> dict:
    return dict(part.split(":", 1) for part in block.split(";") if ":" in part)


for name, page in PAGES.items():
    css = page[page.index("<style>") + 7:page.index("</style>")]
    assert "url(" not in css, (name, "img-src 'none' and no font-src: a url() in the style sheet is never loaded")
    assert "backdrop-filter" not in css, (name, "a bar one sees through is read against whatever scrolls under it")
    light = tokens(re.search(r":root\{([^}]*)\}", css).group(1))
    dark_auto = tokens(re.search(r":root:not\(\[data-theme=light\]\)\{([^}]*)\}", css).group(1))
    dark_set = tokens(re.search(r":root\[data-theme=dark\]\{([^}]*)\}", css).group(1))
    assert dark_auto == dark_set, (name, "the system's dark theme and the chosen one differ", set(dark_auto.items()) ^ set(dark_set.items()))
    for tok in SKIN:
        assert tok[:-1] in light and tok[:-1] in dark_auto, (name, tok)
    assert light["--best"] == "#2a66e0" and dark_auto["--best"] == "#79a7f7", (name, "the accent is the one it was")
    body = re.search(r"\bbody\{([^}]*)\}", css).group(1)
    assert body.count("radial-gradient(") == 2 and "var(--wash1)" in body and "var(--wash2)" in body and body.split("background:")[1].split(";")[0].endswith(",var(--bg)"), (name, body)
assert ":has(" not in m.CONTROL_PAGE and ":has(" not in m.WEB_PAGE
ccss = m.CONTROL_PAGE[m.CONTROL_PAGE.index("<style>"):m.CONTROL_PAGE.index("</style>")]
eased = re.findall(r"transition:([^;}]*)", ccss)
assert len(eased) >= 4 and all(re.fullmatch(r"(box-shadow|transform) [\d.]+s", part) or part == "none!important" for decl in eased for part in decl.split(",")), eased
jcss = m.JOURNAL_PAGE[m.JOURNAL_PAGE.index("<style>"):m.JOURNAL_PAGE.index("</style>")]
# (the review page's one :has() is a rule of its own — an engine without it drops that rule alone and shows the tiles untinted)
assert re.findall(r"[^{}]*:has\([^{}]*\{", jcss) == ["\n.tile:has(>.v.ok){", ".tile:has(>.v.bad){"], re.findall(r"[^{}]*:has\([^{}]*\{", jcss)


# --- a bot whose three pages have something on them ------------------------------------------------------------------------------
class FakeMarket:
    def now_ms(self):
        return NOW


def levels(rows):
    return tuple((D(str(p)), D(str(q))) for p, q in rows)


def rec(i, status, price, shares, opened, **extra):
    r = {"v": 2, "market": f"mk{i}", "slug": f"mk{i}", "market_id": str(i), "item": f"测试市场 {i}", "kind": "close", "key": "HSI", "side": "up",
         "label": "吃涨", "maker": False, "fair": 0.6, "opened": opened, "settle": {}, "order": 100.0, "fills": [], "revisions": [], "entry": {},
         "version": {}, "price": price, "signal": 0.1, "edge": 0.1, "shares": shares, "status": status, "filled": None}
    r.update(extra)
    return r


cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY})
bot = m.Bot(cfg, m.Store(":memory:"), FakeMarket(), None)
bot.cn.quote = m.IndexQuote("上证指数", D("3860"), D("3850"), None, None, None, NOW - 3000, "腾讯")
bot.cn.close = m.DailyClose(dt.date(2026, 9, 25), D("3850"), D("3840"), "腾讯日K", 0)
bot.predict.slugs["SSE"] = SLUG
bot.predict.books["SSE"] = m.PredictBook("SSE", SLUG, "901", "SSE up?", levels([(0.81, 400), (0.80, 110)]), levels([(0.85, 12), (0.94, 157.4)]), NOW - 7000, 200)
# a loss settled today, a larger win two days ago, a position: the tiles read 今天 −, 近 7 天 +, 累计 +, 持仓 1
bot.store.put("sim:a|up|吃", rec(1, "settled", 0.47, 100.0, NOW - 3600_000, payout=0.0, settled=NOW - 600_000, confirm="confirmed"))
bot.store.put("sim:b|up|吃", rec(2, "settled", 0.40, 200.0, NOW - 2 * 86400_000, payout=1.0, settled=NOW - 2 * 86400_000 + 3600_000, confirm="confirmed"))
bot.store.put("sim:c|up|吃", rec(3, "filled", 0.40, 10.0, NOW - 1800_000))


# --- in a browser ----------------------------------------------------------------------------------------------------------------
CHECK = r"""
const { chromium } = require('playwright');
const zlib = require('zlib');
// a screenshot's pixels (8-bit RGB or RGBA, not interlaced: what the browser writes)
function png(buf) {
  let p = 8, w = 0, h = 0, kind = 0; const idat = [];
  while (p < buf.length) { const n = buf.readUInt32BE(p), type = buf.toString('latin1', p + 4, p + 8), data = buf.subarray(p + 8, p + 8 + n);
    if (type === 'IHDR') { w = data.readUInt32BE(0); h = data.readUInt32BE(4); kind = data[9]; if (data[8] !== 8 || (kind !== 2 && kind !== 6) || data[12]) throw new Error('png of a kind not read here') }
    else if (type === 'IDAT') idat.push(data); p += 12 + n }
  const bpp = kind === 6 ? 4 : 3, raw = zlib.inflateSync(Buffer.concat(idat)), row = w * bpp, px = Buffer.alloc(h * row);
  for (let y = 0; y < h; y++) { const f = raw[y * (row + 1)], o = y * (row + 1) + 1;
    for (let x = 0; x < row; x++) { const a = x >= bpp ? px[y * row + x - bpp] : 0, b = y ? px[(y - 1) * row + x] : 0, c = x >= bpp && y ? px[(y - 1) * row + x - bpp] : 0; let v = raw[o + x];
      if (f === 1) v += a; else if (f === 2) v += b; else if (f === 3) v += (a + b) >> 1; else if (f === 4) { const q = a + b - c, pa = Math.abs(q - a), pb = Math.abs(q - b), pc = Math.abs(q - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c }
      px[y * row + x] = v & 255 } }
  return { w, h, at: (x, y) => [px[y * row + x * bpp], px[y * row + x * bpp + 1], px[y * row + x * bpp + 2]] };
}
const lin = c => { c /= 255; return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4) }, lum = c => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05) };
(async () => {
  const [base, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  const PAGES = { board: ['', '#g-index .card'], journal: ['/journal', '#tiles .tile'], control: ['/control', '#gtabs .gtab'] };
  for (const [vp, w, h] of [['phone', 390, 844], ['desk', 1280, 900]]) for (const theme of ['light', 'dark']) for (const [name, [path, ready]] of Object.entries(PAGES)) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1, colorScheme: theme });
    const page = await ctx.newPage(); const errors = []; page.on('pageerror', e => errors.push(String(e)));
    await page.addInitScript(([k, t]) => { sessionStorage.setItem('ctlkey', k); try { localStorage.setItem('theme', JSON.stringify(t)) } catch (e) {} }, [key, theme]);
    await page.goto(base + path); await page.waitForSelector(ready, { timeout: 15000 }); await page.waitForTimeout(300);
    await page.mouse.move(0, 0);
    const info = await page.evaluate(() => {
      const cs = (e, p) => getComputedStyle(e, p || null), q = s => document.querySelector(s), h1 = q('h1'), mark = cs(h1, '::before');
      const alpha = s => { const m = s.match(/^rgba?\(([^)]+)\)$/); if (!m) return 1; const p = m[1].split(/[ ,/]+/).filter(Boolean); return p.length > 3 ? +p[3] : 1 };
      const bar = s => { const e = q(s); return e ? [cs(e).position, alpha(cs(e).backgroundColor), cs(e).backdropFilter || 'none', cs(e).webkitBackdropFilter || 'none'] : null };
      const tiles = [...document.querySelectorAll('#tiles .tile')].map(t => [t.querySelector(':scope>.v.ok') ? 'ok' : t.querySelector(':scope>.v.bad') ? 'bad' : '', cs(t).backgroundImage.includes('linear-gradient'), cs(t).backgroundColor]);
      return { over: document.documentElement.scrollWidth - innerWidth, title: h1.textContent, mark: [mark.width, mark.height, mark.backgroundImage.includes('linear-gradient'), mark.animationName, mark.borderRadius],
        ring: (r => [r.content, r.animationName, r.position, r.willChange])(cs(h1, '::after')),
        body: [cs(document.body).backgroundColor, (cs(document.body).backgroundImage.match(/radial-gradient/g) || []).length], bg: cs(document.documentElement).getPropertyValue('--bg').trim(),
        card: cs(document.documentElement).getPropertyValue('--card').trim(), bar: bar('#bar'), fbar: bar('#fbar'), has: CSS.supports('selector(:has(a))'), tiles,
        plain: ['--bg', '--muted'].map(v => { const i = document.createElement('i'); i.style.color = 'var(' + v + ')'; document.body.append(i); const c = cs(i).color.match(/[\d.]+/g).slice(0, 3).map(Number); i.remove(); return c }),
        pills: [...document.querySelectorAll('a.tog')].map(a => cs(a).textDecorationLine),
        link: (q('.jump a') || q('a.simj') || q('.lnk')) ? cs(q('.jump a') || q('a.simj') || q('.lnk')).color : '', theme: document.documentElement.dataset.theme || '' };
    });
    // the text to read: on the page's own background (nothing with a background of its own between it and the body) in the top 260 px, and the tiles'
    const targets = await page.evaluate(TOP => {
      const rgb = s => { let m = s.match(/^rgba?\(([^)]+)\)$/); if (m) { const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1] }
        m = s.match(/^color\(srgb ([^)]+)\)$/); if (m) { const p = m[1].split(/[ /]+/).filter(Boolean).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p.length > 3 ? p[3] : 1] } return null };
      const own = e => { for (let x = e; x && x !== document.body; x = x.parentElement) { const s = getComputedStyle(x), c = rgb(s.backgroundColor); if ((c && c[3] > 0) || s.backgroundImage !== 'none') return x } return null };
      const seen = e => { let o = 1; for (let x = e; x; x = x.parentElement) { const s = getComputedStyle(x); if (s.display === 'none' || s.visibility === 'hidden') return 0; o *= +s.opacity } return o };
      const got = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n; n = walk.nextNode()) { if (!n.nodeValue.trim()) continue; const e = n.parentElement, tile = e.closest('#tiles .tile');
        if (!tile && own(e)) continue; const o = seen(e); if (!o) continue; const s = getComputedStyle(e), c = rgb(s.color); if (!c) continue;
        const meta = e.closest('header .meta');  // (the line under the title; a link in it keeps its own colour)
        const r = document.createRange(); r.selectNodeContents(n); const rects = [...r.getClientRects()].filter(b => b.width > 2 && b.height > 2 && (tile || b.top + scrollY < TOP)).map(b => [b.left + scrollX, b.top + scrollY, b.right + scrollX, b.bottom + scrollY]);
        if (!rects.length) continue; const size = parseFloat(s.fontSize), bold = +s.fontWeight >= 700;
        got.push({ what: (tile ? 'tile ' : '') + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/).join('.') : '') + ' "' + n.nodeValue.trim().slice(0, 18) + '"',
          color: [c[0], c[1], c[2]], alpha: c[3] * o, large: size >= 24 || (size >= 18.66 && bold), size, tile: !!tile, sub: !!(tile && e.closest('.s')), meta: !!meta && s.color === getComputedStyle(meta).color, rects }) }
      return got }, 260);
    await page.addStyleTag({ content: '*,*::before,*::after{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important;caret-color:transparent!important}::placeholder{color:transparent!important}' });
    const H = Math.min(await page.evaluate(() => document.documentElement.scrollHeight), 1200);
    const shot = png(await page.screenshot({ fullPage: true, clip: { x: 0, y: 0, width: w, height: H } }));
    // worst: the least read on the page's own background; floor: the least the same words give on the plain background in their plain colours
    // (the line under the title: the muted grey it would be there); sub: what is behind the tiles' small lines
    let worst = null, floor = null, n = 0; const low = [], sub = new Set(), [bg0, muted] = info.plain;
    for (const t of targets) for (const [l, top, r, b] of t.rects) { if (b >= H) continue;
      const pts = [[l + 1, top + 1], [r - 2, top + 1], [(l + r) / 2, (top + b) / 2], [l + 1, b - 2], [r - 2, b - 2]].map(([x, y]) => [Math.max(0, Math.min(w - 1, Math.round(x))), Math.max(0, Math.min(H - 1, Math.round(y)))]);
      for (const [x, y] of pts) { const bg = shot.at(x, y), fg = t.color.map((c, i) => c * t.alpha + bg[i] * (1 - t.alpha)), k = Math.round(ratio(fg, bg) * 100) / 100, need = t.large ? 3 : 4.5; n++;
        if (!t.tile && (!worst || k < worst.k)) worst = { k, what: t.what, at: [x, y], bg };
        if (!t.tile) { const k0 = Math.round(ratio((t.meta ? muted : t.color).map((c, i) => c * t.alpha + bg0[i] * (1 - t.alpha)), bg0) * 100) / 100; if (!floor || k0 < floor.k) floor = { k: k0, what: t.what } }
        if (t.sub) sub.add(bg.join(','));
        if (k < need) low.push({ k, need, what: t.what, at: [x, y], bg, fg: t.color }) } }
    out[name + ' ' + vp + ' ' + theme] = { errors, info, read: n, worst, floor, low: low.slice(0, 6), corner: shot.at(3, 2), far: shot.at(w - 4, H - 3), sub: [...sub] };
    await ctx.close();
  }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: String(e && e.stack || e) })); process.exit(0) });
"""


def rgb(text: str) -> list:
    text = text.strip()
    if text.startswith("#"):
        text = text[1:] if len(text) > 4 else "".join(c * 2 for c in text[1:])  # (#fff)
        return [int(text[i:i + 2], 16) for i in (0, 2, 4)]
    return [round(float(x)) for x in re.match(r"rgba?\(([^)]+)\)", text).group(1).replace(",", " ").split()[:3]]


async def browser_check() -> None:
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{TOKEN}", KEY, stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 300)
    finally:
        await web.stop()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    assert len(result) == 12, sorted(result)
    if os.environ.get("SKIN_PRINT"):  # the figures, for a report: the least contrast read on each page's own background
        for name, r in sorted(result.items()):
            print(f"{name}: {r['read']} points, least {r['worst']['k']} at {r['worst']['what']} (on the plain page {r['floor']['k']} at {r['floor']['what']}); corner {r['corner']}; below the mark {len(r['low'])}")
    for name, r in result.items():
        page, vp, theme = name.split()
        info = r["info"]
        assert not r["errors"], (name, r["errors"])
        assert info["theme"] == theme and info["over"] <= 0, (name, info["theme"], info["over"])  # no page wider than its window
        # read where painted: nothing under 4.5:1 (3:1 large), and enough was read for that to mean something
        assert not r["low"], (name, r["low"])
        assert r["read"] >= (60 if page == "journal" else 20) and r["worst"]["k"] >= 4.5, (name, r["read"], r["worst"])
        # and no worse than the plain page: the least read is no lower than the same words give on the plain background
        assert r["worst"]["k"] >= r["floor"]["k"] >= 4.5, (name, "reads worse than on the plain page", r["worst"], r["floor"])
        # the wash is on the page's top and gone further down; the body's own colour is the theme's, as the earlier checks take it to be
        bg = rgb(info["bg"])
        assert rgb(info["body"][0]) == bg and info["body"][1] == 2, (name, info["body"], info["bg"])
        assert r["corner"] != bg and max(abs(a - b) for a, b in zip(r["corner"], bg)) >= 6, (name, "no wash in the corner", r["corner"], bg)
        # the bars that stay on top: opaque, nothing blurred through them
        for bar in (info["bar"], info["fbar"]):
            assert bar is None or (bar[0] == "sticky" and bar[1] == 1 and bar[2] == "none" and bar[3] == "none"), (name, bar)
        assert (info["bar"] is not None) == (page == "control") and (info["fbar"] is not None) == (page == "board"), (name, info["bar"], info["fbar"])
        # the title: its words, and its mark (the board's is its live dot)
        if page == "board":
            assert info["title"] == "收盘涨跌概率" and info["mark"][:2] == ["9px", "9px"] and info["mark"][3] == "none", (name, info["title"], info["mark"])
            # (1.155.27, the seventh outside audit: its ring a layer of its own, scaled and faded — no shadow painted afresh every frame)
            assert info["ring"][1] == "ring" and info["ring"][2] == "absolute" and "transform" in info["ring"][3], (name, info["ring"])
        else:
            assert info["title"] == {"journal": "模拟交易复盘", "control": "交易控制台"}[page], (name, info["title"])
            assert info["mark"][:3] == ["22px", "22px", True] and info["mark"][3] == "none" and info["mark"][4] == "7px", (name, info["mark"])
        assert rgb(info["link"]) == ([42, 102, 224] if theme == "light" else [121, 167, 247]), (name, info["link"])
        assert (len(info["pills"]) == 2 and set(info["pills"]) == {"none"}) if page == "board" else not info["pills"], (name, info["pills"])  # ⚙ 控制台, 📒 复盘
        if page == "journal":
            kinds = [t[0] for t in info["tiles"]]
            assert kinds == ["bad", "ok", "ok", ""], (name, kinds)  # 今天 −, 近 7 天 +, 累计 +, 进行中
            card = rgb(info["card"])
            for kind, tinted, colour in info["tiles"]:
                assert tinted == (bool(kind) and info["has"]) and rgb(colour) == card, (name, kind, tinted, colour)
            # below its large figure a tile is the card's own colour: its small lines (已结算 …; in the live mode 预挂 −$84.00 · 原策略
            # +$4,950.00 in red and blue, and red on the card is 4.55:1 as it is) stand where they did. (One step either way: a
            # gradient is dithered where it is painted, its flat end too — 23,27,34 beside 23,27,33 on the dark card.)
            assert r["sub"] and all(max(abs(a - b) for a, b in zip(rgb("rgb(" + c + ")"), card)) <= 1 for c in r["sub"]), (name, r["sub"], card)
    print("browser ok")


async def run() -> None:
    try:
        await browser_check()
    finally:
        bot.store.close()


asyncio.run(run())
print("SKIN_OK")
