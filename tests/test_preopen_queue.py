"""1.154.90 — /preopen 排队 (the owner: "预挂怎么看比如挂最新的场次 前面有多少人提前挂好了 / 目前会不会一出就立马挂上 / 然后观察下新的
市场是多久更新一次"): a window found at its listing and placed keeps the moments around the listing — the last probe that found it
not listed yet (miss_ms), the read that found it (seen_ms), both sides answered (placed_ms), Predict's createdAt (listed_ms) — and
its book is read once right after: what stood at our price and above it on each side besides our own (queue). /preopen 排队, the
status's 实测 line and the records export say it.

Run: python tests/test_preopen_queue.py
"""
import asyncio
import copy
import datetime as dt
import json
import pathlib
import sys
import types
from decimal import Decimal as D

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

# --- Predict's createdAt -----------------------------------------------------------------------------------------------------------
utc = lambda *a: int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp() * 1000)
assert P.created_ms({"createdAt": "2026-11-30T11:42:28.800095335Z"}) == utc(2026, 11, 30, 11, 42, 28, 800095), "nanoseconds: cut to microseconds"
assert P.created_ms({"createdAt": "2026-06-18T00:16:20.693Z"}) == utc(2026, 6, 18, 0, 16, 20, 693000)
assert P.created_ms({"createdAt": "2026-11-10T00:00:00"}) == utc(2026, 11, 10), "no zone: UTC"
assert P.created_ms({"createdAt": "2026-11-10T08:00:00+08:00"}) == utc(2026, 11, 10)
assert [P.created_ms(x) for x in ({}, {"createdAt": None}, {"createdAt": "soon"}, None, "x")] == [0] * 5

# --- a side's bids on the book --------------------------------------------------------------------------------------------------
book = {"success": True, "data": {"bids": [[0.49, 100], [0.47, 250], ["0.46", "10"], [0, 5], [0.5, -1], "x", [0.4]],
                                  "asks": [[0.51, 40], {"price": "0.53", "size": "300"}, [0.6, 7], {"price": "1", "size": 3}]}}
assert P.book_bids(book, True) == [(D("0.49"), D("100")), (D("0.47"), D("250")), (D("0.46"), D("10"))], "the priced outcome's bids as they are; the broken rows dropped"
assert P.book_bids(book, False) == [(D("0.49"), D("40")), (D("0.47"), D("300")), (D("0.4"), D("7"))], "the other outcome's: 1 − the asks"
assert P.book_bids({"bids": [[round(0.01 * i, 2), 1] for i in range(1, 60)]}, True)[-1] == (D("0.59"), D("1")) and \
    len(P.book_bids({"bids": [[round(0.01 * i, 2), 1] for i in range(1, 60)]}, True)) == 59, "every level: not cut at twenty"
assert P.book_bids(None, True) == [] and P.book_bids({"data": "?"}, False) == []


# --- what stood ahead ----------------------------------------------------------------------------------------------------------
def rec(slug, price, shares, up_ix=1, down_ix=2, state="open", filled=0.0):
    return {"slug": slug, "price": str(price), "shares": str(shares),
            "orders": {"up": {"state": state, "index_set": up_ix, "filled": filled}, "down": {"state": state, "index_set": down_ix, "filled": 0.0}}}


first, deep = rec("w", 0.47, 100), rec("w#1", 0.45, 200)
answer = {"data": {"bids": [[0.49, 30], [0.47, 160], [0.45, 205]],         # 涨 (the book prices it: index 1) — ours: 100 at 47, 200 at 45
                   "asks": [[0.52, 20], [0.53, 100], [0.55, 250]]}}         # 跌 bids at 48 (20), 47 (ours, 100), 45 (ours 200 and 50 more)
got = P.queue_figures(answer, [first, deep])
assert got["w"] == {"up": {"same": 60.0, "better": 30.0, "best": 0.49}, "down": {"same": 0.0, "better": 20.0, "best": 0.48}}, got["w"]
assert got["w#1"] == {"up": {"same": 5.0, "better": 90.0, "best": 0.49}, "down": {"same": 50.0, "better": 20.0, "best": 0.48}}, \
    ("our own 47¢ above the 45¢ level is not somebody ahead of it", got["w#1"])
flipped = P.queue_figures(answer, [rec("w", 0.47, 100, up_ix=2, down_ix=1)])  # the book prices 跌 (its index first): its bids are 跌's
assert flipped["w"] == {"down": {"same": 60.0, "better": 30.0, "best": 0.49}, "up": {"same": 0.0, "better": 20.0, "best": 0.48}}, flipped
early = P.queue_figures({"bids": [[0.47, 40]], "asks": []}, [rec("w", 0.47, 100)])
assert early["w"]["up"] == {"same": 40.0, "better": 0.0, "best": 0.47, "early": True}, "read before ours showed: all 40 were there first"
assert early["w"]["down"] == {"same": 0.0, "better": 0.0, "best": None, "early": True}, "nothing on that side (ours not on it yet either)"
part = P.queue_figures({"bids": [[0.47, 130]]}, [rec("w", 0.47, 100, filled=30.0)])
assert part["w"]["up"]["same"] == 60.0, "the unfilled 70 of ours rest there"
assert P.queue_figures(answer, [rec("w", 0.47, 100, up_ix=0)]) == {} and P.queue_figures(answer, [rec("w", 0.47, 100, up_ix=2)]) == {}, "sides not told apart"
assert P.queue_figures(answer, []) == {}

# --- /preopen 排队's text over the records ------------------------------------------------------------------------------------
NOW = tp.NOW
CYC = 300_000


def fresh(start, level=0, seen_lag=86_315_000, queue=None, miss=600, placed=1100, listed=300, key="BTC-5M"):
    seen = start - seen_lag
    row = {"slug": f"btc-updown-5m-{start // 1000}" + (f"#{level}" if level else ""), "key": key, "name": "BTC 5分涨跌 x", "start_ms": start,
           "level": level, "attempt": 0, "price": "0.47" if not level else "0.45", "shares": "100", "fresh": True, "seen_ms": seen,
           "placed_ms": seen + placed, "phase": "active", "orders": {}}
    if miss:
        row["miss_ms"] = seen - miss
    if listed:
        row["listed_ms"] = seen - listed
    if queue is not None:
        row["queue"] = queue
    return row


q = lambda up, down, ub=0.0, db=0.0: {"at": 1, "ms": 80, "up": {"same": up, "better": ub, "best": 0.47}, "down": {"same": down, "better": db, "best": 0.47}}
starts = [NOW + 86_400_000 + i * CYC for i in range(3)]
rows = [fresh(starts[0], queue=q(0.0, 0.0)), fresh(starts[1], seen_lag=86_315_000 - 1_500, queue=q(30.0, 0.0, 10.0)),
        fresh(starts[2], seen_lag=86_315_000 + 500, queue=q(0.0, 120.0), placed=2300, miss=900),
        fresh(starts[2], level=1, queue=q(5.0, 7.0)),
        {"slug": "old", "key": "BTC-5M", "start_ms": starts[0], "seen_ms": starts[0] - 1000, "placed_ms": starts[0], "orders": {}}]  # not fresh: not counted
wins = P.fresh_windows(rows)
assert [ps[0]["start_ms"] for ps in wins] == starts[::-1] and [len(ps) for ps in wins] == [2, 1, 1], "the latest placed first, its levels together"
assert P.cadence_text(wins) == "BTC 5分 每 5 分钟一场（实测相邻两场查到的间隔中位 301.5 秒，最短 298.0、最长 301.5；2 次），开场前 23 小时 58 分 35 秒发布", P.cadence_text(wins)
text = P.queue_text(rows, NOW)
for want in ("新发布的场次：一出就挂了没有、挂上时前面排了多少（北京时间），最近 3 场",
             "查到的那一次离上一次查（那时还没发布）中位 0.6 秒（最长 0.9）——发布就在这段时间里，从发布到查到不超过这么久；查到→两边挂上中位 1.1 秒（最长 2.3）",
             "Predict 记的创建时间：比我们查到早中位 0.3 秒（最多 0.3；3 场）",
             "挂上那一刻排在我们前面的（第 1 档，3 场）：涨 同价位中位 0 份、更高价中位 0 份；跌 同价位中位 0 份、更高价中位 0 份；1 场两边都没人在前面（我们是第一个）",
             "更深的档（1 条，和第 1 档一起挂上的）：同价位中位 涨 5、跌 7 份", "看不出是几个人", "最近几场："):
    assert want in text, (want, text)
lines = text.splitlines()
assert lines[-3].startswith("· BTC 5分 11-07 09:10 开场的：") and "47¢ 涨 前面 0 份（更高价 0）、跌 前面 120 份（更高价 0）" in lines[-3], lines[-3]
assert "查到离上次查 0.9 秒" in lines[-3] and "查到→挂上 2.3 秒" in lines[-3], lines[-3]
assert "涨 前面 30 份（更高价 10）" in lines[-2] and len(lines) == lines.index("最近几场：") + 4, "a line a window, the latest first"
for later in (0, 86_400_000):  # 1.155.51: placed on another day than today's: with its date
    row, now = fresh(starts[0]), NOW + later
    said = f"{'11-06 ' if later else ''}{P.hms(row['placed_ms'])} 挂上"
    assert P.day_hms(row["placed_ms"], now) + " 挂上" == said and f"：{said}" in P.queue_text([row], now), (said, P.queue_text([row], now))
assert P.queue_text([], NOW).endswith("（只记一发布就挂的；补挂、重挂、开场前才挂的深档不记）")
none_read = P.queue_text([fresh(starts[0]), fresh(starts[1], queue={"at": 1, "ms": 5, "error": "HTTP 500"})], NOW)
assert "1 场盘口没读成，如：HTTP 500" in none_read and "盘口还没读" in none_read and "排在我们前面的" not in none_read, none_read
# --- 1.154.91: what is still ahead as matching comes on; the groups by the shares ahead ----------------------------------------
side_q = lambda same, better=0.0, **kw: {"same": same, "better": better, "best": 0.47, **kw}
ack = {"queue": {"up": side_q(30.0), "down": side_q(0.0)}, "orders": {"up": {"filled": 0.0}, "down": {"filled": 0.0}}}
assert P.queue_left(ack, {"up": side_q(50.0, 5.0), "down": side_q(20.0)}) == {"up": side_q(50.0, 5.0, left=30.0), "down": side_q(20.0, left=0.0)}, \
    "no more than stood there as ours came on"
assert P.queue_left(ack, {"up": side_q(10.0), "down": side_q(20.0)})["up"]["left"] == 10.0, "nor than stands there now"
filled_up = {**ack, "orders": {"up": {"filled": 5.0}, "down": {"filled": 0.0}}}
assert P.queue_left(filled_up, {"up": side_q(80.0), "down": side_q(3.0)})["up"]["left"] == 0.0, "a fill: all before it went first"
assert P.queue_left({"queue": {"error": "x"}}, {"up": side_q(7.0), "down": side_q(2.0)})["up"]["left"] == 7.0, "no first figure: what stands now"
assert [P.queue_group(x) for x in (0, 0.5, 99.9, 100, 499, 500, 1999, 2000, 9999, 10_000, 1e6)] == [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5]


def done(slug, up, down, result, queue, queue_open=None, level=0, accounted=True, is_fresh=True):
    row = {"slug": slug, "price": "0.47", "shares": "30", "level": level, "accounted": accounted, "result": result, "queue": queue,
           "orders": {"up": {"filled": float(up)}, "down": {"filled": float(down)}}}
    if is_fresh:
        row["fresh"] = True
    if queue_open is not None:
        row["queue_open"] = queue_open
    return row


ended = [done("r1", 30, 30, "up", {"up": side_q(0.0), "down": side_q(0.0)}, {"up": side_q(0.0, left=0.0), "down": side_q(5.0, left=0.0)}),
         done("r2", 30, 0, "down", {"up": side_q(150.0), "down": side_q(0.0)}, {"up": side_q(200.0, left=80.0), "down": side_q(0.0, left=0.0)}),
         done("r3", 0, 30, "down", {"up": side_q(3000.0, 100.0), "down": side_q(20.0)}),
         done("r4", 30, 0, "", {"up": side_q(0.0), "down": side_q(0.0)}, accounted=False),          # waiting for its result: not counted
         done("r5", 30, 0, "up", {"up": side_q(0.0), "down": side_q(0.0)}, level=1),               # a deeper level: not counted
         done("r6", 30, 0, "up", {"up": side_q(0.0), "down": side_q(0.0)}, is_fresh=False),        # not placed at its listing
         done("r7", 0, 0, "", {"up": side_q(0.0), "down": side_q(600.0)}),                          # withdrawn, nothing filled
         done("r8", 0, 0, "", {"at": 1, "ms": 1, "error": "HTTP 500"})]                             # no figures: not counted
groups = {g["name"]: g for g in P.queue_groups(ended)}
assert list(groups) == ["0 份", "1–99 份", "100–499 份", "500–1999 份", "2000–9999 份"], list(groups)
assert groups["0 份"] == {"group": 0, "name": "0 份", "orders": 4, "filled": 2, "both": 2, "alone": 0, "alone_won": 0, "shares": 60.0,
                         "pnl": groups["0 份"]["pnl"]} and abs(groups["0 份"]["pnl"] - (0.53 * 30 - 0.47 * 30)) < 1e-9, groups["0 份"]
assert (groups["1–99 份"]["orders"], groups["1–99 份"]["alone"], groups["1–99 份"]["alone_won"]) == (1, 1, 1), "r3 跌: 20 ahead, filled alone, won"
assert (groups["100–499 份"]["alone"], groups["100–499 份"]["alone_won"]) == (1, 0) and abs(groups["100–499 份"]["pnl"] + 0.47 * 30) < 1e-9, "r2 涨: lost"
assert (groups["500–1999 份"]["orders"], groups["500–1999 份"]["filled"], groups["2000–9999 份"]["filled"]) == (1, 0, 0), "3,100 ahead (better too)"
opened_groups = {g["name"]: (g["orders"], g["filled"], g["alone"]) for g in P.queue_groups(ended, "queue_open")}
assert opened_groups == {"0 份": (3, 2, 0), "1–99 份": (1, 1, 1)}, opened_groups  # (r2 涨: at most 80 left)
said = P.queue_group_lines(ended, "queue")
assert said[0] == "· 前面 0 份：4 单，有成交 2（50%），其中两边都成交 2；每份盈亏 +3.0¢（合计 +$1.80）", said[0]
assert said[2] == "· 前面 100–499 份：1 单，有成交 1（100%），其中两边都成交 0；只成交这一边 1 单、赢 0（0%）；每份盈亏 −47.0¢（合计 −$14.10）", said[2]
assert said[3] == "· 前面 500–1999 份：1 单，有成交 0（0%）", said[3]
grouped_text = P.queue_text(rows + [{**r, "key": "BTC-5M", "start_ms": starts[0] - 86_400_000, "seen_ms": 1, "placed_ms": 2} for r in ended], NOW)
assert "按挂上时排在前面的份数（同价位 + 更高价）分组（已结束的第 1 档，涨跌两边各算一单）：\n· 前面 0 份：4 单" in grouped_text, grouped_text
assert "按撮合开启时前面最多还剩的份数（同价位 + 更高价）分组（已结束的第 1 档，涨跌两边各算一单）：\n· 前面 0 份：3 单" in grouped_text
assert "怎么看：排得靠后的那几组如果只成交一边的多" in grouped_text and "怎么看" not in text, "said once there are groups"
assert P.signed_cents(-0.04) == "+0.0¢" and P.signed_cents(-0.06) == "−0.1¢" and P.signed_usd(-3.2) == "−$3.20" and P.signed_usd(-0.001) == "+$0.00", \
    "never a minus zero"

assert P.span_words(12.34) == "12.3 秒" and P.span_words(245) == "4 分 5 秒" and P.span_words(3600) == "1 小时 0 分" and P.span_words(86_315) == "23 小时 58 分 35 秒"
assert P.cycle_words(300_000) == "每 5 分钟" and P.cycle_words(3_600_000) == "每小时" and P.cycle_words(m.DAY_MS) == "每天"


# --- the controller: a listing found, placed, its book read --------------------------------------------------------------------
async def controller_flow() -> None:
    start = NOW + 900_000
    mk = tp.market(at=start)
    mk["createdAt"] = "2026-11-06T01:00:00.300Z"  # (NOW is 09:00 Beijing: 01:00 UTC)
    ctl, api, clock = tp.controller([mk], PREOPEN_MARKETS="btc")
    slug = f"btc-updown-15m-{start // 1000}"
    api.book, api.book_error = {"success": True, "data": {"bids": [[0.5, 10], [0.49, 80]], "asks": [[0.51, 50]]}}, None
    real_call = api.call

    async def call(method, path, **kwargs):
        if path.endswith("/orderbook"):
            api.calls.append(path)
            if api.book_error:
                raise m.RemoteError(api.book_error)
            return copy.deepcopy(api.book)
        return await real_call(method, path, **kwargs)
    api.call = call
    api.unlisted = {slug}
    await ctl.discover()  # not listed yet: the probe that missed it kept
    assert ctl.listing_miss.get(slug) == NOW and ctl.queue.empty(), ctl.listing_miss
    assert len(ctl.listing_miss) <= P.LISTING_MISS_KEPT
    clock.ms += 600
    api.unlisted = set()
    await ctl.discover()  # listed: found and queued fresh, with the moment of the miss
    _, _, c = ctl.queue.get_nowait()
    assert (c["fresh"], c["miss_ms"], c["read_ms"]) == (True, NOW, NOW + 600) and slug not in ctl.listing_miss, c
    clock.ms += 400
    await ctl.place_pair(c)
    pair = ctl.ledger.rows[slug]
    assert (pair["fresh"], pair["miss_ms"], pair["seen_ms"], pair["placed_ms"], pair["listed_ms"]) == (True, NOW, NOW + 600, NOW + 1000, NOW + 300), pair
    assert list(ctl.queue_looks) == [slug]
    await asyncio.gather(*ctl.queue_looks.values())
    # the market's outcomes: Down index 1 — the book prices 跌; ours: 49¢ × 50 a side
    assert pair["queue"] == {"at": NOW + 1000, "ms": 0, "down": {"same": 30.0, "better": 10.0, "best": 0.5}, "up": {"same": 0.0, "better": 0.0, "best": 0.49}}, pair["queue"]
    assert sum(1 for x in api.calls if x.endswith("/orderbook")) == 1, api.calls
    saved = json.loads(ctl.ledger.conn.execute("SELECT body FROM pairs WHERE slug=?", (slug,)).fetchone()[0])
    assert saved["queue"] == pair["queue"] and saved["fresh"] is True, "kept on the record as saved"
    ctl.queue_soon(pair)  # one read a window
    await asyncio.gather(*ctl.queue_looks.values())
    assert sum(1 for x in api.calls if x.endswith("/orderbook")) == 1
    report = ctl.queue_report()
    assert "最近 1 场" in report and "查到离上次查 0.6 秒，查到→挂上 0.4 秒" in report and "49¢ 涨 前面 0 份（更高价 0）、跌 前面 30 份（更高价 10）" in report, report
    assert "Predict 记的创建时间：比我们查到早中位 0.3 秒" in report, report
    status = ctl.status()
    assert "新发布的场次挂上时同价位排在前面中位 30 份（1 场里 0 场两边都是第一个；/preopen 排队 看每一场）" in status, status
    cells = m.Bot.preopen_listing_cells(pair)
    assert cells == ["是", "2026-11-06 09:00:00.000", "2026-11-06 09:00:00.600", "2026-11-06 09:00:01.000", 0.4, "2026-11-06 09:00:00.300",
                     0.0, 0.0, 30.0, 10.0, "2026-11-06 09:00:01.000", "", "", "", "", "", "", "", "", ""], cells  # (matching not on yet, not read by id)
    assert m.Bot.preopen_listing_cells({"slug": "x"}) == [""] * 20 == [""] * m.Bot.PREOPEN_LISTING_CELLS
    assert len(m.Bot.PREOPEN_RECORD_COLUMNS) - m.Bot.PREOPEN_RECORD_COLUMNS.index("发布就挂") == 21  # (1.155.53: 急涨急跌撤单 after them)

    # 1.154.91 — matching comes on: the book once more, what at most is still ahead (no more than stood there as ours came on,
    # nor than stands there now besides ours; none once ours has a fill)
    clock.ms = NOW + 600_000
    api.book = {"data": {"bids": [[0.5, 4], [0.49, 50 + 12]], "asks": [[0.51, 50 + 70], [0.5, 9]]}}  # 跌: 12 at ours, 4 above; 涨: 70 at ours, 9 above (50¢)
    ctl.note_open({**mk, "categorySlug": slug, "tradingStatus": "MATCHING_NOT_ENABLED"})
    assert not ctl.open_looks, "not on yet"
    ctl.note_open({**mk, "categorySlug": slug, "tradingStatus": "OPEN"})
    assert list(ctl.open_looks) == [slug] and pair["open_seen_ms"] == NOW + 600_000
    await asyncio.gather(*ctl.open_looks.values())
    assert pair["queue_open"] == {"at": NOW + 600_000, "ms": 0, "down": {"same": 12.0, "better": 4.0, "best": 0.5, "left": 12.0},
                                  "up": {"same": 70.0, "better": 9.0, "best": 0.5, "left": 0.0}}, pair["queue_open"]  # (涨: none ahead as ours came on)
    assert json.loads(ctl.ledger.conn.execute("SELECT body FROM pairs WHERE slug=?", (slug,)).fetchone()[0])["queue_open"] == pair["queue_open"]
    ctl.note_open({**mk, "categorySlug": slug, "tradingStatus": "OPEN"})
    await asyncio.gather(*ctl.open_looks.values())
    assert sum(1 for x in api.calls if x.endswith("/orderbook")) == 2, "one more read a window"
    report = ctl.queue_report()
    assert "撮合开启时还排在前面的（第 1 档，1 场）：涨 同价位最多还剩中位 0 份、更高价中位 9 份；跌 同价位最多还剩中位 12 份、更高价中位 4 份" in report, report
    assert "撮合开启时 涨 前面最多还剩 0 份（更高价 9）、跌 最多还剩 12 份（更高价 4）" in report, report
    assert m.Bot.preopen_listing_cells(pair)[-9:-4] == [0.0, 9.0, 12.0, 4.0, "2026-11-06 09:10:00.000"]
    await tp.PreopenTests.finish(None, ctl)

    # a window placed from the backlog (not at its listing): nothing read; a read that fails: its reason kept
    ctl, api, clock = tp.controller([tp.market(at=start)], PREOPEN_MARKETS="btc")
    api.call, reads = None, []

    async def failing(method, path, **kwargs):
        reads.append(path)
        if path.endswith("/orderbook"):
            raise m.RemoteError("HTTP 500: busy")
        return await tp.Api.call(api, method, path, **kwargs)
    api.call = failing
    c = P.candidate(tp.market(at=start), NOW, ctl.owner.config, ctl.settings)
    await ctl.place_pair(c)
    assert "fresh" not in ctl.ledger.rows[slug] and not ctl.queue_looks and not any(x.endswith("/orderbook") for x in reads), "not a fresh listing"
    ctl.ledger.rows[slug]["fresh"] = True
    ctl.queue_soon(ctl.ledger.rows[slug])
    await asyncio.gather(*ctl.queue_looks.values())
    assert ctl.ledger.rows[slug]["queue"] == {"at": NOW, "ms": 0, "error": "HTTP 500: busy"}, ctl.ledger.rows[slug]["queue"]
    assert "1 场盘口没读成，如：HTTP 500: busy" in ctl.queue_report()
    await tp.PreopenTests.finish(None, ctl)

    # found by the probe but not seen unlisted just before — listed already at a (re)start, or found a minute and more after the
    # probe that missed it (the discovery paused): queued ahead as ever, not counted as placed at its listing, no book read
    for gap in (None, P.FRESH_GAP_MS + 1):
        ctl, api, clock = tp.controller([tp.market(at=start)], PREOPEN_MARKETS="btc")
        reads = []
        real_call = api.call

        async def noting(method, path, **kwargs):
            reads.append(path)
            return await real_call(method, path, **kwargs)
        api.call = noting
        if gap is not None:
            api.unlisted = {slug}
            await ctl.discover()
            assert ctl.listing_miss.get(slug) == NOW
            clock.ms += gap
            api.unlisted = set()
            ctl.full_scan_ms = ctl.account_at = clock.ms  # (the next pass a probe, as in the sprint; the account snapshot fresh)
        await ctl.discover()
        _, _, c = ctl.queue.get_nowait()
        assert c["fresh"] and c["miss_ms"] == (0 if gap is None else NOW), c
        await ctl.place_pair(c)
        row = ctl.ledger.rows[slug]
        assert row["phase"] == "active" and "fresh" not in row and "miss_ms" not in row and not ctl.queue_looks, (gap, row.get("fresh"))
        assert not any(x.endswith("/orderbook") for x in reads) and ctl.queue_report().endswith("开场前才挂的深档不记）"), gap
        await tp.PreopenTests.finish(None, ctl)


asyncio.run(controller_flow())


# --- 1.154.92: a deeper level rests first — the first level, resting while that read is out, is read in a round of its own ------------
async def levels_race() -> None:
    start = NOW + 900_000
    slug = f"btc-updown-15m-{start // 1000}"
    ctl, api, clock = tp.controller([tp.market(at=start)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS="48x20", PREOPEN_DEEP_AHEAD_MINUTES="0")
    gate, real_call = asyncio.Event(), api.call
    api.book = {"data": {"bids": [[0.49, 50 + 10], [0.48, 20 + 5]], "asks": [[0.51, 50], [0.52, 20]]}}  # 跌 (index 1, priced): 10 and 5 besides ours

    async def call(method, path, **kwargs):
        if path.endswith("/orderbook"):
            api.calls.append(path)
            await gate.wait()
            return copy.deepcopy(api.book)
        return await real_call(method, path, **kwargs)
    api.call = call
    api.unlisted = {slug}
    await ctl.discover()
    clock.ms += 500
    api.unlisted = set()
    await ctl.discover()
    # (1.154.94: the deeper level waits on the side a moment — taken here at once, to place it first)
    items = sorted([*(ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())), *(c for _, c in ctl.parked.values())], key=lambda c: c["level"])
    ctl.parked.clear()
    assert [(c["slug"], c["fresh"], c["miss_ms"]) for c in items] == [(slug, True, NOW), (slug + "#1", True, NOW)], items
    await ctl.place_pair(items[1])  # the deeper level rests first: its read goes out, and waits
    await asyncio.sleep(0)
    assert list(ctl.queue_looks) == [slug] and ctl.queue_wait[slug] == {slug + "#1"}
    clock.ms += 100
    await ctl.place_pair(items[0])  # the first level rests while that read is out
    assert ctl.queue_wait[slug] == {slug, slug + "#1"} and not ctl.queue_looks[slug].done(), "waiting for the read out, not another beside it"
    gate.set()
    await asyncio.gather(*ctl.queue_looks.values())
    first, deep = ctl.ledger.rows[slug], ctl.ledger.rows[slug + "#1"]
    assert deep["queue"] == {"at": NOW + 500, "ms": 100, "down": {"same": 5.0, "better": 60.0, "best": 0.49}, "up": {"same": 0.0, "better": 50.0, "best": 0.49}}, deep["queue"]
    assert first["queue"] == {"at": NOW + 600, "ms": 0, "down": {"same": 10.0, "better": 0.0, "best": 0.49}, "up": {"same": 0.0, "better": 0.0, "best": 0.49}}, \
        ("read in a round of its own", first["queue"])
    assert sum(1 for x in api.calls if x.endswith("/orderbook")) == 2 and slug not in ctl.queue_wait, (api.calls, ctl.queue_wait)
    ctl.queue_soon(first)  # counted already: nothing read
    await asyncio.gather(*ctl.queue_looks.values())
    assert sum(1 for x in api.calls if x.endswith("/orderbook")) == 2 and slug not in ctl.queue_wait
    await tp.PreopenTests.finish(None, ctl)


asyncio.run(levels_race())


# --- /preopen 排队 ------------------------------------------------------------------------------------------------------------
async def command() -> None:
    told = []
    running = types.SimpleNamespace(queue_report=lambda: "排队报告")
    bot = types.SimpleNamespace(preopen=running, preopen_share_line=lambda: "", reply=lambda *a: told.append(a))
    ask = lambda b, *words: L.LiveBot.cmd_preopen(b, m.Request("/preopen", list(words), 1, 0, 42))
    assert await ask(bot, "排队") == "排队报告" and await ask(bot, "queue") == "排队报告"
    off = types.SimpleNamespace(preopen=None, preopen_rows=lambda: rows, market=types.SimpleNamespace(now_ms=lambda: NOW), preopen_share_line=lambda: "")
    said = await ask(off, "排队")
    assert said.startswith("新发布的场次：一出就挂了没有") and said.endswith("（预挂现在没开，上面是记录里的）"), said
    assert "排队 新发布的场次多快挂上、挂上时前面排了多少" in next(c for c in m.COMMANDS if c.name == "preopen").description


asyncio.run(command())
print("PREOPEN_QUEUE_OK")
