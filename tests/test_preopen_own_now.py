"""1.155.6 — the owner, at BTC 15-minute's group on the control page (当前 0¢, 当前 0 份, 当前 and nothing after it, 当前 0 秒): "当前的值 也要
显示出来". A card's own pre-open setting left at 0 / empty says "as every card's" — and 当前 said the 0. It now says what that card is
quoted and timed by instead, and whose it is: 当前 49¢（跟所有卡一样）.

- preopen_own_in_force: nothing set — every card's seven, the general values; a setting with a value of its own is not in it; BTC
  5-minute's whole ladder of 1.154.37 where one is set; none where there is no deeper level;
- the control page's data: "inforce" on those settings alone, the setting's own value as it was (the button 0 = 跟所有卡一样 stays the one
  marked); it follows a save — the card's own (gone), the general one (the new value), back to the environment's;
- 1.155.58: the answer to a save from the page brings it too ("inforce"), the page's settings drawn with it at once: set back to 0 or to the
  environment's, the line read 当前 0 秒 until the read that follows, and the cards following every card's value read the one before;
- what 当前 says of each of the six cards' seven is what the mode quotes and times that card by (candidate, wanted_levels);
- in a browser (skipped without Node's Playwright): the line as it reads, a card's own as before, a ladder of sixteen levels does not
  widen the page (the general group's card did: 869px on a phone), a save and its undo from the page (every read after a save held back:
  what the line reads is the answer's).

Run: python tests/test_preopen_own_now.py
"""
import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, a market)

NOW = tp.NOW
PARTS = ("PRICE_CENTS", "SHARES", "DEEP_LEVELS", "CANCEL_SECONDS", "EXPIRY_SECONDS", "ENTRY_SECONDS", "AHEAD_MINUTES")
STEMS = [stem for _, stem, _, _ in m.PREOPEN_OWN]
CARDS = {"BTC5": ("btc", 5), "BTC15": ("btc", 15), "ETH5": ("eth", 5), "ETH15": ("eth", 15), "BNB5": ("bnb", 5), "BNB15": ("bnb", 15)}
ALL, WHOLE = "跟所有卡一样", "按“整串价格档位”"
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
GEN = {"PREOPEN_MARKETS": "btc,btc5,eth,eth5,bnb,bnb5", "PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "320", "PREOPEN_LEVELS": "43x160,40x80",
       "PREOPEN_CANCEL_SECONDS": "25", "PREOPEN_EXPIRY_SECONDS": "15", "PREOPEN_ENTRY_SECONDS": "240", "PREOPEN_AHEAD_MINUTES": "120"}
GENERAL = ("47", "320", "43x160,40x80", "25", "15", "240", "120")  # (the seven, as GEN says them)
OWN = {**GEN, "PREOPEN_BTC15_SHARES": "5", "PREOPEN_BTC15_CANCEL_SECONDS": "45", "PREOPEN_BNB15_DEEP_LEVELS": "none",
       "PREOPEN_BNB5_PRICE_CENTS": "45", "PREOPEN_BNB5_DEEP_LEVELS": "42x20", "PREOPEN_ETH5_AHEAD_MINUTES": "30", "PREOPEN_ETH5_EXPIRY_SECONDS": "10"}
MINE = {"PREOPEN_BTC15_SHARES", "PREOPEN_BTC15_CANCEL_SECONDS", "PREOPEN_BNB15_DEEP_LEVELS", "PREOPEN_BNB5_PRICE_CENTS", "PREOPEN_BNB5_DEEP_LEVELS",
        "PREOPEN_ETH5_AHEAD_MINUTES", "PREOPEN_ETH5_EXPIRY_SECONDS"}
plain = lambda value: f"{value:.10g}"
keys = lambda stem: [f"PREOPEN_{stem}_{part}" for part in PARTS]


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def in_force(**env) -> dict:
    return m.preopen_own_in_force(m.Config.from_env({**BASE, **env}).preopen, plain)


def said(found: dict, stem: str) -> list:
    """A card's seven as preopen_own_in_force has them: (value, whose) each, None where the card has its own."""
    return [(found[k]["value"], found[k]["of"]) if k in found else None for k in keys(stem)]


def what_holds_where_a_card_has_none_of_its_own() -> None:
    # nothing set anywhere: every card's seven, the defaults (49¢ × 10, no deeper level, 20 / 10 / 180 s, a day)
    found = in_force()
    assert set(found) == {k for stem in STEMS for k in keys(stem)} and len(found) == 42, sorted(found)
    for stem in STEMS:
        assert said(found, stem) == [(v, ALL) for v in ("49", "10", "none", "20", "10", "180", "1440")], (stem, said(found, stem))
    assert all(set(v) == {"value", "of"} for v in found.values())
    # the general ones changed: every card's follow
    found = in_force(**GEN)
    assert all(said(found, stem) == [(v, ALL) for v in GENERAL] for stem in STEMS), found
    # some of a card's own: those are not in it (the page shows their own value), the rest of that card's are the general ones
    found = in_force(**OWN)
    assert set(found) == {k for stem in STEMS for k in keys(stem)} - MINE and len(found) == 35
    g = [(v, ALL) for v in GENERAL]
    assert said(found, "BTC5") == g and said(found, "ETH15") == g
    assert said(found, "BTC15") == [g[0], None, g[2], None, g[4], g[5], g[6]], said(found, "BTC15")
    assert said(found, "ETH5") == [g[0], g[1], g[2], g[3], None, g[5], None], said(found, "ETH5")
    assert said(found, "BNB5") == [None, g[1], None, g[3], g[4], g[5], g[6]], said(found, "BNB5")
    assert said(found, "BNB15") == [g[0], g[1], None, g[3], g[4], g[5], g[6]], said(found, "BNB15")
    # a card's own typed the same as the general one is still its own: not in it (the general one changed later, it stays)
    assert "PREOPEN_ETH15_SHARES" not in in_force(**GEN, PREOPEN_ETH15_SHARES="320") and "PREOPEN_ETH15_CANCEL_SECONDS" not in in_force(**GEN, PREOPEN_ETH15_CANCEL_SECONDS="25")
    # BTC 5-minute's whole ladder of 1.154.37 (PREOPEN_BTC5_LEVELS): what its three settings leave at 0 / empty is that ladder's, said so
    found = in_force(**GEN, PREOPEN_BTC5_LEVELS="46x10,42x40")
    assert said(found, "BTC5") == [("46", WHOLE), ("10", WHOLE), ("42x40", WHOLE), *g[3:]], said(found, "BTC5")
    assert all(said(found, stem) == g for stem in STEMS if stem != "BTC5"), "the whole ladder is BTC 5-minute's alone"
    found = in_force(**GEN, PREOPEN_BTC5_LEVELS="46x10,42x40", PREOPEN_BTC5_SHARES="30")
    assert said(found, "BTC5") == [("46", WHOLE), None, ("42x40", WHOLE), *g[3:]], said(found, "BTC5")
    found = in_force(**GEN, PREOPEN_BTC5_LEVELS="46x10,42x40", PREOPEN_BTC5_DEEP_LEVELS="none")
    assert said(found, "BTC5") == [("46", WHOLE), ("10", WHOLE), None, *g[3:]], said(found, "BTC5")
    assert said(in_force(**GEN, PREOPEN_BTC5_LEVELS="46x10"), "BTC5")[2] == ("none", WHOLE), "a whole ladder of one level: no deeper level"
    # the mode off: read leniently, the defaults shown (as every pre-open setting is)
    off = m.preopen_own_in_force(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_PRICE_CENTS": "47"}).preopen, plain)
    assert off["PREOPEN_BNB5_PRICE_CENTS"] == {"value": "47", "of": ALL} and len(off) == 42


def the_pages_data() -> None:
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE, **OWN}),
                m.Store(":memory:"), FM(NOW), None)
    rows = lambda: {s["key"]: s for s in bot.control_payload()["settings"]}
    r = rows()
    json.dumps(bot.control_payload())  # (the page's data is sent as JSON)
    marked = {k for k, s in r.items() if "inforce" in s}
    # (1.155.24: ...and each card's own daily loss line, none set: what every card has — Bot.control_payload, preopen_own_loss_in_force;
    # 1.155.25: every card's, picked or not — the table under every card's line lists them all)
    seven = {k for stem in STEMS for k in keys(stem)} - MINE
    assert marked == seven | {f"PREOPEN_{stem}_MAX_DAILY_LOSS_USD" for _, stem, _, _ in m.preopen_own_table()}, sorted(marked ^ seven)
    assert all(r[k]["inforce"] == v for k, v in m.preopen_own_in_force(bot.config.preopen, plain).items())
    # the setting's own value as it was: 0 / empty — the button 0（跟所有卡一样）is the one marked, a save of 0 changes nothing
    assert all(r[k]["value"] == ("" if k.endswith("_DEEP_LEVELS") else "0") for k in marked), {k: r[k]["value"] for k in marked if r[k]["value"] not in ("", "0")}
    assert (r["PREOPEN_BTC15_PRICE_CENTS"]["inforce"], r["PREOPEN_BTC15_PRICE_CENTS"]["zero"]) == ({"value": "47", "of": ALL}, ALL)
    assert r["PREOPEN_BTC15_DEEP_LEVELS"]["inforce"] == {"value": "43x160,40x80", "of": ALL} and r["PREOPEN_BTC15_DEEP_LEVELS"]["empty"] == ALL
    # a card's own: its value, nothing else — and no other setting of the page has the field (the general ones say themselves)
    assert {k: r[k]["value"] for k in sorted(MINE)} == {k: OWN[k] for k in sorted(MINE)}
    assert not any("inforce" in r[k] for k in ("PREOPEN_PRICE_CENTS", "PREOPEN_SHARES", "PREOPEN_LEVELS", "PREOPEN_CANCEL_SECONDS", "PREOPEN_DEEP_AHEAD_MINUTES",
                                               "PREOPEN_BTC5_LEVELS", "SIM_TAKER_SHARES", "LIVE"))
    # a save of the card's own: its value shown, the field gone; set back to the environment's: what holds again
    assert bot.control_set({"PREOPEN_BTC15_PRICE_CENTS": "48"})["ok"]
    r = rows()
    assert "inforce" not in r["PREOPEN_BTC15_PRICE_CENTS"] and r["PREOPEN_BTC15_PRICE_CENTS"]["value"] == "48" and r["PREOPEN_ETH15_PRICE_CENTS"]["inforce"]["value"] == "47"
    assert bot.control_set({"PREOPEN_BTC15_PRICE_CENTS": None})["ok"] and rows()["PREOPEN_BTC15_PRICE_CENTS"]["inforce"] == {"value": "47", "of": ALL}
    # a save of the general one: every card following it says the new value, a card with its own keeps that
    assert bot.control_set({"PREOPEN_CANCEL_SECONDS": "30", "PREOPEN_LEVELS": "44x100"})["ok"]
    r = rows()
    assert [r[f"PREOPEN_{stem}_CANCEL_SECONDS"].get("inforce", {}).get("value") for stem in STEMS] == ["30", None, "30", "30", "30", "30"]
    assert r["PREOPEN_BTC15_CANCEL_SECONDS"]["value"] == "45" and r["PREOPEN_ETH15_DEEP_LEVELS"]["inforce"] == {"value": "44x100", "of": ALL}
    assert "inforce" not in r["PREOPEN_BNB5_DEEP_LEVELS"] and r["PREOPEN_BNB5_DEEP_LEVELS"]["value"] == "42x20"
    # ...the general ladder set back to the environment's (the restore link: null): the cards following it say that one again
    assert bot.control_set({"PREOPEN_LEVELS": None})["ok"] and rows()["PREOPEN_ETH15_DEEP_LEVELS"]["inforce"] == {"value": "43x160,40x80", "of": ALL}
    # 1.155.10 (B P1-15): "" — the preset 只挂第一档 — is saved as itself now, over the environment's ladder (it was dropped, and the
    # environment's came back): no deeper levels for the cards following it
    assert bot.control_set({"PREOPEN_LEVELS": ""})["ok"] and rows()["PREOPEN_ETH15_DEEP_LEVELS"]["inforce"] == {"value": "none", "of": ALL}
    bot.store.close()


async def the_answer_says_what_holds() -> None:
    """1.155.58: a save from the page is answered with what holds now for every card's own setting left at 0 / empty — as the page's data
    says it a moment later — whichever it changed: a card's own, every card's, BTC 5-minute's whole ladder. Nothing with a refusal."""
    key, token = "secret-key-12345", "t" * 20
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE, **OWN, "LIVE": "off",
                                   "WEB_CONTROL_KEY": key}), m.Store(":memory:"), FM(NOW), None)
    web = m.WebServer(bot, 0, token)
    port = await web.start()

    async def post(**body) -> tuple[int, dict]:
        raw = json.dumps({"key": key, **body}).encode()
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"POST /p/{token}/control HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw)
        await w.drain()
        head, _, out = (await r.read()).partition(b"\r\n\r\n")
        w.close()
        return int(head.split(b" ")[1]), json.loads(out)
    at = lambda stem, part: f"PREOPEN_{stem}_{part}"
    try:
        for values, now in (({at("BTC15", "CANCEL_SECONDS"): "60"}, {at("BTC15", "CANCEL_SECONDS"): None, at("ETH15", "CANCEL_SECONDS"): ("25", ALL)}),
                            ({at("BTC15", "CANCEL_SECONDS"): "0"}, {at("BTC15", "CANCEL_SECONDS"): ("25", ALL)}),  # its own taken back: every card's
                            ({at("ETH15", "PRICE_CENTS"): "45"}, {at("ETH15", "PRICE_CENTS"): None}),
                            ({at("ETH15", "PRICE_CENTS"): None}, {at("ETH15", "PRICE_CENTS"): ("47", ALL)}),
                            ({"PREOPEN_CANCEL_SECONDS": "30"}, {at("BTC15", "CANCEL_SECONDS"): ("30", ALL), at("BNB5", "CANCEL_SECONDS"): ("30", ALL)}),
                            ({"PREOPEN_BTC5_LEVELS": "46x10,42x40"}, {at("BTC5", "PRICE_CENTS"): ("46", WHOLE), at("BTC5", "DEEP_LEVELS"): ("42x40", WHOLE)}),
                            ({"PREOPEN_BTC5_LEVELS": None}, {at("BTC5", "PRICE_CENTS"): ("47", ALL), at("BTC5", "DEEP_LEVELS"): ("43x160,40x80", ALL)}),
                            ({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "300"}, {at("ETH5", "MAX_DAILY_LOSS_USD"): ("300", ALL)})):
            status, answer = await post(action="set", values=values)
            assert status == 200 and answer["ok"] and set(answer) == {"ok", "message", "inforce"}, (values, status, answer)
            said = {k: (answer["inforce"][k]["value"], answer["inforce"][k]["of"]) if k in answer["inforce"] else None for k in now}
            assert said == now, (values, said, now)
            assert answer["inforce"] == {s["key"]: s["inforce"] for s in bot.control_payload()["settings"] if "inforce" in s}, values
        # refused: nothing of it (the page keeps what it has) — nor with any other action's answer
        status, answer = await post(action="set", values={"PREOPEN_CANCEL_SECONDS": "abc"})
        assert status == 400 and set(answer) == {"ok", "message"} and not answer["ok"], (status, answer)
        status, answer = await post(action="preset", name="没有的")
        assert status == 400 and set(answer) == {"ok", "message"}, (status, answer)
    finally:
        await web.stop()
        bot.store.close()


async def what_is_shown_is_what_is_quoted() -> None:
    """Each of the six cards' seven as the page reads them — a card's own, or what holds for it — against what the mode does with a
    window of that card: its ladder (wanted_levels), its cancel time and signed expiry (candidate), its entry cut-off and horizon."""
    rung = lambda pr, n: f"{float(pr) * 100:g}x{float(n):g}"
    for env in (GEN, OWN, {**GEN, "PREOPEN_BTC5_LEVELS": "46x10,42x40", "PREOPEN_BTC5_SHARES": "30"}, {**OWN, "PREOPEN_LEVELS": ""}):
        markets = {stem: tp.market(stem=coin, at=NOW + 15 * 60_000, mid=10 + i, minutes=minutes) for i, (stem, (coin, minutes)) in enumerate(CARDS.items())}
        ctl, api, clock = tp.controller(list(markets.values()), **env)
        s, cfg = ctl.settings, ctl.owner.config
        bot = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
        rows = {r["key"]: r for r in bot.control_payload()["settings"]}
        bot.store.close()
        for stem, mk in markets.items():
            shown = [(rows[k].get("inforce") or {}).get("value", rows[k]["value"]) for k in keys(stem)]
            assert all(shown) and "0" not in shown, (stem, shown)  # (none of the seven reads 0 or nothing: each says a value)
            c = P.candidate(mk, NOW, cfg, s)
            assert c["key"] == f"{CARDS[stem][0].upper()}-{CARDS[stem][1]}M", c["key"]
            ladder = [(pr, n) for _, _, pr, n in ctl.wanted_levels(c["slug"], c["start_ms"], ctl.ledger.strikes(), dict(pending=0), c["key"])]
            assert shown[0] == f"{float(ladder[0][0]) * 100:g}" and shown[1] == f"{float(ladder[0][1]):g}", (stem, shown[:2], ladder[0])
            assert shown[2] == (",".join(rung(pr, n) for pr, n in ladder[1:]) or "none"), (stem, shown[2], ladder[1:])
            assert shown[3] == str((c["start_ms"] - c["cancel_ms"]) // 1000) and shown[4] == str(c["start_ms"] // 1000 - c["expires"]), (stem, shown[3:5], c)
            # (the entry cut-off and the horizon, to the second and the minute: the same window seen from a little inside and outside each)
            at = lambda before_ms: P.candidate_problem(mk, c["start_ms"] - before_ms, cfg, s)
            entry, ahead = int(shown[5]), int(shown[6])
            assert at((entry - 1) * 1000) == f"已开始或不足 {entry} 秒" and at((entry + 1) * 1000) == "", (stem, entry, at((entry - 1) * 1000), at((entry + 1) * 1000))
            assert at((ahead + 1) * 60_000) == f"开始还在 {ahead} 分钟之外（之后再扫）" and at((ahead - 1) * 60_000) == "", (stem, ahead, at((ahead + 1) * 60_000))
        await tp.PreopenTests.finish(None, ctl)


LONG = "48x160,47x160,46x160,45x160,44x160,43x160,42x160,41x160,40x160,39x160,38x160,37x160,36x160,35x160,30x160"  # (the general ladder: sixteen levels)
PAGE = {"PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc,btc5,eth,eth5,bnb,bnb5", "PREOPEN_PRICE_CENTS": "49", "PREOPEN_SHARES": "320", "PREOPEN_LEVELS": LONG,
        "PREOPEN_CANCEL_SECONDS": "25", "PREOPEN_BTC15_SHARES": "5", "PREOPEN_BNB15_DEEP_LEVELS": "none", "PREOPEN_BTC5_LEVELS": "47x10,43x40",
        "PREOPEN_BTC5_SHARES": "30", "PREOPEN_ETH5_CANCEL_SECONDS": "60"}
CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  for (const [name, w] of [['phone', 390], ['desk', 1280]]) {
    const page = await browser.newPage({ viewport: { width: w, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('dialog', d => d.accept());
    let hold = 0;
    await page.route('**/control.json*', async r => { if (hold) await new Promise(f => setTimeout(f, hold)); await r.continue().catch(() => {}); });
    await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
    await page.goto(url);
    await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
    const r = { errors, groups: {} };
    const tab = t => page.click(`#gtabs .gtab[data-tab="${t}"]`);
    const line = k => page.$eval(`#cards .set[data-key="${k}"] .ttl .now`, e => e.textContent);
    for (const t of ['预挂', '预挂5', '预挂15', '预挂E5', '预挂E15', '预挂B5', '预挂B15', '全部']) {
      await tab(t);
      r.groups[t] = { now: await page.$$eval('#cards .set:not(.lad) > .ttl .now', els => els.map(e => e.textContent)),
                      bold: await page.$$eval('#cards .set:not(.lad) > .ttl .now > b', els => els.map(e => e.textContent)),
                      wide: await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]) };
    }
    await tab('预挂15');
    // a card following every card's: its 0 is still the button marked; a long ladder breaks after its commas, inside its card
    r.sel = await page.$$eval('#cards .set[data-key="PREOPEN_BTC15_PRICE_CENTS"] .opts button.opt.sel', els => els.map(e => e.textContent));
    r.deep = await page.$eval('#cards .set[data-key="PREOPEN_BTC15_DEEP_LEVELS"]', e => { const b = e.querySelector('.ttl .now > b'), box = e.getBoundingClientRect(), now = b.getBoundingClientRect();
      return { breaks: b.querySelectorAll('wbr').length, inside: now.left >= box.left - 0.5 && now.right <= box.right + 0.5,
               sel: [...e.querySelectorAll('.opts button.opt.sel')].map(x => x.textContent), lines: Math.round(now.height / parseFloat(getComputedStyle(b).lineHeight) || 0) } });
    // a save from the page: the card's own, shown as before; its undo: what holds again (1.155.58: with the answer — the reads that
    // follow a save are held back from here on, 3 s each: what a line reads is not theirs)
    hold = 3000;
    const lad = () => page.$eval('#cards .set.lad .ttl .now', e => e.textContent);
    await tab('预挂E15');
    r.lad = [await lad()];
    const shares = '#cards .set[data-key="PREOPEN_ETH15_SHARES"]';
    await page.click(shares + ' .opts button.opt[data-v="30"]');
    await page.waitForSelector(shares + '.changed', { timeout: 8000 });
    r.lad.push(await lad());
    await page.click(shares + ' .opts button.opt[data-v="0"]');
    await page.waitForSelector(shares + ' .opts button.opt.sel[data-v="0"]', { timeout: 8000 });
    r.lad.push(await lad()); r.zero = await line('PREOPEN_ETH15_SHARES');
    await page.click(shares + ' button.lnk:has-text("恢复环境变量")');
    await page.waitForSelector(shares + ':not(.changed)', { timeout: 8000 });
    await tab('预挂15');
    const card = '#cards .set[data-key="PREOPEN_BTC15_CANCEL_SECONDS"]';
    await page.click(card + ' .opts button.opt[data-v="60"]');
    await page.waitForSelector(card + '.changed', { timeout: 8000 });
    r.saved = await line('PREOPEN_BTC15_CANCEL_SECONDS');
    await page.click(card + ' button.lnk:has-text("恢复环境变量")');
    await page.waitForSelector(card + ':not(.changed)', { timeout: 8000 });
    r.undone = await line('PREOPEN_BTC15_CANCEL_SECONDS');
    // the general one saved from the page: the cards following it say the new value at once; undone, the old one
    await tab('预挂');
    const general = '#cards .set[data-key="PREOPEN_CANCEL_SECONDS"]';
    await page.click(general + ' .opts button.opt[data-v="30"]');
    await page.waitForSelector(general + '.changed', { timeout: 8000 });
    await tab('预挂15');
    r.followed = [await line('PREOPEN_BTC15_CANCEL_SECONDS')];
    await tab('预挂E5');
    r.followed.push(await line('PREOPEN_ETH5_CANCEL_SECONDS'));
    await tab('预挂');
    await page.click(general + ' button.lnk:has-text("恢复环境变量")');
    await page.waitForSelector(general + ':not(.changed)', { timeout: 8000 });
    await tab('预挂B5');
    r.back = await line('PREOPEN_BNB5_CANCEL_SECONDS');
    // BTC 5-minute's whole ladder saved as one level alone from the page: no deeper level holds for it — said as the button says it
    // (只挂第一档), not "none"; undone, the whole ladder's deeper level again
    await tab('高级');
    const whole = '#cards .set[data-key="PREOPEN_BTC5_LEVELS"]';
    await page.click(whole + ' .opts button.opt[data-v="47x10"]');
    await page.waitForSelector(whole + '.changed', { timeout: 8000 });
    await tab('预挂5');
    r.alone = await line('PREOPEN_BTC5_DEEP_LEVELS');
    await tab('高级');
    await page.click(whole + ' button.lnk:has-text("恢复环境变量")');
    await page.waitForSelector(whole + ':not(.changed)', { timeout: 8000 });
    await tab('预挂5');
    r.again = await line('PREOPEN_BTC5_DEEP_LEVELS');
    out[name] = r;
    await page.close();
  }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": key, **PAGE})
    bot = m.Bot(cfg, m.Store(":memory:"), FM(1_795_000_000_000), None)
    web = m.WebServer(bot, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{token}/control", key,
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 150)
        left = (bot.config.preopen.cancel_seconds, bot.config.preopen.timing("BTC-15M").cancel_seconds, bot.config.preopen.levels_for("BTC-5M"))
    finally:
        await web.stop()
        bot.store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    a, env = "（跟所有卡一样） 默认值", lambda v: f" 环境变量 {v}"
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])
        g = r["groups"]
        assert all(v["wide"][0] <= v["wide"][1] for v in g.values()), (name, {t: v["wide"] for t, v in g.items()})  # no group wider than the page — the general one's 869px on a phone
        # BTC 15-minute's, as the owner's photograph had them (0¢, 0 份, nothing, 0 秒): each says what holds
        # (1.155.10, B P2-14: a value in force says its preset's name as a value of its own does — 1440 分钟（挂满）; none its words)
        # (1.155.24 made the card's own daily loss line the eighth; 1.155.25: a row of the table under every card's line — seven again)
        assert g["预挂15"]["now"] == ["当前 49¢" + a, "当前 5 份" + env(5), f"当前 {LONG}" + a, "当前 25 秒" + a, "当前 10 秒" + a, "当前 180 秒" + a, "当前 1440 分钟（挂满）" + a], (name, g["预挂15"]["now"])
        assert g["预挂15"]["bold"] == ["49¢", "5 份", LONG, "25 秒", "10 秒", "180 秒", "1440 分钟（挂满）"], (name, g["预挂15"]["bold"])
        assert g["预挂E15"]["bold"] == g["预挂B5"]["bold"] == ["49¢", "320 份", LONG, "25 秒", "10 秒", "180 秒", "1440 分钟（挂满）"], (name, g["预挂E15"]["bold"])
        assert g["预挂E5"]["now"][3] == "当前 60 秒" + env(60) and g["预挂E5"]["bold"][:3] == ["49¢", "320 份", LONG], (name, g["预挂E5"]["now"])
        assert g["预挂B15"]["now"][:3] == ["当前 49¢" + a, "当前 320 份" + a, "当前 只挂第一档" + env("none")], (name, g["预挂B15"]["now"])
        # BTC 5-minute's with its whole ladder of 1.154.37 still set: the first level's price and the deeper ones are that ladder's
        w = "（按“整串价格档位”） 默认值"
        assert g["预挂5"]["now"] == ["当前 47¢" + w, "当前 30 份" + env(30), "当前 43x40" + w, "当前 25 秒" + a, "当前 10 秒" + a, "当前 180 秒" + a, "当前 1440 分钟（挂满：一发布就挂）" + a,
                                    "当前 off 默认值", "当前 0.25 % 默认值", "当前 90 秒 默认值",          # (these three: 1.155.53)
                                    "当前 off 默认值", "当前 一个都不盯 默认值", "当前 1440 分钟（全部撤掉） 默认值",  # (and these: 1.155.60)
                                    "当前 0 分钟 默认值"], (name, g["预挂5"]["now"])  # (1.155.62: 它多少分钟没再吃单就自动恢复 — 0, not by itself)
        # the general group's own cards: themselves, as ever — and nothing on the page reads 当前 0 of these any more
        assert not any("跟所有卡一样" in line or "整串价格档位" in line for line in g["预挂"]["now"]) and f"当前 {LONG}" + env(LONG) in g["预挂"]["now"], (name, g["预挂"]["now"])
        # (全部: the forty-two less the four with a value of their own — thirty-six every card's, two the whole ladder's)
        assert sum("（跟所有卡一样）" in line for line in g["全部"]["now"]) == 42 - 4 - 2 and sum("（按“整串价格档位”）" in line for line in g["全部"]["now"]) == 2, name
        assert r["sel"] == ["0¢（跟所有卡一样）"] and r["deep"]["sel"] == ["跟所有卡一样"], (name, r["sel"], r["deep"])
        assert r["deep"]["breaks"] == LONG.count(",") and r["deep"]["inside"], (name, r["deep"])
        # (the import box's line, 1.155.58: the first level's shares its own, then back to 0 — every card's at once, not a ladder without its first)
        assert r["lad"][0] == r["lad"][2] and r["lad"][0].startswith("当前 49x320, 48x160, ") and "（16 档，" in r["lad"][0] and r["lad"][1].startswith("当前 49x30, 48x160, "), (name, r["lad"])
        assert r["zero"] == "当前 320 份（跟所有卡一样） 已保存", (name, r["zero"])
        assert r["saved"] == "当前 60 秒 已保存" and r["undone"] == "当前 25 秒" + a, (name, r["saved"], r["undone"])
        assert r["followed"] == ["当前 30 秒" + a, "当前 60 秒" + env(60)] and r["back"] == "当前 25 秒" + a, (name, r["followed"], r["back"])
        assert r["alone"] == "当前 只挂第一档" + w and r["again"] == "当前 43x40" + w, (name, r["alone"], r["again"])
    assert result["phone"]["deep"]["lines"] > 1, "the ladder of sixteen takes more than a line on a phone"
    # (what the page saved and undid is undone: the general cancel time, BTC 15-minute's, BTC 5-minute's ladder of two)
    assert left[:2] == (25, 25) and [(round(float(pr) * 100, 6), float(n)) for pr, n in left[2]] == [(47.0, 30.0), (43.0, 40.0)], left
    print("browser ok")


async def main() -> None:
    what_holds_where_a_card_has_none_of_its_own()
    the_pages_data()
    await the_answer_says_what_holds()
    await what_is_shown_is_what_is_quoted()
    await browser_check()
    print("PREOPEN_OWN_NOW_OK")


asyncio.run(main())
