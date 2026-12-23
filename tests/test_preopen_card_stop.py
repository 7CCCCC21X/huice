"""1.155.24 — each card's own daily loss line in the pre-open mode (the owner, 12-15, with a photograph of the control page's 预挂
group, the cards with settings of their own and the whole list of cards marked: "然后这些没单独设置的市场 / 加个各个市场的止损，
防止被操控").

- PREOPEN_CARD_MAX_DAILY_LOSS_USD (0, the default: none): the line every card has, each card judged by its own settled pre-open P&L
  of the Beijing day (Ledger.day_pnl_by_card — the mode's day figure, by card). A card at or under −line is stopped alone: its
  windows that start before the day's end are withdrawn by the cancellation loop (a free withdrawal) and not quoted; every other
  card goes on, and so do that card's windows of the next day (the resting ones stay, new listings are placed).
- A card picked to have settings of its own (PREOPEN_OWN_MARKETS) may set its own line on its tab
  (PREOPEN_<card>_MAX_DAILY_LOSS_USD; 0 = every card's). A card not picked has none of its own in force. 1.155.25: any card's own
  line is read, picked or not, set in a table under every card's line (off: none for that card) — tests/test_card_lines.py.
- As the mode's own line (1.155.12): held for the rest of the day — a later win of that card, a lowered line, a restart, the page's
  恢复 do not lift it; the card's line set to 0, or raised past both the line it tripped at and the card's loss, does, at once and
  said; raised but not past the loss, it stays stopped at the new line. The next Beijing day starts afresh, without a word.
- /preopen, the control page (its 今日 row, the resume's question) and /live resume say which cards are stopped.

Run: python tests/test_preopen_card_stop.py
"""
import asyncio
import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp  # (its fakes: the API, the chain, a market)

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
TR = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), TR)
make_bot = TR["make_bot"]


def bj(day: int, hour: int, minute: int = 0, second: int = 0) -> int:
    """A moment of November 2026 in Beijing, in ms."""
    return int(dt.datetime(2026, 11, day, hour, minute, second, tzinfo=m.BEIJING).timestamp() * 1000)


T = bj(9, 23, 20)  # a Monday night: an hour ahead holds each card's 23:30 and 23:45 (today's) and its 00:00 and 00:15 (tomorrow's)
NIGHT = [bj(9, 23, 30), bj(9, 23, 45), bj(10, 0, 0), bj(10, 0, 15)]
E = bj(9, 22, 20)  # ...and an hour earlier: 22:30, 22:45, 23:00 and 23:15, all four today's
EVENING = [bj(9, 22, 30), bj(9, 22, 45), bj(9, 23, 0), bj(9, 23, 15)]
TODAY, TOMORROW = "2026-11-09", "2026-11-10"
MIDNIGHT = bj(10, 0, 0)


def slug(stem: str, at: int) -> str:
    return f"{stem}-updown-15m-{at // 1000}"


def markets(starts: list[int]) -> list[dict]:
    return [tp.market(stem, at, 100 + 10 * i + k) for i, stem in enumerate(("btc", "eth")) for k, at in enumerate(starts)]


def day_of(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).date().isoformat()


def settled(name: str, card: str, ms: int, pnl: float, late: list | None = None) -> dict:
    """A pre-open pair of ``card`` settled on the Beijing day of ``ms`` with ``pnl`` (``late``: its P&L changes learned on later days)."""
    orders = {side: {"hash": f"0x{name}{side}", "id": f"{name}-{side}", "state": "final", "index_set": index_set, "filled": 20.0 if side == "up" else 0.0,
                     "body": {"data": {"order": {"hash": f"0x{name}{side}", "tokenId": f"{name}{side}", "side": 0,
                                                 "makerAmount": str(L.to_wei(9.8)), "takerAmount": str(L.to_wei(20))}}}}
              for side, index_set in (("up", 2), ("down", 1))}
    return {"slug": name, "key": card, "window": name, "level": 0, "attempt": 0, "price": "0.49", "shares": "20", "phase": "closed",
            "accounted": True, "accounted_day": day_of(ms), "result": "down", "pnl": pnl, "start_ms": ms - 3_600_000,
            "cancel_ms": ms - 3_620_000, "expiry_ms": ms - 3_610_000, "market_id": "777", "name": name, "orders": orders,
            **({"late": late} if late else {})}


def controller(rows=None, now: int = T, **env):
    """The pre-open test suite's controller (test_preopen.controller) at a moment of its own, two crypto cards quoted (BTC and ETH
    15-minute: no exchange hours), the day's stop of all three and the mode's own line off — the owner's notices kept, with their keys."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "STATE_DB": ":memory:", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64,
                             "LIVE_MAX_OPEN_USD": "7000", "PREOPEN_OPEN_QUIET_MINUTES": "0", "PREOPEN_MARKETS": "btc,eth", "PREOPEN_SHARES": "10",
                             "PREOPEN_AHEAD_MINUTES": "60", "LIVE_MAX_DAILY_LOSS_USD": "0", **env})
    clock = types.SimpleNamespace(ms=now)
    wallet = types.SimpleNamespace(maker="0x" + "1" * 40,
                                   sign_order=lambda order, *flags: ("0x" + hashlib.sha256(json.dumps(order, sort_keys=True).encode()).hexdigest(), "0xsignature"))
    owner = types.SimpleNamespace(config=cfg, market=types.SimpleNamespace(now_ms=lambda: clock.ms), stopping=asyncio.Event(),
                                  live=types.SimpleNamespace(wallet=wallet, chain=tp.Chain(), ready=True, api=types.SimpleNamespace(blocked_until=0.0)),
                                  live_paused=lambda: "", live_killed=lambda: "", live_exposure=lambda trades: 0.,
                                  sim_trades=lambda: {}, live_daily_pnl=lambda trades, now: 0., note_keys=[])
    ctl = P.Controller(owner)
    api = tp.Api(ctl, rows if rows is not None else [tp.market("btc", now + 3_600_000)])
    ctl.api = ctl.cancel_api = api
    ctl.account_at, ctl.balance = now, 10000.
    notes: list[str] = []
    owner.live_notify = lambda text, key="": (notes.append(text), owner.note_keys.append(key)) and True
    return ctl, api, clock, notes


def set_lines(ctl, general: float | None = None, own: dict | None = None) -> None:
    """The control page saving a line: the bot's configuration replaced (Bot.apply_config), no controller restarted."""
    change = {} if general is None else {"preopen_card_max_daily_loss_usd": float(general)}
    if own is not None:
        change["preopen_card_loss_lines"] = tuple((k, float(v)) for k, v in own.items())
    ctl.owner.config = dataclasses.replace(ctl.owner.config, **change)


async def until(cond, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"waited {timeout:g}s")


async def loop_until(ctl, cond) -> None:
    """The cancellation loop run until ``cond`` holds (ended for the test: the mode itself goes on)."""
    task = asyncio.create_task(ctl.cancellation_loop())
    try:
        await until(cond)
    finally:
        ctl.stop.set()
        await asyncio.gather(task, return_exceptions=True)
        ctl.stop.clear()


async def read_back(ctl, clock) -> None:
    """The withdrawn pairs' final records read, a minute on (LATE_FILL_MS): accounted — free to be quoted again."""
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    waiting = [x["slug"] for x in ctl.ledger.rows.values() if not x.get("accounted") and x["phase"] != "active"]
    clock.ms = max(clock.ms, *(int(ctl.ledger.rows[s].get("retry_ms") or 0) for s in waiting))
    for s in waiting:
        ctl.bookkeep(ctl.ledger.rows[s])
        ctl.launch_reconcile(ctl.ledger.rows[s])
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert waiting and all(ctl.ledger.rows[s].get("accounted") for s in waiting), "the withdrawn pairs cleared"


async def quote_all(ctl, full: bool = True) -> tuple[list[str], list[str]]:
    """One discovery pass (a full scan unless told), every queued level put to place_pair as the placement workers would (as
    test_preopen_loss_line's): the windows placed, and those held back ("held": the worker parks them, nothing sent)."""
    ctl.full_scan_ms = 0 if full else ctl.now()
    await ctl.discover()
    for name, (_, c) in list(ctl.parked.items()):  # (a listing's deeper levels, their wait over)
        if c.pop("deep_wait", None):
            del ctl.parked[name]
            ctl.queue.put_nowait((P.queue_rank(c), name, c))
    placed, held = [], []
    while not ctl.queue.empty():
        _, _, c = ctl.queue.get_nowait()
        ctl.account_at = ctl.now()
        got = await ctl.place_pair(c)
        assert got in ("", "held"), (c["slug"], got)
        ctl.queued.discard(c["slug"])
        (held if got else placed).append(c["slug"])
    return sorted(placed), sorted(held)


async def finish(ctl) -> None:
    await tp.PreopenTests.finish(None, ctl)


def stop_note(name: str, pnl: str, line: str, how: str) -> str:
    return (f"🛑 开盘前预挂：{name}今天预挂已结算 {pnl}，到了这张卡的当日止损线 {line}——只停这张卡：它今天开场的挂单撤掉、今天不再挂"
            "（撤单以 Predict 的确认为准；已成交的等结果照常结算），明天（北京时间 0 点以后）开场的场次留着不动；别的卡照常。"
            f"想今天恢复这张卡：{how}，保存后马上恢复；不改的话北京时间 0 点自动恢复。")


def how_own(name: str, loss: str) -> str:
    """How a card stopped by a line of its own is let go today (1.155.25: its row of the table under every card's line)."""
    return f"在控制台“预挂”一组“每张卡的当日止损线”下面的表里，把{name}那一行改成大于 {loss}（这张卡今天已亏的数）的金额或“不停这张卡”"


def how_all(name: str, loss: str) -> str:
    """...and one stopped by every card's line: its row, or that line, which is every card's (1.155.25: a card's own line is any
    card's, picked or not — no card is picked first)."""
    return how_own(name, loss) + f"；也可以把共用的那条线改到大于 {loss} 或改成 0（那条线管所有卡）"


def lift_note(name: str, line: str, pnl: str, again: str = "") -> str:
    return (f"▶️ 开盘前预挂：{name}的止损已解除——这张卡的当日止损线现在是 {line}，它今天预挂已结算 {pnl}；恢复挂这张卡，"
            "撤掉的场次还没到“距开场不足几秒不再新挂”的会重新挂" + (f"。这张卡今天再亏到 {again} 会再停" if again else ""))


# --- the settings: every card's line, a picked card's own, the control page's cards -------------------------------------------------
def the_settings() -> None:
    base = {"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on"}
    fields = m.Config.__dataclass_fields__
    assert fields["preopen_card_max_daily_loss_usd"].default == 0.0 and fields["preopen_card_loss_lines"].default == ()
    c = m.Config.from_env(base)
    assert c.preopen_card_max_daily_loss_usd == 0.0 and c.preopen_card_loss_lines == ()
    # every card's; a card's own — 0 and empty are none of its own; 1.155.25: any card's, picked or not (ETH hourly's 70 read, as BTC
    # 15-minute's; until then a card had to be picked — the six unless told — and what was set for another was not read)
    c = m.Config.from_env({**base, "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "50.5", "PREOPEN_BTC15_MAX_DAILY_LOSS_USD": "30", "PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "0",
                           "PREOPEN_BNB5_MAX_DAILY_LOSS_USD": " ", "PREOPEN_ETH1H_MAX_DAILY_LOSS_USD": "70"})
    assert c.preopen_card_max_daily_loss_usd == 50.5 and c.preopen_card_loss_lines == (("BTC-15M", 30.0), ("ETH-1H", 70.0)), c.preopen_card_loss_lines
    c = m.Config.from_env({**base, "PREOPEN_OWN_MARKETS": "eth1h,btc5", "PREOPEN_BTC15_MAX_DAILY_LOSS_USD": "30", "PREOPEN_ETH1H_MAX_DAILY_LOSS_USD": "70",
                           "PREOPEN_BTC5_MAX_DAILY_LOSS_USD": "12.5"})
    assert c.preopen_card_loss_lines == (("BTC-5M", 12.5), ("BTC-15M", 30.0), ("ETH-1H", 70.0)), c.preopen_card_loss_lines  # (the table's order; BTC 15-minute's read, not picked or not)
    for name, bad in [("PREOPEN_CARD_MAX_DAILY_LOSS_USD", x) for x in ("-1", "abc", "1e12")] + [("PREOPEN_BTC15_MAX_DAILY_LOSS_USD", x) for x in ("-1", "abc", "1e12")]:
        try:
            m.Config.from_env({**base, name: bad})
        except ValueError as error:
            assert name in str(error), error
        else:
            raise AssertionError((name, bad))
    # the control page: every card's line right after the mode's own; each of the 29 cards' own the last of its eight, in its group
    keys = [k for k, _, _ in m.CONTROL_KEYS]
    words = {k: (label, hint) for k, label, hint in m.CONTROL_KEYS}
    assert keys.index("PREOPEN_CARD_MAX_DAILY_LOSS_USD") == keys.index("PREOPEN_MAX_DAILY_LOSS_USD") + 1
    label, hint = words["PREOPEN_CARD_MAX_DAILY_LOSS_USD"]
    assert label == "每张卡的当日止损线（$）" and hint.startswith("0 = 不设（默认）。每张卡各算各的：") and hint.endswith("哪条先到按哪条（1.155.24）"), hint
    for part in ("就只停这张卡——它今天开场的挂单撤掉、今天不再挂，别的卡照常", "它明天（北京时间 0 点以后）开场的场次留着不撤", "所以实际亏的会比这条线多，一般多出一两场的量。"
                 "日卡一天只有一场，这条线基本停不到它；跨北京时间 0 点的盘（美股夜里那段）0 点起重新算。",
                 "在下面“按市场设置”的表里给它单独选（不停 / 一个金额）或自定义（1.155.25）"):
        assert part in hint, part
    assert m.CONTROL_FORMS["PREOPEN_CARD_MAX_DAILY_LOSS_USD"] == {"kind": "number", "group": "预挂", "presets": ["0", "20", "50", "100", "200", "300"],
                                                                 "unit": "$", "zero": "不设"}
    table, cards = m.preopen_own_table(), m.preopen_own_setting_cards()
    assert len(table) == 29 and "MAX_DAILY_LOSS_USD" not in m.PREOPEN_OWN_PARTS and len(m.PREOPEN_OWN_PARTS) == 7  # (1.155.25: none of a card's own)
    for card, stem, name, group in table:
        key = f"PREOPEN_{stem}_MAX_DAILY_LOSS_USD"
        label, hint = words[key]
        assert label == f"{name}：当日止损线（$）" and hint.startswith(f"只管 {name}卡（1.155.24）：在“预挂”一组“每张卡的当日止损线”下面的表里，{name}那一行（1.155.25）。"), (key, label, hint)
        assert "1～100000000 = 这张卡自己的线：北京时间当天预挂已结算亏到这个数，就只停它——今天开场的挂单撤掉、今天不再挂，别的卡照常，明天开场的场次留着。" in hint, hint
        # (a daily card has one window a day: nothing of the day is left to stop — said on its card)
        assert hint.endswith("。日卡一天只有一场：这条线基本停不到它") == (card in ("BTC-1D", "ETH-1D", "BNB-1D")), (key, hint)
        assert keys.index(key) == keys.index(f"PREOPEN_{stem}_AHEAD_MINUTES") + 1, key
        # (1.155.25: a row of the table under every card's line — whatever group it was listed with; a card's own no more: no pick wakes it)
        assert m.CONTROL_FORMS[key] == {"kind": "cardline", "group": "预挂", "presets": ["0", "off", "50", "100", "200", "300", "500", "1000"], "unit": "$",
                                        "zero": "跟所有卡一样", "captions": {"off": "不停这张卡"}}, (key, m.CONTROL_FORMS[key])
        assert key not in cards, key
    page = m.CONTROL_PAGE
    for part in ('"PREOPEN_CARD_MAX_DAILY_LOSS_USD"', "；每张卡各自的当日止损线 ", "也不会因此恢复——各自亏到了这张卡的当日止损线", "今天各自亏到了这张卡的当日止损线"):
        assert part in page, part
    assert P.day_end_ms(TODAY) == MIDNIGHT and P.day_end_ms("") == 0 == P.day_end_ms("yesterday")
    assert P.card_name("BTC-15M") == "BTC 15 分钟" and P.card_name("XAU-15M") == "黄金 15 分钟" and P.card_name("NEW-1M") == "NEW-1M"


# --- the day's figure, by card ------------------------------------------------------------------------------------------------------
async def the_day_by_card() -> None:
    ctl, api, clock, notes = controller()
    led = ctl.ledger
    assert led.day_pnl_by_card(TODAY) == {}
    led.save(settled("a", "BTC-15M", T, -30.0))
    led.save(settled("b", "ETH-15M", T, -20.0))
    led.save(settled("c", "BTC-15M", T, -25.5))
    led.save(settled("d", "BTC-5M", T, 4.25))
    led.save(settled("e", "BTC-15M", T - P.core.DAY_MS, -99.0))  # yesterday's
    # ...and a pair of yesterday's whose fills were read later: −$12 in all — −$7 yesterday, −$3 of it learned (and counted) today,
    # −$2 tomorrow: each day its own part
    led.save(settled("f", "ETH-15M", T - P.core.DAY_MS, -12.0, late=[{"day": TODAY, "pnl": -3.0, "at": T}, {"day": TOMORROW, "pnl": -2.0, "at": T}]))
    led.save(settled("g", "BNB-15M", T, 0.0))  # nothing won or lost: no figure of its card
    today, eve = led.day_pnl_by_card(TODAY), led.day_pnl_by_card("2026-11-08")
    assert today == {"BTC-15M": -55.5, "ETH-15M": -23.0, "BTC-5M": 4.25}, today
    assert eve == {"BTC-15M": -99.0, "ETH-15M": -7.0}, eve
    assert sum(today.values()) == led.day_pnl(TODAY) == -74.25 and sum(eve.values()) == led.day_pnl("2026-11-08") == -106.0
    assert led.day_pnl_by_card(TOMORROW) == {"ETH-15M": -2.0} and led.day_pnl(TOMORROW) == -2.0 and led.day_pnl_by_card("2026-11-11") == {}
    # a record whose day was changed in memory and is not saved yet (the index files it under the old day still): judged by what
    # it says now, as day_pnl judges it — the cards together are the day's figure at every moment
    led.rows["c"]["accounted_day"] = "2026-11-08"
    today = led.day_pnl_by_card(TODAY)
    assert today == {"BTC-15M": -30.0, "ETH-15M": -23.0, "BTC-5M": 4.25} and sum(today.values()) == led.day_pnl(TODAY) == -48.75, today
    await finish(ctl)


# --- no line: nothing --------------------------------------------------------------------------------------------------------------
async def off_by_default() -> None:
    ctl, api, clock, notes = controller()
    assert ctl.card_lines() == (0.0, {})
    ctl.ledger.save(settled("a", "BTC-15M", clock.ms, -500.0))
    asked: list[str] = []
    real = ctl.ledger.day_pnl_by_card
    ctl.ledger.day_pnl_by_card = lambda day: asked.append(day) or real(day)
    ctl.check_card_stops(clock.ms)
    assert asked == [], "no line and no card stopped: the day is not summed by card (twice a second, from the cancellation loop)"
    assert ctl.card_stops == {} and ctl.card_stop_until == {} and ctl.cards_stopped() == [] and notes == []
    assert not ctl.card_stopped("BTC-15M", clock.ms + 600_000) and ctl.due(clock.ms) == []
    assert ctl.card_loss_text() == "" and "单张卡止损" not in ctl.status()
    await finish(ctl)


# --- a card at its line: that card alone, its windows of the day alone -----------------------------------------------------------------
async def one_card_stops_alone() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    placed, held = await quote_all(ctl)
    assert placed == sorted(slug(s, at) for s in ("btc", "eth") for at in NIGHT) and held == [], (placed, held)
    assert ctl.unplaced() == (0, 0, 0.0)
    rows = ctl.ledger.rows
    btc_today, btc_next = [slug("btc", at) for at in NIGHT[:2]], [slug("btc", at) for at in NIGHT[2:]]
    eth_all = [slug("eth", at) for at in NIGHT]
    ids = lambda names: sorted(o["id"] for s in names for o in rows[s]["orders"].values())
    doomed = ids(btc_today)
    assert len(doomed) == 4 and all(rows[s]["key"] == "BTC-15M" for s in btc_today + btc_next) and all(rows[s]["key"] == "ETH-15M" for s in eth_all)
    # BTC −$30 and ETH −$20 settled today: neither at the $50 line — nothing stopped, /preopen says how far each is
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -30.0))
    ctl.ledger.save(settled("s2", "ETH-15M", clock.ms, -20.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and notes == [] and ctl.due(clock.ms) == []
    assert ("\n单张卡止损：每张卡当日止损线 $50；今天没有卡停；离线最近的：BTC 15 分钟 今天 −$30.00（再亏 $20.00 就停它）、"
            "ETH 15 分钟 今天 −$20.00（再亏 $30.00 就停它）\n") in ctl.status() + "\n", ctl.card_loss_text()
    # ...and /preopen check says the same line; lines set and no card stopped is nothing wrong
    assert ctl.check().splitlines()[0].endswith("：正常") and ctl.card_loss_text().strip() in ctl.check().splitlines(), ctl.check()
    # BTC −$55: BTC 15-minute alone is stopped — the mode is not (the two cards together are −$75: no line of the mode's is set)
    ctl.ledger.save(settled("s3", "BTC-15M", clock.ms, -25.0))
    assert ctl.due(clock.ms) == [], "judged by the cancellation loop (and at a loss booked: booked_at_once)"
    await loop_until(ctl, lambda: len(api.removed) >= 4 and len(notes) == 1)
    assert sorted(api.removed) == doomed, (api.removed, doomed)
    assert all(rows[s]["phase"] != "active" and rows[s]["reason"] == "到时撤单或真实交易暂停" and rows[s].get("free") for s in btc_today)
    assert not any(P.counts_against(rows[s]) for s in btc_today), "a free withdrawal: none of the window's attempts used up"
    assert all(rows[s]["phase"] == "active" for s in btc_next + eth_all), "the card's windows of tomorrow and the other card's rest on"
    assert ctl.due(clock.ms) == [] and ctl.withdrawing() == "" == ctl.blocked() == ctl.loss_stop()
    trip = {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T}}
    assert ctl.card_stops == trip and ctl.ledger.kept(P.CARD_STOP_KEY) == trip and ctl.card_stop_until == {"BTC-15M": MIDNIGHT}, ctl.card_stops
    assert ctl.cards_stopped() == ["BTC 15 分钟"]
    assert notes == [stop_note("BTC 15 分钟", "−$55.00", "$50", how_all("BTC 15 分钟", "$55"))], notes
    assert ctl.owner.note_keys == [f"preopen:card:stop:BTC-15M:{T}"], ctl.owner.note_keys
    writes: list[str] = []
    kept = ctl.ledger.kept
    ctl.ledger.kept = lambda name, value=None: (writes.append(name) if value is not None else None) or kept(name, value)
    ctl.check_card_stops(clock.ms + 500)
    ctl.ledger.kept = kept
    assert len(notes) == 1 and writes == [], "told once, written once: a pass that changes nothing writes nothing (twice a second)"
    said = ("\n单张卡止损：每张卡当日止损线 $50；今天已停（只停它自己，北京时间 0 点恢复，或改大它的线）：BTC 15 分钟（23:20 亏到 −$55.00，线 $50）；"
            "离线最近的：ETH 15 分钟 今天 −$20.00（再亏 $30.00 就停它）\n")
    assert said in ctl.status() + "\n" and ctl.status().startswith("开盘前自动预挂：运行\n"), ctl.card_loss_text()
    # ...and /preopen check: a card stopped is a thing to see there; its withdrawn windows are not counted as waiting to be placed
    # ("已发布未挂 2 场…补挂中" and the minutes that would take: they are not being placed)
    assert ctl.check().splitlines()[0].endswith("：有问题") and said.strip() in ctl.check().splitlines(), ctl.check()
    assert ctl.unplaced() == (0, 0, 0.0) and "已发布未挂" not in ctl.status(), ctl.unplaced()
    # the day's windows of the card are its windows that start before Beijing midnight
    assert ctl.card_stopped("BTC-15M", MIDNIGHT - 1) and not ctl.card_stopped("BTC-15M", MIDNIGHT) and not ctl.card_stopped("ETH-15M", NIGHT[0])
    # nothing of the card's day is quoted while it stands: the withdrawn pairs cleared (a minute on), a full pass asks Predict for
    # neither of the two windows and places nothing
    await read_back(ctl, clock)
    sent, asked = len(api.sent), len(api.calls)
    assert await quote_all(ctl) == ([], []) and len(api.sent) == sent
    assert not [c for c in api.calls[asked:] if any(s in c for s in btc_today)], api.calls[asked:]
    # raised past the $50 it tripped at, not past the card's loss (−$55 under −$52): it stays stopped, at the new line — said
    set_lines(ctl, 52)
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops["BTC-15M"] == {"day": TODAY, "line": 52.0, "pnl": -55.0, "at": clock.ms} and len(notes) == 2, ctl.card_stops
    assert notes[-1] == stop_note("BTC 15 分钟", "−$55.00", "$52", how_all("BTC 15 分钟", "$55")), notes[-1]
    # a win of the card settled since (a fill of before the stop): −$35, over the line again — held all the same
    ctl.ledger.save(settled("s4", "BTC-15M", clock.ms, 20.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops["BTC-15M"]["line"] == 52.0 and len(notes) == 2 and ctl.card_stopped("BTC-15M", NIGHT[0])
    assert "BTC 15 分钟（23:21 亏到 −$55.00，线 $52，现在 −$35.00）" in ctl.status(), ctl.card_loss_text()
    # a lowered line: still stopped, nothing kept anew (and nobody else at it: ETH is −$20 against $40)
    set_lines(ctl, 40)
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {"BTC-15M": {"day": TODAY, "line": 52.0, "pnl": -55.0, "at": clock.ms}} and len(notes) == 2
    # raised past the line it stands at ($52), the card's day (−$35) above the new one: lifted at once, said, nothing kept
    set_lines(ctl, 53)
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.ledger.kept(P.CARD_STOP_KEY) == {} and ctl.card_stop_until == {} and ctl.cards_stopped() == []
    assert notes[2:] == [lift_note("BTC 15 分钟", "$53", "−$35.00", again="−$53.00")], notes[2:]
    assert ctl.owner.note_keys[-1] == f"preopen:card:lift:BTC-15M:{clock.ms}"
    # ...and its two windows of today are quoted again (new orders, 23:30 still before its entry cutoff): waiting to be placed now
    assert ctl.unplaced()[:2] == (2, 2) and "\n已发布未挂：2 场 2 档" in ctl.status(), ctl.unplaced()
    first = {rows[s]["orders"]["up"]["hash"] for s in btc_today}
    assert await quote_all(ctl) == (btc_today, [])
    again = {rows[s]["orders"]["up"]["hash"] for s in btc_today if rows[s]["phase"] == "active"}
    assert len(again) == 2 and not again & first, "new orders"
    assert not set(P.window_strikes(rows.values())) & set(btc_today), "the stop counted against no window"
    # a further loss: −$53, at the new line — stopped again, told again, the two pairs due again
    ctl.ledger.save(settled("s5", "BTC-15M", clock.ms, -18.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops["BTC-15M"]["line"] == 53.0 and len(notes) == 4 and notes[-1] == stop_note("BTC 15 分钟", "−$53.00", "$53", how_all("BTC 15 分钟", "$53"))
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == btc_today
    # every card's line set to 0 (none): lifted at once
    set_lines(ctl, 0)
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.due(clock.ms) == [] and notes[4:] == [lift_note("BTC 15 分钟", "0（不设）", "−$53.00")], notes[4:]
    assert ctl.card_loss_text() == ""
    await finish(ctl)


# --- nothing new for a stopped card: not asked for, not read, not sent — and the cards beside it found as ever ---------------------------
async def nothing_new_for_a_stopped_card() -> None:
    for turn in (0, 1):  # (the pass's sentinel is the group's cards in turn: whichever of the two it would have been)
        ctl, api, clock, notes = controller(markets(EVENING), now=E, PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
        late = {slug(s, at) for s in ("btc", "eth") for at in EVENING[2:]}
        api.unlisted = set(late)  # 23:00 and 23:15 are not listed yet
        placed, _ = await quote_all(ctl)
        assert placed == sorted(slug(s, at) for s in ("btc", "eth") for at in EVENING[:2]), placed
        ctl.ledger.save(settled("lost", "BTC-15M", clock.ms, -60.0))
        ctl.check_card_stops(clock.ms)
        assert ctl.cards_stopped() == ["BTC 15 分钟"]
        # Predict lists 23:00 for both. A probe between the full scans reads one card of those listed together and the rest once
        # that one is seen listed: the stopped card is not that one — ETH's listing is found by this very pass, BTC's is not asked for
        api.unlisted -= {slug("btc", EVENING[2]), slug("eth", EVENING[2])}
        api.calls.clear()
        ctl.probe_turn = turn
        ctl.full_scan_ms = ctl.now()
        await ctl.discover()
        asked = [c.removeprefix("/categories/") for c in api.calls]
        assert slug("eth", EVENING[2]) in asked and not [a for a in asked if a.startswith("btc-")], (turn, asked)
        assert sorted(ctl.queued) == [slug("eth", EVENING[2])], (turn, sorted(ctl.queued))
        # a level of the stopped card that waited in the queue (found before the stop): dropped unread — no details read, nothing
        # signed or sent, no record and no word of a failure
        c = P.candidate(next(x for x in markets(EVENING) if x["categorySlug"] == slug("btc", EVENING[2])), clock.ms, ctl.owner.config, ctl.settings)
        assert c is not None and c["key"] == "BTC-15M" and c["slug"] not in ctl.ledger.rows
        reads: list[str] = []
        real = api.market

        async def market(mid):
            reads.append(mid)
            return await real(mid)
        api.market = market
        ctl.error, sent = "", len(api.sent)
        assert await ctl.place_pair(c) == "" and reads == [] and len(api.sent) == sent and ctl.error == "" and c["slug"] not in ctl.ledger.rows, (reads, ctl.error)
        # ...and a pair whose card's line trips while its orders wait their turn on the way out (ETH's here, −$60 booked as the
        # request is about to leave): refused at the last gate, neither side sent
        _, _, queued = ctl.queue.get_nowait()
        assert queued["slug"] == slug("eth", EVENING[2])

        async def trip():
            if "ETH-15M" not in ctl.card_stops:
                ctl.ledger.save(settled("lost2", "ETH-15M", clock.ms, -60.0))
                ctl.check_card_stops(clock.ms)
        api.before = trip
        await ctl.place_pair(queued)
        api.before = None
        assert len(api.sent) == sent, "neither side left"
        assert ctl.error.endswith("ETH 15 分钟今天亏到了这张卡的当日止损线 $50，今天不再挂这张卡"), ctl.error
        assert ctl.card_stop_text("ETH-15M") == "ETH 15 分钟今天亏到了这张卡的当日止损线 $50，今天不再挂这张卡"
        await finish(ctl)


# --- a stopped card's day goes a batch a pass: the soonest first, the other cards' cancel times looked at in between -------------------
async def a_day_in_rounds() -> None:
    ctl, api, clock, notes = controller(markets(EVENING), now=E, PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    # a batch: one round of the batch withdrawal's requests — BULK_WORKERS of them at Predict's measured size, two orders a pair
    assert P.BULK_WORKERS == 4 and ctl.card_stop_batch() == 40, "an account nothing is measured on yet: four requests of 20 ids"
    ctl._remove_limit = L.RemoveLimit(ok=99, cap=160, at=clock.ms)
    assert ctl.card_stop_batch() == 198, "the owner's (99 ids a request, 160 found too many): BTC 5-minute's 2,000 pairs in some eleven passes"
    ctl._remove_limit = L.RemoveLimit(ok=1, cap=2, at=clock.ms)
    assert ctl.card_stop_batch() == 2, "...and here one id a request: two pairs a pass"
    # the later windows are placed first (23:00 and 23:15 listed before 22:30 and 22:45): the records' order is not the windows'
    early = {slug(s, at) for s in ("btc", "eth") for at in EVENING[:2]}
    api.unlisted = set(early)
    placed, _ = await quote_all(ctl)
    assert placed == sorted(slug(s, at) for s in ("btc", "eth") for at in EVENING[2:]), placed
    api.unlisted = set()
    placed, _ = await quote_all(ctl)
    assert placed == sorted(early), placed
    rows = ctl.ledger.rows
    btc, eth = [slug("btc", at) for at in EVENING], [slug("eth", at) for at in EVENING]
    assert [p["slug"] for p in ctl.ledger.pending() if p["key"] == "BTC-15M"] == btc[2:] + btc[:2], "as placed"
    ctl.ledger.save(settled("lost", "BTC-15M", clock.ms, -60.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["BTC 15 分钟"] and len(notes) == 1
    # this pass: the card's two soonest windows; its other two wait for the next
    assert [p["slug"] for p in ctl.due(clock.ms)] == btc[:2], [p["slug"] for p in ctl.due(clock.ms)]
    # the mode itself withdrawing (a pause): every resting pair at once, as ever — the batch is the card's stop's alone
    ctl.owner.live_paused = lambda: "真实交易已暂停"
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == sorted(btc + eth)
    ctl.owner.live_paused = lambda: ""
    # a window at its cancel time is none of the batch: at 22:30's, BTC's and ETH's 22:30 go as every window at its cancel time
    # does, and the stopped card's next two with them
    clock.ms = rows[btc[0]]["cancel_ms"]
    assert rows[eth[0]]["cancel_ms"] == clock.ms and sorted(p["slug"] for p in ctl.due(clock.ms)) == sorted([btc[0], eth[0], btc[1], btc[2]])
    passes: list[list[str]] = []
    real = ctl.cancel_many

    async def cancel_many(pairs, *args, **kwargs):
        passes.append(sorted(p["slug"] for p in pairs))
        return await real(pairs, *args, **kwargs)
    ctl.cancel_many = cancel_many
    await loop_until(ctl, lambda: len(api.removed) >= 10)
    ctl.cancel_many = real
    # ...the loop's passes: the two at their cancel time, the card's next two beside them in a withdrawal of their own (1.155.44: theirs
    # has not a request of the card's to wait for), then the card's last window — ETH's later ones looked at in between
    assert passes == [sorted([btc[0], eth[0]]), sorted([btc[1], btc[2]]), [btc[3]]], passes
    ids = lambda names: sorted(o["id"] for s in names for o in rows[s]["orders"].values())
    assert sorted(api.removed) == ids(btc + eth[:1]) and len(api.removed) == 10, api.removed
    assert all(rows[s]["phase"] != "active" and rows[s]["reason"] == "到时撤单或真实交易暂停" and rows[s].get("free") for s in btc)
    assert all(rows[s]["phase"] == "active" for s in eth[1:]) and ctl.due(clock.ms) == [] and len(notes) == 1
    await finish(ctl)


# --- a card's own line (a card picked to have settings of its own) -------------------------------------------------------------------
async def a_line_of_its_own() -> None:
    # every card's $50; BTC 15-minute's own $100 (ETH hourly has none of its own here: 1.155.25 reads it, picked or not —
    # tests/test_card_lines.py — where 1.155.24 left it unread while the card was not picked)
    ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_BTC15_MAX_DAILY_LOSS_USD="100")
    assert ctl.card_lines() == (50.0, {"BTC-15M": 100.0})
    for name, card in (("a", "BTC-15M"), ("b", "ETH-15M"), ("c", "ETH-1H")):
        ctl.ledger.save(settled(name, card, clock.ms, -60.0 if card != "ETH-1H" else -20.0))
    ctl.check_card_stops(clock.ms)
    # BTC 15-minute −$60 goes on (its own $100); ETH 15-minute −$60 stops (every card's $50); ETH hourly −$20 goes on
    assert list(ctl.card_stops) == ["ETH-15M"] and notes == [stop_note("ETH 15 分钟", "−$60.00", "$50", how_all("ETH 15 分钟", "$60"))], notes
    assert ("\n单张卡止损：每张卡当日止损线 $50（BTC 15 分钟 $100 用自己的）；今天已停（只停它自己，北京时间 0 点恢复，或改大它的线）："
            "ETH 15 分钟（23:20 亏到 −$60.00，线 $50）；离线最近的：ETH 小时 今天 −$20.00（再亏 $30.00 就停它）、BTC 15 分钟 今天 −$60.00（再亏 $40.00 就停它）\n") \
        in ctl.status() + "\n", ctl.card_loss_text()
    # a card not picked at every card's line: let alone go on today by its row in the table (1.155.25: no pick first)
    ctl.ledger.save(settled("d", "ETH-1H", clock.ms, -35.0))
    ctl.check_card_stops(clock.ms)
    assert notes[1:] == [stop_note("ETH 小时", "−$55.00", "$50", how_all("ETH 小时", "$55"))], notes[1:]
    # BTC 15-minute at its own line: said with its own way out
    ctl.ledger.save(settled("e", "BTC-15M", clock.ms, -40.0))
    ctl.check_card_stops(clock.ms)
    assert notes[2:] == [stop_note("BTC 15 分钟", "−$100.00", "$100", how_own("BTC 15 分钟", "$100"))], notes[2:]
    assert ctl.cards_stopped() == ["BTC 15 分钟", "ETH 15 分钟", "ETH 小时"]  # (in the order of their keys)
    # its own line raised past its loss: BTC 15-minute alone is let go — the other two stand at every card's
    set_lines(ctl, own={"BTC-15M": 150})
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["ETH 15 分钟", "ETH 小时"] and notes[3:] == [lift_note("BTC 15 分钟", "$150", "−$100.00", again="−$150.00")], notes[3:]
    # ETH 15-minute given a line of its own past its loss: let go, every card's line as it was
    set_lines(ctl, own={"BTC-15M": 150, "ETH-15M": 61})
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["ETH 小时"] and notes[4:] == [lift_note("ETH 15 分钟", "$61", "−$60.00", again="−$61.00")], notes[4:]
    # ...and its own taken away again (0: every card's $50 holds for it, −$60 against it): stopped again
    set_lines(ctl, own={"BTC-15M": 150})
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["ETH 15 分钟", "ETH 小时"] and len(notes) == 6 and notes[-1].startswith("🛑 开盘前预挂：ETH 15 分钟今天预挂已结算 −$60.00")
    await finish(ctl)
    # a card's own line alone, none for every card: that card alone has one
    ctl, api, clock, notes = controller(PREOPEN_BTC15_MAX_DAILY_LOSS_USD="20")
    assert ctl.card_lines() == (0.0, {"BTC-15M": 20.0})
    ctl.ledger.save(settled("a", "BTC-15M", clock.ms, -25.0))
    ctl.ledger.save(settled("b", "ETH-15M", clock.ms, -500.0))
    ctl.check_card_stops(clock.ms)
    assert list(ctl.card_stops) == ["BTC-15M"] and len(notes) == 1
    assert ctl.card_loss_text() == ("\n单张卡止损：没设所有卡共用的线（BTC 15 分钟 $20 用自己的）；今天已停（只停它自己，北京时间 0 点恢复，或改大它的线）："
                                    "BTC 15 分钟（23:20 亏到 −$25.00，线 $20）"), ctl.card_loss_text()
    await finish(ctl)
    # the cards nearest their line: three of them, the nearest first — a card that is up today, and one with no line, are not among them
    ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_BTC15_MAX_DAILY_LOSS_USD="500")
    for name, card, pnl in (("a", "ETH-15M", -10.0), ("b", "BTC-5M", -45.0), ("c", "ETH-5M", -30.0), ("d", "BNB-15M", -20.0), ("e", "BTC-15M", -400.0),
                            ("f", "XAU-15M", 12.0)):
        ctl.ledger.save(settled(name, card, clock.ms, pnl))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.card_loss_text() == (
        "\n单张卡止损：每张卡当日止损线 $50（BTC 15 分钟 $500 用自己的）；今天没有卡停；离线最近的：BTC 5 分钟 今天 −$45.00（再亏 $5.00 就停它）、"
        "ETH 5 分钟 今天 −$30.00（再亏 $20.00 就停它）、BNB 15 分钟 今天 −$20.00（再亏 $30.00 就停它）"), ctl.card_loss_text()
    await finish(ctl)
    # ...and with fewer than three losing: those alone — a card that is up today is no nearer its line for it
    ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    ctl.ledger.save(settled("a", "ETH-15M", clock.ms, -10.0))
    ctl.ledger.save(settled("b", "XAU-15M", clock.ms, 12.0))
    assert ctl.card_loss_text() == "\n单张卡止损：每张卡当日止损线 $50；今天没有卡停；离线最近的：ETH 15 分钟 今天 −$10.00（再亏 $40.00 就停它）", ctl.card_loss_text()
    await finish(ctl)


# --- the trip's record not written (a full disk): said, and held by this run all the same --------------------------------------------
async def a_write_that_fails() -> None:
    ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    kept = ctl.ledger.kept

    def full(name, value=None):
        if value is not None:
            raise OSError("database or disk is full")
        return kept(name)
    ctl.ledger.kept = full
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -70.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.error == "单张卡止损的记录没写进记录文件（这次运行照样按它停）：database or disk is full", ctl.error
    assert ctl.card_stopped("BTC-15M", NIGHT[0]) and ctl.cards_stopped() == ["BTC 15 分钟"] and kept(P.CARD_STOP_KEY) is None
    # (the stop's own notice, then the failure's — the mode's problems are told as they come)
    assert len(notes) == 2 and notes[0].startswith("🛑 开盘前预挂：BTC 15 分钟今天预挂已结算 −$70.00") and \
        notes[1] == "⚠️ 开盘前预挂：单张卡止损的记录没写进记录文件（这次运行照样按它停）：database or disk is full", notes
    ctl.ledger.kept = kept
    await finish(ctl)


# --- the next Beijing day: afresh, without a word ------------------------------------------------------------------------------------
async def the_next_day() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -70.0))
    await loop_until(ctl, lambda: len(api.removed) >= 4 and len(notes) == 1)
    rows = ctl.ledger.rows
    assert all(rows[slug("btc", at)]["phase"] == "active" for at in NIGHT[2:]) and len(api.removed) == 4
    clock.ms = bj(10, 0, 0, 1)  # a second past midnight
    # (before the loop's next pass even: nothing of the new day is held, the card is not named as stopped)
    assert ctl.cards_stopped() == [] and not ctl.card_stopped("BTC-15M", NIGHT[3])
    assert slug("btc", NIGHT[3]) not in [x["slug"] for x in ctl.due(clock.ms)], "00:15's rests on (00:00's is at its own cancel time by now)"
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.ledger.kept(P.CARD_STOP_KEY) == {} and ctl.card_stop_until == {} and len(notes) == 1, "no word at midnight: the stop's notice said it ends then"
    assert ctl.ledger.day_pnl_by_card(TOMORROW) == {} and "今天没有卡停" in ctl.card_loss_text()
    await finish(ctl)


# --- a restart keeps it ----------------------------------------------------------------------------------------------------------------
async def kept_across_a_restart() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", **db)
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -70.0))
        ctl.check_card_stops(clock.ms)
        ctl.ledger.save(settled("s2", "BTC-15M", clock.ms, 30.0))  # −$40: over the line, held by the trip
        assert len(notes) == 1
        await finish(ctl)
        again, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", **db)  # a restart (a deploy): the trip read back
        assert again.card_stops == {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -70.0, "at": T}}, again.card_stops
        # ...and in force from the start, before the loop's first pass: the card's windows of the day are not quoted, and are due
        assert again.card_stopped("BTC-15M", NIGHT[0]) and not again.card_stopped("BTC-15M", NIGHT[2]) and again.cards_stopped() == ["BTC 15 分钟"]
        again.check_card_stops(clock.ms)
        assert notes == [] and "BTC-15M" in again.card_stops, "nothing said again"
        await finish(again)


# --- judged at the loss itself, not at the loop's next turn ---------------------------------------------------------------------------
async def booked_at_once() -> None:
    ctl, api, clock, notes = controller(PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.loss_booked(5.0)  # (a win books nothing)
    assert ctl.card_stops == {}
    ctl.loss_booked(-55.0)  # the settlement's own call (settle_pair, late_fill): a win of the card settled beside it cannot get in first
    assert list(ctl.card_stops) == ["BTC-15M"] and len(notes) == 1
    await finish(ctl)


# --- the bot: the page's block, the resume's reply, a save restarts nothing -----------------------------------------------------------
async def the_bot() -> None:
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    await r.live_prepare()
    ctl = r.preopen = P.Controller(r)
    now = r.market.now_ms()
    assert r.control_value("PREOPEN_CARD_MAX_DAILY_LOSS_USD") == "50" and r.control_value("PREOPEN_BTC15_MAX_DAILY_LOSS_USD") == "0"
    assert "card_stops" not in r.preopen_page(), "left out with no card stopped (the block as before)"
    ctl.ledger.save(settled("s1", "BTC-15M", now, -55.0))
    ctl.ledger.save(settled("s2", "ETH-5M", now, -70.0))
    ctl.check_card_stops(now)
    r.__dict__.pop("preopen_page_held", None)  # (the page's copy, past its PREOPEN_PAGE_SECONDS)
    assert r.preopen_page()["card_stops"] == ["BTC 15 分钟", "ETH 5 分钟"] and "loss_stop" not in r.preopen_page()
    assert r.live_killed() == "" and r.live_paused() == "" and ctl.withdrawing() == "", "the mode and the model trader go on"
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert reply == ("▶️ 真实交易已恢复：满足条件的建议会重新下单；开盘前预挂的 BTC 15 分钟、ETH 5 分钟 今天仍不挂"
                     "（各自亏到了这张卡的当日止损线：把它的线改大就恢复，不改的话北京时间 0 点恢复）。"), reply
    assert ctl.cards_stopped() == ["BTC 15 分钟", "ETH 5 分钟"], "not lifted by the resume"
    ctl.alive = False  # (a mode that is not running — stopped by its own failure — holds nothing back: its cards are not named)
    assert await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1)) == "▶️ 真实交易已恢复：满足条件的建议会重新下单。"
    ctl.alive = True
    # saved on the page: every card's line, a card's own — no controller restarted, the stop judged by the new line at the next pass
    got = r.control_set({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "60"})
    assert got == {"ok": True, "message": "已保存并生效：PREOPEN_CARD_MAX_DAILY_LOSS_USD=60（原 50）"}, got
    assert r.preopen is ctl and ctl.card_lines() == (60.0, {})
    ctl.check_card_stops(now)
    assert ctl.cards_stopped() == ["ETH 5 分钟"], "BTC 15-minute (−$55) let go by $60; ETH 5-minute (−$70) stopped at it"
    got = r.control_set({"PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "80"})
    assert got == {"ok": True, "message": "已保存并生效：PREOPEN_ETH5_MAX_DAILY_LOSS_USD=80（原 0）"}, got
    assert r.preopen is ctl and ctl.card_lines() == (60.0, {"ETH-5M": 80.0}) and r.config.preopen_card_loss_lines == (("ETH-5M", 80.0),)
    ctl.check_card_stops(now)
    assert ctl.cards_stopped() == []
    r.__dict__.pop("preopen_page_held", None)
    assert "card_stops" not in r.preopen_page()
    got = r.control_set({"PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "-5"})
    assert not got["ok"] and "PREOPEN_ETH5_MAX_DAILY_LOSS_USD" in got["message"], got
    # the page's rows: a card's own left at 0 says what holds for it; one with its own says its own; 1.155.25: a card not picked as well
    shown = {x["key"]: x for x in r.control_payload()["settings"]}
    assert shown["PREOPEN_BTC15_MAX_DAILY_LOSS_USD"]["inforce"] == {"value": "60", "of": "跟所有卡一样"}, shown["PREOPEN_BTC15_MAX_DAILY_LOSS_USD"]
    assert "inforce" not in shown["PREOPEN_ETH5_MAX_DAILY_LOSS_USD"] and shown["PREOPEN_ETH5_MAX_DAILY_LOSS_USD"]["value"] == "80"
    assert shown["PREOPEN_ETH1H_MAX_DAILY_LOSS_USD"]["inforce"] == {"value": "60", "of": "跟所有卡一样"}, shown["PREOPEN_ETH1H_MAX_DAILY_LOSS_USD"]
    got = r.control_set({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "0"})
    assert got["ok"] and {x["key"]: x for x in r.control_payload()["settings"]}["PREOPEN_BTC15_MAX_DAILY_LOSS_USD"]["inforce"] == {"value": "0", "of": "跟所有卡一样：不设"}
    # 1.155.25: a card not picked has its own line read as any card's — one that does not read is refused at once (until then it was
    # saved unread, and dropped once the card was picked); one that reads holds now, and a pick neither wakes nor drops it
    got = r.control_set({"PREOPEN_ETH1H_MAX_DAILY_LOSS_USD": "-5"})
    assert not got["ok"] and "PREOPEN_ETH1H_MAX_DAILY_LOSS_USD（ETH 小时自己的当日止损线）只能是 0 或留空" in got["message"], got
    got = r.control_set({"PREOPEN_ETH1H_MAX_DAILY_LOSS_USD": "70"})
    assert got["ok"] and r.config.preopen_card_loss_lines == (("ETH-5M", 80.0), ("ETH-1H", 70.0)), got
    got = r.control_set({"PREOPEN_OWN_MARKETS": "btc5,btc,eth5,eth,bnb5,bnb,eth1h"})
    assert got["ok"] and "MAX_DAILY_LOSS_USD" not in got["message"] and "多出标签页：" in got["message"], got
    assert "ETH-1H" in r.config.preopen.own_picked and r.config.preopen_card_loss_lines == (("ETH-5M", 80.0), ("ETH-1H", 70.0))
    ctl.ledger.close()


# --- in a browser: the control page's 今日 row and the resume's question ------------------------------------------------------------
CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key, phase] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
  await page.waitForSelector('#livelines .k', { timeout: 15000 });
  const r = { errors };
  r.rows = await page.$$eval('#livelines .k', ks => ks.map(k => [k.textContent, k.nextElementSibling.textContent]));
  if (phase === 'paused') {
    await page.click('[data-act="resume"]');
    await page.waitForSelector('#dlgtext', { timeout: 8000 });
    r.ask = await page.$eval('#dlgtext', e => e.textContent);
    await page.click('.dbtns button:has-text("取消")');
    await page.click('#gtabs .gtab[data-tab="预挂"]');
    r.card = await page.$eval('#cards .set[data-key="PREOPEN_CARD_MAX_DAILY_LOSS_USD"]', e => [e.querySelector('.ttl').textContent, [...e.querySelectorAll(':scope > .opts button.opt')].map(b => b.textContent)]);
    // (1.155.25: a card's own line a row of the table under every card's — its list says what holds; its tab has the line no more)
    r.own = await page.$eval('#cardlines .cl-row[data-key="PREOPEN_BTC15_MAX_DAILY_LOSS_USD"]', e => [e.querySelector('.cl-name').textContent, e.querySelector('.cl-now').textContent]);
    r.sel = await page.$eval('#cardlines .cl-row[data-key="PREOPEN_BTC15_MAX_DAILY_LOSS_USD"] select', s => [s.value, s.options[s.selectedIndex].text]);
    await page.click('#gtabs .gtab[data-tab="预挂15"]');
    r.tab = await page.$$eval('#cards .set[data-key="PREOPEN_BTC15_MAX_DAILY_LOSS_USD"]', els => els.length);
  } else {
    // nothing to resume: the button is off by now. Its handler is reached all the same where the pause was lifted elsewhere
    // (Telegram, another tab) since the page last drew — it reads the state anew and says so: called as the press calls it
    r.off = await page.$eval('[data-act="resume"]', b => [b.disabled, b.title]);
    await page.evaluate(() => { resumeAsk(); });
    await page.waitForFunction(() => { const t = document.getElementById('toast'); return t && !t.hidden && t.textContent.includes('不需要恢复'); }, null, { timeout: 15000 });
    r.toast = await page.$eval('#toast', e => e.textContent);
  }
  console.log(JSON.stringify(r));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    node = shutil.which("node")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", WEB_CONTROL_KEY=key)
    await r.live_prepare()
    ctl = r.preopen = P.Controller(r)
    now = r.market.now_ms()
    ctl.ledger.save(settled("s1", "BTC-15M", now, -55.0))
    ctl.ledger.save(settled("s2", "ETH-5M", now, -70.0))
    ctl.check_card_stops(now)
    assert "已暂停" in await r.cmd_live(m.Request("/live", ["pause"], 1, 0, 1))  # (something for 恢复 to lift: its question is asked)
    web = m.WebServer(r, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")

            async def look(phase: str) -> dict:
                r.__dict__.pop("preopen_page_held", None)  # (the page's copy of the mode's block, past its PREOPEN_PAGE_SECONDS)
                proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{token}/control", key, phase,
                                                            stdout=asyncio.subprocess.PIPE, env={**os.environ})
                out, _ = await asyncio.wait_for(proc.communicate(), 150)
                seen = json.loads(out.decode().strip().splitlines()[-1])
                assert "failed" not in seen and not seen["errors"], (phase, seen)
                return seen

            result = await look("paused")
            # ...real trading resumed: nothing for 恢复 to lift. No line every card has, ETH 5-minute a line of its own it is still
            # under (−$70 against $60): BTC 15-minute is let go, ETH 5-minute stays stopped
            assert "已恢复" in await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
            assert r.control_set({"PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "60"})["ok"] and r.control_set({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "0"})["ok"]
            ctl.check_card_stops(now)
            assert ctl.cards_stopped() == ["ETH 5 分钟"] and ctl.card_lines() == (0.0, {"ETH-5M": 60.0})
            own_only = await look("running")
            # ...and every card's line at $100, ETH 5-minute's own past its loss: no card stopped
            assert r.control_set({"PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "80"})["ok"] and r.control_set({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "100"})["ok"]
            ctl.check_card_stops(now)
            assert ctl.cards_stopped() == []
            none_stopped = await look("running")
            # ...and no line at all: the row as it was before 1.155.24
            assert r.control_set({"PREOPEN_ETH5_MAX_DAILY_LOSS_USD": "0"})["ok"] and r.control_set({"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "0"})["ok"]
            no_line = await look("running")
    finally:
        await web.stop()
        ctl.ledger.close()
        r.store.close()
    rows = dict(result["rows"])
    assert rows["今日"].endswith("；每张卡各自的当日止损线 $50（今天已停 BTC 15 分钟、ETH 5 分钟：只停这几张，改大它的线就恢复）"), rows["今日"]
    assert result["ask"].startswith("点“恢复”会同时解除：\n· 暂停开新仓（"), result["ask"]
    assert ("\n\n开盘前预挂的 BTC 15 分钟、ETH 5 分钟 也不会因此恢复——各自亏到了这张卡的当日止损线：把它的线改大就恢复，不改的话北京时间 0 点恢复。"
            in result["ask"]), result["ask"]
    title, opts = result["card"]
    assert title == "每张卡的当日止损线（$）当前 $50 环境变量 50" and opts == ["$0（不设）", "$20", "$50", "$100", "$200", "$300", "保存"], result["card"]
    name, now = result["own"]  # (a card's own left at 0: what holds for it — every card's $50 — and its 0 the choice its list shows)
    assert name == "BTC 15 分钟" and now.startswith("线 $50跟所有卡"), result["own"]
    assert result["sel"] == ["0", "跟所有卡 $50"] and result["tab"] == 0, (result["sel"], result["tab"])
    # nothing to resume: the page says so, and names the cards their own line holds — pressing 恢复 does not bring them back
    today = dict(own_only["rows"])["今日"]
    assert today.endswith("；每张卡各自的当日止损线 没设共用的（今天已停 ETH 5 分钟：只停这几张，改大它的线就恢复）"), today
    said = lambda seen: seen["toast"].removesuffix("×")  # (the toast's own close button)
    assert said(own_only) == ("现在没有暂停，也没有停机：不需要恢复。开盘前预挂的 ETH 5 分钟 今天各自亏到了这张卡的当日止损线："
                              "把它的线改大就恢复，不改的话北京时间 0 点恢复。"), own_only["toast"]
    today = dict(none_stopped["rows"])["今日"]
    assert today.endswith("；每张卡各自的当日止损线 $100"), today
    assert said(none_stopped) == "现在没有暂停，也没有停机：不需要恢复。", none_stopped["toast"]
    assert own_only["off"] == none_stopped["off"] == [True, "现在没有暂停，也没有停机：不需要恢复"], own_only["off"]
    today = dict(no_line["rows"])["今日"]
    assert "每张卡各自的当日止损线" not in today and "当日止损线" not in today and said(no_line) == "现在没有暂停，也没有停机：不需要恢复。", today
    print("browser ok")


async def main() -> None:
    the_settings()
    await the_day_by_card()
    await off_by_default()
    await one_card_stops_alone()
    await nothing_new_for_a_stopped_card()
    await a_day_in_rounds()
    await a_line_of_its_own()
    await a_write_that_fails()
    await the_next_day()
    await kept_across_a_restart()
    await booked_at_once()
    await the_bot()
    await browser_check()


asyncio.run(main())
print("PREOPEN_CARD_STOP_OK")
