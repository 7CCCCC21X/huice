"""1.155.25 — every card's own daily loss line in one table on the control page (the owner, 12-16: "每张卡的当日止损线（$）要每个
市场都显示，然后可以选择的 自定义输入 然后优化下排版 优化下UI").

- Every card's own line (PREOPEN_<card>_MAX_DAILY_LOSS_USD) is read, whether or not the card is picked to have its other settings
  of its own (PREOPEN_OWN_MARKETS) — 1.155.24 read a picked card's alone, its line on its tab — and off (or none) is a line of its
  own: that card stopped by no line, every card's included (until now a very large number said so).
- The control page lists every card the mode can quote under 每张卡的当日止损线 — the quoted ones, the rest folded — each with its
  settled P&L of the day, the line it is held to and whose, its stop today or how far it is from one, and its own line chosen from a
  list (跟所有卡 / 不停这张卡 / a sum) or typed (自定义…), saved at once; cards ticked — or a group at a tap — are set together in one
  save. A card's tab holds its seven again. Wide, a row is one line of four columns; narrow (a phone, a desk's half), two lines.
- /preopen and the stop's notice say where the line is set now, and which cards are set to no line.

Offline. The page's part runs in Chromium when Playwright is there.

Run: python tests/test_card_lines.py
"""
import asyncio
import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import live as L  # noqa: E402
import main as m  # noqa: E402
import preopen as P  # noqa: E402
import test_preopen as tp  # noqa: E402  (its fakes: the API, the chain, a market)

BASE = {"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on"}
TOKEN, KEY, WEI = "c" * 24, "demo-key-123456", 10 ** 18
STEMS = [stem for _, stem, _, _ in m.preopen_own_table()]
LINE = lambda stem: f"PREOPEN_{stem}_MAX_DAILY_LOSS_USD"
CHIPS = [short for short, _ in m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"]]


def chip_order() -> list[str]:
    """Every card's key in the order of the control page's chips (PREOPEN_MARKETS)."""
    return [c.key for c in sorted(m.preopen_cards(), key=lambda c: CHIPS.index(c.short))]


# --- the settings ---------------------------------------------------------------------------------------------------------------------
def the_settings() -> None:
    # every card's own read, picked or not (the six picked by default: gold, NVIDIA and ETH hourly are not); off / none in any case and
    # spacing = none for that card (0.0); 0 and empty = every card's (left out); in the table's order
    c = m.Config.from_env({**BASE, "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "250", "PREOPEN_XAU15_MAX_DAILY_LOSS_USD": "70", "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "off",
                           "PREOPEN_NVDA15_MAX_DAILY_LOSS_USD": " None ", "PREOPEN_ETH1H_MAX_DAILY_LOSS_USD": "OFF", "PREOPEN_BNB5_MAX_DAILY_LOSS_USD": "0",
                           "PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "", "PREOPEN_MU15_MAX_DAILY_LOSS_USD": "35.5"})
    assert c.preopen.own_picked == m.PREOPEN_OWN_DEFAULT
    assert c.preopen_card_loss_lines == (("BTC-5M", 0.0), ("ETH-1H", 0.0), ("XAU-15M", 70.0), ("MU-15M", 35.5), ("NVDA-15M", 0.0)), c.preopen_card_loss_lines
    assert m.Config.from_env(BASE).preopen_card_loss_lines == ()
    for stem, bad in (("XAU15", "-1"), ("XAU15", "abc"), ("NVDA15", "1e12"), ("BTC5", "offf"), ("ETH1H", "nan"), ("MU15", "inf")):
        try:
            m.Config.from_env({**BASE, LINE(stem): bad})
        except ValueError as error:
            assert LINE(stem) in str(error) and "0 或留空（跟所有卡一样）、off（这张卡不停）或 1～100000000（$）" in str(error), (stem, bad, error)
        else:
            raise AssertionError((stem, bad))
    # none of a card's own settings any more: its tab holds its seven, and picking it wakes nothing of its line
    assert "MAX_DAILY_LOSS_USD" not in m.PREOPEN_OWN_PARTS and len(m.PREOPEN_OWN_PARTS) == 7
    assert not any(k.endswith("_MAX_DAILY_LOSS_USD") for k in m.preopen_own_setting_cards())
    for stem in STEMS:
        assert m.CONTROL_FORMS[LINE(stem)] == {"kind": "cardline", "group": "预挂", "presets": ["0", "off", "50", "100", "200", "300", "500", "1000"],
                                               "unit": "$", "zero": "跟所有卡一样", "captions": {"off": "不停这张卡"}}, stem
        for value in m.CONTROL_FORMS[LINE(stem)]["presets"]:
            m.Config.from_env({**BASE, LINE(stem): value})  # (every choice of the list reads)
    words = {k: hint for k, _, hint in m.CONTROL_KEYS}
    assert "在下面“按市场设置”的表里给它单独选（不停 / 一个金额）或自定义（1.155.25）" in words["PREOPEN_CARD_MAX_DAILY_LOSS_USD"]
    assert "先在“单独设置哪几张卡”里点亮它" not in words["PREOPEN_CARD_MAX_DAILY_LOSS_USD"]
    assert words[LINE("XAU15")].startswith("只管 黄金 15 分钟卡（1.155.24）：在“预挂”一组“每张卡的当日止损线”下面的表里，黄金 15 分钟那一行（1.155.25）。0 = 跟所有卡一样；off = 这张卡不停")
    # the rows: every card, in the chips' order, its group and whether the mode quotes it
    rows = m.preopen_card_line_rows(m.Config.from_env({**BASE, "PREOPEN_MARKETS": "btc,btc5,xau,nvda,eth1h"}))
    assert [r["card"] for r in rows] == chip_order() and len(rows) == 29
    assert [r["key"] for r in rows] == [LINE(m.preopen_own_stem(r["card"])) for r in rows]
    assert {g: sum(r["group"] == g for r in rows) for g in ("crypto", "us", "other")} == {"crypto": 12, "us": 12, "other": 5}
    groups = {r["card"]: r["group"] for r in rows}
    assert (groups["BTC-1D"], groups["NVDA-15M"], groups["XAU-15M"], groups["SKHYNIX-15M"], groups["SPY-15M"]) == ("crypto", "us", "other", "other", "us")
    assert [r["card"] for r in rows if r["on"]] == ["BTC-15M", "BTC-5M", "ETH-1H", "XAU-15M", "NVDA-15M"]
    assert {r["card"]: r["name"] for r in rows}["XAU-15M"] == "黄金 15 分钟" and {r["card"]: r["name"] for r in rows}["BTC-1H"] == "BTC 小时"
    print("settings ok")


class Clock:
    config = None

    def __init__(self, ms: int) -> None:
        self.ms = ms

    def now_ms(self) -> int:
        return self.ms


# --- the page's data and a save -------------------------------------------------------------------------------------------------------
def the_payload() -> None:
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE,
                                   "PREOPEN_MARKETS": "btc,btc5,xau,nvda", "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "250", "PREOPEN_XAU15_MAX_DAILY_LOSS_USD": "70",
                                   "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "off"}),
                m.Store(":memory:"), Clock(1_795_000_000_000), None)
    data = bot.control_payload()
    json.dumps(data)  # (sent as JSON)
    S = {s["key"]: s for s in data["settings"]}
    rows = data["card_lines"]
    assert [r["card"] for r in rows] == chip_order() and all(r["key"] in S for r in rows), "every card's row, its setting in the page's data"
    assert all((S[r["key"]]["kind"], S[r["key"]]["group"]) == ("cardline", "预挂") for r in rows)
    assert [r["card"] for r in rows if r["on"]] == ["BTC-15M", "BTC-5M", "XAU-15M", "NVDA-15M"]
    assert (S[LINE("XAU15")]["value"], S[LINE("BTC5")]["value"], S[LINE("NVDA15")]["value"]) == ("70", "off", "0")
    assert "inforce" not in S[LINE("XAU15")] and "inforce" not in S[LINE("BTC5")] and S[LINE("NVDA15")]["inforce"] == {"value": "250", "of": "跟所有卡一样"}
    # a picked card's tab: its seven, not the line (1.155.53: and BTC 5-minute's three of 急涨急跌时撤掉一边; 1.155.60: and its three of 指定地址出现就停;
    # 1.155.62: and that one's fourth, 它多少分钟没再吃单就自动恢复)
    for group, *_ in data["own_groups"]:
        mine = [s["key"] for s in data["settings"] if s["group"] == group]
        assert len(mine) == (14 if group == "预挂5" else 7) and not any(k.endswith("_MAX_DAILY_LOSS_USD") for k in mine), (group, mine)
        assert (group == "预挂5") == ("PREOPEN_BTC5_WATCH_RESUME_MINUTES" in mine), (group, mine)
    # saved from the table: any card's, picked or not; several in one save; one that does not read refused, nothing saved
    got = bot.control_set({LINE("CL15"): "off", LINE("MU15"): "35.5", LINE("XAU15"): "0"})
    assert got["ok"] and all(f"{LINE(s)}={v}" in got["message"] for s, v in (("CL15", "off"), ("MU15", "35.5"), ("XAU15", "0"))), got
    lines = dict(bot.config.preopen_card_loss_lines)
    assert lines == {"BTC-5M": 0.0, "CL-15M": 0.0, "MU-15M": 35.5}, lines
    for bad in ("-5", "abc", "1e12"):
        got = bot.control_set({LINE("MU15"): bad, LINE("CL15"): "100"})
        assert not got["ok"] and "PREOPEN_MU15_MAX_DAILY_LOSS_USD（美光 15 分钟自己的当日止损线）只能是" in got["message"], (bad, got)
        assert dict(bot.config.preopen_card_loss_lines) == lines, "nothing of a refused save"
    # a pick neither drops nor wakes a card's line (1.155.24 dropped one saved while the card was not picked, once it was)
    got = bot.control_set({"PREOPEN_OWN_MARKETS": "btc5,mu"})
    assert got["ok"] and "MAX_DAILY_LOSS_USD" not in got["message"] and dict(bot.config.preopen_card_loss_lines) == lines, got
    got = bot.control_set({"PREOPEN_OWN_MARKETS": "none"})
    assert got["ok"] and dict(bot.config.preopen_card_loss_lines) == lines
    bot.store.close()
    print("payload ok")


# --- the mode: off holds no card; the notices and /preopen ---------------------------------------------------------------------------
def bj(day: int, hour: int, minute: int = 0) -> int:
    return int(dt.datetime(2026, 11, day, hour, minute, tzinfo=m.BEIJING).timestamp() * 1000)


T = bj(9, 23, 20)


def day_of(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).date().isoformat()


def settled(name: str, card: str, ms: int, pnl: float) -> dict:
    orders = {side: {"hash": f"0x{name}{side}", "id": f"{name}-{side}", "state": "final", "index_set": index_set, "filled": 20.0 if side == "up" else 0.0,
                     "body": {"data": {"order": {"hash": f"0x{name}{side}", "tokenId": f"{name}{side}", "side": 0,
                                                 "makerAmount": str(L.to_wei(9.8)), "takerAmount": str(L.to_wei(20))}}}}
              for side, index_set in (("up", 2), ("down", 1))}
    return {"slug": name, "key": card, "window": name, "level": 0, "attempt": 0, "price": "0.49", "shares": "20", "phase": "closed",
            "accounted": True, "accounted_day": day_of(ms), "result": "down", "pnl": pnl, "start_ms": ms - 3_600_000,
            "cancel_ms": ms - 3_620_000, "expiry_ms": ms - 3_610_000, "market_id": "777", "name": name, "orders": orders}


def controller(**env):
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "STATE_DB": ":memory:", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64,
                             "LIVE_MAX_OPEN_USD": "7000", "PREOPEN_OPEN_QUIET_MINUTES": "0", "PREOPEN_MARKETS": "btc,eth", "PREOPEN_SHARES": "10",
                             "PREOPEN_AHEAD_MINUTES": "60", "LIVE_MAX_DAILY_LOSS_USD": "0", **env})
    clock = types.SimpleNamespace(ms=T)
    wallet = types.SimpleNamespace(maker="0x" + "1" * 40,
                                   sign_order=lambda order, *flags: ("0x" + hashlib.sha256(json.dumps(order, sort_keys=True).encode()).hexdigest(), "0xsignature"))
    owner = types.SimpleNamespace(config=cfg, market=types.SimpleNamespace(now_ms=lambda: clock.ms), stopping=asyncio.Event(),
                                  live=types.SimpleNamespace(wallet=wallet, chain=tp.Chain(), ready=True, api=types.SimpleNamespace(blocked_until=0.0)),
                                  live_paused=lambda: "", live_killed=lambda: "", live_exposure=lambda trades: 0.,
                                  sim_trades=lambda: {}, live_daily_pnl=lambda trades, now: 0.)
    ctl = P.Controller(owner)
    api = tp.Api(ctl, [tp.market("btc", T + 3_600_000)])
    ctl.api = ctl.cancel_api = api
    ctl.account_at, ctl.balance = T, 10000.
    notes: list[str] = []
    owner.live_notify = lambda text, key="": notes.append(text) or True
    return ctl, clock, notes


def set_lines(ctl, general: float | None = None, own: dict | None = None) -> None:
    change = {} if general is None else {"preopen_card_max_daily_loss_usd": float(general)}
    if own is not None:
        change["preopen_card_loss_lines"] = tuple((k, float(v)) for k, v in own.items())
    ctl.owner.config = dataclasses.replace(ctl.owner.config, **change)


async def the_mode() -> None:
    # every card's $50; nothing picked; ETH 15-minute's own $80 (read though not picked), BTC 15-minute's off
    ctl, clock, notes = controller(PREOPEN_OWN_MARKETS="none", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_ETH15_MAX_DAILY_LOSS_USD="80",
                                   PREOPEN_BTC15_MAX_DAILY_LOSS_USD="off")
    assert ctl.settings.own_picked == frozenset() and ctl.card_lines() == (50.0, {"BTC-15M": 0.0, "ETH-15M": 80.0})
    ctl.ledger.save(settled("a", "BTC-15M", T, -120.0))
    ctl.ledger.save(settled("b", "ETH-15M", T, -70.0))
    ctl.ledger.save(settled("c", "BNB-15M", T, -45.0))
    ctl.check_card_stops(T)
    assert ctl.card_stops == {} and notes == [], "BTC 15-minute −$120 at no line; ETH 15-minute −$70 under its own $80; BNB −$45 under $50"
    text = ctl.card_loss_text()
    assert text == ("\n单张卡止损：每张卡当日止损线 $50（ETH 15 分钟 $80 用自己的；BTC 15 分钟 不停）；今天没有卡停；"
                    "离线最近的：BNB 15 分钟 今天 −$45.00（再亏 $5.00 就停它）、ETH 15 分钟 今天 −$70.00（再亏 $10.00 就停它）"), text
    # ETH 15-minute at its own line: stopped, the way out its row of the table
    ctl.ledger.save(settled("d", "ETH-15M", T, -15.0))
    ctl.check_card_stops(T)
    assert list(ctl.card_stops) == ["ETH-15M"] and len(notes) == 1, notes
    assert ("想今天恢复这张卡：在控制台“预挂”一组“每张卡的当日止损线”下面的表里，把ETH 15 分钟那一行改成大于 $85（这张卡今天已亏的数）的金额或“不停这张卡”，"
            "保存后马上恢复；") in notes[0] and "共用的那条线" not in notes[0] and "标签页" not in notes[0], notes[0]
    # BNB at every card's line: its row, or that line
    ctl.ledger.save(settled("e", "BNB-15M", T, -6.0))
    ctl.check_card_stops(T)
    assert sorted(ctl.card_stops) == ["BNB-15M", "ETH-15M"] and len(notes) == 2
    assert ("把BNB 15 分钟那一行改成大于 $51（这张卡今天已亏的数）的金额或“不停这张卡”；也可以把共用的那条线改到大于 $51 或改成 0（那条线管所有卡），保存后马上恢复；"
            in notes[1]) and "单独设置哪几张卡" not in notes[1], notes[1]
    day = ctl.card_day()
    assert day["pnl"] == {"BTC-15M": -120.0, "ETH-15M": -85.0, "BNB-15M": -51.0}, day
    assert day["stops"] == {"BNB-15M": {"at": T, "pnl": -51.0, "line": 50.0}, "ETH-15M": {"at": T, "pnl": -85.0, "line": 80.0}}, day
    json.dumps(day)
    # ETH 15-minute set to off: let go at once — said so
    set_lines(ctl, own={"BTC-15M": 0.0, "ETH-15M": 0.0})
    ctl.check_card_stops(T)
    assert list(ctl.card_stops) == ["BNB-15M"] and len(notes) == 3, notes
    assert notes[2].startswith("▶️ 开盘前预挂：ETH 15 分钟的止损已解除——这张卡的当日止损线现在是 不停（这张卡选了不设线），它今天预挂已结算 −$85.00；") \
        and "今天再亏到" not in notes[2], notes[2]
    assert ctl.card_day()["stops"] == {"BNB-15M": {"at": T, "pnl": -51.0, "line": 50.0}}
    # none for every card: a card set to off is what every card is — not named
    set_lines(ctl, general=0, own={"BTC-15M": 0.0, "ETH-15M": 30.0})
    ctl.check_card_stops(T)
    text = ctl.card_loss_text()
    assert text.startswith("\n单张卡止损：没设所有卡共用的线（ETH 15 分钟 $30 用自己的）；") and "不停" not in text, text
    set_lines(ctl, general=0, own={"BTC-15M": 0.0})
    ctl.check_card_stops(T)
    assert ctl.card_loss_text() == "" and ctl.card_stops == {}, "off alone, no line anywhere: nothing to say (BNB let go: no line holds it)"
    await tp.PreopenTests.finish(None, ctl)
    print("mode ok")


# --- the real account's bot: the page's block ------------------------------------------------------------------------------------------
class FakeApi:
    def __init__(self) -> None:
        self.jwt, self.jwt_exp, self.auth_error, self.lookup = "t", 0, "", ""
        self.open, self.closed, self.calls, self.positions_rows, self.markets = {}, {}, [], [], {}

    async def ensure_auth(self) -> None:
        pass

    async def market(self, mid):
        return self.markets[str(mid)]

    async def remove_orders(self, ids):
        return {"removed": [], "noop": list(ids)}

    async def orders(self, status="OPEN", **params):
        return []

    async def order(self, oid, hash_=""):
        return None

    async def positions(self):
        return []


class FakeChain:
    async def usdt_balance(self, owner=None):
        return 3812 * WEI

    async def bnb_balance(self, owner=None):
        return 10 ** 17

    async def allowance(self, key, owner=None):
        return 10 ** 30


async def live_bot(tmp: str):
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "WEB_CONTROL_KEY": KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k", "SIM_MARKETS": "all",
           "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREOPEN_15M": "on", "PREOPEN_DB": str(pathlib.Path(tmp, "preopen.db")),
           "PREOPEN_MARKETS": "btc,eth,bnb,btc5,eth5,btc1h,xau,skhynix,mu,nvda,meta,tsm", "PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "30",
           "PREOPEN_LEVELS": "43x160", "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "2", "PREOPEN_AHEAD_MINUTES": "1440",
           "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "250", "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "1000", "PREOPEN_XAU15_MAX_DAILY_LOSS_USD": "off"}
    now = int(time.time() * 1000)
    bot = L.LiveBot(m.Config.from_env(env), m.Store(":memory:"), Clock(now), None)
    bot.live.api, bot.live.chain = FakeApi(), FakeChain()
    try:
        await bot.live_prepare()
    except Exception:
        pass
    ctl = P.Controller(bot)
    day = ctl.beijing_day()
    figures = {"BTC-5M": -612.4, "ETH-15M": -263.5, "BNB-15M": -12.0, "XAU-15M": -310.0, "NVDA-15M": -245.5, "MU-15M": 23.5}
    rows = []
    for i, (card, pnl) in enumerate(figures.items()):
        row = settled(f"w{i}", card, now - 600_000, pnl)
        row["accounted_day"] = day
        rows.append(row)
    ctl.ledger.save_many(rows)
    bot.preopen = ctl
    ctl.check_card_stops(now)
    return bot, ctl, now


async def the_block() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        bot, ctl, now = await live_bot(tmp)
        assert ctl.cards_stopped() == ["ETH 15 分钟"], ctl.cards_stopped()
        block = bot.preopen_page()
        assert block["card_stops"] == ["ETH 15 分钟"] and block["card_day"]["pnl"]["BTC-5M"] == -612.4 and list(block["card_day"]["stops"]) == ["ETH-15M"], block
        data = bot.control_payload()
        json.dumps(data)
        assert data["preopen"]["card_day"] == block["card_day"] and len(data["card_lines"]) == 29
        ctl.ledger.close()
        bot.store.close()
    print("block ok")


# --- the page -------------------------------------------------------------------------------------------------------------------------
async def until(test, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if await test():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"waited {seconds:g}s")


async def the_page() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        bot, ctl, now = await live_bot(tmp)
        web = m.WebServer(bot, 0, TOKEN)
        bot.web = web
        port = await web.start()
        url = f"http://127.0.0.1:{port}/p/{TOKEN}/control"
        sent: list[dict] = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                # --- a desk: four columns; the choices; a sum typed; cards ticked and set together ----------------------------------
                page = await browser.new_page(viewport={"width": 900, "height": 1000})
                errors: list = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.method == "POST" and r.url.endswith("/control") else None)
                await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
                await page.goto(url)
                await page.wait_for_selector("#cardlines .cl-row", timeout=20000)
                row = lambda stem: f'#cardlines .cl-row[data-key="{LINE(stem)}"]'
                facts = await page.evaluate("""() => {const rows=[...document.querySelectorAll('#cardlines .cl-list')[0].querySelectorAll('.cl-row')];
                  return {names: rows.map(r => r.querySelector('.cl-name').textContent),
                          head: document.querySelector('#cardlines .cl-head').textContent,
                          more: document.querySelector('#cardlines details.cl-more summary').textContent,
                          hidden: document.querySelectorAll('#cardlines details.cl-more .cl-row').length,
                          opts: [...document.querySelector('#cardlines .cl-row select').options].map(o => [o.value, o.text]),
                          tops: ['.cl-name', '.cl-day', '.cl-now', '.cl-set'].map(q => Math.round(rows[0].querySelector(q).getBoundingClientRect().top)),
                          lineShown: getComputedStyle(rows[0].querySelector('.cl-line')).display}}""")
                quoted = [r["name"] for r in bot.control_payload()["card_lines"] if r["on"]]
                assert facts["names"] == quoted and facts["hidden"] == 29 - len(quoted), facts
                assert facts["head"] == f"按市场设置{len(quoted)} 张在挂 · 1 张用自己的线 · 1 张不停 · 今天已停 1 张", facts["head"]
                assert facts["more"].startswith(f"没在挂的卡（{29 - len(quoted)} 张）"), facts["more"]
                assert facts["opts"] == [["0", "跟所有卡 $250"], ["off", "不停这张卡"], ["50", "$50"], ["100", "$100"], ["200", "$200"], ["300", "$300"],
                                         ["500", "$500"], ["1000", "$1,000"], ["custom", "自定义…"]], facts["opts"]
                assert max(facts["tops"]) - min(facts["tops"]) <= 12 and facts["lineShown"] != "none", ("a wide row: one line", facts["tops"])
                stop = await page.eval_on_selector(row("ETH15"), "e => [e.className, e.querySelector('.cl-now').textContent, e.querySelector('.cl-day').textContent]")
                assert "stop" in stop[0] and "已停 " in stop[1] and stop[2] == "今天 −$263.50", stop
                btc5 = await page.eval_on_selector(row("BTC5"), "e => [e.className, e.querySelector('.cl-now').textContent, e.querySelector('select').value]")
                assert "own" in btc5[0] and btc5[1].startswith("线 $1,000自己的再亏 $388 停") and btc5[2] == "1000", btc5
                xau = await page.eval_on_selector(row("XAU15"), "e => [e.querySelector('.cl-now').textContent, e.querySelector('select').value]")
                assert xau == ["不停这张卡不设线", "off"], xau
                nvda = await page.eval_on_selector(row("NVDA15"), "e => e.querySelector('.cl-now').textContent")
                assert nvda == "线 $250跟所有卡再亏 $4.50 停", nvda  # (under $10 off: to the cent — whole dollars above; nearer than 30% of the line: warned)
                assert await page.eval_on_selector(row("NVDA15"), "e => e.querySelector('.cl-now .badge.warn') !== null")
                # a choice of the list: saved at once
                await page.select_option(f"{row('BNB15')} select", "300")
                await until(lambda: page.eval_on_selector(row("BNB15"), "e => e.querySelector('select').value === '300' && e.className.includes('own')"))
                assert sent[-1] == {"key": KEY, "action": "set", "values": {LINE("BNB15"): "300"}}, sent[-1]
                assert dict(bot.config.preopen_card_loss_lines)["BNB-15M"] == 300.0
                # a card's own line saved here marks every card's card as changed (its tab's 改 count, 已改)
                assert await page.eval_on_selector('#cards .set[data-key="PREOPEN_CARD_MAX_DAILY_LOSS_USD"]', "e => e.classList.contains('changed')")
                # a list open is not drawn away under the hand by the page's five-second redraw (a box ticked is no reason to hold it) —
                # a redraw that has something new to show (1.155.27: one with nothing new draws nothing: setSig)
                held = await page.evaluate("""() => {const s=document.querySelector('#cardlines .cl-row select');s.focus();setSig="";render();
                  const kept=document.querySelector('#cardlines .cl-row select')===s;s.blur();
                  const b=document.querySelector('#cardlines .cl-row input[data-part=pick]');b.focus();setSig="";render();
                  return [kept, document.querySelector('#cardlines .cl-row input[data-part=pick]')!==b]}""")
                assert held == [True, True], held
                # 自定义…: a field, Enter saves; then the list shows the sum
                n = len(sent)
                await page.select_option(f"{row('ETH5')} select", "custom")
                await page.wait_for_selector(f"{row('ETH5')} input[data-part=in]")
                assert await page.evaluate("document.activeElement && document.activeElement.dataset.part") == "in"
                await page.keyboard.type("abc")
                await page.keyboard.press("Enter")
                await until(lambda: page.evaluate("document.getElementById('toast').textContent.includes('填一个大于 0 的金额')"))
                assert len(sent) == n, "nothing sent for a sum that is none"
                await page.fill(f"{row('ETH5')} input[data-part=in]", "$75")
                await page.press(f"{row('ETH5')} input[data-part=in]", "Enter")
                await until(lambda: page.eval_on_selector(row("ETH5"), "e => e.querySelector('select').value === '75' && !e.querySelector('input[data-part=in]')"))
                assert sent[-1]["values"] == {LINE("ETH5"): "75"} and dict(bot.config.preopen_card_loss_lines)["ETH-5M"] == 75.0, sent[-1]
                assert await page.eval_on_selector(f"{row('ETH5')} select", "s => s.options[s.selectedIndex].text") == "$75"
                # 美股 at a tap, then 不停这张卡 for them all — one save
                await page.click('#cardlines button[data-g="us"]')
                us = [r["key"] for r in bot.control_payload()["card_lines"] if r["on"] and r["group"] == "us"]

                async def counted() -> bool:
                    return await page.evaluate("document.querySelector('#cardlines .cl-n').textContent") == f"已勾 {len(us)} 张，都设成"
                await until(counted)
                ticked = await page.eval_on_selector_all("#cardlines .cl-row input[data-part=pick]", "els => els.filter(e => e.checked).map(e => e.closest('.cl-row').dataset.key)")
                assert sorted(ticked) == sorted(us), (ticked, us)
                await page.select_option("#cardlines select[data-part=bsel]", "off")
                n = len(sent)
                await page.click("#cardlines button[data-part=bgo]")
                await until(lambda: page.evaluate("[...document.querySelectorAll('#cardlines .cl-row input[data-part=pick]')].every(e => !e.checked)"))
                assert len(sent) == n + 1 and sent[-1]["values"] == {k: "off" for k in us}, sent[n:]
                lines = dict(bot.config.preopen_card_loss_lines)
                assert all(lines[r["card"]] == 0.0 for r in bot.control_payload()["card_lines"] if r["key"] in us)
                # a box ticked by hand, then 自定义 for the bulk: a sum typed
                await page.check(f"{row('SKHYNIX15')} input[data-part=pick]")
                await page.select_option("#cardlines select[data-part=bsel]", "custom")
                await page.fill("#cardlines input[data-part=bin]", "120")
                await page.click("#cardlines button[data-part=bgo]")
                await until(lambda: page.eval_on_selector(row("SKHYNIX15"), "e => e.querySelector('select').value === '120'"))
                assert sent[-1]["values"] == {LINE("SKHYNIX15"): "120"}, sent[-1]
                # back to every card's line: 0
                await page.select_option(f"{row('BNB15')} select", "0")
                await until(lambda: page.eval_on_selector(row("BNB15"), "e => e.querySelector('select').value === '0' && !e.className.includes('own')"))
                assert "BNB-15M" not in dict(bot.config.preopen_card_loss_lines)
                # a card's name in the search finds the table; the card's tab has no line
                await page.fill("#setq", "英伟达")
                await until(lambda: page.evaluate("!!document.querySelector('#cards .set[data-key=\"PREOPEN_CARD_MAX_DAILY_LOSS_USD\"] #cardlines')"))
                await page.fill("#setq", "")
                await page.click('#gtabs .gtab[data-tab="预挂5"]')
                assert await page.eval_on_selector_all('#cards .set', "els => els.map(e => e.dataset.key).filter(k => k.endsWith('_MAX_DAILY_LOSS_USD'))") == []
                assert not errors, errors
                await page.close()
                # --- a phone: two lines a card, nothing wider than the screen -----------------------------------------------------
                ctx = await browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=1)
                phone = await ctx.new_page()
                phone.on("pageerror", lambda e: errors.append(str(e)))
                await phone.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
                await phone.goto(url)
                await phone.wait_for_selector("#cardlines .cl-row", timeout=20000)
                shape = await phone.evaluate("""() => {const d=document.documentElement,r=document.querySelector('#cardlines .cl-row');const top=q=>Math.round(r.querySelector(q).getBoundingClientRect().top);
                  return {scroll: d.scrollWidth - d.clientWidth, name: top('.cl-name'), set: top('.cl-set'), day: top('.cl-day'),
                          line: getComputedStyle(r.querySelector('.cl-line')).display, select: Math.round(r.querySelector('select').getBoundingClientRect().height),
                          wide: [...document.querySelectorAll('#cardlines .cl-row')].filter(x => x.scrollWidth > x.clientWidth + 1).length}}""")
                assert shape["scroll"] <= 0 and shape["wide"] == 0, shape
                assert abs(shape["name"] - shape["set"]) <= 12 and shape["day"] > shape["name"] + 15 and shape["line"] == "none", shape
                assert shape["select"] >= 38, shape  # (a thumb's: 38px and more on a touch screen)
                assert not errors, errors
                await ctx.close()
                # --- a wide desk: since 1.155.27 (the seventh outside audit, A2) the settings across the page — four columns, a card a
                # line, as on a desk of 900 (they stood in one of two columns, a narrow box beside thousands of pixels of nothing) ------
                desk = await browser.new_page(viewport={"width": 1280, "height": 900})
                await desk.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');localStorage.setItem('ctlsettab','预挂')")
                await desk.goto(url)
                await desk.wait_for_selector("#cardlines .cl-row", timeout=20000)
                shape = await desk.evaluate("""() => {const r=document.querySelector('#cardlines .cl-row');const top=q=>Math.round(r.querySelector(q).getBoundingClientRect().top);
                  return {box: Math.round(document.getElementById('cardlines').getBoundingClientRect().width), name: top('.cl-name'), set: top('.cl-set'),
                          day: top('.cl-day'), line: getComputedStyle(r.querySelector('.cl-line')).display}}""")
                assert shape["box"] > 1100 and abs(shape["name"] - shape["set"]) <= 12 and abs(shape["day"] - shape["name"]) <= 12 and shape["line"] != "none", shape
                await desk.close()
                await browser.close()
        finally:
            await web.stop()
            ctl.ledger.close()
            bot.store.close()
    print("page ok")


async def main() -> None:
    the_settings()
    the_payload()
    await the_mode()
    await the_block()
    await the_page()
    print("CARD_LINES_OK")


if __name__ == "__main__":  # (test_page_taps uses its live bot)
    asyncio.run(main())
