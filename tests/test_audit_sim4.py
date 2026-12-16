"""1.154.82 — an outside audit (11-28) of the model trader; four of its findings held:

- N3: sim_confirm was handed the step's view of the records, which the step itself changes while Predict's answers are on their
  way. A slot quoted or taken again in that step (the due record moved to tid#n, a fresh order put at tid) passed sim_still
  against itself, and the old record's market answer went onto the fresh order — a resting order expired ("市场已出结果"), a new
  buy settled — while the record that was due waited a round. sim_confirm now keeps the records it scanned and acts only on one
  still kept at its key.
- sim_requote_reason read the book through SIM_MARKET_BLEND (sim_fair → market_view) for its exit line before its stale / crossed
  guard: a crossed snapshot withdrew a bid the books before and after it kept; a book frozen above the model held up a bid the
  model's fall had put under the line. The model's fair price alone there.
- market_view took our own real orders for the market's: a 1¢ floor bid on a side nobody else bids for turned that side's 0 into
  the middle of 1¢ and the ask, and a taker the blend refused bought; a deep-bid order a cent over the best bid lifted the middle.
  Taken out first (paper orders are on no book).
- A real taker settled before the minute's positions trim (Predict takes the fee in shares) was paid out on the shares bought, at
  the average plus the fee: 100 at 50¢ for $50, 98 held — +$49 booked for +$48, −$51 for −$50. Trimmed at its settlement.

Run: python tests/test_audit_sim4.py
"""
import asyncio
import datetime as dt
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import rules as R

D = m.D
BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def book(bids, asks, at, slug, mid, key="X"):
    return m.PredictBook(key, slug, mid, "t", tuple((D(p), D(q)) for p, q in bids), tuple((D(p), D(q)) for p, q in asks), at, None)


def paper(now, **env):
    """A paper trader on stubbed markets; Predict's answers come a moment after the step's decisions, as a real read does."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_GROUP_USD": "0",
                             "SIM_MAKER_POINTS": "off", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0", "SIM_OPEN_QUIET_MINUTES": "0", **env})
    bot = m.Bot(cfg, m.Store(":memory:"), FM(now), None)
    world, answers = {"markets": []}, {}
    bot.sim_markets = lambda now, only=None: world["markets"]

    async def details(mid):
        await asyncio.sleep(0.01)
        return answers.get(mid, {"outcomes": ["Yes", "No"], "status": "REGISTERED", "resolved": None})
    bot.predict.market_details = details

    async def step(at, *markets):
        bot.market.now, bot.sim_ran = at, -1e9
        world["markets"] = list(markets)
        await bot.sim_step(at)
    return bot, step, answers


# --- N3: the step's own re-key of a slot while sim_confirm waits ---------------------------------------------------------------------
async def n3_slot_quoted_again() -> None:
    now = BJ(11, 27, 10)
    bot, step, answers = paper(now, SIM_WAYS="maker", SIM_MARKETS="close", SIM_MARKET_BLEND="none")
    slug, mid = "n3-market", "201"
    tid = f"{slug}|up|挂"
    # a maker position due for Predict's word (its record's close two hours ago), on a market the step still quotes (handed with a
    # later close: the one way a stub reaches it on a maker slot)
    old = {"v": 2, "market": slug, "slug": slug, "market_id": mid, "item": "X", "kind": "close", "key": "X", "side": "up", "label": "挂涨",
           "maker": True, "fair": 0.7, "opened": now - 5 * 3_600_000, "price": 0.55, "order": 100.0, "shares": 100.0, "status": "filled",
           "settle": {"key": "X", "target": "2026-11-26", "line": 1.0, "close_ms": now - 2 * 3_600_000}, "filled": now - 5 * 3_600_000,
           "fills": [], "revisions": [], "edge": 0.15, "version": {"sim_shares": 100, "sim_edge": 0.10}}
    bot.sim_save([(tid, old)])
    old = bot.sim_trades()[tid]  # (the record as kept: read back from the store)
    assert bot.sim_due(old, now)
    answers[mid] = {"outcomes": ["Up", "Down"], "status": "RESOLVED", "resolved": {"index": 0, "name": "Up", "split": False, "how": "x"}}
    mk = m.SimMarket(slug, "X", "close", "X", 0.70, book([("0.55", "300")], [("0.58", "400")], now, slug, mid), 0.03, "", ("涨", "跌"),
                     {"key": "X", "target": "2026-11-27", "line": 1.0, "close_ms": now + 5 * 3_600_000}, in_session=True)
    await step(now, mk)
    tr = bot.sim_trades()
    fresh, moved = tr[tid], tr[tid + "#1"]
    assert moved is old and fresh is not old and fresh["opened"] == now
    assert fresh["status"] == "resting" and "final" not in fresh and fresh["shares"] == 0, (fresh["status"], fresh.get("note"))  # was: expired, 市场已出结果
    assert "final" not in moved and moved["status"] == "filled"  # moved by the step: its answer waits for the next round
    bot.sim_checked.clear()
    await step(now + 1_000, mk)
    tr = bot.sim_trades()
    assert tr[tid + "#1"]["status"] == "settled" and tr[tid + "#1"]["confirm"] == "confirmed" and tr[tid + "#1"]["payout"] == 1.0
    assert tr[tid] is fresh and fresh["status"] == "resting" and "final" not in fresh


async def n3_slot_taken_again() -> None:
    # a taker settled on our data (a market-cap level reached), its market still trading, a bar low enough to buy under the 95¢ cap
    now = BJ(11, 27, 10)
    bot, step, answers = paper(now, SIM_WAYS="taker", SIM_MARKETS="ladder", SIM_EDGE_CENTS="2", SIM_MARKET_BLEND="none")
    slug, mid = "cap-ladder", "301"
    market = f"{slug}#{mid}"
    tid = f"{market}|up|吃"
    settle = {"target": "200000000", "end": now + 3 * 3_600_000}
    old = {"v": 2, "market": market, "slug": slug, "market_id": mid, "item": "X $200M", "kind": "ladder", "key": "NIULAI", "side": "up",
           "label": "吃Yes", "maker": False, "fair": 1.0, "opened": now - 600_000, "settle": settle, "price": 0.80, "order": 100.0,
           "shares": 100.0, "status": "settled", "payout": 1.0, "settled": now - 300_000, "filled": now - 600_000, "confirm": "local",
           "local": {"up": 1.0, "note": "已触及", "at": now - 300_000}, "fills": [], "revisions": [], "edge": 0.15,
           "version": {"sim_shares": 100, "sim_edge": 0.10}}
    bot.sim_save([(tid, old)])
    old = bot.sim_trades()[tid]  # (the record as kept: read back from the store)
    assert bot.sim_due(old, now)
    answers[mid] = {"outcomes": ["Yes", "No"], "status": "RESOLVED", "resolved": {"index": 0, "name": "Yes", "split": False, "how": "x"}}
    mk = m.SimMarket(market, "X $200M", "ladder", "NIULAI", 1.0, book([("0.90", "500")], [("0.91", "200")], now, slug, mid), 0.0, "",
                     ("Yes", "No"), settle)
    await step(now, mk)
    tr = bot.sim_trades()
    fresh, moved = tr[tid], tr[tid + "#1"]
    assert moved is old and fresh["opened"] == now
    assert fresh["status"] == "filled" and "final" not in fresh and fresh.get("confirm") is None, (fresh["status"], fresh.get("confirm"))  # was: settled, confirmed on the old one's answer
    assert moved["confirm"] == "local"
    bot.sim_checked.clear()
    await step(now + 1_000)
    tr = bot.sim_trades()
    assert tr[tid + "#1"]["confirm"] == "confirmed" and "final" not in tr[tid]


# --- the exit line on a stale or crossed book: the model alone ------------------------------------------------------------------------
SSE_SLUG = "sse-composite-index-up-or-down-on-november-27-2026"
SSE_SETTLE = {"key": "SSE", "target": "2026-11-27", "line": 3476.88, "close_ms": BJ(11, 27, 15)}


def sse(fair_up, bids, asks, at, fetched=None):
    return m.SimMarket(SSE_SLUG, "上证指数", "close", "SSE", fair_up, book(bids, asks, at if fetched is None else fetched, SSE_SLUG, "4827036", "SSE"),
                       0.03, "", ("涨", "跌"), SSE_SETTLE, in_session=True)


async def exit_line_stale_crossed() -> None:
    now = BJ(11, 27, 10, 40)
    # (halfway set here: the figures below are worked on it — the default is 0.8 since 1.155.26, tests/test_calib_gates.py)
    bot, step, _ = paper(now, SIM_WAYS="maker", SIM_MARKETS="close", SIM_MAKER_FLOOR_SHARES="0", SIM_MARKET_BLEND="SSE:0.5")
    assert bot.sim_blend(sse(0.5, [], [], now)) == 0.5, "SIM_MARKET_BLEND SSE:0.5: SSE halfway"
    tid = f"{SSE_SLUG}|up|挂"
    await step(now, sse(0.80, [("0.55", "300")], [("0.58", "400")], now))  # judged at 68.25¢: a 55¢ bid worth 13.25¢
    t = bot.sim_trades()[tid]
    assert t["status"] == "resting" and t["price"] == 0.55
    at = now + 5_000
    crossed = sse(0.80, [("0.55", "300")], [("0.20", "50"), ("0.58", "400")], at)  # an ask left behind in the snapshot
    assert m.book_crossed(crossed.book)
    assert bot.sim_requote_reason(t, crossed, at) == "", bot.sim_requote_reason(t, crossed, at)  # was: 净优势降到 3.7¢，低于撤单线 5.0¢
    assert bot.sim_requote_reason(t, sse(0.80, [("0.55", "300")], [("0.58", "400")], at), at) == ""
    await step(at, crossed)
    assert sorted(bot.sim_trades()) == [tid] and bot.sim_trades()[tid]["status"] == "resting", "kept through the crossed snapshot"
    # a book frozen 140 s above the model, the model fallen under the bid's exit line: the model's own edge says withdraw
    later = now + 200_000
    frozen = sse(0.50, [("0.69", "300")], [("0.71", "400")], later, fetched=now + 60_000)
    assert frozen.book.stale(later) and not m.book_crossed(frozen.book)
    low = {**t, "price": 0.52}
    assert bot.sim_requote_reason(low, frozen, later) == "净优势降到 -2.0¢，低于撤单线 5.0¢", bot.sim_requote_reason(low, frozen, later)  # was: kept
    # a fresh book: the blend as before — 38/40 takes the 80¢ model to 59.5¢, a 55¢ bid's edge to 4.5¢
    fresh = sse(0.80, [("0.38", "300")], [("0.40", "400")], later)
    assert bot.sim_requote_reason(t, fresh, later) == "净优势降到 4.5¢，低于撤单线 5.0¢", bot.sim_requote_reason(t, fresh, later)
    # every other caller as before: sim_fair without the moment blends whatever the book
    assert abs(bot.sim_fair(crossed, "up")[0] - (0.80 + 0.5 * (m.market_view(crossed.book, "up") - 0.80))) < 1e-12
    assert abs(bot.sim_fair(crossed, "up", at)[0] - 0.80) < 1e-12 and abs(bot.sim_fair(frozen, "up", later)[0] - 0.50) < 1e-12


# --- market_view: our own real orders out of the book ------------------------------------------------------------------------------
def market_view_levels() -> None:
    mv = m.market_view
    lone = book([("0.01", "100")], [("0.22", "300")], 0, "x", "1")
    assert abs(mv(lone, "up") - 0.115) < 1e-12 and mv(lone, "up", [("up", 0.01, 100.0)]) == 0.0, "our 1¢ bid alone: nobody else bids"
    assert abs(mv(lone, "down", [("up", 0.01, 100.0)]) - 0.78) < 1e-12  # 跌: 1 − the ask, as a one-sided book reads
    # a 跌 bid at 55¢ stands as a 涨 ask at 45¢
    ours_down = book([("0.40", "300")], [("0.45", "100"), ("0.50", "300")], 0, "x", "1")
    assert abs(mv(ours_down, "up") - 0.425) < 1e-12
    assert abs(mv(ours_down, "up", [("down", 0.55, 100.0)]) - 0.45) < 1e-12 and abs(mv(ours_down, "down", [("down", 0.55, 100.0)]) - 0.55) < 1e-12
    # a level holding others' shares beside ours stays; ours on another price takes nothing
    joined = book([("0.51", "150"), ("0.50", "300")], [("0.60", "300")], 0, "x", "1")
    assert abs(mv(joined, "up", [("up", 0.51, 100.0)]) - 0.555) < 1e-12 and abs(mv(joined, "up", [("up", 0.49, 100.0)]) - 0.555) < 1e-12


_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (FakeApi, make_bot, step, hsi …) without its suites
make_bot, tstep, hsi, TNOW, HSI_SLUG, tworld, WEI = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"], T["WEI"]


def own_order(price, side="up", state="open", answered=None, **extra):
    now = BJ(11, 27, 10, 40)
    return {"v": 2, "market": SSE_SLUG, "slug": SSE_SLUG, "market_id": "4827036", "kind": "close", "key": "SSE", "side": side, "maker": True,
            "status": "resting", "price": price, "order": 100.0, "shares": 0.0, "opened": now - 60_000, "fills": [], "revisions": [],
            "live": {"state": state, "order_id": "9", "hash": "0x9", "answered_ms": now - 30_000 if answered is None else answered, "events": []},
            **extra}


def market_view_own_orders() -> None:
    now = BJ(11, 27, 10, 40)
    bot = make_bot(SIM_MARKET_BLEND="SSE:0.5")  # LIVE=on: our orders are Predict's book's (halfway set: the figures below are on it)
    assert not bot.sim_paper() and bot.sim_blend(sse(0.6, [], [], now)) == 0.5
    tid = f"{SSE_SLUG}|up|挂"
    # nobody bids 涨 but our 1¢ floor order; asks at 22¢; the model says 60¢ — halfway to a market bidding nothing is 30¢
    bot.sim_save([(tid, own_order(0.01, floor=True))])
    mk = sse(0.60, [("0.01", "100")], [("0.22", "300")], now)
    cap = bot.sim_taker_cap(mk, "up", 200)
    assert cap < 0.22, cap  # was 25¢: the 22¢ asks bought on the strength of our own bid
    assert bot.sim_own_book(mk) == [("up", 0.01, 100.0)]
    assert bot.sim_market_view(mk, "up") == 0.0 and abs(bot.sim_fair(mk, "up")[0] - 0.30) < 1e-12
    assert "市场 0.0¢" in bot.sim_blend_note(mk, "up"), bot.sim_blend_note(mk, "up")
    # a deep-bid order a cent over the others' 50¢: the middle is the others' (55¢), not 55.5¢
    bot.sim_save([(tid, own_order(0.51, deep=True))])
    front = sse(0.62, [("0.51", "100"), ("0.50", "300")], [("0.60", "300")], now)
    assert abs(bot.sim_fair(front, "up")[0] - (0.62 + 0.5 * (0.55 - 0.62))) < 1e-12, bot.sim_fair(front, "up")
    # an order not on the book yet (pending; a book read before Predict's answer): nothing of it taken out
    bot.sim_save([(tid, own_order(0.51, state="pending", deep=True))])
    assert bot.sim_own_book(front) == [] and abs(bot.sim_market_view(front, "up") - 0.555) < 1e-12
    bot.sim_save([(tid, own_order(0.51, answered=now + 5_000, deep=True))])  # answered after the book's levels were taken
    assert bot.sim_own_book(front) == []
    # our 跌 bid at 55¢ (a 涨 ask at 45¢) out of the asks
    dn = f"{SSE_SLUG}|down|挂"
    bot.sim_save([(tid, {**own_order(0.51), "status": "cancelled", "live": {"state": "done", "events": []}}), (dn, own_order(0.55, side="down"))])
    two = sse(0.62, [("0.40", "300")], [("0.45", "100"), ("0.50", "300")], now)
    assert bot.sim_own_book(two) == [("down", 0.55, 100.0)] and abs(bot.sim_market_view(two, "up") - 0.45) < 1e-12
    # paper: a paper order is on no book — the 1¢ bid the book shows is somebody's
    pbot, _, _ = paper(now, SIM_WAYS="both", SIM_MARKETS="close", SIM_MARKET_BLEND="SSE:0.5")  # (halfway, as above)
    pbot.sim_save([(tid, {**own_order(0.01, floor=True), "live": None})])
    assert pbot.sim_own_book(mk) == [] and abs(pbot.sim_market_view(mk, "up") - 0.115) < 1e-12 and abs(pbot.sim_fair(mk, "up")[0] - 0.3575) < 1e-12


# --- a taker settled before the minute's positions trim: the shares it holds, at the money it spent ---------------------------------
card = lambda at: hsi(0.70, [("0.45", "300")], [("0.50", "400")], at)  # 100 shares offered at 50¢ (the fee: 1¢ a share, 2 of the 100)


async def filled_taker():
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare()
    tworld["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, card(TNOW))
    tid = f"{HSI_SLUG}|up|吃"
    t = bot.sim_trades()[tid]
    oid = t["live"]["order_id"]
    bot.live.api.fill(oid, 100, done=True, price=0.50)
    bot.live_apply(tid, t, dict(bot.live.api.closed[oid]), None, TNOW + 5_000)
    bot.sim_save([(tid, t)])
    assert (t["status"], t["shares"], t["avg"], t["price"]) == ("filled", 100.0, 0.5, 0.51), (t["status"], t["shares"], t.get("avg"), t["price"])
    return bot, tid, t


def holding(bot, t, shares):
    want = t["live"]["want"]
    bot.live.api.positions_rows = [] if shares is None else [
        {"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"],
                                                                         "onChainId": want["token"]}, "amount": str(int(shares * WEI))}]


async def positions_checks(bot, at):
    for k in (0, 1):  # the same shortfall on two looks a minute apart
        bot.live_late_checked = 0
        await bot.live_late_fills(at + k * 61_000)


async def fee_in_shares() -> None:
    rule = {"orders": [{"filled": 100.0, "avg": 0.50, "fee_bps": 200, "state": "final"}]}
    assert abs(R.net(rule) - 98.0) < 1e-9 and abs(R.net(rule) * 1.0 - R.cost(rule) - 48.0) < 1e-9  # the rule taker, the same sample
    bot, tid, t = await filled_taker()
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
    bot.sim_save([(tid, t)])
    assert abs(L.LiveBot.live_settled_pnl(t) - 48.0) < 1e-9 and m.sim_status(t) == "赢 +$48.00", (L.LiveBot.live_settled_pnl(t), m.sim_status(t))  # was +$49
    assert (t["shares"], t.get("fee_shares")) == (98.0, 2.0) and abs(t["price"] * 98 - 50.0) < 1e-9, (t["shares"], t.get("fee_shares"), t["price"])
    assert any(e["what"].startswith("结算时按手续费以份额扣除校正份数：100 → 98") for e in t["live"]["events"]), t["live"]["events"]
    holding(bot, t, 98.0)  # the account: 98 held — nothing left to trim or adopt
    await positions_checks(bot, TNOW + 120_000)
    holding(bot, t, None)  # redeemed
    await positions_checks(bot, TNOW + 600_000)
    assert t["shares"] == 98.0 and abs(bot.live_daily_pnl(bot.sim_trades(), TNOW + 700_000) - 48.0) < 1e-9
    # a re-settlement (Predict's word on it) changes nothing of that
    bot.sim_settle(t, 1.0, "Predict 结算：Up", TNOW + 800_000, "Predict 最终结果")
    assert t["shares"] == 98.0 and t["fee_shares"] == 2.0
    # a loss: −$50, the money spent
    bot2, _, t2 = await filled_taker()
    bot2.sim_settle(t2, 0.0, "收盘 跌", TNOW + 30_000, "本地预结算")
    assert abs(L.LiveBot.live_settled_pnl(t2) + 50.0) < 1e-9, L.LiveBot.live_settled_pnl(t2)  # was −$51
    # trimmed by the positions check first: settled as it stands, not cut again
    bot3, tid3, t3 = await filled_taker()
    holding(bot3, t3, 98.0)
    await positions_checks(bot3, TNOW + 120_000)
    assert (t3["shares"], t3["fee_shares"]) == (98.0, 2.0), (t3["shares"], t3.get("fee_shares"))
    price = t3["price"]
    bot3.sim_settle(t3, 1.0, "收盘 涨", TNOW + 400_000, "本地预结算")
    assert (t3["shares"], t3["fee_shares"], t3["price"]) == (98.0, 2.0, price) and abs(L.LiveBot.live_settled_pnl(t3) - 48.0) < 1e-3
    # left alone: a maker (no fee), one booked from the holding (net already), an old record settled untrimmed
    _, _, t4 = await filled_taker()
    for rec in ({**t4, "maker": True, "price": 0.55, "live": {**t4["live"], "events": []}},
                {**t4, "live": {**t4["live"], "adopted": {"at": TNOW, "by": "x", "shares": 100.0}, "events": []}},
                {**t4, "status": "settled", "payout": 0.0, "settled": TNOW, "live": {**t4["live"], "events": []}}):
        before = (rec["shares"], rec["price"])
        bot.sim_settle(rec, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
        assert (rec["shares"], rec["price"]) == before and not rec.get("fee_shares"), rec
    # 1.155.10 (outside audits, 12-04: b10 4a): a paper record (no live state) is no longer left alone — the base class trims
    # it the same way at its first settlement (Bot.sim_paper_fee_trim): 98 kept, +$48
    paper = {**t4, "live": None}
    bot.sim_settle(paper, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
    assert (paper["shares"], paper["fee_shares"]) == (98.0, 2.0) and abs(paper["price"] * 98 - 50.0) < 1e-9 and m.sim_status(paper) == "赢 +$48.00", paper


async def run() -> None:
    await n3_slot_quoted_again()
    await n3_slot_taken_again()
    await exit_line_stale_crossed()
    market_view_levels()
    market_view_own_orders()
    await fee_in_shares()


asyncio.run(run())
print("AUDIT_SIM4_OK")
