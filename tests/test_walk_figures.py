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
import re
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
    assert t["cost_read"] == {"at": TNOW + 200_000, "avg_was": 0.5, "cost_was": 51.0, "shares": 100.0, "fee": 2.0}, t["cost_read"]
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
    bot.live_cost_next_ms = at + 60_000
    bot.live_cost_tick(at + 60_000)  # (at the very ms: over)
    assert bot.live_cost_task is not None and not bot.live_cost_task.done()
    bot.live_cost_task.cancel()
    await asyncio.gather(bot.live_cost_task, return_exceptions=True)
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
    # /diag's line, whole: nothing read and nothing to read, none
    bot.live_cost_apart_n = 0  # (1.155.52: the old ones the matches do not account for are said apart — tests/test_status_words.py)
    for kept, left, error, line in (
            (None, 0, "", ""), ({"n": 0, "less": 0.0}, 0, "Predict 接口超时", ""), (None, 1, "", "吃单成本：0 笔已按 Predict 成交记录改成真实成交价（合计少 $0.00），还有 1 笔按限价记、等读成交记录"),
            ({"n": 1318, "less": 228.17}, 0, "", "吃单成本：1,318 笔已按 Predict 成交记录改成真实成交价（合计少 $228.17）"),
            ({"told": True}, 2, "", "吃单成本：0 笔已按 Predict 成交记录改成真实成交价（合计少 $0.00），还有 2 笔按限价记、等读成交记录"),
            ({"n": 1, "less": 5.0}, 1200, "网" * 90, "吃单成本：1 笔已按 Predict 成交记录改成真实成交价（合计少 $5.00），还有 1,200 笔按限价记、等读成交记录；上次读取失败：" + "网" * 79 + "…")):
        bot.store.delete_keys([bot.LIVE_COST_KEY])
        if kept is not None:
            bot.store.put(bot.LIVE_COST_KEY, kept)
        bot.live_cost_open_n, bot.live_cost_error = left, error
        assert bot.live_cost_line() == line, bot.live_cost_line()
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
        mine = next(iter(bot.live_trim_seen))  # (the outcome, as the check names it)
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
    # each way the fee's shares are taken off forgets the shortfall noted of that outcome, and of no other
    def settlement(bot, t, digest):
        bot.live_fee_trim(t, TNOW + 200_000)

    def later_shares(bot, t, digest):  # 30 of the 100 read after a trim: their fee
        t.update(shares=98.6, fee_shares=1.4, fee_untrimmed=30.0)
        bot.live_fee_more(t, TNOW + 200_000)

    def another_average(bot, t, digest):
        t.update(shares=98.0, fee_shares=2.0, avg=0.40, fee_calc={"avg": 0.5, "shares": 100.0, "cut": 2.0})
        bot.live_fee_recut(t, TNOW + 200_000)

    def the_cost(bot, t, digest):
        assert bot.live_true_cost(t, 100 * WEI, 45 * WEI, 2 * WEI, TNOW + 200_000)
    for way, shares in ((settlement, 98.0), (later_shares, 98.0), (another_average, 98.0), (the_cost, 98.0)):
        bot, t, digest = await bought(100)
        others = {("202", mine[1]): (3.0, TNOW), (mine[0], 3 - mine[1]): (4.0, TNOW)}
        bot.live_trim_seen = {mine: (2.0, TNOW), **others}
        way(bot, t, digest)
        assert bot.live_trim_seen == others and abs(t["shares"] - shares) < 0.5 and t["shares"] < 98.6, (way.__name__, bot.live_trim_seen, t["shares"])
        assert abs(t["shares"] + t["fee_shares"] - 100) < 1e-6, (way.__name__, t["shares"], t["fee_shares"])
    print("CUT_ONCE_OK")


async def what_fits() -> None:
    """What the match events have to say of an order to be booked: its shares, to two hundredths; a price of its own, at its limit or under."""
    bot, t, digest = await bought(100)
    raw = m.json.dumps(t)

    def says(shares: float, spent: float, taken: float | None = 2.0, **want) -> dict | None:
        """The record after it, None where it was not booked (and nothing of it changed)."""
        one = m.json.loads(raw)
        for k, v in want.items():
            one["live"]["want"].pop(k) if v is None else one["live"]["want"].update({k: v})
        before = m.json.dumps(one)
        ok = bot.live_true_cost(one, round(shares * WEI), round(spent * WEI), None if taken is None else round(taken * WEI), TNOW)
        assert ok or m.json.dumps(one) == before, "not booked: nothing touched"
        return one if ok else None
    assert says(100, 45)["avg"] == 0.45 and says(99.985, 45)["shares"] < 98.01 and says(100.015, 45) is not None  # (an order is signed in whole hundredths)
    assert [says(*x) for x in ((99.97, 45), (100.03, 45), (0, 0), (100, 0), (60, 27))] == [None] * 5
    assert says(100, 50.05) is not None and says(100, 50.06) is None and says(100, 70) is None  # the limit, 50¢, and the rounding of its price
    assert says(100, 60, limit=None, cap=0.6) is not None and says(100, 61, limit=None, cap=0.6) is None  # a record from before the limit was kept: the cap
    assert says(100, 60, limit=0.5, cap=0.6) is None and says(100, 99, limit=None, cap=None) is not None  # (both: the limit; neither: a share is $1 at the most)
    assert says(100, 100, limit=None, cap=None) is not None and says(100, 101, limit=None, cap=None) is None
    empty = {**m.json.loads(raw), "shares": 0.0}  # (never asked about: and nothing is made of it)
    assert not bot.live_true_cost(empty, 0, 0, 0, TNOW) and not bot.live_true_cost(empty, WEI, WEI // 2, 0, TNOW) and "cost_read" not in empty
    # the fee: none taken, none in the cost (1.155.57, P1-08: a maker's fill — the formula's stood in it); one that took everything is no fee
    one = says(100, 45, 0.0)
    assert (one["shares"], one.get("fee_shares"), one["price"], one["fee"], one["cost_read"]["fee"]) == (100.0, None, 0.45, 0.0, 0.0), one
    one = says(100, 45, None)
    assert abs(one["price"] - (0.45 + m.taker_fee(0.45, one["live"]["want"]["fee_bps"]))) < 1e-9 and one["price"] > 0.45 and one["cost_read"]["fee"] is None
    assert says(100, 45, 0.0, fee_bps=None)["price"] == 0.45 and says(100, 45, None, fee_bps=None)["price"] == 0.45  # (no rate stated: no fee)
    assert says(100, 45, 100.0)["shares"] == 100.0 and says(100, 45, 99.0)["shares"] == 1.0
    assert says(100, 45, 100.0)["price"] == says(100, 45, None)["price"] and says(100, 45, 100.0)["cost_read"]["fee"] is None  # (no fee either: the formula's)
    one = says(100, 45, None)  # not stated in shares, nothing cut yet: left to the positions check, or the settlement
    assert one["shares"] == 100.0 and one["cost_confirmed"] is True and "fee_calc" not in one
    one = says(100, 45)
    assert one["cost_read"] == {"at": TNOW, "avg_was": 0.5, "cost_was": round(100 * t["price"], 6), "shares": 100.0, "fee": 2.0} and abs(one["price"] * one["shares"] - 45) < 1e-9
    assert one["fee_calc"] == {"avg": 0.45, "shares": 100.0, "cut": 2.0} and one["slip"] == 0.45 - one.get("best", 0.45)
    one = m.json.loads(raw)  # (part of it stated a price before: what it stood at is what is kept)
    one["avg"] = 0.47
    assert bot.live_true_cost(one, 100 * WEI, 45 * WEI, 2 * WEI, TNOW) and one["cost_read"]["avg_was"] == 0.47
    # shares read after a trim whose fee was still to be cut (fee_untrimmed): cut with the rest; a record not settled moves no P&L
    epoch, one = bot.__dict__.get("live_pnl_epoch", 0), m.json.loads(raw)
    one.update(shares=98.6, fee_shares=1.4, fee_untrimmed=30.0, fee_calc={"avg": 0.5, "shares": 70.0, "cut": 1.4})
    assert bot.live_true_cost(one, 100 * WEI, 45 * WEI, 2 * WEI, TNOW) and (one["shares"], one["fee_shares"], "fee_untrimmed" in one) == (98.0, 2.0, False), one
    assert bot.__dict__.get("live_pnl_epoch", 0) == epoch
    print("WHAT_FITS_OK")


async def maker_filled() -> None:
    """1.155.57 (an outside audit, 12-30: P1-08): a taker that found nothing stands on the book until it runs out, and may be sold into: a
    maker's fill, of which Predict takes no fee (its leg states 0 shares: all 38 makers' buys among the test network's latest 40 events read on
    12-31) — the 2 % went off the record all the same, at its settlement or left from one before the read: 100 won, 98 paid out."""
    def makers(digest: str, shares: float = 100, fee: float = 0.0, price: float = 0.50) -> dict:
        return event(leg("0xseller", shares, 1 - price, 1.0, quote="Ask", unit="COLLATERAL"), leg(digest, shares, price, fee))
    for up, worth in ((1.0, 50.0), (0.0, -50.0)):
        for first in ("read", "settled"):
            bot, t, digest = await bought(100)
            matched(bot, makers(digest))
            if first == "read":
                await read(bot, TNOW + 200_000)
                assert (t["shares"], t.get("fee_shares"), t["price"], t["fee"]) == (100.0, None, 0.5, 0.0), t
            bot.sim_settle(t, up, "收盘", TNOW + 300_000, "本地预结算")
            bot.sim_save([(TID, t)])
            if first == "settled":
                assert (t["shares"], t["fee_shares"]) == (98.0, 2.0) and abs(pnl(t) - (98 * up - 50)) < 1e-9, (t["shares"], pnl(t))
                await read(bot, TNOW + 400_000)
            assert (t["shares"], float(t.get("fee_shares") or 0)) == (100.0, 0.0) and abs(pnl(t) - worth) < 1e-9, (up, first, t["shares"], pnl(t))
            bot.live_fee_trim({**t, "status": "filled"}, TNOW + 500_000)
            assert abs(bot.live_daily_pnl(bot.sim_trades(), TNOW + 500_000) - worth) < 1e-9
    # half of it taken as it arrived, half sold into after: the fee of the one half
    bot, t, digest = await bought(100)
    matched(bot, event(leg(digest, 50, 0.48, 1.0)), makers(digest, 50))
    await read(bot, TNOW + 200_000)
    assert (t["shares"], t["fee_shares"]) == (99.0, 1.0) and abs(t["price"] * 99 - 49) < 1e-9 and abs(t["fee"] - 0.0049) < 1e-9, t
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 300_000, "本地预结算")
    assert t["shares"] == 99.0 and abs(pnl(t) - 50) < 1e-9
    # the rest of it learned after that read, and settled before the next: the formula's until the matches say of them all
    bot, t, digest = await bought(50)
    matched(bot, makers(digest, 50))
    await read(bot, TNOW + 200_000)
    assert (t["shares"], t["cost_read"]["shares"], t["cost_read"]["fee"]) == (50.0, 50.0, 0.0)
    bot.live_apply(TID, t, row(100), None, TNOW + 210_000)
    assert t["shares"] == 100.0 and t["cost_confirmed"] is False
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 220_000, "本地预结算")
    bot.sim_save([(TID, t)])
    assert (t["shares"], t["fee_shares"]) == (98.0, 2.0), t
    matched(bot, makers(digest, 60), makers(digest, 40))
    await read(bot, TNOW + 400_000)
    assert (t["shares"], t["fee_shares"], t["cost_read"]["shares"]) == (100.0, 0.0, 100.0) and abs(pnl(t) - 50) < 1e-9, t
    # ...and a price its record states later (no legacy record does): the fee read is not worked out again at it
    one = {**t, "avg": 0.4, "fee_calc": {"avg": 0.5, "shares": 100.0, "cut": 0.0}}
    bot.live_fee_recut(one, TNOW + 500_000)
    assert one["shares"] == 100.0
    print("MAKER_FILLED_OK")


async def fees_of_before() -> None:
    """...and the records of 1.155.50–56 costed by their matches with the fee they stated thrown away: those that cost the very price they were
    signed at (a maker's fill does) asked once more — their P&L right, said once; not counted among those still to be costed."""
    def before(t: dict, limit: float = 0.50, avg: float = 0.50, up: float | None = 1.0) -> None:
        """As 1.155.56 left one whose matches said ``avg`` and no fee, settled on ``up``."""
        bot, fee = make, m.taker_fee(avg, t["live"]["want"]["fee_bps"])
        t.update(shares=100.0, avg=avg, fee=fee, price=avg + fee, cost_confirmed=True, cost_read={"at": 5, "avg_was": 0.77, "cost_was": 51.0})
        t["live"]["want"]["limit"] = limit
        t.pop("fee_calc", None), t.pop("fee_shares", None)
        if up is not None:
            m.Bot.sim_settle(bot, t, up, "收盘", TNOW + 30_000, "Predict 最终结果")
            bot.live_fee_trim({**t, "status": "filled"}, TNOW)  # (nothing of the copy is kept)
            t.update(shares=98.0, fee_shares=2.0, price=avg * 100 / 98, fee_calc={"avg": avg, "shares": 100.0, "cut": 2.0})
    make, t, digest = await bought(100)
    notes: list = []
    make.live_notify = lambda text, key="", **kw: notes.append((key, text))
    make.store.put(make.LIVE_COST_KEY, {"n": 900, "less": 500.0, "pnl": -74.43, "fees": 800, "told": True})
    before(t)
    # (tid, limit, avg, settled on) — the matches: a maker's, a taker's at its limit, one under its limit, a maker's that lost, one not settled
    cases = {"b1": (0.507, 0.50, 1.0), "b2": (0.50, 0.50, 1.0), "b3": (0.50, 0.48, 1.0), "b4": (0.50, 0.50, 0.0), "b5": (0.50, 0.50, None)}
    raw = m.json.dumps(t)
    for tid, (limit, avg, up) in cases.items():
        one = m.json.loads(raw)
        one["live"].update(hash="0x" + tid, order_id=tid)
        one.update(status="filled", opened=TNOW)
        before(one, limit, avg, up)
        make.sim_save([(tid, one)])
    make.sim_save([(TID, t)])
    trades = make.sim_trades()
    assert [make.live_fee_unread(trades[k]) for k in (TID, "b1", "b2", "b3", "b4", "b5")] == [True, True, True, False, True, True]
    asked = matched(make, *(event(leg("0xseller", 100, 0.5, 1.0, quote="Ask", unit="COLLATERAL"), leg(h, 100, 0.50, 0.0)) for h in (digest, "0xb1", "0xb4", "0xb5")),
                    event(leg("0xb2", 100, 0.50, 2.0)), event(leg("0xb3", 100, 0.48, 2.0)))
    was = {k: pnl(trades[k]) for k in (TID, "b1", "b2", "b3", "b4")}
    await read(make, TNOW + 200_000)
    assert len(asked) == 1 and sorted(asked[0]) == sorted([digest.lower(), "0xb1", "0xb2", "0xb4", "0xb5"]), asked
    trades = make.sim_trades()
    got = {k: (trades[k]["shares"], float(trades[k].get("fee_shares") or 0)) for k in (TID, "b1", "b2", "b3", "b4", "b5")}
    assert got == {TID: (100.0, 0.0), "b1": (100.0, 0.0), "b2": (98.0, 2.0), "b3": (98.0, 2.0), "b4": (100.0, 0.0), "b5": (100.0, 0.0)}, got
    assert {k: round(pnl(trades[k]) - v, 6) for k, v in was.items()} == {TID: 2.0, "b1": 2.0, "b2": 0.0, "b3": 0.0, "b4": 0.0}
    assert trades["b5"]["price"] == 0.5 and trades["b2"]["cost_read"] == {"avg_was": 0.77, "cost_was": 51.0, "at": TNOW + 200_000, "shares": 100.0, "fee": 2.0}, trades["b2"]["cost_read"]
    kept = make.store.get(make.LIVE_COST_KEY)
    assert (kept["n"], kept["fees"], kept["free"], kept["free_pnl"], round(kept["pnl"], 6)) == (900, 800, 3, 4.0, -70.43), kept
    assert "还有" not in make.live_cost_line() and "另有" not in make.live_cost_line(), make.live_cost_line()
    # asked once: then said, once
    assert notes == []
    for at in (300_000, 400_000):
        await read(make, TNOW + at)
    assert len(asked) == 1 and notes == [("live:cost-free", "ℹ️ 过去 3 笔吃单是挂在盘口上等到的成交：Predict 没收手续费，以前却按吃单扣了份数。已经改准，复盘页的累计盈亏因此多了 $4.00（算在各笔自己的日子里）。")], notes
    # a read of theirs that does not add up is no order still costed at its limit
    late = m.json.loads(raw)
    late["live"].update(hash="0xb9", order_id="b9")
    late.update(status="filled", opened=TNOW - 9 * 3_600_000)
    before(late)
    make.sim_save([("b9", late)])
    for at in (500_000, 600_000):
        await read(make, TNOW + at)
    assert "还有" not in make.live_cost_line() and "另有" not in make.live_cost_line() and late["shares"] == 98.0 and make.live_cost_waits, make.live_cost_line()
    make.live_cost_next_ms = TNOW + 10_000
    make.live_cost_tick(TNOW + 610_000)  # (not due again yet: looked through, counted by neither)
    assert make.live_cost_waits and (make.live_cost_open_n, make.live_cost_apart_n) == (0, 0), (make.live_cost_open_n, make.live_cost_apart_n)
    # one that lost: no money in it, and no word of it; one whose fee was never cut, cut now as stated, is no order costed anew
    both = (("ba", 0.0, 0.0), ("bb", 1.0, 2.0))
    for tid, up, fee in both:
        one = m.json.loads(raw)
        one["live"].update(hash="0x" + tid, order_id=tid)
        one.update(status="filled", opened=TNOW)
        before(one, 0.50, 0.50, up)
        if fee:
            one.update(shares=100.0, price=0.50, fee_calc=None)
            one.pop("fee_shares")
        make.sim_save([(tid, one)])
    matched(make, *(event(leg("0x" + tid, 100, 0.50, fee)) for tid, _, fee in both))
    for at in (700_000, 800_000):
        await read(make, TNOW + at)
    trades, kept = make.sim_trades(), make.store.get(make.LIVE_COST_KEY)
    assert [(trades[tid]["shares"], trades[tid]["cost_read"]["fee"]) for tid, _, _ in both] == [(100.0, 0.0), (98.0, 2.0)] and len(notes) == 1, notes
    assert (kept["n"], kept["fees"], kept["free"], kept["free_told"]) == (900, 800, 4, 4), kept
    print("FEES_OF_BEFORE_OK")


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
    # as many as one read takes: a minute to the next look; twenty at the first look are a backlog, told of — nineteen are not; and one of which
    # nothing could be booked is not told of as done
    for n, first, told, fits in ((25, 60_000, 1, True), (26, 10_000, 1, True), (20, 60_000, 1, True), (19, 60_000, 0, True), (30, 10_000, 0, False)):
        bot, t, _ = await bought(100)
        notes = []
        bot.live_notify = lambda text, key="", **kw: notes.append(key)
        copies = []
        for i in range(n):
            one = m.json.loads(m.json.dumps(t))
            one["live"]["hash"], one["opened"] = f"0x{i:03d}", t["opened"] + i + 1
            copies.append((f"{TID}#{i + 1}", one))
        bot.store.delete_keys([f"sim:{TID}"])
        bot.sim_cache = None
        bot.sim_save(copies)
        asked = matched(bot, *(event(leg(f"0x{i:03d}", 100 if fits else 50, 0.45, 2.0)) for i in range(n)))
        now, waits = TNOW + 200_000, []
        while not (bot.store.get(bot.LIVE_COST_KEY) or {}).get("told") or len(waits) < 4:
            await read(bot, now)
            waits.append(bot.live_cost_next_ms - now)
            now = bot.live_cost_next_ms
            assert len(waits) < 20, (n, waits)
        assert waits[:2] == [first, 60_000] and len(asked[0]) == min(n, 25), (n, waits, [len(x) for x in asked])
        assert not fits or (sum(len(x) for x in asked) == n and set(waits[1:]) == {60_000}), (n, waits, [len(x) for x in asked])
        assert notes.count("live:cost") == told, (n, notes)
    # a read that failed with more than a batch due: a minute's rest, not ten seconds'
    bot.store.delete_keys([bot.LIVE_COST_KEY])
    for one in bot.sim_trades().values():
        one["cost_confirmed"] = False
    bot.live_cost_waits.clear()
    asked = matched(bot, fail="Predict 接口超时")
    await read(bot, now)
    assert len(asked) == 1 and bot.live_cost_open_n == 30 and bot.live_cost_next_ms == now + 60_000, (bot.live_cost_open_n, bot.live_cost_next_ms - now)
    # the notice's words: some of the old records never had the fee's shares cut (what falls, falls on their own days)
    bot, t, digest = await bought(100)
    bot.sim_trades()[TID]["cost_confirmed"] = True  # (nothing due)
    matched(bot)
    notes = []
    bot.live_notify = lambda text, key="", **kw: notes.append((key, text))
    head = "ℹ️ 过去 1,318 笔吃单的成本已改成 Predict 成交记录里的真实成交价（之前按限价记），合计少 $228.17。"
    tail = "算在各笔自己的日子里，不算今天的盈亏）。以后的吃单成交后一两分钟内自动改准。"
    # one is told of as well; none is not
    for n in (0, 1):
        bot.store.put(bot.LIVE_COST_KEY, {"n": n, "less": 5.0, "pnl": 5.0, "fees": 0, "told": False})
        await read(bot, TNOW + 250_000 + n * 1_000)
        assert bot.store.get(bot.LIVE_COST_KEY)["told"] is True and [text for _, text in notes] == [head.replace("1,318", "1").replace("228.17", "5.00") + "复盘页的累计盈亏因此多了 $5.00（" + tail][:n], notes
    for kept, middle in (({"fees": 1150, "pnl": -74.43}, "其中 1,150 笔早期的单没扣过手续费的那几份，这次一起扣了。复盘页的累计盈亏因此少了 $74.43（"),
                         ({"fees": 0, "pnl": 153.74}, "复盘页的累计盈亏因此多了 $153.74（"), ({"pnl": 0.005}, "复盘页的累计盈亏因此多了 $0.01（"),
                         ({"fees": 1, "pnl": 0.004}, "其中 1 笔早期的单没扣过手续费的那几份，这次一起扣了。复盘页的累计盈亏合计不变（各笔有增有减，")):
        bot.store.put(bot.LIVE_COST_KEY, {"n": 1318, "less": 228.17, "told": False, **kept})
        notes.clear()
        for k in range(2):  # once
            await read(bot, TNOW + 300_000 + k * 60_000)
        assert notes == [("live:cost", head + middle + tail)], notes
    # what is kept of it: the fee's shares that were never cut, counted where there is a fee; nothing kept yet (a file from before): begun
    for fee, fees in ((2.0, 1), (0.0, 0)):
        bot, t, digest = await bought(100)
        bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
        t.update(shares=100.0)  # (settled before 1.154.82: on the shares bought)
        for k in ("fee_shares", "fee_calc"):
            t.pop(k, None)
        bot.store.delete_keys([bot.LIVE_COST_KEY])
        matched(bot, event(leg(digest, 100, 0.45, fee)))
        await bot.live_cost_round([(TID, digest)])
        kept = bot.store.get(bot.LIVE_COST_KEY)
        assert (kept["n"], kept["fees"], kept["told"]) == (1, fees, True) and abs(kept["less"] - 5.0) < 1.1, kept
    # not in the seconds the rule taker has the loop to itself
    bot, t, digest = await bought(100)
    asked = matched(bot, event(leg(digest, 100, 0.45, 2.0)))
    bot.rules_quiet = lambda: 0.4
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
    assert (bot.live_cost_next_ms, bot.live_cost_open_n, bot.live_cost_error, bot.live_cost_waits, bot.live_cost_task) == (TNOW + bot.LIVE_COST_FIRST_MS, 0, "", {}, None)  # (its steps so far)
    await tstep(bot, TNOW + 200_000, hsi(0.70, [("0.45", "300")], [("0.90", "400")], TNOW + 200_000))
    task = bot.live_cost_task
    assert task is not None and not task.done() and task in bot.loose_tasks()
    gate.set()
    await task
    assert t["cost_confirmed"] is True and t["shares"] == 98.0 and not any("核对吃单成本" in e for e in bot.live_errors), bot.live_errors
    # a stop while a read is on its way ends it: nothing booked, no failure noted
    gate.clear()
    bot.live_cost_task = asyncio.create_task(bot.live_cost_round([("x", "0xx")]))
    await asyncio.sleep(0)
    bot.live_cost_task.cancel()
    await asyncio.gather(bot.live_cost_task, return_exceptions=True)
    assert bot.live_cost_task.cancelled() and bot.live_cost_error == ""
    # an error of its own is noted, and holds nothing of the step after it
    after: list = []

    def fails(now_ms):
        raise KeyError("shares")
    bot.live_cost_tick, bot.live_redeem_tick = fails, after.append
    await tstep(bot, TNOW + 210_000, hsi(0.70, [("0.45", "300")], [("0.90", "400")], TNOW + 210_000))
    assert after == [TNOW + 210_000] and any("核对吃单成本失败：'shares'" in e for e in bot.live_errors), (after, bot.live_errors)

    def silent(now_ms):
        raise KeyError()
    bot.live_cost_tick = silent
    await tstep(bot, TNOW + 220_000, hsi(0.70, [("0.45", "300")], [("0.90", "400")], TNOW + 220_000))
    assert any("核对吃单成本失败：KeyError" in e for e in bot.live_errors), bot.live_errors
    notes: list = []
    bot, t = await A.taker()
    bot.live_notify = lambda text, key="", **kw: notes.append(text)
    bot.live_apply(TID, t, row(40), None, TNOW + 3_000)
    bot.live_apply(TID, t, row(100, price=0.48), None, TNOW + 4_000)
    assert "≤51.0¢×40 份" in notes[0] and " 49.0¢×60 份" in notes[1], notes
    assert all(x.startswith(f"✅ 成交：{t['item']} {t['label']} ") for x in notes), notes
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
        reads = t.reads
        await t.true_costs()
        assert len(asked) == 1 and len(asked[0]) == 25 and asked[0][-1] == "0xps" and asked[0][0] == "0xp4", asked
        clock.ms += 59_999
        await t.true_costs()
        assert len(asked) == 1 and t.reads == reads + 1, "four more to read: a minute after the last read, not before"
        clock.ms -= 59_999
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
        # ...bought 跌: it pays when the result is 跌, nothing when it is 涨
        won, lost = window(t, "pw", rule_order(t, "0xpw"), side="down", result="down", pnl=53.0), window(t, "pl", rule_order(t, "0xpl"), side="down", result="up", pnl=-45.0)
        events[:] = [event(leg("0xpw", 100, 0.42, 2.0)), event(leg("0xpl", 100, 0.42, 2.0))]
        clock.ms += 60_000
        await t.true_costs()
        assert (round(won["pnl"], 6), round(lost["pnl"], 6)) == (56.0, -42.0), (won, lost)
        # 1.155.57 (P1-08): the fee as the matches state it — none for an order that stood on the book and was sold into, part for one that did
        # for a part; by the formula where they state none in shares, and for shares read after
        for i, (fee, kept) in enumerate(((0.0, 100.0), (0.5, 99.5), (None, 98.0), (100.0, 98.0))):  # (the last took everything: no fee anybody takes)
            rec = window(t, f"m{i}", rule_order(t, f"0xm{i}"))
            events[:] = [event(leg(f"0xm{i}", 100, 0.45, fee))]
            await t.settle()
            o = rec["orders"][0]
            assert o["fee_taken"] == (fee if fee != 100 else None) and abs(R.kept_shares(o) - kept) < 1e-9 and abs(rec["pnl"] - (kept - 45)) < 1e-6, (fee, o, rec["pnl"])
            assert abs(R.kept_shares({**o, "filled": 150.0}) - (kept + 49)) < 1e-9
        # ...the windows of 1.155.50–56, their orders costed before the fee was kept: read once more — one filled as a maker's, one as a taker's
        # at its limit, one 40 of which were taken a cent below it and the rest filled as a maker's, one taken whole below it
        def told(slug: str, avg: float, **more) -> dict:
            return window(t, slug, rule_order(t, "0x" + slug, limit=0.457, avg=avg, avg_stated=True, fills_read=100.0, **more), result="up", pnl=98 - avg * 100)
        olds = {"q0": told("q0", 0.45), "q1": told("q1", 0.45), "q2": told("q2", 0.446), "q3": told("q3", 0.45, paper=True), "q4": told("q4", 0.44)}
        events[:] = [event(leg("0xseller", 100, 0.55, 1.0, quote="Ask", unit="COLLATERAL"), leg("0xq0", 100, 0.45, 0.0)), event(leg("0xq1", 100, 0.45, 2.0)),
                     event(leg("0xq2", 40, 0.44, 0.8)), event(leg("0xother", 60, 0.55, 0.5), leg("0xq2", 60, 0.45, 0.0)), event(leg("0xq4", 100, 0.44, 2.0))]
        asked.clear()
        for _ in range(3):
            clock.ms += 60_000
            await t.true_costs()
        assert len(asked) == 1 and sorted(asked[0]) == ["0xq0", "0xq1", "0xq2", "0xq4"], asked
        assert {k: round(r["pnl"], 6) for k, r in olds.items()} == {"q0": 55.0, "q1": 53.0, "q2": 54.6, "q3": 53.0, "q4": 54.0}, olds
        assert not any(map(t.cost_open, olds["q0"]["orders"])) and t.owner.store.get("rule:q0")["pnl"] == 55.0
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
    assert x.notes[0].endswith(" ≤45¢；成交价还没读到，先按限价记）") and x.notes[1].endswith(" ≤45¢）"), x.notes
    print("RULE_TAKER_COSTS_OK")


async def rule_taker_edges() -> None:
    t, api, clock, x = TR.taker()
    api.blocked_until, api.order_matches = 0.0, None
    # which orders are asked about: real, of the legacy protocol, over, with shares, a hash, no price stated yet
    one = rule_order(t, "0xaa")
    assert not t.cost_open(one), "a client that cannot ask"

    async def order_matches(hashes):
        asked.append(list(hashes))
        if fail:
            raise fail[0]
        return list(events)
    asked, events, fail = [], [], []
    api.order_matches = order_matches
    assert t.cost_open(one) and t.cost_open({**one, "hash": "", "api_hash": "0xaa"}) and t.cost_open({**one, "filled": R.DUST * 2})
    for no in ({"protocol": m.PREDICT_PROTOCOL}, {"paper": True}, {"state": "open"}, {"avg_stated": True}, {"filled": 0.0}, {"filled": R.DUST}, {"filled": None}, {"hash": ""}):
        assert t.cost_open({**one, **no}) is False, no

    # what the matches have to say of an order to be booked
    def says(shares: float, price: float, held: float = 100.0, **more) -> dict | None:
        order = {**rule_order(t, "0xaa", held), "fills_error": "上次的", **more}
        ok = t.book_avg(order, [event(leg("0xaa", shares, price, 2.0))] if shares else [], held)
        assert (order.get("avg"), order.get("avg_stated"), order.get("fills_read")) == ((price, True, held) if ok else (None, None, None)) and ("fills_error" in order) is not ok, order
        return None if ok else order["fills_error"]
    assert [says(*c) for c in ((100, 0.41), (99.985, 0.41), (100.015, 0.41), (100, 0.4504))] == [None] * 4
    assert says(100, 0.99, limit=None) is None, "no limit kept: a share is $1 at the most"
    assert says(99.97, 0.41) == "成交记录里这张单 99.97 份、均价 41.0¢，订单记录 100 份：还没对上，下次再读"
    assert says(100, 0.46) == "成交记录里这张单 100 份、均价 46.0¢，订单记录 100 份：还没对上，下次再读"
    assert says(0, 0.0) == "成交记录里这张单 0 份、均价 0.0¢，订单记录 100 份：还没对上，下次再读" and says(100, 0.0) is not None and says(0.01, 0.41, 0.015) is None

    # before a window is settled: 25 orders an ask, the last ones; the new protocol's own matches; an error stays on each order
    orders = [rule_order(t, f"0xc{i:02d}") for i in range(26)]
    events[:] = [event(leg(o["hash"], 100, 0.40, 2.0)) for o in orders]
    reads = t.reads
    await t.window_costs(orders)
    assert asked == [[o["hash"] for o in orders[1:]]] and "avg" not in orders[0] and all(o["avg"] == 0.40 for o in orders[1:]) and t.reads == reads + 1
    read_v2: list = []

    async def v2_fills(order, shares):
        read_v2.append((order["hash"], shares))
        return None if order["hash"] == "0xv9" else "0.43"
    t.v2_fills = v2_fills
    new = lambda digest, **more: rule_order(t, digest, protocol=m.PREDICT_PROTOCOL, **more)
    orders = [new("0xv1"), new("0xv2", fills_read=100.0, avg=0.44), new("0xv3", fills_read=60.0), new("0xv4", filled=0.0), new("0xv5", paper=True), new("0xv9")]
    asked.clear()
    await t.window_costs(orders)
    assert read_v2 == [("0xv1", 100.0), ("0xv3", 100.0), ("0xv9", 100.0)] and not asked, (read_v2, asked)
    assert [(o.get("avg"), o.get("avg_stated")) for o in orders] == [(0.43, True), (0.44, None), (0.43, True), (None, None), (None, None), (None, None)], orders
    for error, said in ((R.core.RemoteError("Predict 接口超时"), "Predict 接口超时"), (KeyError(), "KeyError")):
        fail[:] = [error]
        orders = [rule_order(t, "0xd1"), rule_order(t, "0xd2")]
        await t.window_costs(orders)
        assert [o["fills_error"] for o in orders] == [said] * 2 and "avg" not in orders[0], orders
        x.notes.clear()
        window(t, "wd", *orders)
        t.cost_next_ms = 0
        await t.true_costs()
        assert t.error == f"读吃单的真实成交价失败：{said}" and "cost_tries" not in orders[0], (t.error, orders)
    fail[:] = [asyncio.CancelledError()]  # a stop: nothing noted, the task ends
    for call in (lambda: t.window_costs([rule_order(t, "0xd3")]), t.true_costs):
        t.cost_next_ms, t.error = 0, ""
        try:
            await call()
            raise AssertionError("a stop held back")
        except asyncio.CancelledError:
            assert t.error == ""
    fail.clear()
    t.recs.clear()

    # not there yet: asked again after one minute, five, twenty-five, two hours, then every six hours — each order at its own pace
    events[:] = []
    rec = window(t, "wt", rule_order(t, "0xe1"), result="up", pnl=53.0)
    waits = []
    for _ in range(6):
        t.cost_next_ms = 0
        before = clock.ms
        await t.true_costs()
        waits.append((rec["orders"][0]["cost_next_ms"] - before) // 60_000)
        t.cost_next_ms, n = 0, len(asked)
        clock.ms = rec["orders"][0]["cost_next_ms"] - 1
        await t.true_costs()
        assert len(asked) == n, "not before its time"
        clock.ms += 1
    assert waits == [1, 5, 25, 125, 360, 360] and rec["orders"][0]["cost_tries"] == 6, waits
    # a record another took the place of while the read was on its way, and an order costed meanwhile, are left as they are
    events[:] = [event(leg("0xe1", 100, 0.40, 2.0)), event(leg("0xe2", 100, 0.40, 2.0)), event(leg("0xe3", 100, 0.40, 2.0))]
    kept, open_, down = window(t, "wk", rule_order(t, "0xe2"), result="up", pnl=53.0), window(t, "wo", rule_order(t, "0xe3")), rec
    swapped = {**kept}
    plain = api.order_matches

    async def meanwhile(hashes):
        t.recs["wk"] = swapped
        rec["orders"][0].update(avg=0.42, avg_stated=True)
        return await plain(hashes)
    api.order_matches = meanwhile
    t.cost_next_ms, clock.ms = 0, clock.ms + 1
    summed: list = []
    t.sum_pnl = lambda now: summed.append(now) or 0.0
    await t.true_costs()
    assert "avg" not in kept["orders"][0] and rec["orders"][0]["avg"] == 0.42 and rec["pnl"] == kept["pnl"] == 53.0, (kept, rec)
    assert open_["orders"][0]["avg"] == 0.40 and open_["pnl"] is None, "a window without its result yet: the price alone"
    # the day's figure is summed again where a loss line of the day looks at it
    assert summed == [clock.ms]
    for mode, line, n in (("on", 0.0, 0), ("paper", 100.0, 0), ("on", 100.0, 1)):
        summed.clear()
        t.settings = dataclasses.replace(t.settings, mode=mode)
        t.owner.config = dataclasses.replace(t.owner.config, live_max_daily_loss_usd=line)
        window(t, "wl", rule_order(t, "0xe9"))
        t.cost_next_ms = 0
        await t.true_costs()
        assert len(summed) == n, (mode, line, summed)
    # the day's cap written out, wherever it is named
    t.settings = dataclasses.replace(t.settings, mode="on", max_day_usd=1_234_567.0)
    assert "｜每天最多花 $1234567（今天已花 $" in t.status()
    t.settings = dataclasses.replace(t.settings, max_day_usd=0.0)
    assert "每天最多花" not in t.status(), "no cap, no word of one"
    print("RULE_TAKER_EDGES_OK")


# --- 9: rounds and levels ---------------------------------------------------------------------------------------------------------------
def rounds_and_levels() -> None:
    assert [P.count_text(*x) for x in ((0, 0), (3, 3), (3, 12), (1, 7))] == ["0 场", "3 场", "3 场 12 档", "1 场 7 档"]
    assert P.rounds_text([]) == "0 场" and P.rounds_text(["a", "a#1", "a#2@3", "b", "b@1"]) == "2 场 5 档" and P.rounds_text(iter(["a", "b"])) == "2 场"
    book = P.Ledger(":memory:")
    for s in ("a", "b", "a#1", "c", "c#1", "b#1", "d@2", "d#1"):
        book.save({"slug": s, "phase": "closed", "orders": {}})
    rows = list(book.rows.values())
    got = lambda n, wanted=lambda p: True: (sorted(r["slug"] for r in book.last_rounds(rows, n, wanted)[0]), book.last_rounds(rows, n, wanted)[1])
    assert got(1) == (["d#1", "d@2"], 1) and got(2) == (["b", "b#1", "d#1", "d@2"], 2) and got(9) == (sorted(book.rows), 4) and book.last_rounds([], 5, bool) == ([], 0)
    assert got(2, lambda p: "#" not in p["slug"]) == (["c", "d@2"], 2), "a record not wanted neither names a round nor is one of its"
    book.close()
    # the status's line on the last twenty rounds, whole: two levels each, an order whose removal is not confirmed yet, one withdrawn early (a restart)
    ctl, _, clock = tp.controller(PREOPEN_AHEAD_MINUTES="1440")
    assert ctl.timing_line() == "撤单确认用时：还没有撤过；撮合开启：还没有观察"
    ahead = {"slug": "btc-updown-15m-1", "start_ms": clock.ms + 30_001, "cancel_ms": clock.ms + 1, "phase": "active", "orders": {}, "price": "0.48", "shares": "10"}
    ctl.ledger.save(ahead)
    assert ctl.timing_line().endswith("；撮合开启：还没有观察"), "not withdrawn yet: nothing to have been seen by then"
    clock.ms += 1
    assert ctl.timing_line().endswith("；撮合开启：1 场到撤单时还没见到 OPEN"), ctl.timing_line()
    ctl.ledger.rows.pop(ahead["slug"])
    first = clock.ms - 40 * 900_000
    for i in range(25):
        start, cancel = first + i * 900_000, first + i * 900_000 - 30_000
        pair = lambda level, **more: {"slug": f"btc-updown-15m-{start // 1000}{level}", "start_ms": start, "cancel_ms": cancel, "phase": "closed", "orders": {}, "price": "0.48", "shares": "10",
                                      "open_seen_ms": start - (30 + i) * 1000, "created_ms": start - (60 + i) * 60_000, **more}
        sent = cancel - 1000 * (i == 24)  # (the last one a second early to the millisecond: a scheduled one still)
        for level in ("", "#1"):
            ctl.ledger.save(pair(level, cancel_sent_ms=sent, cancel_done_ms=sent + 400 * (i + 1)))
        if i == 24:
            ctl.ledger.save(pair("#2", cancel_sent_ms=cancel))
            ctl.ledger.save(pair("#3", cancel_sent_ms=cancel - 1001, cancel_done_ms=cancel + 25_000))
    assert ctl.timing_line() == ("撤单确认用时中位 6.4 秒（最长 10.0），确认时距开场中位 24 秒（最短 20；最近 20 场）；撮合开启（列表显示 OPEN）在开场前中位 45 秒（最早 54、最晚 35；20 场）；"
                                 "挂上时距开场中位 75 分钟（最长 84；20 场）"), ctl.timing_line()
    ctl.ledger.close()
    print("ROUNDS_TEXT_OK")


async def rounds_passed_over() -> None:
    """1.155.51: a round whose market is not one to hang (a fee, a question of another time, closed to orders) is named with its reason — and
    was counted as 补挂中 as well, to its start. One not read yet (404) waits, as before; one hung after all is not named any more."""
    start = tp.NOW + 900_000
    slug = lambda k: f"btc-updown-15m-{(start + k * 900_000) // 1000}"
    markets = [tp.market(at=start + k * 900_000, mid=700 + k) for k in range(6)]
    markets[1]["makerFeeBps"] = 200
    markets[2].update(question="Bitcoin Up or Down - January 1, 1:00AM-1:15AM ET", title="x")
    markets[4]["tradingStatus"] = "CANCEL_ONLY"
    del markets[3]
    ctl, api, clock = tp.controller(markets, PREOPEN_MARKETS="btc", PREOPEN_LEVELS="", PREOPEN_AHEAD_MINUTES="120")
    ctl.listed_by_card["BTC-15M"] = start + 5 * 900_000
    line = lambda head: next((x for x in ctl.status().split("\n") if x.startswith(head)), "")
    at = lambda k: "BTC-15M " + P.when(start + k * 900_000, clock.ms)

    async def hung() -> list[str]:
        ctl.account_at, ctl.rescan_ms, done = ctl.now(), 0, []
        await ctl.discover()
        while not ctl.queue.empty():
            c = ctl.queue.get_nowait()[2]
            ctl.queued.discard(c["slug"])
            assert await ctl.place_pair(c) == ""
            done.append(c["slug"])
        return done
    assert await hung() == [slug(0), slug(5)]
    assert ctl.skipped == {slug(1): "挂单费率 200 bps", slug(2): "问题里的时间段和链接对不上", slug(3): P.SKIPPED_UNREAD, slug(4): "交易状态 CANCEL_ONLY"}, ctl.skipped
    assert ctl.unplaced()[:2] == (1, 1) and line("已发布未挂").startswith("已发布未挂：1 场 1 档，约 "), line("已发布未挂")
    assert line("没挂的") == f"没挂的已发布场次：{at(4)}：交易状态 CANCEL_ONLY；{at(3)}：已发布的场次读不到（404）；{at(2)}：问题里的时间段和链接对不上", line("没挂的")
    # its reason gone at the next look, a minute on: hung, and named no more; when it was last asked is kept (the pace of the looks)
    markets[1]["makerFeeBps"] = 0
    clock.ms += P.SKIP_RETRY_MS - 1
    assert await hung() == [] and slug(1) in ctl.skipped
    asked = ctl.skipped_at[slug(1)]
    clock.ms += 1
    assert await hung() == [slug(1)] and slug(1) not in ctl.skipped and ctl.skipped_at[slug(1)] == asked
    # every reason a market gives is one of these; what passes with time, or with a setting, is not
    why = lambda at=start + 5 * 900_000, **over: P.candidate_problem({**tp.market(at=at), **over}, clock.ms, ctl.owner.config, ctl.settings)
    given = [why(**over) for over in ({"status": "RESOLVED"}, {"isVisible": False}, {"tradingStatus": "CLOSED"}, {"tradingStatus": None}, {"makerFeeBps": 20},
                                      {"id": ""}, {"conditionId": None}, {"question": "Bitcoin Up or Down - January 1, 1:00AM-1:15AM ET"})]
    assert given == ["状态 RESOLVED", "状态 REGISTERED、不可见", "交易状态 CLOSED", "交易状态 缺失", "挂单费率 20 bps", "缺少 id 或 conditionId", "缺少 id 或 conditionId",
                     "问题里的时间段和链接对不上"] and all(x.startswith(P.SKIPPED_MARKET) for x in given), given
    passing = [why(at=clock.ms // 900_000 * 900_000 + 9 * 900_000), why(at=clock.ms // 900_000 * 900_000), P.SKIPPED_UNREAD, m.PROTOCOL_WORDS]
    assert passing[0] == "开始还在 120 分钟之外（之后再扫）" and not any(x.startswith(P.SKIPPED_MARKET) for x in passing), passing
    assert ctl.unplaced()[:2] == (1, 1)
    for n, words in enumerate(passing):
        ctl.note_skipped(slug(4), words)
        assert ctl.unplaced()[:2] == (2, 2), (words, ctl.unplaced())
    # all of them begun: no line, nothing counted
    clock.ms = start + 6 * 900_000
    assert line("没挂的") == "" and ctl.skipped == {} and set(ctl.skipped_at) == {slug(k) for k in (1, 2, 3, 4)}, ctl.skipped
    ctl.ledger.close()


async def preopen_counts() -> None:
    start = tp.NOW + 900_000
    slugs = [f"btc-updown-15m-{(start + k * 900_000) // 1000}" for k in range(3)]
    ctl, api, clock = tp.controller([tp.market(at=start + k * 900_000, mid=700 + k) for k in range(3)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS="48x20,47x40,46x40",
                                    PREOPEN_AHEAD_MINUTES="60", PREOPEN_DEEP_AHEAD_MINUTES="60")
    # a mode just started, nothing taken over, nothing quoted again: neither is said; what its reservation is
    status = ctl.status()
    assert "本次启动接管" not in status and "重新报价" not in status, status
    assert (f"（本模式自己的账：Predict 不锁定挂单资金，和原策略的持仓+挂单上限各算各的；撤掉的场次在撤单 {P.LATE_FILL_MS // 1000} 秒后读到一份没成交才释放）") in status, status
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
    assert "队列 2 场 8 档（2 场 8 档在等，见“最近问题”）" in status and "队列 0 场，等候 2 场 8 档：" in ctl.check(), (status, ctl.check())
    # 1.155.51: ...and which line says why they wait — it was 见暂不新挂 whatever it was, with no such line for the balance or a halted stock
    assert "已发布未挂：3 场 12 档" in status and "其余按开场先后补挂中（在等的 8 档除外）" in status, status
    waits = lambda: (re.search(r"在等，见(.*?)）", ctl.status()) or [""])[1]
    ctl.room_held[items[4]["slug"]] = (clock.ms, "这一场挂单合计会到 $56，超过余额 $33", "BTC 15分涨跌 12:30–12:45")
    assert waits() == "“等余额”" and "\n等余额：1 档先不挂" in ctl.status(), ctl.status()
    ctl.card_holds["SKHYNIX-15M"] = "SK 海力士 交易时段里成交时间 31 分钟没动（临停或 VI）"
    assert waits() == "“等余额”、“股票卡暂停”" and "\n股票卡暂停：SK 海力士" in ctl.status(), ctl.status()
    ctl.room_held.clear()
    assert waits() == "“股票卡暂停”", ctl.status()
    read_at, ctl.account_at = ctl.account_at, 1
    assert waits() == "“暂不新挂”、“股票卡暂停”" and "\n暂不新挂：账户快照过期" in ctl.status(), ctl.status()
    ctl.card_holds.clear()
    blocked, ctl.blocked = ctl.blocked, lambda: "手动暂停"
    assert waits() == "开头的状态" and ctl.status().startswith("开盘前自动预挂：暂停，手动暂停") and "\n暂不新挂：" not in ctl.status(), ctl.status()
    left = lambda: next(x for x in ctl.status().split("\n") if x.startswith("已发布未挂：3 场 12 档，约 ")).partition("U，")[2]
    assert left() == "恢复后再挂：新发布的先挂，其余按开场先后", ctl.status()  # (it was 补挂中 all through a pause)
    ctl.account_at, ctl.blocked = read_at, blocked
    ctl.winding = "这台不再挂新的"
    assert left() == "不再挂" and waits() == "开头的状态", ctl.status()
    ctl.winding = ""
    ctl.settings = dataclasses.replace(ctl.settings, max_open_usd=500.0)
    assert "已发布未挂：3 场 12 档，约 " in ctl.status() and "；预挂资金上限调到 " in ctl.status() and "补挂中" not in ctl.status(), ctl.status()
    ctl.settings = dataclasses.replace(ctl.settings, max_open_usd=0)
    ctl.parked.clear()
    assert "在等" not in ctl.status() and "其余按开场先后补挂中\n" in ctl.status(), ctl.status()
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
        level = int(key.partition("#")[2] or 0)
        ctl.enqueue(tp.market(at=start, mid=700), slugs[0], [(key, level, *ctl.settings.levels_for("BTC-15M")[level])], {}, {"found": 0})
    assert "重新报价 1 场 3 档" in ctl.status(), ctl.status()
    ctl.move = moved
    # ...one quoted for the first time is none
    fresh = f"btc-updown-15m-{(start + 3 * 900_000) // 1000}"
    ctl.requoted_windows, ctl.requoted = set(), 0
    ctl.enqueue(tp.market(at=start + 3 * 900_000, mid=703), fresh, [(fresh, 0, *ctl.settings.levels_for("BTC-15M")[0])], {}, {"found": 0})
    assert fresh in ctl.queued and (ctl.requoted, ctl.requoted_windows) == (0, set()) and "重新报价" not in ctl.status(), ctl.status()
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
    takes = [True]
    ctl.notify = lambda text, key="", **kw: told.append((key, text)) or takes[0]
    ctl.check_stuck(clock.ms)
    # ...the notice whole, 1.155.51 one for all of them (three a minute before): how long, each side's state, why it was withdrawn, the
    # mode's last problem; three of them by name, the rest counted
    line = lambda p, why: (f"{p['name']}" + (f" 第 {p['level'] + 1} 档" if p.get("level") else "") + f" 撤单 {(clock.ms - p['cancel_ms']) // 60_000} 分钟后仍未结清："
                           + "涨：已撤，成交还没核对；跌：已撤，成交还没核对" + (f"（{why}）" if why else ""))
    end = "\n会一直自动重试。最近问题：无"
    names = lambda rows: "\n".join("· " + line(p, p.get("reason") or "") for p in rows)
    assert told == [("preopen:stuck", f"⚠️ 预挂有 12 档撤单很久了还没结清：\n{names(stuck[:3])}\n另有 9 档同样没结清，发 /preopen check 查看{end}")], told
    assert {p.get("level") for p in stuck[:4]} == {0, 1, 2, 3} and " 第 2 档 撤单" in told[0][1], "the levels of a round told apart"
    # ...not said again for the same ones for an hour; for one more, yes; again once the hour is over; a notice nobody took is not said
    clock.ms += P.STUCK_AGAIN_MS - 1
    ctl.check_stuck(clock.ms)
    assert len(told) == 1
    clock.ms += 1
    takes[0] = False
    ctl.check_stuck(clock.ms); ctl.check_stuck(clock.ms)
    assert len(told) == 3, "nobody took it: asked again at the next look"
    takes[0] = True
    ctl.check_stuck(clock.ms); ctl.check_stuck(clock.ms)
    assert len(told) == 4
    many, p = ctl.stuck_pairs, stuck[0]
    for k, reason, more in ((2, "到时撤单", ""), (3, "到时撤单", ""), (4, "到时撤单", "\n另有 1 档同样没结清，发 /preopen check 查看")):
        p["reason"] = reason
        ctl.stuck_pairs = lambda now, k=k: stuck[:k]
        told.clear()
        ctl.stuck_told = {x["slug"] for x in stuck[:k - 1]}  # (one more than was told)
        ctl.check_stuck(clock.ms)
        assert [x for _, x in told] == [f"⚠️ 预挂有 {k} 档撤单很久了还没结清：\n{names(stuck[:min(k, 3)])}{more}{end}"], told
        ctl.check_stuck(clock.ms)
        assert len(told) == 1 and ctl.stuck_told == {x["slug"] for x in stuck[:k]}
    for reason in ("到时撤单", None):  # ...a single one
        p["reason"] = reason
        ctl.stuck_pairs, ctl.stuck_told = (lambda now: stuck[:1]), set()
        told.clear()
        ctl.check_stuck(clock.ms)
        assert [x for _, x in told] == [f"⚠️ 预挂 {line(p, reason)}{end}"], told
    ctl.stuck_pairs = lambda now: []  # ...all settled: nothing to say, and the next one is news
    told.clear()
    ctl.check_stuck(clock.ms)
    assert (told, ctl.stuck_told) == ([], set())
    ctl.stuck_pairs = lambda now: stuck[:1]
    ctl.check_stuck(clock.ms)
    assert len(told) == 1, "it was settled meanwhile: news again"
    ctl.stuck_pairs = many
    clock.ms = start + 3 * 3_600_000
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

    def fills(days=30, markets=None):
        looks.append((days, markets))
        return {k: shares for k, shares in filled.items() if k[0] in markets}  # (1.155.58: the listed markets' alone are asked for)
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
    # both sides bought by the original strategy itself: merged as well — its filled records alone, each under its market and side
    def ours(token: str, shares: float | None, status: str = "filled", **live) -> dict:
        return {"status": status, "shares": shares, "live": {"order_id": token, "want": {"token": token, "market_id": "906", "index_set": int(token[-1]), **live}}}
    two = {"a": ours("9062", 50.0), "b": ours("9061", 30.0, "settled"), "c": ours("9061", None), "d": ours("9061", 25.0, "cancelled"), "e": ours("9071", 9.0, market_id="907"),
           "p": {"status": "filled", "shares": 5.0, "market_id": "906"}}
    said = lambda *rows, of=two: bot.position_lines([rows[0]], of, now, whole=list(rows))[0].split("份", 1)[1]
    assert said(position(906, 2, 20.0)) == "｜记录 1 笔 50 份（#9062），其中 30 份已和另一边合并成 USDT，一致"
    assert said(position(906, 2, 19.0)) == "｜记录 1 笔 50 份（#9062），其中 30 份已和另一边合并成 USDT，比记录少 1 份"
    assert said(position(906, 2, 20.0), position(906, 1, 30.0)) == "｜记录 1 笔 50 份（#9062），比记录少 30 份", "the other side still there: none of it merged"
    assert said(position(906, 2, 20.0), position(906, 1, 12.0)) == "｜记录 1 笔 50 份（#9062），其中 18 份已和另一边合并成 USDT，比记录少 12 份"
    top = {"a": two["a"], "b": {**ours("9061", 30.0, "resting", market_id=None), "market_id": "906"}}  # (the market's number on the record itself)
    assert said(position(906, 2, 20.0), of=top) == "｜记录 1 笔 50 份（#9062），其中 30 份已和另一边合并成 USDT，一致"
    # a row that does not say which side it is of: its own token's records are compared, nothing "merged" is worked out
    blank = lambda token, shares: {**position(906, 2, shares), "outcome": {"name": "Up", "onChainId": token}}
    assert said(blank("9062", 20.0)) == "｜记录 1 笔 50 份（#9062），比记录少 30 份" and said(blank("9062", 50.0)) == "｜记录 1 笔 50 份（#9062），一致"
    # ...of a token no record has: not a record's of that market that does not say its side either
    sideless = {"a": ours("9062", 50.0, index_set=0), "b": ours("9068", 4.0, index_set=None)}
    assert said(blank("9067", 20.0), of=sideless).startswith("｜⚠️ 无记录（") and said(blank("9062", 50.0), of=sideless) == "｜记录 1 笔 50 份（#9062），一致"
    # looked up once in ten seconds, whatever the number of rows and builds
    looks.clear()
    bot.side_seen = None
    for at in (now, now + 5_000, now + 9_999, now + 10_000):
        bot.position_lines([position(900 + i, 2, 5.0) for i in range(8)], bot.sim_trades(), at)
    eight = {str(900 + i) for i in range(8)}
    assert looks == [(30, eight), (30, eight)], looks
    # ...but at once for a market that look was not made for (1.155.58: a position more on the list), and then for all of them
    at = now + 12_000
    bot.position_lines([position(901, 2, 5.0)], bot.sim_trades(), at)
    assert len(looks) == 2, looks
    bot.position_lines([position(901, 2, 5.0), position(908, 2, 5.0)], bot.sim_trades(), at)
    bot.position_lines([position(908, 2, 5.0)], bot.sim_trades(), at)
    assert looks[2:] == [(30, {"901", "908"})], looks
    # the head's counts; the page's colours come of the same words (main.py posTone)
    unsure.discard(("901", 2))
    bot.side_seen = None
    text = bot.positions_text([position(901, 2, 20.0), position(900, 2, 3.0), position(903, 2, 9.0), position(905, 2, 9.0), position(904, 1, 1.0)], now)
    assert text.split("\n")[0] == "Predict 上的持仓 5 个：2 个与记录一致，1 个份数不符，1 个无记录，1 个无法核对", text
    # the pre-open's ledger unreadable: said, not "hand-bought"
    bot.preopen_filled, bot.preopen_fills_unknown = lambda days=30, markets=None: {}, lambda: "预挂的账本打不开"
    bot.side_seen = None
    assert tail(position(901, 2, 20.0)) == "｜记录？（预挂的账本打不开，无法对照）"

    for error, why in ((RuntimeError("disk"), "disk"), (RuntimeError(), "RuntimeError")):
        def broken(days=30, markets=None):
            raise error
        bot.preopen_filled = broken
        bot.side_seen = None
        assert bot.position_lines([position(901, 2, 20.0)], {}, now)[0].endswith(f"｜记录？（预挂和规则吃单的记录没读到：{why}，无法对照）")
    print("WHOSE_POSITION_OK")


async def the_switched_off_ledger() -> None:
    """The mode off: its file read once for both lookups, and again only when it changed."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "p.sqlite3")
        led = P.Ledger(path)
        now = TNOW
        pair = lambda slug, mid, filled, state="final", start=now: {"slug": slug, "start_ms": start, "end_ms": now, "cancel_ms": now, "market_id": mid, "phase": "closing", "price": "0.49", "shares": "50",
                                                          "orders": {"up": {"state": state, "filled": filled, "index_set": 2, "hash": "0x1"}, "down": {"state": "final", "filled": 0.0, "index_set": 1, "hash": "0x2"}}}
        led.save(pair("a", "11", 20.0))
        led.save(pair("b", "12", 0.0, "removed"))
        led.save(pair("old", "10", 5.0, start=now - 30 * m.DAY_MS))  # (thirty days and a minute: no longer a position's)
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
        pathlib.Path(path + "-wal").write_bytes(b"")  # (an empty WAL comes and goes with every reader: the same file)
        assert bot.preopen_filled() == {("11", 2): 20.0} and len(reads) == 1
        pathlib.Path(path + "-wal").unlink()
        led = P.Ledger(path)
        led.save(pair("c", "13", 7.0))
        led.close()
        assert bot.preopen_filled() == {("11", 2): 20.0, ("13", 2): 7.0} and len(reads) == 2
        bot.market.now += bot.PREOPEN_SIDES_MS
        assert bot.preopen_filled()[("13", 2)] == 7.0 and len(reads) == 3, "once an hour whatever the file: the windows' ages"
        bot.preopen_unsaved = {"d": m.json.dumps(pair("d", "14", 9.0))}  # what the last controller could not write
        assert bot.preopen_filled()[("14", 2)] == 9.0 and len(reads) == 4
        kept, bot.preopen_unsaved = bot.preopen_unsaved, {"d": m.json.dumps(pair("d", "14", 11.0))}  # ...another controller's, as many of them
        assert bot.preopen_filled()[("14", 2)] == 11.0 and len(reads) == 5 and kept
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
    await what_fits()
    await maker_filled()
    await fees_of_before()
    await pace_and_backlog()
    await from_the_sync()
    await rule_taker()
    await rule_taker_edges()
    rounds_and_levels()
    await rounds_passed_over()
    await preopen_counts()
    await whose_position()
    await the_switched_off_ledger()
    await placed_today()
    print("WALK_FIGURES_OK")


if __name__ == "__main__":
    asyncio.run(run())
