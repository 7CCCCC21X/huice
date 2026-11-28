"""1.154.82 — the third outside audit (11-28, two reports on 1.154.81), the live and pre-open findings that held:

- the minute's positions check (live_late_fills (a)) no longer books shares onto an ended order when the position's own time is later
  than every ended order's end plus the grace and nothing else recorded there could have changed it (a manual buy, a transfer in:
  "📌 没有补记", once); a record whose shares a guess put on it counts its loss only in the day's loss stop (live_daily_pnl);
- the cost a late fill's adoption re-prices a record settled on an earlier day at is in today's loss figure too (live_note_late);
- the pre-open ledger file not there when the mode is off is read again a minute on, not taken as 0 for the rest of the day;
- /preopen's 作废核对 against a control: the levels placed and their refusals, by whether the market's bids were past the balance
  as they went out; a refusal Predict says was a post-only crossing apart, out of the verdict;
- a filled pair waits on Predict's settlement (settle_wait: no 仍未结清 notice for six hours, 等 Predict 结算 in the check) only
  with both sides read to the end; the wait dropped once Predict calls the market settled, or the pair is booked.

Run: python tests/test_audit_live4.py
"""
import asyncio
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, HSI_SLUG, WEI, BJ, CLOSE = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["WEI"], T["BJ"], T["CLOSE"]
req = lambda *args: m.Request("/live", list(args), 1, 0, 1)


async def cancelled_maker(fill: float = 0.0):
    """A 47¢ × 100 maker on 恒生 涨, withdrawn by /live cancel all at NOW (``fill`` shares matched before): its record, the fake."""
    bot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await bot.live_prepare()
    fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.47", "300")], [("0.55", "400")], NOW))
    oid = bot.sim_trades()[f"{HSI_SLUG}|up|挂"]["live"]["order_id"]
    if fill:
        fake.fill(oid, fill)
    await bot.cmd_live(req("cancel", "all"))
    t = next(x for x in bot.sim_trades().values() if x["live"].get("order_id") == oid)
    assert t["live"]["state"] == "done" and t["shares"] == fill and fake.closed[oid]["status"] == "CANCELLED", t
    return bot, fake, t


def holding(t: dict, shares: float, **extra) -> list[dict]:
    want = t["live"]["want"]
    return [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
             "amount": str(int(shares * WEI)), **extra}]


def notes(bot) -> list:
    sent: list = []
    bot.live_notify = lambda text, key="": sent.append((key, text))
    return sent


# --- the positions check: shares that came after every ended order there ---------------------------------------------------------------------
async def stray_shares() -> None:
    later = {"avgPrice": "0.60", "updatedAt": "2026-10-05T02:05:00Z"}  # bought at 60¢ five minutes after the cancel (NOW = 02:00 UTC)
    # (a) the position's time later than the order's end plus the grace, nothing else recorded there: not that order's
    bot, fake, t = await cancelled_maker()
    fake.positions_rows = holding(t, 30, **later)
    sent = notes(bot)
    reads = []
    plain = fake.order

    async def order(oid, hash_=""):
        reads.append(oid)
        return await plain(oid, hash_)
    fake.order = order
    for at in (NOW + 6 * 60_000, NOW + 11 * 60_000, NOW + 13 * 60_000):  # (the minute's checks after that buy)
        await bot.live_late_fills(at)
    assert t["shares"] == 0 and t["status"] == "cancelled" and not t["live"].get("adopted"), (t["status"], t["shares"], t["live"].get("adopted"))  # (1.154.81: 30 at $0.60, 补记成交)
    strays = [text for key, text in sent if key.startswith("latestray:")]
    assert len(strays) == 1 and strays[0].startswith("📌 没有补记：恒生指数（") and "持仓比记录多 30 份" in strays[0] and "10-05 10:05" in strays[0], sent
    assert "不是这些订单的成交，没有记到任何一笔上" in strays[0] and not any("补记成交" in text for _, text in sent), sent
    assert len(reads) == 1, ("judged once: the order's record not read again while nothing changes", reads)
    # ...more of them later: judged afresh
    fake.positions_rows = holding(t, 40, avgPrice="0.60", updatedAt="2026-10-05T02:20:00Z")
    await bot.live_late_fills(NOW + 25 * 60_000)
    assert t["shares"] == 0 and len(reads) == 2 and bot.live_late_strays, (t["shares"], reads)
    # (b) no time on the row (Predict's documented shape): booked on the order as before — a guess
    bot, fake, t = await cancelled_maker()
    fake.positions_rows = holding(t, 30)
    sent = notes(bot)
    await bot.live_late_fills(NOW + 70_000)
    await bot.live_late_fills(NOW + 11 * 60_000)
    assert t["shares"] == 30 and t["live"]["adopted"]["guess"] and abs(t["price"] - 0.47) < 1e-9, (t["shares"], t["live"].get("adopted"))
    assert any(text.startswith("📌 补记成交：") for _, text in sent), sent
    # (c) the time later, but another record holds shares there (its fill may be that later change): the pass goes on as before
    bot, fake, t = await cancelled_maker()
    other = json.loads(json.dumps(t))
    other.update(shares=10.0, order=10.0, status="filled", unfilled=0.0, filled=NOW + 290_000,
                 fills=[{"at": NOW + 290_000, "shares": 10.0, "fair": 0.7, "how": "真实成交（吃单）", "order_id": "777"}])
    other["live"].update(order_id="777", hash="0x777", final="filled")
    bot.sim_save([(f"{HSI_SLUG}|up|吃", other)])
    fake.positions_rows = holding(t, 40, **later)
    sent = notes(bot)
    await bot.live_late_fills(NOW + 6 * 60_000)
    await bot.live_late_fills(NOW + 11 * 60_000)
    assert t["shares"] == 30 and t["live"]["adopted"]["guess"], (t["shares"], t["live"].get("adopted"))
    assert not any(key.startswith("latestray:") for key, _ in sent), sent
    # (d) ...or on the market's other side (Predict merges the two sides into USDT: a merge changes this side's holding too)
    bot, fake, t = await cancelled_maker()
    other = json.loads(json.dumps(t))
    other.update(side="down", shares=10.0, order=10.0, status="filled", unfilled=0.0, filled=NOW + 290_000,
                 fills=[{"at": NOW + 290_000, "shares": 10.0, "fair": 0.3, "how": "真实成交（吃单）", "order_id": "778"}])
    other["live"].update(order_id="778", hash="0x778", final="filled")
    other["live"]["want"].update(index_set=2, outcome="Down", token="1012", side="down")
    bot.sim_save([(f"{HSI_SLUG}|down|吃", other)])
    fake.positions_rows = holding(t, 30, **later) + [{**holding(other, 10)[0], "id": "p2"}]
    sent = notes(bot)
    await bot.live_late_fills(NOW + 6 * 60_000)
    await bot.live_late_fills(NOW + 11 * 60_000)
    down = bot.sim_trades()[f"{HSI_SLUG}|down|吃"]
    assert t["shares"] == 30 and t["live"]["adopted"]["guess"] and down["shares"] == 10, (t["shares"], t["live"].get("adopted"), down["shares"])
    assert not any(key.startswith("latestray:") for key, _ in sent), sent
    print("STRAY_SHARES_OK")


# --- the day's loss stop: a guess loosens nothing ----------------------------------------------------------------------------------------------
async def guess_in_the_stop() -> None:
    for won, want in ((1.0, 0.0), (0.0, -14.10)):
        bot, fake, t = await cancelled_maker()
        fake.positions_rows = holding(t, 30)  # 30 shares no record explains, no time, no price: guessed onto the cancelled 47¢ order
        notes(bot)
        await bot.live_late_fills(NOW + 70_000)
        await bot.live_late_fills(NOW + 11 * 60_000)
        assert t["shares"] == 30 and t["live"]["adopted"]["guess"], t["live"].get("adopted")
        bot.sim_settle(t, won, "test", NOW + 3_600_000, "test")
        assert abs((t["payout"] - t["price"]) * t["shares"] - (15.90 if won else -14.10)) < 1e-9
        got = bot.live_daily_pnl(bot.sim_trades(), NOW + 3_600_000)
        assert abs(got - want) < 1e-9, (won, got)  # (1.154.81: +15.90 of room in the stop for a win that may be no fill of the order's)
    # a fill the order's own record shows counts whole, as ever
    bot, fake, t = await cancelled_maker(fill=30)
    bot.sim_settle(t, 1.0, "test", NOW + 3_600_000, "test")
    assert abs(bot.live_daily_pnl(bot.sim_trades(), NOW + 3_600_000) - 15.90) < 1e-9
    print("GUESS_IN_THE_STOP_OK")


# --- a re-price on adoption, noted for today's stop ----------------------------------------------------------------------------------------------
async def reprice_noted() -> None:
    bot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await bot.live_prepare()
    fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    oid = bot.sim_trades()[f"{HSI_SLUG}|up|挂"]["live"]["order_id"]
    fake.fill(oid, 40)
    await bot.cmd_live(req("cancel", "all"))
    t = next(x for x in bot.sim_trades().values() if x["live"].get("order_id") == oid)
    bot.sim_settle(t, 0.0, "lost", CLOSE, "test")  # 10-05: 40 at 55¢ lost
    booked = bot.live_settled_pnl(t)
    fake.positions_rows = holding(t, 70, avgPrice=str(round((40 * 0.55 + 30 * 0.75) / 70, 6)))  # 30 more at 75¢: a 63.57¢ average
    notes(bot)
    day2 = BJ(10, 6, 0, 30)
    await bot.live_late_fills(day2)
    change = bot.live_settled_pnl(t) - booked
    assert t["shares"] == 70 and abs(change + 22.50) < 1e-3, (t["shares"], change)  # (the average as stated: 6 places)
    assert abs(sum(e["pnl"] for e in t["late"]) - change) < 1e-6 and len(t["late"]) == 2, t["late"]
    got = bot.live_daily_pnl(bot.sim_trades(), day2)
    assert abs(got - change) < 1e-9 and abs(got + 22.50) < 1e-3, got  # (1.154.81: −16.50, the re-price's −6.00 on no day)
    print("REPRICE_NOTED_OK")


# --- the pre-open ledger file, the mode off ---------------------------------------------------------------------------------------------------------
def ledger_file() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "bot.preopen.sqlite3")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE pairs (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute("INSERT INTO pairs VALUES (?,?)", ("btc-x", json.dumps({"slug": "btc-x", "accounted": True, "accounted_day": m.beijing_day(NOW / 1000),
                                                                            "pnl": -35.0, "orders": {}})))
        conn.commit()
        conn.close()
        bot = make_bot(PREOPEN_DB=path, LIVE_MAX_DAILY_LOSS_USD="30")
        assert bot.preopen is None
        os.rename(path, path + ".away")
        assert bot.preopen_pnl() == 0.0
        os.rename(path + ".away", path)
        with mock.patch("time.monotonic", return_value=time.monotonic() + 30):
            assert bot.preopen_pnl() == 0.0, "within the minute: the figure kept"
        with mock.patch("time.monotonic", return_value=time.monotonic() + 61):
            assert bot.preopen_pnl() == -35.0, bot.preopen_day_read  # (1.154.81: 0 until midnight)
            bot.live_check_kill(bot.sim_trades(), NOW)
            assert "−$35.00" in bot.live_killed(), bot.live_killed()
        with mock.patch("time.monotonic", return_value=time.monotonic() + 7200):
            assert bot.preopen_pnl() == -35.0 and bot.preopen_day_read[3] == float("inf"), "a file read whole: kept for the day, as before"
    print("LEDGER_FILE_OK")


# --- 作废核对 against a control ------------------------------------------------------------------------------------------------------------------
async def ladder(ctl, markets, balance: float) -> list[list[dict]]:
    """Each market's window quoted at 49¢, 48¢ and 47¢ × 50 a side, the balance ``balance`` (one pair's worth fits: $49)."""
    ctl.balance = balance
    out = []
    for mk in markets:
        c0 = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
        assert c0, p.candidate_problem(mk, tp.NOW, ctl.owner.config, ctl.settings)
        levels = []
        for level, price in ((0, None), (1, "0.48"), (2, "0.47")):
            c = c0 if not level else {**c0, "slug": f"{c0['slug']}#{level}", "window": c0["slug"], "level": level, "price": price, "shares": "50"}
            assert await ctl.place_pair(c) == "", ctl.error
            levels.append(ctl.ledger.rows[c["slug"]])
        out.append(levels)
    return out


async def invalidate(ctl, api, clock, pair: dict, reason: str = "") -> dict:
    up = pair["orders"]["up"]
    api.rows[up["hash"]].update(status="INVALIDATED", **({"statusReason": reason} if reason else {}))
    clock.ms += 10_000
    ctl.account_at, ctl.listed_ids = clock.ms, set()
    await ctl.monitor_pair(pair)
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert up.get("refused"), up
    return up["refused_ctx"]


async def refusal_control() -> None:
    markets = [tp.market(at=tp.NOW + 3_600_000 + i * 900_000, mid=300 + i) for i in range(10)]
    env = {"PREOPEN_AHEAD_MINUTES": "1440", "PREOPEN_MAX_OPEN_USD": "0", "PREOPEN_BALANCE_CAP": "off"}  # (1.154.83: ladders placed past the balance on purpose)
    # (a) ten post-only crossings Predict names as such, every ladder past the balance at the refusal: apart, out of the verdict
    ctl, api, clock = tp.controller(markets, **env)
    windows = await ladder(ctl, markets, 100.0)
    ctxs = [await invalidate(ctl, api, clock, levels[2], "post-only order would cross the book") for levels in windows]
    line = ctl.refusal_line()
    assert "基本可以确定" not in line, line  # (1.154.81: 合计超过余额的 10 次（100%）——基本可以确定)
    assert "作废核对（本次启动后 10 次，Predict 写明 post-only 会吃单的 10 次另计、不算进结论）" in line, line
    assert line.endswith("——次数还少，再看一阵") and "超过余额的 10 档、被作废 0 次（0%）" in line, line
    assert all(x.get("crossing") is True and x["usd"] > x["balance"] for x in ctxs), ctxs
    ctl.ledger.close()
    # (b) a $100 balance: the first two levels go out under it ($49, $97), the third past it ($144) — and Predict invalidates the third
    ctl, api, clock = tp.controller(markets, **env)
    windows = await ladder(ctl, markets, 100.0)
    assert [lv.get("bids_over") for lv in windows[0]] == [False, False, True], [lv.get("bids_over") for lv in windows[0]]
    assert (ctl.refusal_table["placed_over"], ctl.refusal_table["placed_under"]) == (10, 20), ctl.refusal_table
    for levels in windows:
        ctx = await invalidate(ctl, api, clock, levels[2])
        assert ctx.get("placed_over") is True and not ctx.get("crossing"), ctx
    line = ctl.refusal_line()
    assert "挂出时这一场挂单合计超过余额的 10 档、被作废 10 次（100%），没超过的 20 档、被作废 0 次（0%）——基本可以确定：Predict 不许同一场的挂单合计超过余额" in line, line
    ctl.ledger.close()
    # (c) the same ladders, but Predict invalidates the first levels — placed under the balance: the balance is not what it goes by
    ctl, api, clock = tp.controller(markets, **env)
    windows = await ladder(ctl, markets, 100.0)
    for levels in windows:
        await invalidate(ctl, api, clock, levels[0])
    line = ctl.refusal_line()
    assert "超过余额的 10 档、被作废 0 次（0%），没超过的 20 档、被作废 10 次（50%）——和余额关系不大" in line, line  # (1.154.81: 基本可以确定 — $144 at the refusals, $100)
    ctl.ledger.close()
    # (d) a $49 balance — one pair's worth and no more: the deeper levels go out past it; with nearly every level so, no comparing
    others = [tp.market(at=tp.NOW + 3_600_000 + i * 900_000, mid=400 + i) for i in range(10)]
    ctl2, api2, clock2 = tp.controller(others, **env)
    windows = await ladder(ctl2, others, 49.0)
    assert (ctl2.refusal_table["placed_over"], ctl2.refusal_table["placed_under"]) == (20, 10), ctl2.refusal_table  # ($49 of bids is not past $49)
    ctl2.refusal_table.update(placed_over=400, placed_under=10)  # (a longer run of the same)
    for levels in windows:
        await invalidate(ctl2, api2, clock2, levels[2])
    assert ctl2.refusal_line().endswith("——看不出来：挂出时几乎都超过余额，两种情况没法比"), ctl2.refusal_line()
    # a level placed before this start: its refusal counted apart (its placement is in no count here)
    pair = windows[0][1]
    pair["placed_ms"] = ctl2.started_ms - 1
    ctx = await invalidate(ctl2, api2, clock2, pair)
    assert "placed_over" not in ctx and ctl2.refusal_table["before"] == 1 and "启动前挂出的 1 次" in ctl2.refusal_line(), ctl2.refusal_table
    ctl2.ledger.close()
    print("REFUSAL_CONTROL_OK")


# --- settle_wait: only with both sides read to the end --------------------------------------------------------------------------------------------
async def settle_wait_verified() -> None:
    ctl, api, clock = tp.controller()
    told = []
    ctl.notify = lambda text, key="": told.append(text)
    api.fail_side = 2  # the second send: a timeout, its answer lost (unknown, no id)
    c = p.candidate(tp.market(), tp.NOW, ctl.owner.config, ctl.settings)
    await ctl.place_pair(c)
    pair = ctl.ledger.rows[c["slug"]]
    placed = next(s for s, o in pair["orders"].items() if o.get("id"))
    lost = next(s for s, o in pair["orders"].items() if o["state"] == "unknown")
    row = api.rows[pair["orders"][placed]["hash"]]
    row.update(amountFilled=row["amount"])  # filled whole before the withdrawal landed
    lost_hash, plain = pair["orders"][lost]["hash"], api.order

    async def order(oid, digest=""):
        if digest == lost_hash:
            raise m.RemoteError("HTTP 500: boom")  # every read of the lost order's hash fails
        return await plain(oid, digest)
    api.order = order
    clock.ms = pair["cancel_ms"]
    await ctl.cancel_many([pair], "到时撤单")
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    for _ in range(6):
        clock.ms = max(clock.ms + 60_000, int(pair.get("retry_ms") or 0))
        if pair in ctl.due(clock.ms):
            ctl.bookkeep(pair)
            ctl.launch_reconcile(pair)
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert (pair["orders"][placed]["state"], pair["orders"][lost]["state"]) == ("final", "unknown"), pair["orders"]
    end = p.settle_from(pair)
    clock.ms = end + 31 * 60_000
    await ctl.settle_pair(pair)  # Predict: REGISTERED, no result yet
    assert pair.get("settle_wait"), pair
    assert ctl.stuck_pairs(clock.ms) == [pair], "a side in doubt: stuck half an hour past the end, as before 1.154.81"  # (1.154.81: [] for six hours)
    assert ctl.settle_waiting(clock.ms) == [], "not 等 Predict 结算 (两边已读完) with a side unknown"
    assert not p.waiting_settle(pair)
    ctl.account_at = clock.ms
    check = ctl.check()
    assert "撤单后超过 15 分钟未结清：1 场" in check and "等 Predict 结算" not in check and "状态未知的订单：1 张" in check, check
    ctl.check_stuck(clock.ms)
    assert any("仍未结清" in text for text in told), told
    # saved with the record: on disk with its next save
    ctl.bookkeep(pair)
    body = json.loads(ctl.ledger.conn.execute("SELECT body FROM pairs WHERE slug=?", (pair["slug"],)).fetchone()[0])
    assert body.get("settle_wait") == pair["settle_wait"], body.get("settle_wait")
    # Predict calls the market settled: the wait is gone — what holds the booking now is the lost order's read
    api.markets["123"]["status"] = "RESOLVED"
    api.markets["123"]["outcomes"][1]["status"] = "WON"
    clock.ms = end + 2 * 3_600_000
    try:
        await ctl.settle_pair(pair)
    except m.RemoteError:
        pass  # (the lost order's read)
    assert "settle_wait" not in pair and not pair.get("accounted"), pair.get("settle_wait")  # (1.154.81: kept, 市场状态 REGISTERED)
    assert ctl.stuck_pairs(clock.ms) == [pair]
    ctl.ledger.close()
    # a pair whose sides are both read to the end waits on Predict as 1.154.81 made it, and is booked without its wait
    ctl, api, clock = tp.controller()
    c = p.candidate(tp.market(), tp.NOW, ctl.owner.config, ctl.settings)
    await ctl.place_pair(c)
    pair = ctl.ledger.rows[c["slug"]]
    for row in api.rows.values():
        row["amountFilled"] = row["amount"]
    await ctl.cancel_many([pair], "cancel")
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    clock.ms = max(clock.ms, int(pair["retry_ms"]))
    ctl.bookkeep(pair)
    ctl.launch_reconcile(pair)
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    end = p.settle_from(pair)
    clock.ms = end + 31 * 60_000
    await ctl.settle_pair(pair)
    assert p.waiting_settle(pair) and ctl.stuck_pairs(clock.ms) == [] and ctl.settle_waiting(clock.ms) == [pair]
    api.markets["123"]["status"] = "RESOLVED"
    api.markets["123"]["outcomes"][1]["status"] = "WON"
    ctl.owner.live_redeem_soon = lambda market_id="": None
    clock.ms += 60_000
    await ctl.settle_pair(pair)
    assert pair["accounted"] and "settle_wait" not in pair, pair.get("settle_wait")
    ctl.ledger.close()
    print("SETTLE_WAIT_VERIFIED_OK")


asyncio.run(stray_shares())
asyncio.run(guess_in_the_stop())
asyncio.run(reprice_noted())
ledger_file()
asyncio.run(refusal_control())
asyncio.run(settle_wait_verified())
print("AUDIT_LIVE4_OK")
