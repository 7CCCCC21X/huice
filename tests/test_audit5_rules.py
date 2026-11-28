"""1.154.85 — an outside audit (11-28) of the rule taker, the findings that held:

- X03: an order whose answer went missing kept its USDT (pending_usd) only CONFLICT_GRACE_MS, whatever its reads said — five
  reads a 500, the reservation gone at 90,001 ms and a second order sized on it; and one the journal brings back at a start
  (its "at" before the restart) was let go before its first read. Now: let go after CONFLICT_MISSES reads that found nothing,
  as a 409's.
- D-03: a quarter hour of 17:00–17:45 New York inside a holiday's shut that runs on through the weekend (73–78 hours) was
  bought as the daily break.
- D-02: a market listing Down first had its book read as Up's.

Run: python tests/test_audit5_rules.py
"""
import asyncio
import pathlib
import sys
from decimal import Decimal as D

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import rules as R
import test_rules as TR  # (its taker, its fake Predict: a suite of its own, run only as __main__)

GOLD_0615 = TR.GOLD_0600 + 900_000
SHUT = {"RULE_GOLD_SHARES": "50", "RULE_GOLD_SHUT_CENTS": "58", **TR.IN}


def slug_of(start: int) -> str:
    return f"xau-updown-15m-{start // 1000}"


# --- X03: an answer gone missing, its reads failing: its USDT held -------------------------------------------------------------
async def unknown_held_while_reads_fail() -> None:
    t, api, clock, x = TR.taker("on", **SHUT)
    x.state.usd = 30.0
    for start, mid in ((TR.GOLD_0600, "901"), (GOLD_0615, "902")):
        api.markets[mid] = TR.gold_market(start, mid=int(mid))
        api.listed.add(slug_of(start))
    api.books["901"] = {"bids": [], "asks": [[0.58, 50]]}
    api.books["902"] = {"bids": [], "asks": []}
    api.timeout = True  # accepted by Predict (its record is there), the answer lost
    await t.tick()
    o = t.record(slug_of(TR.GOLD_0600))["orders"][0]
    assert (o["state"], o["id"], o.get("conflict"), o["shares"], o["limit"]) == ("unknown", "", None, 50.0, 0.58), o
    reads = []

    async def failing(oid, digest=""):
        reads.append(digest)
        raise m.RemoteError("HTTP 500: Internal Server Error")
    api.order = failing
    at = int(o["at"])
    for k in range(1, 10):
        clock.ms = at + k * 10_000
        await t.tick()
    assert len(reads) >= 5 and o["state"] == "unknown" and not o.get("misses"), (len(reads), o)
    clock.ms = at + R.CONFLICT_GRACE_MS
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()
    clock.ms += 1
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()  # (1.154.84: 0.0 — every read had failed)
    assert int(o["expires"]) * 1000 - clock.ms > 1_600_000, "its signature still good for some 28 minutes"
    assert t.block(29.0, net=True) == "USDT 余额 $30.00，在途的规则单还要 $29.00，剩下的不足本单 $29.00", t.block(29.0, net=True)
    # the next window's offer at that moment: no second order of $29 on the $30 the first may still take
    api.books["902"] = {"bids": [], "asks": [[0.58, 50]]}
    t.stream.changed.add("902")
    await t.tick()
    assert len(api.sent) == 1, [b["data"]["order"]["takerAmount"] for b in api.sent]  # (1.154.84: two)
    assert t.track[slug_of(GOLD_0615)]["word"] == "USDT 余额 $30.00，在途的规则单还要 $29.00，剩下的不够一张最小订单", t.track[slug_of(GOLD_0615)]["word"]
    x.owner.store.close()


async def unknown_let_go_once_found_nowhere() -> None:
    """The design kept: an answer gone missing whose hash Predict cannot show, CONFLICT_MISSES reads over CONFLICT_GRACE_MS, has its
    USDT let go (it cut every other window's size for hours); its own window stays held until its expiry, as before."""
    t, api, clock, x = TR.taker("on", **SHUT)
    x.state.usd = 30.0
    api.markets["901"] = TR.gold_market(TR.GOLD_0600)
    api.listed.add(slug_of(TR.GOLD_0600))
    api.books["901"] = {"bids": [], "asks": [[0.58, 50]]}

    async def lost(body):  # the request never reached Predict: nothing to find by its hash
        raise m.RemoteError("timeout: delivery unknown")
    api.create_order = lost
    await t.tick()
    rec = t.record(slug_of(TR.GOLD_0600))
    o = rec["orders"][0]
    at = int(o["at"])
    for k in range(1, 10):
        clock.ms = at + k * 10_000
        await t.tick()
    assert o["state"] == "unknown" and int(o.get("misses") or 0) >= R.CONFLICT_MISSES, o
    clock.ms = at + R.CONFLICT_GRACE_MS
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()
    clock.ms += 1
    assert t.pending_usd() == 0.0 and R.held(rec) == 50.0 and o["state"] == "unknown", (t.pending_usd(), R.held(rec), o["state"])
    x.owner.store.close()


async def recovered_at_a_start() -> None:
    """C-02's money part: at a start the first tick's looks come before follow's first read — an order the journal brought back
    (its answer never came before the restart, its "at" minutes back) was let go of at once, and the next window sized on it."""
    _, _, clock, x = TR.taker("on", **SHUT)
    rec = {"slug": slug_of(TR.GOLD_0600), "rule": "gold_shut", "card": "XAU-15M", "side": "up", "mode": "on", "name": "黄金 06:00",
           "start_ms": TR.GOLD_0600, "end_ms": TR.GOLD_0600 + 900_000, "market_id": "901", "index_set": 1, "cents": 58,
           "created_ms": clock.ms - 300_000, "result": "", "pnl": None,
           "orders": [{"hash": "0xold", "id": "", "state": "unknown", "shares": 50.0, "limit": 0.58, "filled": 0.0, "avg": None,
                       "fee_bps": 200, "at": clock.ms - 300_000, "expires": TR.GOLD_0600 // 1000 - R.EXPIRY_BEFORE_S, "next_ms": 0,
                       "error": "重启前发出的单，记录里还没有：按哈希核对"}]}
    x.owner.store.put(R.PREFIX + rec["slug"], rec)
    t = R.RuleTaker(x.owner)  # (the process started anew on that store)
    api = t.api = TR.Api(t)
    x.state.usd = 30.0
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()  # (1.154.84: 0.0)
    api.markets["902"] = TR.gold_market(GOLD_0615, mid=902)
    api.listed.add(slug_of(GOLD_0615))
    api.books["902"] = {"bids": [], "asks": [[0.51, 50]]}
    await t.tick()
    assert api.sent == [], len(api.sent)  # (1.154.84: an order of 50 × 51¢ on the $30 the old order may still take $29 of)
    assert t.track[slug_of(GOLD_0615)]["word"] == "USDT 余额 $30.00，在途的规则单还要 $29.00，剩下的不够一张最小订单", t.track[slug_of(GOLD_0615)]["word"]
    old = t.record(slug_of(TR.GOLD_0600))["orders"][0]
    assert old["state"] == "unknown" and old["misses"] == 1, old  # (read at the tick's end: Predict knows nothing of it yet)
    x.owner.store.close()


# --- D-03: a holiday's shut that runs on through the weekend is no daily break -------------------------------------------------------
def holiday_shuts() -> None:
    bj = TR.bj
    quarter = lambda y, mo, d, h: [bj(y, mo, d, h, mi) for mi in (0, 15, 30, 45)]
    for name, starts in (("Christmas Eve 2026 (shut from noon to Sunday 18:00, 78 h)", quarter(2026, 12, 25, 6)),
                         ("New Year's Eve 2026 (78 h)", quarter(2027, 1, 1, 6)),
                         ("the eve of Good Friday 2027 (73 h; summer time)", quarter(2027, 3, 26, 5)),
                         ("the eve of Christmas 2027 (73 h)", quarter(2027, 12, 24, 6))):
        assert [R.daily_break(s) for s in starts] == [False] * 4, name  # (1.154.84: all four)
        assert all(not R.daily_reopen(s) for s in starts)
    gold, oil = R.RULE_OF["gold_shut"], R.RULE_OF["oil_shut"]
    assert R.windows(gold, bj(2026, 12, 24, 12), bj(2026, 12, 25, 12)) == [], "no gold window bought into Christmas"
    assert R.windows(oil, bj(2026, 12, 31, 12), bj(2027, 1, 1, 12)) == []
    # the daily break as before, and a holiday's halt that reopens at 18:00 the same day (Thanksgiving's, a holiday Monday's)
    for name, starts in (("a Tuesday", quarter(2026, 11, 17, 6)), ("summer", quarter(2026, 7, 14, 5)),
                         ("the Wednesday before Christmas", quarter(2026, 12, 24, 6)),
                         ("Thanksgiving (shut from noon, reopened at 18:00)", quarter(2026, 11, 27, 6)),
                         ("MLK Day 2027", quarter(2027, 1, 19, 6))):
        assert [R.daily_break(s) for s in starts] == [True] * 4, name
    assert R.windows(gold, bj(2026, 11, 17, 0), bj(2026, 11, 18, 0)) == quarter(2026, 11, 17, 6)
    assert not R.daily_break(bj(2026, 11, 21, 6)) and not R.daily_break(bj(2026, 11, 17, 7)), "the weekend's, and 18:00"
    assert "当晚 18:00 不开盘的那几场不做" in gold.when and gold.when == oil.when


# --- D-02: a market listed Down first ---------------------------------------------------------------------------------------------------
def down_first(start: int, mid: int = 901) -> dict:
    market = TR.gold_market(start, mid)
    market["outcomes"] = [{"name": "Down", "indexSet": 1, "onChainId": str(mid * 2 + 1)}, {"name": "Up", "indexSet": 2, "onChainId": str(mid * 2)}]
    return market


async def down_first_book() -> None:
    lv = lambda *rows: tuple((D(str(p)), D(str(q))) for p, q in rows)
    assert R.up_book(down_first(TR.GOLD_0600), lv((0.45, 50)), lv((0.70, 50))) == (lv((0.30, 50)), lv((0.55, 50)))
    assert R.up_book(TR.gold_market(TR.GOLD_0600), lv((0.45, 50)), lv((0.70, 50))) == (lv((0.45, 50)), lv((0.70, 50))), "Up first: as it comes"
    plain = TR.gold_market(TR.GOLD_0600)
    plain["outcomes"] = [{"name": "A", "indexSet": 1, "onChainId": "1"}, {"name": "B", "indexSet": 2, "onChainId": "2"}]
    assert R.up_book(plain, lv((0.45, 50)), lv((0.70, 50))) == (lv((0.45, 50)), lv((0.70, 50))), "names that say neither way: as it comes"
    slug = slug_of(TR.GOLD_0600)
    # the book prices Down (the first outcome): Down offered at 40¢ is no Up at 40¢ — Up is offered at 1 − 38¢ = 62¢, over the rule's 58¢
    t, api, clock, x = TR.taker("on", **SHUT)
    api.markets["901"] = down_first(TR.GOLD_0600)
    api.listed.add(slug)
    api.books["901"] = {"bids": [[0.38, 50]], "asks": [[0.40, 50]]}
    await t.tick()
    assert api.sent == [] and t.track[slug]["word"] == "盘口没有 ≤58¢ 的涨（最低 62¢）", (len(api.sent), t.track[slug]["word"])  # (1.154.84: bought on Down's offers)
    x.owner.store.close()
    # ...and a bid for Down at 45¢ is Up for sale at 55¢: bought, the Up token (by the names), at the rule's price
    t, api, clock, x = TR.taker("on", **SHUT)
    api.markets["901"] = down_first(TR.GOLD_0600)
    api.listed.add(slug)
    api.books["901"] = {"bids": [[0.45, 50]], "asks": [[0.70, 50]]}
    await t.tick()
    assert len(api.sent) == 1, t.track[slug]["word"]  # (1.154.84: none — Down's 70¢ offers read as Up's)
    order = t.record(slug)["orders"][0]
    assert api.sent[0]["data"]["order"]["tokenId"] == "1802" and order["limit"] == 0.58 and order["book"] == [[0.55, 50.0]], (api.sent[0]["data"]["order"], order)
    assert t.record(slug)["index_set"] == 2 and t.track[slug]["seen"]["best"] == 0.55
    x.owner.store.close()


asyncio.run(unknown_held_while_reads_fail())
asyncio.run(unknown_let_go_once_found_nowhere())
asyncio.run(recovered_at_a_start())
holiday_shuts()
asyncio.run(down_first_book())
print("AUDIT5_RULES_OK")
