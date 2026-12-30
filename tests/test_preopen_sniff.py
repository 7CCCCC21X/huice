"""1.154.93 — the read-by-id test (the owner picked it after /preopen 排队 showed Predict's createdAt 54 s before the category answered a
new 5- or 15-minute window, 9 minutes for an hourly one): while a card's next window is awaited, the market ids above the highest
known are read (sniff_round); a market found is kept with when, its createdAt, status and title, and its book as then (sniff_book);
the fresh record of it carries that, /preopen 排队 says how much sooner it was read by id, whether it was on sale then and whether
others' orders stood on it, and the records export has it four columns. Read-only: nothing is placed on it.

Run: python tests/test_preopen_sniff.py
"""
import asyncio
import copy
import datetime as dt
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW
iso = lambda ms: dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

# --- /preopen 排队's line ----------------------------------------------------------------------------------------------------------
fresh = lambda seen, sniff=None: {"slug": f"w{seen}", "key": "BTC-5M", "start_ms": seen + 86_344_000, "seen_ms": seen, "placed_ms": seen + 800,
                                  "fresh": True, "price": "0.47", "shares": "30", **({"sniff": sniff} if sniff else {})}
assert P.sniff_text([fresh(1000)]) == "按编号提前看（只读实验）：还没有数据"
assert P.sniff_text([fresh(1000)], "还没开始（等下一场新场次进入 24 小时范围）") == "按编号提前看（只读实验）：还没开始（等下一场新场次进入 24 小时范围）"
late = {"at": 2000, "created": 0, "status": "REGISTERED", "trading": "MATCHING_NOT_ENABLED"}
assert P.sniff_text([fresh(1000, late)], "按编号读了 9 次（3 轮），读到 1 个新市场（最新编号 7）") == \
    "按编号提前看（只读实验）：最近 1 场一场也没在按链接查到之前读到；按编号读了 9 次（3 轮），读到 1 个新市场（最新编号 7）", "read by id after the category: not sooner"
on_sale = {"at": 10_000, "created": 9_000, "status": "REGISTERED", "trading": "MATCHING_NOT_ENABLED", "book": {"at": 10_100, "bids": 100.0, "asks": 130.0, "levels": 3}}
dark = {"at": 30_000, "created": 29_500, "status": "CREATED", "trading": "", "book": {"at": 30_100, "bids": 0.0, "asks": 0.0, "levels": 0}}
said = P.sniff_text([fresh(64_000, on_sale), fresh(84_000, dark), fresh(100_000), fresh(1_500, late)])  # (late: read by id after the category)
assert said == ("按编号提前看（只读实验）：最近 4 场里 2 场在按链接查到之前就按市场编号读到了，早中位 54.0 秒（最多 54.0），离 Predict 创建中位 1.0 秒；"
                "那时 1 场已经能下单（状态 REGISTERED）；读了盘口的 2 场里 1 场那时已经有别人的单（买卖合计中位 230 份）"), said


# --- the controller ----------------------------------------------------------------------------------------------------------------
async def flow() -> None:
    start = NOW + 900_000
    slug = f"btc-updown-15m-{start // 1000}"
    mk = tp.market(at=start)  # (id 123)
    mk["createdAt"] = iso(NOW - 100)
    ctl, api, clock = tp.controller([mk], PREOPEN_MARKETS="btc")
    api.by_id, api.by_id_error, real_call = set(), None, api.call
    api.book = {"success": True, "data": {"bids": [[0.49, 100]], "asks": [[0.51, 100], [0.52, 30]]}}
    reads = []

    async def call(method, path, **kwargs):
        if path.endswith("/orderbook"):
            reads.append(path)
            return copy.deepcopy(api.book)
        if path.startswith("/markets/"):
            mid = path.removeprefix("/markets/")
            reads.append(path)
            if api.by_id_error:
                raise m.RemoteError(api.by_id_error)
            if mid in api.by_id:
                return {"success": True, "data": copy.deepcopy(api.markets[mid])}
            raise m.RemoteError("HTTP 404: market not found")
        return await real_call(method, path, **kwargs)
    api.call = call
    by_id = lambda: [r for r in reads if not r.endswith("/orderbook")]

    await ctl.sniff_tick()
    assert reads == [] and not ctl.sniffing(), "no window awaited: nothing read"
    assert ctl.sniff_note() == "还没开始（等下一场新场次进入 24 小时范围）"
    api.unlisted = {slug}
    await ctl.discover()  # not listed by its category yet
    assert ctl.awaiting.get("BTC-15M") and not ctl.sniffing(), "(the tests' horizon: entered the range 45 minutes ago — past SNIFF_WINDOW_MS)"
    ctl.awaiting["BTC-15M"] = clock.ms - 2_000  # entered the range a moment ago, as a new window does
    assert ctl.sniffing()
    ctl.id_top = 0
    await ctl.sniff_tick()
    assert by_id() == [] and ctl.id_top == 0, "no id known yet (no record, no listing read): nothing to read above"
    ctl.id_top = 122
    clock.ms = NOW + 200
    api.by_id = {"123"}
    await ctl.sniff_tick()
    assert by_id() == ["/markets/123", "/markets/124", "/markets/125", "/markets/124", "/markets/125", "/markets/126"], by_id()
    assert ctl.id_top == 123 and ctl.sniff_stats["found"] == 1 and ctl.sniff_stats["rounds"] == 1 and ctl.sniff_stats["reads"] == 6
    await asyncio.gather(*ctl.sniff_tasks)
    assert ctl.sniffed["123"] == {"at": NOW + 200, "created": NOW - 100, "status": "REGISTERED", "trading": "MATCHING_NOT_ENABLED", "title": "",
                                  "book": {"at": NOW + 200, "bids": 100.0, "asks": 130.0, "levels": 3}}, ctl.sniffed["123"]
    await ctl.sniff_tick()  # nothing new: a span read, nothing kept again
    assert ctl.sniff_stats["found"] == 1 and by_id()[-3:] == ["/markets/124", "/markets/125", "/markets/126"]
    # the category answers it: placed at its listing, carrying what was read by id
    clock.ms = NOW + 500
    await ctl.discover()  # (still not listed: the miss just before the listing)
    api.unlisted = set()
    clock.ms = NOW + 1_000
    ctl.full_scan_ms = clock.ms
    await ctl.discover()
    _, _, c = ctl.queue.get_nowait()
    assert c["fresh"] and c["miss_ms"] == NOW + 500, c
    await ctl.place_pair(c)
    pair = ctl.ledger.rows[slug]
    assert pair["fresh"] and pair["sniff"] == ctl.sniffed["123"] and pair["sniff"] is not ctl.sniffed["123"], pair.get("sniff")
    report = ctl.queue_report()
    assert ("按编号提前看（只读实验）：最近 1 场里 1 场在按链接查到之前就按市场编号读到了，早中位 0.8 秒（最多 0.8），离 Predict 创建中位 0.3 秒；"
            "那时 1 场已经能下单（状态 REGISTERED）；读了盘口的 1 场里 1 场那时已经有别人的单（买卖合计中位 230 份）") in report, report
    assert m.Bot.preopen_sniff_cells(pair) == ["2026-11-06 09:00:00.200", "REGISTERED / MATCHING_NOT_ENABLED", 100.0, 130.0]
    assert m.Bot.preopen_listing_cells(pair)[-4:] == m.Bot.preopen_sniff_cells(pair) and m.Bot.preopen_sniff_cells({"slug": "x"}) == [""] * 4
    cols = m.Bot.PREOPEN_RECORD_COLUMNS
    assert cols[-5:] == ("按编号读到", "按编号读到时状态", "按编号读到时盘口买单份数", "按编号读到时盘口卖单份数", "急涨急跌撤单") and m.Bot.PREOPEN_LISTING_CELLS == 20

    # a catch-up: at most SNIFF_BURST ids a round; an old market's book not read
    old = {**copy.deepcopy(mk), "createdAt": iso(NOW - 3_600_000)}
    for i in range(124, 400):
        api.markets[str(i)] = {**old, "id": i}
    api.by_id = {str(i) for i in range(124, 400)}
    before, books = ctl.sniff_stats["reads"], sum(1 for r in reads if r.endswith("/orderbook"))
    await ctl.sniff_tick()
    assert ctl.sniff_stats["reads"] == before and not ctl.sniffing(), "the window listed: none awaited, nothing read"
    ctl.awaiting["BTC-15M"] = clock.ms - 2_000  # (the next window entered the range)
    await ctl.sniff_tick()
    await asyncio.gather(*ctl.sniff_tasks)
    assert ctl.sniff_stats["reads"] - before == P.SNIFF_BURST and ctl.id_top == 123 + P.SNIFF_BURST, (ctl.sniff_stats, ctl.id_top)
    assert sum(1 for r in reads if r.endswith("/orderbook")) == books, "created an hour ago: whose orders stood on it is not the question"
    assert len(ctl.sniffed) <= P.SNIFF_KEPT

    # a read answered otherwise than with a market or a 404: the round ends, and the rounds rest
    api.by_id_error = "HTTP 403: forbidden"
    clock.ms = NOW + 5_000
    await ctl.sniff_tick()
    assert ctl.sniff_stats["error"] == "HTTP 403: forbidden" and ctl.sniff_rest_until > 0
    count = ctl.sniff_stats["reads"]
    await ctl.sniff_tick()
    assert ctl.sniff_stats["reads"] == count, "resting"
    assert ctl.sniff_note().endswith("09:00:05 出错：HTTP 403: forbidden，停了 10 分钟再读"), ctl.sniff_note()
    # the card's window awaited for long (never listed): not read for
    ctl.sniff_rest_until, api.by_id_error = 0.0, None
    ctl.awaiting = {"BTC-15M": clock.ms - P.SNIFF_WINDOW_MS - 1}
    await ctl.sniff_tick()
    assert ctl.sniff_stats["reads"] == count and not ctl.sniffing()
    assert ctl.top_market_id() == 123, "the records' highest id: the start before a listing is read"
    await tp.PreopenTests.finish(None, ctl)


asyncio.run(flow())
print("PREOPEN_SNIFF_OK")
