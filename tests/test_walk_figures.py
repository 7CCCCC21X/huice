"""1.155.50 — the walk-through of 12-24, the figures made exact (the report's items 7, 8, 9, 10, 12, 13); what held:

- 7: a taker's fills were booked at its limit (Predict's record of a legacy order states no price) and stayed so for good — 1,296 of
  them, up to $235.91 too dear. They are costed at the prices paid now, read from the match events by the order's hash
  (PredictApi.order_matches, live.legacy_fills): the original strategy's within a minute or two of the order's end, the past ones 25 a
  read (LiveBot.live_cost_round); the rule taker's before a window is settled, the past ones once a minute (RuleTaker.true_costs);
- 13: with both sides of a market bought, each short by its own fee, the positions check took the one's shortfall for shares merged
  with the other's and the fee's shares stayed in the records: they are taken off by the same read, exactly.

- 9: /preopen's lines counted the levels of a round and called them rounds ("队列 84 场" for twelve rounds of seven levels; "最近 20 场" the
  last twenty records — three rounds): rounds are counted as rounds, the levels beside them where they are more (preopen.count_text);
- 10: every fill of the pre-open mode's (and the rule taker's) was listed under Predict's positions as "⚠️ 无记录（…手动买的或旧持仓…）": those
  strategies' own records are looked at too, whose shares they are is said, and what both sides of a market lost to a merge is no
  shortfall (LiveBot.position_lines, side_look). The mode off, its file is read again only once it changed (preopen_file_sides);
- 12: 今日下单 (and 失败) went down each hour, as the empty attempts of a slot past its newest twenty are deleted: those of the day are
  counted as they go (core.sim_pruned_day, LiveBot.live_gone_today).

Run: python tests/test_walk_figures.py
"""
import asyncio
import dataclasses
import pathlib
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import rules as R
import preopen as P
import test_preopen as tp
import test_rules as TR

_src = (ROOT / "tests" / "test_audit5_fills.py").read_text(encoding="utf-8").split("\nasync def run() -> None:")[0]
_a5: dict = {"__file__": str(ROOT / "tests" / "test_audit5_fills.py")}
exec(compile(_src, "test_audit5_fills_head", "exec"), _a5)  # its helpers (a real taker at NOW, the account's holding, the minute's check) without its suites
A = types.SimpleNamespace(**{k: v for k, v in _a5.items() if not k.startswith("__")})
make_bot, tstep, hsi, TNOW, HSI_SLUG, WEI, TID, row = A.make_bot, A.tstep, A.hsi, A.TNOW, A.HSI_SLUG, A.WEI, A.TID, A.row
pnl = L.LiveBot.live_settled_pnl


def wei(x: float) -> str:
    return str(int(round(x * 1e6)) * 10 ** 12)


def leg(digest: str, shares: float, price: float, fee: float | None = 0.0, quote: str = "Bid", unit: str = "SHARES") -> dict:
    return {"hash": digest, "signer": "0xme", "quoteType": quote, "amount": wei(shares), "price": wei(price),
            **({} if fee is None else {"fee": {"amount": wei(fee), "type": unit}})}


def event(taker: dict, *makers: dict) -> dict:
    return {"transactionHash": "0xt", "executedAt": "2026-10-05T02:00:00Z", "amountFilled": taker["amount"], "priceExecuted": taker["price"],
            "taker": taker, "makers": list(makers) or [leg("0xother", 1, 0.5)]}


# --- 7: what the match events say -------------------------------------------------------------------------------------------------
def fills_of_an_order() -> None:
    events = [event(leg("0xAB", 40, 0.44, 0.8), leg("0xm1", 25, 0.43), leg("0xm2", 15, 0.4566)),
              event(leg("0xelse", 500, 0.31, 10)),
              event(leg("0xt2", 30, 0.55, 0.3, quote="Ask", unit="COLLATERAL"), leg("0xab", 30, 0.45, 0.0), leg("0xm3", 9, 0.45))]
    assert L.legacy_fills(events, " 0xAb ") == (70 * WEI, int(31.1 * WEI), int(0.8 * WEI)), L.legacy_fills(events, "0xab")  # the taker's part, and its rest filled as a maker's
    assert L.legacy_fills(events, "0xnone") == (0, 0, 0) and L.legacy_fills([], "0xab") == (0, 0, 0) and L.legacy_fills(events, "") == (0, 0, 0)
    assert L.legacy_fills(["x", {"taker": None, "makers": None}], "0xab") == (0, 0, 0)
    assert L.legacy_fills([event(leg("0xab", 10, 0.5, None))], "0xab")[2] is None  # no fee stated: none known, not none taken
    assert L.legacy_fills([event(leg("0xab", 10, 0.5, 0.1, unit="COLLATERAL")), event(leg("0xab", 5, 0.5, 0.1))], "0xab") == (15 * WEI, int(7.5 * WEI), None)
    # the ends of what is sensible are taken (nothing filled, a price of 0 or of the whole share), one past them is not; the error says the figures
    for good, want in (({"amount": "0"}, (0, 0, 0)), ({"price": "0"}, (10 * WEI, 0, 0)), ({"price": str(WEI)}, (10 * WEI, 10 * WEI, 0))):
        assert L.legacy_fills([event({**leg("0xab", 10, 0.5), **good})], "0xab") == want, good
    fee = {"amount": "-1", "type": "SHARES"}
    for bad, says in ((leg("0xab", 10, 0.5, 0.1, quote="Ask"), f"（Ask，数量 {10 * WEI}，价格 {WEI // 2}，手续费 {WEI // 10}）"),
                      ({**leg("0xab", 10, 0.5), "amount": "-1"}, "（Bid，数量 -1，"), ({**leg("0xab", 10, 0.5), "price": "-1"}, "，价格 -1，手续费 0）"),
                      ({**leg("0xab", 10, 0.5), "price": str(WEI + 1)}, f"，价格 {WEI + 1}，"), ({**leg("0xab", 10, 0.5), "fee": fee}, "，手续费 -1）"),
                      ({**leg("0xab", 10, 0.5), "fee": fee, "quoteType": None}, "数字不合常理（?，数量 "),
                      ({**leg("0xab", 10, 0.5), "amount": "ten"}, "读不懂（{'hash': '0xab'"), ({**leg("0xab", 10, 0.5), "price": None}, "读不懂（{'hash': '0xab'")):
        try:
            L.legacy_fills([event(bad)], "0xab")
        except m.RemoteError as error:
            assert says in str(error) and str(error).startswith("成交记录里这张单的"), (says, str(error))
            continue
        raise AssertionError(bad)
    print("ORDER_FILLS_OK")


async def matches_request() -> None:
    api = L.PredictApi("https://x/v1", "k", None)
    asked, answers = [], []

    async def call(method, path, payload=None, timeout=15, priority=False):
        asked.append((method, path))
        return answers.pop(0)
    api.call = call
    answers += [{"success": True, "cursor": "c1", "data": [{"id": 1}, "x"]}, {"success": True, "cursor": "c2", "data": [{"id": 2}]}, {"success": True, "cursor": "c3", "data": []}]
    assert await api.order_matches(["0xAA", " 0xbb ", ""]) == [{"id": 1}, {"id": 2}]
    assert asked == [("GET", "/orders/matches?orderHashes=0xaa%2C0xbb&first=150"), ("GET", "/orders/matches?orderHashes=0xaa%2C0xbb&first=150&after=c1"),
                     ("GET", "/orders/matches?orderHashes=0xaa%2C0xbb&first=150&after=c2")], asked
    asked.clear()
    answers += [{"success": True, "cursor": "same", "data": [{"id": 1}]}] * 2  # a cursor that leads nowhere
    assert len(await api.order_matches(["0xaa"])) == 2 and len(asked) == 2
    asked.clear()
    answers[:] = [{"success": True, "cursor": f"c{i}", "data": [{"id": i}]} for i in range(40)]
    assert len(await api.order_matches(["0xaa"])) == api.MATCH_PAGES == len(asked)
    long = ["数" * 200]
    for bad, says in (({}, "{}"), ({"success": False, "message": "no"}, "no"), ({"success": False, "data": []}, '{"success": false, "data": []}'), ({"data": None}, '{"data": null}'),
                      ([], "[]"), (long, m.brief_error('["' + "数" * 200 + '"]', 120))):
        answers[:] = [bad]
        try:
            await api.order_matches(["0xaa"])
        except m.RemoteError as error:
            assert str(error) == "Predict 成交记录应答读不懂：" + says, (says, str(error))
            continue
        raise AssertionError(bad)
    asked.clear()
    answers[:] = [{"success": True, "data": []}] * 2
    assert await api.order_matches(["0xaa"]) == [] and await api.order_matches([f"0x{i}" for i in range(25)]) == [] and len(asked) == 2  # one, and as many as Predict takes
    for hashes in ([], [""], [f"0x{i}" for i in range(26)]):
        try:
            await api.order_matches(hashes)
        except ValueError as error:
            assert "1～25 个订单哈希" in str(error)
            continue
        raise AssertionError(hashes)
    print("ORDER_MATCHES_OK")


# --- 7: the original strategy's records --------------------------------------------------------------------------------------------
def matched(bot, *events, fail: str = "") -> list:
    """The stand-in client's match events: what it is asked."""
    asked: list = []

    async def order_matches(hashes):
        asked.append(list(hashes))
        if fail:
            raise m.RemoteError(fail)
        return list(events)
    bot.live.api.order_matches = order_matches
    return asked


async def bought(shares: float, limit: str = "0.50", fair: float = 0.70, **env):
    """``shares`` of a 100-share taker on 恒生 涨 bought, no price stated (a legacy record): the bot, its record, its hash."""
    bot, t = await A.taker(fair, limit, **env)
    api, oid = bot.live.api, t["live"]["order_id"]
    api.closed[oid] = {**api.open.pop(oid), "status": "CANCELLED", "amountFilled": str(int(shares * WEI))}  # (off the book there as well)
    bot.live_finish(TID, t, row(shares, status="FILLED" if shares == 100 else "CANCELLED"), None, TNOW + 5_000)
    bot.sim_save([(TID, t)])
    assert t["cost_confirmed"] is False and abs(t["avg"] - float(limit)) < 1e-9 and t["live"]["state"] == "done", t
    return bot, t, t["live"]["hash"]


async def read(bot, at: int) -> None:
    """One look for the takers due at ``at``, and its read done."""
    bot.market.now = at
    bot.live_cost_next_ms = at
    bot.live_cost_tick(at)
    if bot.live_cost_task is not None:
        await bot.live_cost_task


async def real_price() -> None:
    bot, t, digest = await bought(100)
    assert abs(t["price"] - 0.51) < 1e-9 and t["shares"] == 100.0  # the limit and the fee a share: $51.00
    stamp, events = m.trade_updated(t), len(t["live"]["events"])
    asked = matched(bot, event(leg(digest, 60, 0.45, 1.2)), event(leg(digest.upper().replace("0X", "0x"), 40, 0.475, 0.8)))
    await read(bot, TNOW + 200_000)
    assert asked == [[digest]], asked
    assert t["cost_confirmed"] is True and abs(t["avg"] - 0.46) < 1e-9 and (t["shares"], t["fee_shares"]) == (98.0, 2.0), t
    assert abs(t["price"] * t["shares"] - 46.0) < 1e-9 and abs(t["slip"] - (0.46 - t["best"])) < 1e-9 and abs(t["fee"] - 0.0092) < 1e-9, (t["price"], t["slip"])
    assert t["cost_read"] == {"at": TNOW + 200_000, "avg_was": 0.5, "cost_was": 51.0}, t["cost_read"]
    assert m.trade_updated(t) == stamp and len(t["live"]["events"]) == events, "not an order that ended just now (the positions check, the page's order)"
    kept = bot.store.get(f"sim:{TID}")
    assert kept["avg"] == t["avg"] and kept["shares"] == 98.0 and kept["cost_confirmed"] is True
    assert bot.store.get(bot.LIVE_COST_KEY)["n"] == 1 and abs(bot.store.get(bot.LIVE_COST_KEY)["less"] - 5.0) < 1e-6
    assert "1 笔已按 Predict 成交记录改成真实成交价（合计少 $5.00）" in bot.live_cost_line() and "还有" not in bot.live_cost_line(), bot.live_cost_line()
    # known: not asked again
    await read(bot, TNOW + 300_000)
    assert len(asked) == 1, asked
    # the account holds just these shares: no trim, nothing adopted
    A.holding(bot, t, 98.0)
    await A.positions_checks(bot, TNOW + 400_000)
    assert (t["shares"], t["fee_shares"]) == (98.0, 2.0) and abs(t["price"] * 98 - 46.0) < 1e-9
    # its market settled: the shares held paid out, the money spent
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 500_000, "本地预结算")
    assert abs(pnl(t) - 52.0) < 1e-6, pnl(t)
    print("REAL_PRICE_OK")


async def trimmed_already() -> None:
    """A record the positions check has cut keeps its shares: only the money is the real one."""
    bot, t, digest = await bought(50)
    A.holding(bot, t, 49.0)
    await A.positions_checks(bot, TNOW + 120_000)
    assert (t["shares"], t["fee_shares"]) == (49.0, 1.0) and abs(t["price"] * 49 - 25.0) < 1e-4
    matched(bot, event(leg(digest, 50, 0.42, 1.0)))
    await read(bot, TNOW + 200_000)
    assert (t["shares"], t["fee_shares"]) == (49.0, 1.0) and abs(t["price"] * 49 - 21.0) < 1e-9 and "fee_calc" not in t, (t["shares"], t["price"])
    # the fee not stated in shares, nothing cut yet: the average and the fee a share, the cut the positions check's
    bot, t, digest = await bought(50)
    matched(bot, event(leg(digest, 50, 0.42, None)))
    await read(bot, TNOW + 200_000)
    assert t["shares"] == 50.0 and not t.get("fee_shares") and abs(t["price"] - 0.42 * 1.02) < 1e-9 and t["cost_confirmed"] is True, t
    A.holding(bot, t, 49.0)
    await A.positions_checks(bot, TNOW + 300_000)
    assert (t["shares"], t["fee_shares"]) == (49.0, 1.0) and abs(t["price"] * 49 - 21.0) < 1e-4, (t["shares"], t["price"])
    print("TRIMMED_KEPT_OK")


async def settled_already() -> None:
    """A record settled before its matches were read: its fee was cut at the limit's average (live_fee_trim) — cut and costed at the real
    one, its P&L and the day's figure with it."""
    bot, t, digest = await bought(100, limit="0.65", fair=0.90)
    bot.sim_settle(t, 0.0, "收盘 跌", TNOW + 30_000, "本地预结算")
    bot.sim_save([(TID, t)])
    held = t["shares"]
    assert t["fee_calc"] and held < 100 and abs(pnl(t) + 65.0) < 1e-6
    day = bot.live_daily_pnl(bot.sim_trades(), TNOW + 40_000)
    assert abs(day + 65.0) < 1e-6
    epoch = bot.__dict__.get("live_pnl_epoch", 0)
    fee = 100 * 0.02 * 0.4 / 0.6
    matched(bot, event(leg(digest, 100, 0.60, fee)))
    await read(bot, TNOW + 200_000)
    assert abs(t["shares"] - (100 - fee)) < 1e-5 and t["shares"] < held and abs(t["shares"] + t["fee_shares"] - 100) < 1e-9, (t["shares"], held)
    assert abs(pnl(t) + 60.0) < 1e-6 and abs(bot.live_daily_pnl(bot.sim_trades(), TNOW + 210_000) + 60.0) < 1e-6 and "late" not in t
    assert bot.__dict__["live_pnl_epoch"] > epoch
    # ...with no fee stated, by Predict's formula at the real average
    bot, t, digest = await bought(100, limit="0.65", fair=0.90)
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
    bot.sim_save([(TID, t)])
    matched(bot, event(leg(digest, 100, 0.60, None)))
    await read(bot, TNOW + 200_000)
    assert abs(t["shares"] - (100 - fee)) < 1e-5 and abs(pnl(t) - (100 - fee - 60)) < 1e-5, (t["shares"], pnl(t))
    print("SETTLED_RECUT_OK")


async def not_booked() -> None:
    """What does not add up, does not read or costs more than the limit allows books nothing: asked again after a while."""
    bot, t, digest = await bought(100)
    before = {k: v for k, v in t.items()}
    asked = matched(bot, event(leg(digest, 60, 0.45, 1.2)))  # a match not listed yet
    at = TNOW + 200_000
    await read(bot, at)
    assert t == before and bot.live_cost_waits[digest] == (1, at + 60_000), bot.live_cost_waits
    await read(bot, at + 59_000)
    assert len(asked) == 1, "asked again only once its wait is over"
    assert "还有 1 笔按限价记、等读成交记录" in bot.live_cost_line(), bot.live_cost_line()
    asked = matched(bot, event(leg(digest, 100, 0.52, 2.0)))  # dearer than its limit: not this order's figures
    await read(bot, at + 61_000)
    assert len(asked) == 1 and t == before and bot.live_cost_waits[digest] == (2, at + 61_000 + 300_000)
    matched(bot, event({**leg(digest, 100, 0.45, 2.0), "price": "?"}))
    await read(bot, at + 400_000)
    assert t == before and "读不懂" in bot.live_cost_line(), bot.live_cost_line()
    # a read that fails is nobody's try: the next look asks for all of them again
    asked = matched(bot, fail="Predict 接口超时")
    tries = dict(bot.live_cost_waits)
    await read(bot, at + 10_000_000)
    assert len(asked) == 1 and bot.live_cost_waits == tries and "Predict 接口超时" in bot.live_cost_line() and t == before
    assert bot.live_cost_next_ms == at + 10_000_000 + bot.LIVE_COST_LOOK_MS
    # the last wait stays
    for n in range(3, 8):
        matched(bot)
        await read(bot, at + n * 100_000_000)
    assert bot.live_cost_waits[digest][1] - (at + 700_000_000) == bot.LIVE_COST_WAITS_MS[-1]
    matched(bot, event(leg(digest, 100, 0.48, 2.0)))
    await read(bot, at + 900_000_000)
    assert t["cost_confirmed"] is True and digest not in bot.live_cost_waits and not bot.live_cost_error
    print("NOT_BOOKED_OK")


async def not_asked() -> None:
    """A maker, an order still out, one with nothing filled, one with no hash, one booked from the account's holding: never asked for."""
    bot, t, digest = await bought(100)
    hash_of = bot.live_cost_hash
    assert hash_of(t) == digest
    for change in ({"maker": True}, {"cost_confirmed": True}, {"cost_confirmed": None}, {"shares": 0.0}, {"live": None}):
        assert hash_of({**t, **change}) == "", change
    for change in ({"state": "cancelling"}, {"state": "unknown"}, {"state": "open"}, {"hash": ""},
                   {"adopted": {"at": TNOW, "shares": 5}}, {"events": [{"at": TNOW, "what": "账户在这一边的持仓比记录多 5 份"}]}):
        assert hash_of({**t, "live": {**t["live"], **change}}) == "", change
    # the stand-ins of other suites and clients without the read: nothing starts
    bot.live_cost_next_ms = 1
    bot.live_cost_tick(TNOW + 10 ** 6)
    assert bot.live_cost_task is None
    # moved to another key while the read was on its way: neither the fresh order at the slot nor the moved one takes it now
    matched(bot, event(leg(digest, 100, 0.45, 2.0)))
    bot.market.now = TNOW + 200_000
    fresh = {**t, "live": {**t["live"], "hash": "0xfresh"}}
    bot.sim_trades = lambda: {TID: fresh}
    await bot.live_cost_round([(TID, digest)])
    assert fresh["cost_confirmed"] is False and t["cost_confirmed"] is False and digest not in bot.live_cost_waits
    print("NOT_ASKED_OK")


async def both_sides() -> None:
    """Item 13: 100 涨 and 100 跌 bought by takers, 98 of each held: the positions check took each side's shortfall for shares merged with
    the other's — both kept their fee's shares. The matches say what each order holds."""
    async def world():
        bot, t, digest = await bought(100)
        down = m.json.loads(m.json.dumps(t))
        down.update(side="down", label="吃跌")
        down["live"].update(hash="0xdown", order_id="900")
        down["live"]["want"].update(index_set=2, side="down")
        bot.sim_save([(TID.replace("|up|", "|down|"), down)])
        rows = []
        for want, shares in ((t["live"]["want"], 98.0), (down["live"]["want"], 98.0)):
            A.holding(bot, {"live": {"want": want}}, shares)
            rows += bot.live.api.positions_rows
        bot.live.api.positions_rows = [{**r, "id": f"p{i}"} for i, r in enumerate(rows)]
        return bot, t, bot.sim_trades()[TID.replace("|up|", "|down|")], digest
    bot, up, down, digest = await world()
    await A.positions_checks(bot, TNOW + 120_000)
    assert (up["shares"], down["shares"]) == (100.0, 100.0), "the check alone cannot tell the fee from a merge"
    matched(bot, event(leg(digest, 100, 0.47, 2.0)), event(leg("0xdown", 100, 0.45, 2.0)))
    await read(bot, TNOW + 200_000)
    assert (up["shares"], down["shares"]) == (98.0, 98.0) and abs(up["price"] * 98 - 47) < 1e-9 and abs(down["price"] * 98 - 45) < 1e-9, (up["shares"], down["shares"])
    await A.positions_checks(bot, TNOW + 400_000)
    assert (up["shares"], down["shares"]) == (98.0, 98.0)
    print("BOTH_SIDES_OK")


async def settled_long_ago() -> None:
    """Won before 1.154.82, the fee's shares never taken off: 100 bought at 50¢, paid out on 100 where 98 were held. The read takes them off —
    in the record's own day: the day's loss stop is not told of it (sixty such winners were −$60 "lost today", and tripped it)."""
    day = 86_400_000

    async def world(payout_of, price: float):
        bot, t, _ = await bought(100, limit="0.50", fair=0.70, LIVE_MAX_DAILY_LOSS_USD="50")
        notes: list = []
        bot.live_notify = lambda text, key="", **kw: notes.append(text)
        pairs = []
        for i in range(120):
            one = m.json.loads(m.json.dumps(t))
            one["live"]["hash"], one["opened"] = f"0x{i:03d}", t["opened"] + i
            m.Bot.sim_settle(bot, one, payout_of(i), "收盘", TNOW + 60_000 + i, "Predict 最终结果")  # (as 1.154.81 settled: no fee taken off)
            pairs.append((f"{TID}#{i + 1}", one))
        bot.store.delete_keys([f"sim:{TID}"])
        bot.sim_cache = None
        bot.sim_save(pairs)
        matched(bot, *(event(leg(f"0x{i:03d}", 100, price, 2.0)) for i in range(120)))
        total = lambda: round(sum(pnl(x) for x in bot.sim_trades().values()), 2)
        now, was = TNOW + 25 * day, total()
        assert bot.live_daily_pnl(bot.sim_trades(), now) == 0.0
        for _ in range(8):
            now += 60_001
            bot.live_cost_next_ms = now
            await read(bot, now)
        trades = bot.sim_trades()
        assert all(x["cost_confirmed"] is True and x["shares"] == 98.0 and not x.get("late") for x in trades.values())
        assert bot.live_daily_pnl(trades, now) == 0.0, "nothing was lost today"
        bot.live_check_kill(trades, now)
        assert not bot.live_killed() and len(notes) == 1, notes
        return bot, round(total() - was, 2), notes[0]
    _, change, said = await world(lambda i: float(i % 2 == 0), 0.50)  # half won, half lost, all bought at the limit
    assert change == 0.0 and "合计少 $120.00。其中 120 笔早期的单没扣过手续费的那几份，这次一起扣了。复盘页的累计盈亏合计不变（各笔有增有减，算在各笔自己的日子里，不算今天的盈亏）" in said, (change, said)
    _, change, said = await world(lambda i: 1.0, 0.50)
    assert change == -120.0 and "复盘页的累计盈亏因此少了 $120.00（算在各笔自己的日子里，不算今天的盈亏）" in said, (change, said)
    _, change, said = await world(lambda i: 1.0, 0.45)
    assert change == 480.0 and "合计少 $720.00" in said and "复盘页的累计盈亏因此多了 $480.00（" in said, (change, said)
    # one settled today counts whole, at what it is now
    bot, t, digest = await bought(100, limit="0.50", fair=0.70, LIVE_MAX_DAILY_LOSS_USD="50")
    bot.sim_settle(t, 0.0, "收盘", TNOW + 60_000, "Predict 最终结果")
    bot.live_save(TID, t)
    first = bot.live_daily_pnl(bot.sim_trades(), TNOW + 120_000)
    matched(bot, event(leg(digest, 100, 0.45, 2.0)))
    await read(bot, TNOW + 200_000)
    assert (round(first, 6), round(bot.live_daily_pnl(bot.sim_trades(), TNOW + 200_000), 6)) == (-50.0, -45.0)
    print("SETTLED_LONG_AGO_OK")


async def cut_once() -> None:
    """The cost read lands while the minute's positions check waits for another order's record: the fee's shares go once. The check had added
    the records up before (100), and scaled the 98 left by 98/100 again: 96.04 for good."""
    for by in ("the cost", "a settlement"):
        bot, t, digest = await bought(100)
        other = m.json.loads(m.json.dumps(t))  # another outcome's order, ended with nothing filled as far as its record says
        other.update(market_id="202", shares=0.0, status="cancelled", unfilled=100.0, fills=[], filled=None, maker=True, cost_confirmed=None)
        other["live"].update(hash="0xother", order_id="777")
        other["live"]["want"].update(market_id="202", index_set=1, token="tok202")
        bot.sim_save([("other|up|挂", other)])
        want = t["live"]["want"]
        rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]}, "amount": wei(98)}]
        bot.live.api.positions_rows = list(rows)
        at = TNOW + 200_000
        bot.live_late_checked = 0
        await bot.live_late_fills(at)
        assert t["shares"] == 100.0 and len(bot.live_trim_seen) == 1, "two shares short: noted, not cut yet"
        # the account holds 10 on the other outcome: its order's own record is read — and the first one's is booked meanwhile
        bot.live.api.positions_rows = rows + [{"id": "p2", "market": {"id": 202, "title": "别的"}, "outcome": {"name": "Yes", "indexSet": 1, "onChainId": "tok202"}, "amount": wei(10)}]
        matched(bot, event(leg(digest, 100, 0.46, 2.0)))

        async def order(oid, h=""):
            if str(oid) == "777":
                bot.market.now = at + 61_000
                if by == "the cost":
                    await bot.live_cost_round([(TID, digest)])
                else:
                    bot.sim_settle(t, 1.0, "收盘", at + 61_000, "本地预结算")
            return {"id": oid, "status": "CANCELLED", "amount": wei(100), "amountFilled": "0"}
        bot.live.api.order = order
        for k in range(1, 6):
            bot.live_late_checked = 0
            await bot.live_late_fills(at + k * 61_000)
        t = bot.sim_trades()[TID]
        assert (t["shares"], t["fee_shares"]) == (98.0, 2.0), (by, t["shares"], t.get("fee_shares"))
    print("CUT_ONCE_OK")


async def pace_and_backlog() -> None:
    """The first look 150 s after the start, 25 orders a read, the newest first, ten seconds apart while more are due, a minute once none is left; a
    backlog told once, when it is done."""
    bot, t, _ = await bought(100)
    notes: list = []
    bot.live_notify = lambda text, key="", **kw: notes.append((key, text))
    pairs = []
    for i in range(60):
        one = m.json.loads(m.json.dumps(t))
        one["live"]["hash"] = f"0x{i:03d}"
        one["opened"] = t["opened"] + i + 1
        pairs.append((f"{TID}#{i + 1}", one))
    bot.store.delete_keys([f"sim:{TID}"])
    bot.sim_cache = None
    bot.sim_save(pairs)
    asked = matched(bot, *(event(leg(f"0x{i:03d}", 100, 0.45, 2.0)) for i in range(60)))
    at = TNOW + 1_000_000
    bot.live_cost_next_ms = 0
    bot.live_cost_tick(at)
    assert bot.live_cost_next_ms == at + bot.LIVE_COST_FIRST_MS and bot.live_cost_task is None
    looks = []
    now = at + bot.LIVE_COST_FIRST_MS
    while len(looks) < 5:
        bot.market.now = now
        before = len(asked)
        bot.live_cost_tick(now)
        if bot.live_cost_task is not None and not bot.live_cost_task.done():
            bot.live_cost_tick(now + 10 ** 6)  # one read at a time
            await bot.live_cost_task
        assert len(asked) - before <= 1
        looks.append((len(asked), bot.live_cost_next_ms - now))
        now = bot.live_cost_next_ms
    assert looks == [(1, 10_000), (2, 10_000), (3, 60_000), (3, 60_000), (3, 60_000)], looks
    assert [len(x) for x in asked] == [25, 25, 10] and asked[0][-1] == "0x059" and asked[0][0] == "0x035" and asked[2][0] == "0x000", asked
    told = [text for key, text in notes if key == "live:cost"]
    assert len(told) == 1 and "过去 60 笔吃单" in told[0] and "合计少 $360.00" in told[0].replace("$ ", "$"), notes  # $51.00 → $45.00 each
    assert bot.store.get(bot.LIVE_COST_KEY) == {"n": 60, "less": 360.0, "pnl": 0.0, "fees": 0, "told": True}, bot.store.get(bot.LIVE_COST_KEY)  # (none settled)
    # a handful at the first look ever is the day's own: never told
    bot, t, digest = await bought(100)
    notes = []
    bot.live_notify = lambda text, key="", **kw: notes.append((key, text))
    matched(bot, event(leg(digest, 100, 0.45, 2.0)))
    for k in range(3):
        await read(bot, TNOW + 200_000 + k * 60_000)
    assert t["cost_confirmed"] is True and not [n for n in notes if n[0] == "live:cost"], notes
    # not in the seconds the rule taker has the loop to itself
    bot, t, digest = await bought(100)
    asked = matched(bot, event(leg(digest, 100, 0.45, 2.0)))
    bot.rules_quiet = lambda: 3.0
    await read(bot, TNOW + 200_000)
    assert not asked
    print("PACE_BACKLOG_OK")


async def from_the_sync() -> None:
    """The step's sync starts it, beside itself; a stop finds it among the loose tasks; a fill's notice says ≤ while the price is the limit."""
    bot, t, digest = await bought(100)
    gate = asyncio.Event()

    async def order_matches(hashes):
        await gate.wait()
        return [event(leg(digest, 100, 0.45, 2.0))]
    bot.live.api.order_matches = order_matches
    bot.live_cost_next_ms = 1
    await tstep(bot, TNOW + 200_000, hsi(0.70, [("0.45", "300")], [("0.90", "400")], TNOW + 200_000))
    task = bot.live_cost_task
    assert task is not None and not task.done() and task in bot.loose_tasks()
    gate.set()
    await task
    assert t["cost_confirmed"] is True and t["shares"] == 98.0
    notes: list = []
    bot, t = await A.taker()
    bot.live_notify = lambda text, key="", **kw: notes.append(text)
    bot.live_apply(TID, t, row(40), None, TNOW + 3_000)
    bot.live_apply(TID, t, row(100, price=0.48), None, TNOW + 4_000)
    assert "≤51.0¢×40 份" in notes[0] and " 49.0¢×60 份" in notes[1], notes
    print("FROM_THE_SYNC_OK")


# --- 7: the rule taker's windows ------------------------------------------------------------------------------------------------------
PLACED = iter(range(1, 10_000))


def rule_order(t, digest: str, shares: float = 100.0, limit: float = 0.45, **more) -> dict:
    return {"state": "final", "id": digest[-3:], "hash": digest, "shares": shares, "filled": shares, "limit": limit, "fee_bps": 200,
            "at": t.now() + next(PLACED), **more}


def window(t, slug: str, *orders, side: str = "up", **more) -> dict:
    rec = {"slug": slug, "name": slug, "rule": next(iter(R.RULE_OF)), "side": side, "mode": "on", "market_id": "7", "index_set": 1, "start_ms": t.now() - 3_600_000,
           "end_ms": t.now() - 2_700_000, "orders": list(orders), "result": "", "pnl": None, **more}
    t.recs[slug] = rec
    return rec


async def rule_taker() -> None:
    t, api, clock, x = TR.taker()
    asked: list = []
    events: list = []
    api.blocked_until = 0.0

    async def order_matches(hashes):
        asked.append(list(hashes))
        return list(events)

    async def market(mid):
        return {"id": 7, "status": "RESOLVED", "resolution": {"name": "Up"}, "outcomes": []}
    api.order_matches, api.market = order_matches, market
    keep = R.core.predict_resolution, R.core.PredictFeed.market_settled
    R.core.predict_resolution, R.core.PredictFeed.market_settled = (lambda mk: {"name": "Up"}), staticmethod(lambda mk: True)
    try:
        # the real price read before the window is settled: its P&L right from the first
        events[:] = [event(leg("0xw1", 100, 0.41, 2.0))]
        rec = window(t, "w1", rule_order(t, "0xW1"))
        await t.settle()
        o = rec["orders"][0]
        assert asked == [["0xW1"]] and o["avg_stated"] is True and abs(o["avg"] - 0.41) < 1e-9 and o["fills_read"] == 100.0, o
        assert abs(rec["pnl"] - (98 - 41)) < 1e-6, rec["pnl"]  # +$53.00 at the limit
        assert "按限价算" not in x.notes[-1], x.notes
        # three orders of a window: one read — and in the per-second hours none, an offer pushed meanwhile would wait for it: said, made exact after
        for fast in (False, True):
            asked.clear()
            events[:] = [event(leg(f"0xf{i}", 100, 0.40 + i / 100, 2.0)) for i in range(3)]
            rec = window(t, f"three{fast}", *(rule_order(t, f"0xf{i}") for i in range(3)))
            t.fast = fast
            await t.settle()
            assert asked == ([] if fast else [["0xf0", "0xf1", "0xf2"]]) and abs(rec["pnl"] - (3 * 98 - (135 if fast else 123))) < 1e-6, (asked, rec["pnl"])
            assert ("（成本先按限价算，读到真实成交价后自动改准）" in x.notes[-1]) is fast, x.notes[-1]
        t.fast, t.cost_next_ms = False, 0
        await t.true_costs()
        assert len(asked) == 1 and abs(rec["pnl"] - (3 * 98 - 123)) < 1e-6, (asked, rec["pnl"])
        # not listed yet: booked at the limit, what it cost at the most — and costed anew once the matches are there
        events[:] = []
        rec = window(t, "w2", rule_order(t, "0xw2"))
        await t.settle()
        assert abs(rec["pnl"] - (98 - 45)) < 1e-6 and "还没对上" in rec["orders"][0]["fills_error"], rec
        asked.clear()
        t.cost_next_ms = 0
        await t.true_costs()
        assert asked == [["0xw2"]] and rec["orders"][0]["cost_tries"] == 1 and rec["orders"][0]["cost_next_ms"] == clock.ms + 60_000
        await t.true_costs()
        assert len(asked) == 1, "a read a minute at the most"
        clock.ms += 60_000
        events[:] = [event(leg("0xw2", 100, 0.40, 2.0))]
        await t.true_costs()
        assert len(asked) == 2 and abs(rec["pnl"] - (98 - 40)) < 1e-6 and "fills_error" not in rec["orders"][0], rec
        assert t.owner.store.get("rule:w2")["pnl"] == rec["pnl"], "saved"
        clock.ms += 60_000
        await t.true_costs()
        assert len(asked) == 2, "known: not asked again"
        # the windows settled before this version: 25 a read, the newest first; a loss, a split; paper and the new protocol's left alone
        old = [window(t, f"p{i}", rule_order(t, f"0xp{i}"), result="down", pnl=-45.0) for i in range(28)]
        split = window(t, "ps", rule_order(t, "0xps"), side="down", result="split", pnl=4.0)
        paper = window(t, "pp", rule_order(t, "0xpp"), mode="paper", result="down", pnl=-45.0)
        v2 = window(t, "pv", rule_order(t, "0xpv", protocol=m.PREDICT_PROTOCOL), result="down", pnl=-45.0)
        events[:] = [event(leg(f"0xp{i}", 100, 0.42, 2.0)) for i in range(28)] + [event(leg("0xps", 100, 0.40, 2.0))]
        asked.clear()
        clock.ms += 60_000
        await t.true_costs()
        assert len(asked) == 1 and len(asked[0]) == 25 and asked[0][-1] == "0xps" and asked[0][0] == "0xp4", asked
        assert abs(split["pnl"] - (49 - 40)) < 1e-6 and abs(old[27]["pnl"] + 42) < 1e-6 and old[0]["pnl"] == -45.0
        # not in the per-second hours, nor while the key cools down
        clock.ms += 60_000
        t.fast = True
        await t.true_costs()
        t.fast, api.blocked_until = False, 1e18
        await t.true_costs()
        api.blocked_until = 0.0
        assert len(asked) == 1
        await t.true_costs()
        assert [round(r["pnl"], 6) for r in old] == [-42.0] * 28 and paper["pnl"] == v2["pnl"] == -45.0, [r["pnl"] for r in old]
        # dearer than the limit allows, a sale: nothing booked
        for n, bad in enumerate((leg("0xb0", 100, 0.47, 2.0), leg("0xb1", 100, 0.40, 2.0, quote="Ask"))):
            rec = window(t, f"b{n}", rule_order(t, f"0xb{n}"), result="up", pnl=53.0)
            events[:] = [event(bad)]
            clock.ms += 600_000
            await t.true_costs()
            assert rec["pnl"] == 53.0 and rec["orders"][0].get("avg") is None and rec["orders"][0]["fills_error"], rec
        # the loop's tick does it
        calls: list = []

        async def true_costs():
            calls.append(1)
        t.true_costs = true_costs
        await t.tick()
        assert calls == [1]
    finally:
        R.core.predict_resolution, R.core.PredictFeed.market_settled = keep
    # a fill's notice: the limit is said to be the limit while the price is not known
    x.notes.clear()
    rec = window(t, "n1", {"state": "open", "id": "9", "hash": "0xn1", "shares": 100.0, "filled": 0.0, "limit": 0.45, "fee_bps": 200, "at": t.now()})
    t.take_fills(rec, rec["orders"][0], row(40))
    t.take_fills(rec, rec["orders"][0], row(100, price=0.44))
    assert "成交价还没读到，先按限价记" in x.notes[0] and "先按限价记" not in x.notes[1], x.notes
    print("RULE_TAKER_COSTS_OK")


# --- 9: rounds and levels ---------------------------------------------------------------------------------------------------------------
def rounds_and_levels() -> None:
    assert [P.count_text(*x) for x in ((0, 0), (3, 3), (3, 12), (1, 7))] == ["0 场", "3 场", "3 场 12 档", "1 场 7 档"]
    assert P.rounds_text([]) == "0 场" and P.rounds_text(["a", "a#1", "a#2@3", "b", "b@1"]) == "2 场 5 档" and P.rounds_text(iter(["a", "b"])) == "2 场"
    rows = [{"slug": s} for s in ("a", "b", "a#1", "c", "c#1", "b#1", "d@2", "d#1")]
    got = lambda n: ([r["slug"] for r in P.last_rounds(rows, n)[0]], P.last_rounds(rows, n)[1])
    assert got(1) == (["d@2", "d#1"], 1) and got(2) == (["b", "b#1", "d@2", "d#1"], 2) and got(9) == ([r["slug"] for r in rows], 4) and P.last_rounds([], 5) == ([], 0)
    print("ROUNDS_TEXT_OK")


async def preopen_counts() -> None:
    start = tp.NOW + 900_000
    slugs = [f"btc-updown-15m-{(start + k * 900_000) // 1000}" for k in range(3)]
    ctl, api, clock = tp.controller([tp.market(at=start + k * 900_000, mid=700 + k) for k in range(3)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS="48x20,47x40,46x40",
                                    PREOPEN_AHEAD_MINUTES="60", PREOPEN_DEEP_AHEAD_MINUTES="60")
    await ctl.discover()
    status = ctl.status()
    assert "队列 3 场 12 档（9 档是刚发布场次的深档，第 1 档先挂" in status and "场在等" not in status, [x for x in status.split("\n") if "队列" in x]
    assert "队列 3 场，等候 3 场 9 档：" in ctl.check(), ctl.check()
    clock.ms += P.FRESH_DEEP_WAIT_MS
    ctl.unpark()
    queued = ctl.queued_keys()
    assert {k.split("#")[0] for k in queued} == set(slugs) and len(queued) == 12, queued  # three rounds of four levels
    line = next(x for x in ctl.status().split("\n") if "队列 " in x)
    assert "队列 3 场 12 档" in line, line
    assert "队列 3 场 12 档，等候 0 场" in ctl.check(), ctl.check()
    items = [ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())]
    for c in items[4:]:
        ctl.parked[c["slug"]] = (clock.ms + 60_000, c)
    status = ctl.status()
    assert "队列 2 场 8 档（2 场 8 档在等，见暂不新挂）" in status and "队列 0 场，等候 2 场 8 档：" in ctl.check(), (status, ctl.check())
    ctl.parked.clear()
    for c in items:
        assert await ctl.place_pair(c) == ""
    rows = [p for p in ctl.ledger.rows.values()]
    assert len(rows) == 12
    # taken over at a start; quoted again
    ctl.resumed, ctl.resumed_windows, ctl.requoted, ctl.requoted_windows = 12, set(slugs), 5, set(slugs[:2])
    status = ctl.status()
    assert "本次启动接管 3 场 12 档；重新报价 2 场 5 档" in status, status
    # ...a round whose levels are quoted again one by one, or twice over, is one
    moved, ctl.requoted_windows, ctl.requoted = ctl.move, set(), 0
    ctl.move = lambda aside: None
    for key in (rows[0]["slug"], rows[1]["slug"], rows[0]["slug"]):
        assert P.window_of(ctl.ledger.rows[key]) == slugs[0]
        ctl.enqueue(tp.market(at=start, mid=700), slugs[0], [(key, 0, P.D("0.48"), P.D("20"))], {}, {"found": 0})
    assert "重新报价 1 场 3 档" in ctl.status(), ctl.status()
    ctl.move = moved
    while not ctl.queue.empty():
        ctl.queue.get_nowait()
    # what the last windows measured: rounds, every level of theirs
    clock.ms = start + 1_900_000
    for k, p in enumerate(rows):
        p.update(cancel_sent_ms=p["cancel_ms"], cancel_done_ms=p["cancel_ms"] + 300 + k, open_seen_ms=p["start_ms"] - 40_000, phase="closing")
    line = ctl.timing_line()
    assert "最近 3 场）" in line and "最晚 40；3 场）" in line and "；3 场）" in line.split("挂上时距开场")[1] and "12 场" not in line, line
    for p in rows:
        p.pop("open_seen_ms")
    assert "撮合开启：3 场到撤单时还没见到 OPEN" in ctl.timing_line(), ctl.timing_line()
    # not cleared long after: the check's counts, the notice's "another so many"
    for p in rows:
        for o in p["orders"].values():
            o["state"] = "removed"
    clock.ms = start + 3 * 3_600_000
    stuck = ctl.stuck_pairs(clock.ms)
    assert len(stuck) == 12 and "分钟未结清：3 场 12 档：" in ctl.check(), ctl.check()
    told: list = []
    ctl.notify = lambda text, key="", **kw: told.append(text)
    ctl.check_stuck(clock.ms)
    assert len(told) == 3 and all("（另有 9 档同样未结清" in x for x in told), told
    # filled, waiting for the result: rounds
    for p in rows[:8]:
        for o in p["orders"].values():
            o.update(filled=5.0, state="final")
    assert ctl.results_awaited(clock.ms) == len({P.window_of(p) for p in rows if P.awaiting_result(p, clock.ms)}) and ctl.results_awaited(clock.ms) in (2, 3)
    await tp.PreopenTests.finish(None, ctl)
    print("PREOPEN_COUNTS_OK")


# --- 10: whose shares a position is --------------------------------------------------------------------------------------------------------
def position(mid: int, index: int, shares: float, token: str = "", title: str = "") -> dict:
    return {"market": {"id": mid, "title": title or f"m{mid}"}, "outcome": {"name": {1: "Down", 2: "Up"}[index], "indexSet": index, "onChainId": token or f"{mid}{index}"},
            "amount": wei(shares)}


async def whose_position() -> None:
    bot, t, digest = await bought(50)
    want = t["live"]["want"]
    A.holding(bot, t, 50.0)
    mine = bot.live.api.positions_rows[0]
    now = TNOW + 60_000
    filled = {("900", 2): 40.0, ("900", 1): 37.0, ("901", 2): 20.0, ("902", 1): 30.0}
    unsure = {("903", 2)}
    recs = {"w": {"mode": "on", "start_ms": now, "market_id": "904", "index_set": 1, "orders": [{"filled": 100.0, "state": "final", "limit": 0.5, "avg": 0.5, "fee_bps": 200}]}}
    held_r = R.filled_by_outcome(recs, now)[("904", 1)]
    looks: list = []

    def fills(days=30):
        looks.append(days)
        return dict(filled)
    bot.preopen_filled, bot.preopen_unverified, bot.rules_records = fills, lambda: set(unsure), lambda: recs
    bot.preopen_fills_unknown = lambda: ""
    tail = lambda row, *more: bot.position_lines([row, *more], bot.sim_trades(), now)[0].split("份", 1)[1]
    assert tail(position(901, 2, 20.0)) == "｜预挂成交 20 份，一致"
    assert tail(position(901, 2, 25.0)) == "｜预挂成交 20 份，比记录多 5 份" and tail(position(901, 2, 18.5)) == "｜预挂成交 20 份，比记录少 1.5 份"
    assert tail(position(904, 1, held_r)) == f"｜规则吃单成交 {held_r:g} 份，一致"
    # both sides bought: what is gone from both is merged — here all of the smaller side; the other side's row counts what is left of it
    assert tail(position(900, 2, 3.0)) == "｜预挂成交 40 份，其中 37 份已和另一边合并成 USDT，一致", tail(position(900, 2, 3.0))
    assert tail(position(900, 2, 40.0), position(900, 1, 37.0)) == "｜预挂成交 40 份，一致"
    assert tail(position(900, 2, 30.0), position(900, 1, 37.0)) == "｜预挂成交 40 份，比记录少 10 份"
    assert bot.position_lines([position(900, 2, 30.0)], bot.sim_trades(), now, whole=[position(900, 1, 37.0), position(900, 2, 30.0)])[0].endswith("比记录少 10 份"), \
        "the other side's row past the lines listed counts too"
    # an order there whose fills are not read yet: neither hand-bought nor an odd count
    assert tail(position(903, 2, 9.0)) == "｜记录？（预挂或规则吃单这一边的成交还没读完，无法对照）"
    unsure.add(("901", 2))
    bot.side_seen = None
    assert tail(position(901, 2, 25.0)) == "｜预挂成交 20 份，比记录多 5 份（预挂或规则吃单这一边的成交还没读完）"
    # nobody's: as it read
    assert tail(position(905, 2, 9.0)) == "｜⚠️ 无记录（本机器人近两天没有这一边的订单：手动买的或旧持仓，到期照常自动领取）"
    # the original strategy's: its record alone, and beside the others' shares on the same side
    line = bot.position_lines([mine], bot.sim_trades(), now)[0]
    assert line.endswith(f"｜记录 1 笔 50 份（#{t['live']['order_id']}），一致"), line
    here = L.position_side(mine)
    filled[here] = 12.0
    bot.side_seen = None
    line = bot.position_lines([{**mine, "amount": wei(62)}], bot.sim_trades(), now)[0]
    assert line.endswith(f"｜记录 1 笔 50 份（#{t['live']['order_id']}） + 预挂成交 12 份，一致"), line
    # looked up once in ten seconds, whatever the number of rows and builds
    looks.clear()
    bot.side_seen = None
    for at in (now, now + 5_000, now + 9_999, now + 10_000):
        bot.position_lines([position(900 + i, 2, 5.0) for i in range(8)], bot.sim_trades(), at)
    assert len(looks) == 2, looks
    # the head's counts; the page's colours come of the same words (main.py posTone)
    unsure.discard(("901", 2))
    bot.side_seen = None
    text = bot.positions_text([position(901, 2, 20.0), position(900, 2, 3.0), position(903, 2, 9.0), position(905, 2, 9.0), position(904, 1, 1.0)], now)
    assert text.split("\n")[0] == "Predict 上的持仓 5 个：2 个与记录一致，1 个份数不符，1 个无记录，1 个无法核对", text
    # the pre-open's ledger unreadable: said, not "hand-bought"
    bot.preopen_filled, bot.preopen_fills_unknown = lambda days=30: {}, lambda: "预挂的账本打不开"
    bot.side_seen = None
    assert tail(position(901, 2, 20.0)) == "｜记录？（预挂的账本打不开，无法对照）"

    def broken(days=30):
        raise RuntimeError("disk")
    bot.preopen_filled = broken
    bot.side_seen = None
    assert "｜记录？（预挂和规则吃单的记录没读到：" in bot.position_lines([position(901, 2, 20.0)], {}, now)[0]
    print("WHOSE_POSITION_OK")


async def the_switched_off_ledger() -> None:
    """The mode off: its file read once for both lookups, and again only when it changed."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "p.sqlite3")
        led = P.Ledger(path)
        now = TNOW
        pair = lambda slug, mid, filled, state="final": {"slug": slug, "start_ms": now, "end_ms": now, "cancel_ms": now, "market_id": mid, "phase": "closing", "price": "0.49", "shares": "50",
                                                          "orders": {"up": {"state": state, "filled": filled, "index_set": 2, "hash": "0x1"}, "down": {"state": "final", "filled": 0.0, "index_set": 1, "hash": "0x2"}}}
        led.save(pair("a", "11", 20.0))
        led.save(pair("b", "12", 0.0, "removed"))
        led.close()
        bot, _, _ = await bought(50)
        bot.config = dataclasses.replace(bot.config, preopen=dataclasses.replace(bot.config.preopen, db=path))
        bot.preopen, reads = None, []
        real = bot.preopen_file_rows

        def rows():
            reads.append(1)
            return real()
        bot.preopen_file_rows = rows
        bot.market.now = now + 60_000
        for _ in range(3):
            assert bot.preopen_filled() == {("11", 2): 20.0} and bot.preopen_unverified() == {("12", 2)}
        assert len(reads) == 1, reads
        bot.preopen_filled()[("x", 1)] = 5.0  # (each caller's own copy)
        assert ("x", 1) not in bot.preopen_filled()
        led = P.Ledger(path)
        led.save(pair("c", "13", 7.0))
        led.close()
        assert bot.preopen_filled() == {("11", 2): 20.0, ("13", 2): 7.0} and len(reads) == 2
        bot.market.now += bot.PREOPEN_SIDES_MS
        assert bot.preopen_filled()[("13", 2)] == 7.0 and len(reads) == 3, "once an hour whatever the file: the windows' ages"
        bot.preopen_unsaved = {"d": m.json.dumps(pair("d", "14", 9.0))}  # what the last controller could not write
        assert bot.preopen_filled()[("14", 2)] == 9.0 and len(reads) == 4
        pathlib.Path(path).write_bytes(b"not a database at all, " * 400)
        assert bot.preopen_filled() == {} and bot.preopen_fills_why and bot.preopen_unverified() == set()
        n = len(reads)
        bot.preopen_filled()
        assert len(reads) > n, "an error is not kept"
    print("SWITCHED_OFF_LEDGER_OK")


# --- 12: the orders placed today, whatever sim_prune deleted -------------------------------------------------------------------------------
async def placed_today() -> None:
    bot, t, _ = await bought(50)
    base, day_ms = TID.rpartition("|")[0], m.DAY_MS
    noon = TNOW - (TNOW + 8 * 3_600_000) % day_ms + day_ms // 2  # Beijing's
    bot.market.now = noon
    bot.sim_save([(TID, {**t, "opened": noon})])

    def attempt(slot: str, n: int, opened: int, **live) -> tuple[str, dict]:
        return f"{slot}|挂跌#{n}", {**t, "maker": True, "status": "cancelled", "shares": 0.0, "opened": opened, "id": f"{slot}|挂跌#{n}",
                                   "live": {"state": "done", "order_id": f"{slot}-{n}", "want": {"token": "9"}, **live}}
    mine = [attempt(base, i, noon - i * 1_000, **({"final": "failed"} if i % 10 == 0 else {})) for i in range(1, 61)]  # sixty today, six of them failed
    old = [attempt(base + "x", i, noon - day_ms - i * 1_000) for i in range(1, 41)]  # forty of yesterday, another slot
    bot.sim_save([*mine, *old])
    bot.live_open_ids_at = 1.0
    bot.prunable = lambda trade: True
    said = lambda: tuple(bot.live_status(bot.market.now)[k] for k in ("placed_today", "failed_today"))
    line = lambda: next(l for l in bot.live_text(bot.market.now).split("\n") if "今日下单" in l).split("｜今日下单 ")[1]
    assert said() == (61, 6) and line() == "61｜失败 6", (said(), line())
    assert bot.sim_prune() == 40 + 20 and len(bot.sim_trades()) == 1 + 40
    assert said() == (61, 6) and line() == "61｜失败 6", (said(), line())  # (it read 21 and 2)
    assert bot.store.get(m.SIM_PRUNED_DAY_KEY) == {"day": m.beijing_day(noon / 1000), "placed": 40, "failed": 4}
    # a second pruning of the day adds to it; the next day starts from none, whatever is stored
    bot.sim_save([attempt(base, 100 + i, noon + i * 1_000) for i in range(1, 6)])
    assert said() == (66, 6)
    assert bot.sim_prune() == 5 and said() == (66, 6), said()
    bot.market.now = noon + day_ms
    assert said() == (0, 0), said()
    bot.sim_save([attempt(base, 200 + i, noon + day_ms + i * 1_000) for i in range(1, 26)])
    assert said() == (25, 0) and bot.sim_prune() == 25 and said() == (25, 0), said()
    assert bot.store.get(m.SIM_PRUNED_DAY_KEY)["placed"] == 5
    print("PLACED_TODAY_OK")


async def run() -> None:
    fills_of_an_order()
    await matches_request()
    await real_price()
    await trimmed_already()
    await settled_already()
    await not_booked()
    await not_asked()
    await both_sides()
    await settled_long_ago()
    await cut_once()
    await pace_and_backlog()
    await from_the_sync()
    await rule_taker()
    rounds_and_levels()
    await preopen_counts()
    await whose_position()
    await the_switched_off_ledger()
    await placed_today()
    print("WALK_FIGURES_OK")


if __name__ == "__main__":
    asyncio.run(run())
