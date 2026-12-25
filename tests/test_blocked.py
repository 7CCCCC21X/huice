"""1.155.42 — 被拦下的机会 (the review page's fold, summary.csv): a refused taker buy and a refused resting bid apart.

The owner's summary of 12-23 read 被拦下的机会 +$2,507.74 over 34 settled rows, "按 300 份算": every refused buy booked as SIM_SHARES
bought at its price. 28 of the 34 were resting bids — a 2¢ bid on the side that then won, noted as the market closed, was 300
shares bought at 2¢ (+$294.00) — and the 6 takers' rows together +$159: the total said the caps were costing $2,500 a week.

- a refused taker buy: its quote was there, at its cost, for the shares it showed — the block keeps them from now on (sim_take:
  q["got"]), and its P&L is (payout − cost) × those; a block of before 1.155.42 has none and is figured on SIM_SHARES, counted
  ("unsized") and said;
- a refused resting bid: it buys only what someone sells into it, and nothing kept says how much — listed with its result, its
  P&L what SIM_SHARES filled in full would have made, summed apart and said to be a bound; never in the total;
- the page's fold, the head line of 复盘分析 and summary.csv's lines say which is which.

1.155.50 (the walk-through of 12-24, item 8): every buy that was not made stood under the group cap — "⛔ 组上限 $300 一周内拦下 104 笔" in
a week it had refused none: 48 were the quiet times', 37 waited for the order before to be withdrawn. The refusals are counted by what
their own text says refused them (sim_block_kind), and those made after all within ten minutes (sim_blocks_went) are no missed buy.

Run: python tests/test_blocked.py — the browser part needs Python Playwright and Chromium, skipped without.
"""
import asyncio
import csv
import datetime as dt
import io
import json
import os
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import test_audit6_pages as A6  # noqa: E402

D = m.D
TOKEN, KEY = A6.TOKEN, A6.KEY
NOW = A6.bj(12, 23, 10, 0)
END = A6.bj(12, 31, 12, 0)
near = lambda a, b: abs(a - b) < 1e-9

settled = lambda market, label, payout: {"market": market, "label": label, "status": "settled", "payout": payout}
TRADES = [settled("m-hsi", "吃涨", 1.0), settled("m-cxmt", "挂跌", 0.0), settled("m-kospi", "吃涨", 0.5), settled("m-hsi", "挂跌", 0.0),
          {"market": "m-open", "label": "吃涨", "status": "filled", "payout": None}]
BLOCKS = [  # (newest first, as Bot.sim_blocks gives them)
    {"at": 7, "market": "m-hsi", "item": "恒生指数", "label": "吃跌", "price": 0.092, "why": "组上限", "shares": 50.0},   # 涨 won: (0 − 0.092) × 50
    {"at": 6, "market": "m-hsi", "item": "恒生指数", "label": "吃涨", "price": 0.765, "why": "单边上限"},                 # no shares kept: (1 − 0.765) × 300
    {"at": 5, "market": "m-cxmt", "item": "长鑫 CXMT", "label": "挂涨", "price": 0.02, "why": "组上限", "shares": 12.0},  # a bid, 涨 won: 300 at 2¢ in full
    {"at": 4, "market": "m-cxmt", "item": "长鑫 CXMT", "label": "挂跌", "price": 0.01, "why": "组上限"},                  # a bid, lost
    {"at": 3, "market": "m-kospi", "item": "KOSPI", "label": "吃跌", "price": 0.40, "why": "组上限", "shares": 20.0},     # 50/50: (0.5 − 0.40) × 20
    {"at": 2, "market": "m-open", "item": "上证指数", "label": "吃涨", "price": 0.30, "why": "组上限", "shares": 9.0},    # no result yet
    {"at": 1, "market": "m-none", "item": "SHEIN 希音", "label": "挂涨", "price": 0.03, "why": "组上限"}]                 # no record on its market


def the_outcomes() -> dict:
    out = m.sim_blocked_outcomes(BLOCKS, TRADES, 300)
    assert (out["n"], out["settled"], out["shares"], out["wins"], out["losses"], out["ties"]) == (7, 5, 300, 2, 2, 1), out
    rows = [(r["label"], r["maker"], r["shares"], r["sized"], round(r["pnl"], 4), r["payout"]) for r in out["rows"]]
    assert rows == [("吃跌", False, 50.0, True, -4.6, 0.0), ("吃涨", False, 300, False, 70.5, 1.0), ("挂涨", True, 300, False, 294.0, 1.0),
                    ("挂跌", True, 300, False, -3.0, 0.0), ("吃跌", False, 20.0, True, 2.0, 0.5)], rows
    tk, bm = out["taker"], out["maker"]
    assert (tk["n"], tk["settled"], tk["wins"], tk["losses"], tk["ties"], tk["unsized"]) == (4, 3, 1, 1, 1, 1) and near(tk["pnl"], 67.9), tk
    assert (bm["n"], bm["settled"], bm["wins"], bm["losses"], bm["ties"]) == (3, 2, 1, 1, 0) and near(bm["pnl"], 291.0) and "unsized" not in bm, bm
    # the total is the takers' alone: the bids' +$291 is in none of it (every row at 300 shares, as before, read +$363.90)
    assert near(out["pnl"], tk["pnl"]) and not near(out["pnl"], 363.9), out["pnl"]
    # a bid's own "shares" is nothing a taker's quote showed: never its count
    assert m.sim_block_maker({"label": "挂涨"}) and not m.sim_block_maker({"label": "吃涨"}) and not m.sim_block_maker({})
    # nothing refused, nothing settled: the parts all the same
    none = m.sim_blocked_outcomes([], TRADES, 300)
    assert (none["n"], none["settled"], none["pnl"], none["taker"]["settled"], none["maker"]["n"], none["rows"]) == (0, 0, 0, 0, 0, []), none
    waiting = m.sim_blocked_outcomes(BLOCKS[5:], TRADES, 300)
    assert (waiting["n"], waiting["settled"], waiting["taker"]["n"], waiting["maker"]["n"], waiting["taker"]["unsized"]) == (2, 0, 1, 1, 0), waiting
    # shares that are no count (0, a negative, none) are SIM_SHARES, and counted unsized
    odd = m.sim_blocked_outcomes([{**BLOCKS[0], "shares": s} for s in (0, -5, None)], TRADES, 300)
    assert [r["shares"] for r in odd["rows"]] == [300, 300, 300] and odd["taker"]["unsized"] == 3, odd
    print("THE_OUTCOMES_OK")
    return out


def the_kinds() -> None:
    """What refused a buy, by its text; made soon after: late, not missed."""
    kind = m.sim_block_kind
    texts = {
        "group": ("收涨时这组仓位合计将亏 $350.00，超过组上限 $300（恒生指数 已有 3 笔，SIM_GROUP_USD 调整）",
                  "缩到 163 份（$70.00）仍被拦：收跌时这组仓位合计将亏 $301.00，超过组上限 $300（长鑫 CXMT 已有 2 笔，SIM_GROUP_USD 调整）"),
        "busy": ("这个市场这一边还有同类订单在发送中、撤单中或对账中，等它结束（#12 64.0¢×300 份，撤单待 Predict 确认，自 11-27 14:02；撤单原因：结束前 2 分钟不交易）",),
        "time": ("已到结束时间，等结果出来：不开新单，挂单撤掉", "结束前 2 分钟不交易", "开盘后 5 分钟内不开新单，挂单撤掉（SIM_OPEN_QUIET_MINUTES）",
                 "15 分钟涨跌结束前 90 秒不挂新单（内测，SIM_CRYPTO_15M_MAKER_QUIET_SECONDS）", "Predict 市场状态 CLOSED，不再交易"),
        "move": ("今日已跌 2.1%、0.4 个日 σ，不买涨、挂着的撤掉（SIM_AGAINST_MOVE_SIGMAS）", "今日已涨 0.6%、0.12 个日 σ，盘中不吃跌（SIM_AGAINST_MOVE_SIGMAS，只管盘中吃单）"),
        "hold": ("净优势要连续保持 30 秒才吃（SIM_TAKER_HOLD_RANGE_SECONDS）",),
        "money": ("USDT 余额 $12.00 不足本单 $150.00", "未授权交易所使用 USDT（python main.py --approve）", "交易所的 USDT 授权额度只有 $0.00，不够本单 $1.00"),
        "off": ("LIVE=pause：只做登录、自检、挂单测试和撤单，不开新仓（改成 LIVE=on 才会下单）", "真实交易已暂停（手动暂停；/live resume 恢复）", "今日停止开新仓：触发日亏损上限",
                "余额尚未读到，暂不开新仓", "账户订单已 200 秒没有同步成功，暂不开新仓", "安全模式：不下单（SIM_EDGE_CENTS 有问题，在 Railway 改对后自动恢复）",
                "预挂记录读不出来，今天的亏损算不准，先不开新单（能读出来后自动恢复）：disk", "开盘前固定双边预挂模式：普通模型策略不开新仓", "真实交易未就绪：正在登录 Predict",
                "部署变量 LIVE_TRADING_ALLOWED=off：不下真实单"),
        "cap": ("单笔 $231.00 超过 LIVE_MAX_ORDER_USD $100", "持仓+挂单 $990.00 加本单 $20.00 超过 LIVE_MAX_OPEN_USD $1000", "盘后这一边持仓 300 份，达到上限 300 份（SIM_AFTER_HOURS_MAX_SHARES）",
                "盘后这一边只剩 3 份额度，封顶价之下买不到一份", "本单 $0.60 低于 Predict 最低订单金额 $1（提高 SIM_SHARES）",
                "这一边只剩 40 份额度，托底单要 100 份（1.0¢×100 份 = Predict 最低订单金额）才挂得上", "单边上限",
                "托底单要 100 份（1.0¢×100 份 = Predict 最低订单金额 $1），超过BTC 15 分钟每单 50 份", "超过每单 50 份"),
        "other": ("市场信息（结果代币、费率）尚未读到，稍后再试", "吃单未成交（吃单 5 秒未全部成交），30 秒后再试", "", None)}
    for want, whys in texts.items():
        assert [kind(w) for w in whys] == [want] * len(whys), (want, [(w, kind(w)) for w in whys if kind(w) != want])
    assert set(texts) == {key for key, _, _ in m.BLOCK_KINDS}
    assert [name for _, name, _ in m.BLOCK_KINDS] == ["组上限", "上一张单还没了结", "这个时段不交易", "逆势不买", "优势没保持够久", "余额或授权不够", "实盘没开、暂停、停机或在对账",
                                                      "份数或金额限制", "其他（没读到数据、刚失败过等）"]
    # made after all: the same market, side and way within ten minutes of the refusal — a taker's that filled, a bid's that was placed
    mm = 60_000
    blocks = [{"at": 100 * mm, "market": "m-hsi", "label": "吃涨", "price": 0.5, "why": texts["hold"][0], "shares": 10.0},
              {"at": 100 * mm, "market": "m-hsi", "label": "挂涨", "price": 0.4, "why": texts["busy"][0]},
              {"at": 100 * mm, "market": "m-hsi", "label": "吃跌", "price": 0.5, "why": texts["time"][0], "shares": 10.0},
              {"at": 100 * mm, "market": "m-hsi", "label": "挂跌", "price": 0.4, "why": texts["time"][1]}]
    made = lambda label, opened, shares, market="m-hsi", **more: {"market": market, "label": label, "maker": label[0] == "挂", "opened": opened * mm, "shares": shares,
                                                                  "status": "settled", "payout": float(label[1] == "涨"), **more}
    went = m.sim_blocks_went
    assert went(blocks, [made("吃涨", 101, 0.5), made("挂涨", 110, 0.0)]) == [True, True, False, False]  # (half a share is a fill)
    assert went(blocks, [made("吃涨", 101, 0.0), made("挂涨", 111, 0.0), made("吃跌", 99, 5.0), made("挂跌", 101, 5.0, market="m-other")]) == [False] * 4
    assert went(blocks, [made("挂跌", 100, 0.0), made("吃跌", 100, 5.0)]) == [False, False, True, True] and went([], []) == [] and went(blocks, []) == [False] * 4
    out = m.sim_blocked_outcomes(blocks, [made("吃涨", 101, 5.0)], 300)  # 涨 won: the refused 吃涨 was bought a minute later
    assert (out["n"], out["went"], out["settled"], out["taker"]["n"], out["maker"]["n"]) == (3, 1, 3, 1, 2) and near(out["pnl"], -5.0), out
    assert [(k["key"], k["n"], k["taker"], k["settled"], round(k["pnl"], 6)) for k in out["kinds"]] == [("time", 2, 1, 1, -5.0), ("busy", 1, 0, 0, 0)], out["kinds"]
    # ...each reason's own wins, losses and ties: the takers' alone, against each market's result (涨 won m-w, 跌 won m-l, m-t a tie, m-o still open)
    each = [{"at": mm, "market": mk, "label": label, "price": 0.4, "why": texts[of][0], "shares": 10.0} for of, mk, label in (
        ("time", "m-w", "吃涨"), ("time", "m-w", "挂涨"), ("time", "m-l", "吃涨"), ("time", "m-t", "吃跌"), ("time", "m-o", "吃涨"), ("busy", "m-l", "吃跌"), ("busy", "m-w", "吃跌"), ("busy", "m-l", "吃跌"))]
    over = [{**made("吃涨", 900, 5.0, market=mk), "payout": pay} for mk, pay in (("m-w", 1.0), ("m-l", 0.0), ("m-t", 0.5))]
    out = m.sim_blocked_outcomes(each, over, 300)
    assert [(k["key"], k["n"], k["taker"], k["settled"], k["wins"], k["losses"], k["ties"], round(k["pnl"], 6)) for k in out["kinds"]] == [
        ("time", 5, 4, 3, 1, 1, 1, 3.0), ("busy", 3, 3, 3, 2, 1, 0, 8.0)], out["kinds"]
    # the group cap's line leads however few there are; the counts add up to the total's
    out = m.sim_blocked_outcomes(BLOCKS + [{**b, "market": "m-x"} for b in blocks], TRADES, 300)
    assert [(k["name"], k["n"]) for k in out["kinds"]] == [("组上限", 6), ("这个时段不交易", 2), ("上一张单还没了结", 1), ("优势没保持够久", 1), ("份数或金额限制", 1)], out["kinds"]
    assert sum(k["n"] for k in out["kinds"]) == out["n"] == 11 and near(sum(k["pnl"] for k in out["kinds"]), out["pnl"])
    print("THE_KINDS_OK")


def book(bids, asks, at, mid):
    return m.PredictBook("PONS", "what-fdv-will-pons-hit-before-nov-2026", mid, "t", tuple((D(p), D(q)) for p, q in bids),
                         tuple((D(p), D(q)) for p, q in asks), at, 200)


LEVELS = (("300000000", "$300M", "1", "500"), ("500000000", "$500M", "2", "500"), ("700000000", "$700M", "3", "500"), ("1000000000", "$1B", "4", "37"))


def ladder(at):
    """Four $PONS levels, each suggesting 吃No at 86¢ + fee against a fair No of 98¢ (tests/test_risk.py's) — the fourth's book
    shows 37 shares where the others show 500."""
    return [m.SimMarket(f"what-fdv-will-pons-hit-before-nov-2026#{mid}", f"$PONS FDV {label}", "ladder", "PONS", 0.02,
                        book([("0.14", size)], [("0.16", size)], at, mid), 0.02, "", ("Yes", "No"), {"target": target, "end": END},
                        {"basis": {"cap": 7e7, "target": float(target)}, "sources": [{"what": "价格", "source": "DexScreener"}]})
            for target, label, mid, size in LEVELS]


async def the_note() -> None:
    """A taker the group cap refuses keeps the shares its quote showed (37 of the 100 it wanted: a thin book); a bid keeps none."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_TAKER_MAX_SHARES": "0",
                             "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAX_FAIR_CENTS": "100", "WEB_PORT": "8080", "SIM_MARKETS": "all", "SIM_GROUP_USD": "259"})
    bot = m.Bot(cfg, m.Store(":memory:"), A6.Clock(NOW), None)
    bot.sim_markets = lambda now: ladder(NOW)
    bot.sim_ran = -1e9
    await bot.sim_step(NOW)
    assert len(bot.sim_trades()) == 3, sorted(bot.sim_trades())
    (b,) = bot.sim_blocks()
    assert (b["item"], b["label"], b["shares"]) == ("$PONS FDV $1B", "吃No", 37.0) and "超过组上限 $259" in b["why"], b
    assert near(b["price"], 0.86 + m.held_fee(0.86, 200)), b["price"]
    mk = ladder(NOW)[3]
    tid = f"{mk.market}|up|挂"
    bot.sim_note_block(tid, mk, "挂Yes", 0.02, "收涨时这组仓位合计将亏 $350.00，超过组上限 $259", NOW)
    kept = {x["id"]: x for x in bot.sim_blocks()}
    assert "shares" not in kept[tid] and kept[b["id"]]["shares"] == 37.0, kept
    for none in (0, 0.0, None, -3):
        bot.sim_note_block(tid + "#x", mk, "吃Yes", 0.5, f"原因 {none!r}", NOW, shares=none)
        assert "shares" not in {x["id"]: x for x in bot.sim_blocks()}[tid + "#x"], none
    # 1.155.50: one count wherever they are counted — a refused buy made minutes later is none of the group cap's in /sim or on the odds
    # page, the review page and the export keep it, marked
    mine = {**next(iter(bot.sim_trades().values())), "market": b["market"], "item": b["item"], "opened": NOW + 60_000, "filled": NOW + 60_000}
    assert (mine["label"], mine["status"]) == ("吃No", "filled") and mine["shares"] > 0, mine
    text = "\n".join(bot.sim_risk_lines(bot.sim_report()))
    capped = [x["id"] for x in bot.sim_report()["blocks"] if m.sim_block_kind(x["why"]) == "group"]
    assert "⛔ 组上限 $259 一周内拦下 2 笔" in text and sorted(capped) == sorted([b["id"], tid]), (text, capped)
    assert not any(x.get("went") for x in bot.journal_payload()["blocks"])
    # a record that is none (a damaged one) is passed over, by the list and by the hourly pruning's look alike
    bot.store.put("simblock:odd", [1, 2])
    assert len(bot.sim_blocks()) == 3 and bot.sim_blocks_kept([mine]) == [("simblock:" + b["driver"], {"name": kept[tid]["name"], "blocked": {
        i: {k: v for k, v in x.items() if k not in ("id", "driver", "name")} | ({"went": True} if i == b["id"] else {})
        for i, x in {x["id"]: x for x in bot.sim_blocks()}.items()}})], bot.sim_blocks_kept([mine])
    bot.store.delete_keys(["simblock:odd"])
    # with a real account behind the records the public odds page gets the totals alone: no refused buy, no trade, no group
    assert bot.sim_report(public=True)["blocks"], "paper records: shown there as before"
    real, bot.config = bot.config, m.dataclasses.replace(bot.config, live_key="0x" + "1" * 64)
    shown = bot.sim_report(public=True)
    assert shown["private"] and [shown[k] for k in ("blocks", "rows", "groups", "sources")] == [[], [], [], []] and bot.sim_report()["blocks"], shown
    bot.config = real
    bot.store.put("sim:later|down|吃", mine)
    text = "\n".join(bot.sim_risk_lines(bot.sim_report()))
    assert "⛔ 组上限 $259 一周内拦下 1 笔" in text, text
    assert "⛔ 组上限 $1000000 一周内拦下 1 笔" in "\n".join(bot.sim_risk_lines({**bot.sim_report(), "group_cap": 1_000_000.0}))  # (it said $1e+06)
    assert {x["id"] for x in bot.journal_payload()["blocks"] if x.get("went")} == {b["id"]} and len(bot.journal_payload()["blocks"]) == len(bot.sim_blocks())
    assert bot.journal_payload()["analysis"]["blocked"]["went"] == 1
    bot.store.delete_keys(["sim:later|down|吃"])
    # the outcome: the market settled No — the 37 shares the quote showed, not SIM_SHARES (100 here)
    won = m.sim_blocked_outcomes([b], [settled(b["market"], "吃No", 1.0)], cfg.sim_shares)
    assert cfg.sim_shares == 100 and near(won["pnl"], (1 - b["price"]) * 37) and won["rows"][0]["sized"] and won["taker"]["unsized"] == 0, won
    bot.store.close()
    print("THE_NOTE_OK")


def journal_bot():
    """A paper bot with settled records on three markets, and refused buys on them: two takers (one with the shares its quote
    showed, one of before 1.155.42), two resting bids (one that then won, one that lost), a taker on a market still open."""
    bot = A6.paper_bot(NOW, WEB_CONTROL_KEY=KEY, SIM_SHARES="300")
    for i in range(3):  # t0000 恒生指数 m0 won (吃涨 1.0), t0001 KOSPI m1 lost (吃涨 0.0), t0002 上证指数 m2 won
        tid, t = A6.rec(i, NOW - (i + 1) * 3_000_000, payout=float(i % 2 == 0))
        bot.store.put(f"sim:{tid}", t)
    tid, t = A6.rec(3, NOW - 600_000, status="filled")  # m3: held, no result
    bot.store.put(f"sim:{tid}", t)

    def mk(i: int) -> m.SimMarket:
        item, key = A6.CARDS[i % 3]
        return m.SimMarket(f"m{i}", item, "close", key, 0.55, m.PredictBook(key, f"m{i}", str(500 + i), "t", (), (), NOW, 200), 0.03, "", ("涨", "跌"),
                           {"key": key, "target": "2026-12-23"}, {})
    why = "收涨时这组仓位合计将亏 $350.00，超过组上限 $300"
    bot.sim_note_block("m0|down|吃", mk(0), "吃跌", 0.092, why, NOW - 50_000, shares=50.0)   # 涨 won: −$4.60
    bot.sim_note_block("m0|up|吃", mk(0), "吃涨", 0.765, why, NOW - 40_000)                  # of before: 300 × 23.5¢ = +$70.50
    bot.sim_note_block("m1|down|挂", mk(1), "挂跌", 0.02, why, NOW - 30_000)                 # KOSPI closed down: the 2¢ bid "won"
    bot.sim_note_block("m2|down|挂", mk(2), "挂跌", 0.01, why, NOW - 20_000)                 # 上证 closed up: lost
    bot.sim_note_block("m3|up|吃", mk(3), "吃涨", 0.30, why, NOW - 10_000, shares=9.0)       # no result yet
    return bot


def the_file(bot) -> None:
    a = bot.journal_payload()["analysis"]["blocked"]
    assert (a["n"], a["settled"], a["taker"]["n"], a["maker"]["n"], a["taker"]["unsized"]) == (5, 4, 3, 2, 1) and near(a["pnl"], 65.9) and near(a["maker"]["pnl"], 291.0), a
    rows = [r for r in csv.reader(io.StringIO(bot.journal_summary_csv().lstrip("\ufeff"))) if r and r[0] == "被拦下的机会"]
    head = next(csv.reader(io.StringIO(bot.journal_summary_csv().lstrip("\ufeff"))))
    col = {name: head.index(name) for name in ("行", "记录", "已结算", "赢", "输", "平", "盈亏")}
    line = lambda r: (r[col["行"]], r[col["记录"]], r[col["已结算"]], r[col["赢"]], r[col["输"]], r[col["平"]], r[col["盈亏"]])
    assert line(rows[0]) == ("最近一周 5 次，市场已出结果 4 次（盈亏只算吃单：挂单能成交多少无从知道）", "5", "4", "2", "2", "0", "65.9"), rows[0]
    assert line(rows[1]) == ("其中吃单：按当时盘口能买到的份数算（1 次是 1.155.42 之前记的，按 300 份）", "3", "2", "1", "1", "0", "65.9"), rows[1]
    assert line(rows[2]) == ("其中挂单：盈亏是每次 300 份全部成交才有的数（上限，不是预期）", "2", "2", "1", "1", "0", "291.0"), rows[2]
    assert line(rows[3]) == ("原因：组上限（吃单 3、挂单 2；结果和盈亏只算吃单）", "5", "2", "1", "1", "0", "65.9"), rows[3]
    rows = rows[:3] + rows[4:]
    labels = [r[col["行"]] for r in rows[3:]]
    assert labels == ["2026-12-23 09:59:40 上证指数 挂跌 @1.0¢（挂单，300 份全部成交才有）", "2026-12-23 09:59:30 KOSPI 挂跌 @2.0¢（挂单，300 份全部成交才有）",
                      "2026-12-23 09:59:20 恒生指数 吃涨 @76.5¢ × 300 份", "2026-12-23 09:59:10 恒生指数 吃跌 @9.2¢ × 50 份"], labels
    assert [r[col["盈亏"]] for r in rows[3:]] == ["-3.0", "294.0", "70.5", "-4.6"], rows[3:]
    assert "按 300 份算" not in bot.journal_summary_csv()
    # every refused buy with its own shares: nothing said of older ones
    bot.sim_note_block("m0|up|吃", m.SimMarket("m0", "恒生指数", "close", "HSI", 0.55, m.PredictBook("HSI", "m0", "500", "t", (), (), NOW, 200), 0.03, "", ("涨", "跌"),
                                              {"key": "HSI", "target": "2026-12-23"}, {}), "吃涨", 0.765, "另一个原因", NOW, shares=40.0)
    text = bot.journal_summary_csv()
    assert "其中吃单：按当时盘口能买到的份数算," in text and "之前记的" not in text and "恒生指数 吃涨 @76.5¢ × 40 份" in text, [x for x in text.split("\n") if "吃单" in x]
    # another reason: its own line; one made after all: a count, nowhere else
    mk0 = m.SimMarket("m0", "恒生指数", "close", "HSI", 0.55, m.PredictBook("HSI", "m0", "500", "t", (), (), NOW, 200), 0.03, "", ("涨", "跌"), {"key": "HSI", "target": "2026-12-23"}, {})
    bot.sim_note_block("m0|down|挂", mk0, "挂跌", 0.30, "结束前 2 分钟不交易", NOW)
    rec = next(t for t in bot.sim_trades().values() if t["market"] == "m0")
    b0 = next(b for b in bot.sim_blocks() if b["id"] == "m0|up|吃")
    bot.sim_save([("m0|up|吃#9", {**rec, "opened": b0["at"] + 5_000})])
    got = [r[col["行"]] for r in csv.reader(io.StringIO(bot.journal_summary_csv().lstrip("\ufeff"))) if r and r[0] == "被拦下的机会"]
    assert got[0].startswith("最近一周 5 次") and got[3:6] == ["原因：组上限（吃单 2、挂单 2；结果和盈亏只算吃单）", "原因：这个时段不交易（吃单 0、挂单 1；结果和盈亏只算吃单）",
                                                                "几分钟内就买成或挂上了的（不算在上面）"], got
    assert not any("恒生指数 吃涨" in x for x in got), got
    print("THE_FILE_OK")


def the_code() -> None:
    page = m.JOURNAL_PAGE
    assert "若按 \"+num(bl.shares)+\" 份买入" not in page and "被拦下的若买入" not in page, "every refused buy as SIM_SHARES bought: gone"
    assert 'hd.append(" · 被拦下的吃单若买入 ",pn(bl.pnl))' in page and "if((bl.taker||{}).settled)hd.append" in page
    assert "挂单：要等别人来卖才成交，这些能成交多少无从知道，所以只列出来、不计入盈亏" in page and "是个上限，不是预期" in page
    assert "按每笔份数（SIM_SHARES）算若当时买入的盈亏——长期为正说明上限偏紧" not in page
    assert "哪个原因长期为正，说明那条规则偏紧" in page and "最近一周被上限拦下、没下的买入" not in page  # 1.155.50
    assert 's.blocks.length+" 笔；最近 "' not in m.WEB_PAGE and "/组上限/.test" in m.WEB_PAGE and "/组上限/.test" in page, "the group cap's own count"
    print("THE_CODE_OK")


async def the_page(browser, url: str) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 900})
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(url)
    await page.wait_for_function("typeof data!=='undefined'&&data&&data.analysis&&document.getElementById('tiles').children.length>0")
    await page.evaluate("openAnaFold('blocked')")
    await page.wait_for_function("document.querySelectorAll('#a-blocked table tr').length>1")
    r = await page.evaluate("""() => { const b = document.getElementById('a-blocked'), ps = [...b.querySelectorAll('p')].map(p => [p.textContent, p.className]);
        const [kt, rt] = [...b.querySelectorAll('table')].map(t => [...t.querySelectorAll('tr')]), rows = rt.map(tr => [...tr.cells].map(c => c.textContent));
        return {ps, rows, kinds: kt.map(tr => [...tr.cells].map(c => c.textContent)), keys: rt.slice(1).map(tr => tr.cells[6].dataset.k)} }""")
    assert r["kinds"] == [["原因", "次数", "吃单", "挂单", "吃单已出结果", "若当时买入（吃单）"], ["组上限", "5", "3", "2", "赢 1 输 1", "+$65.90"]], r["kinds"]  # 1.155.50
    ps = r["ps"]
    assert ps[0][0] == "最近一周被拦下 5 次（吃单 3、挂单 2），其中市场已出结果的 4 次", ps
    assert ps[1][0] == "吃单 2 次：赢 1 输 1，若当时买入 +$65.90（按当时盘口能买到的份数；其中 1 次是 1.155.42 之前记的、没有份数，按 300 份）", ps[1]
    assert ps[2][0] == ("挂单 2 次：赢 1 输 1。挂单要等别人来卖才成交，这些能成交多少无从知道，不计入盈亏；每次 300 份全部成交才有 +$291.00，"
                        "是上限不是预期——后来赢的那一边，很少有人肯按挂单的低价卖") and "mut" in ps[2][1], ps[2]
    rows = r["rows"]
    assert rows[0] == ["时间", "市场", "方向", "价格", "份数", "结果", "若买入的盈亏", "原因"], rows[0]
    assert [x[1:7] for x in rows[1:]] == [["上证指数", "挂跌", "1.0¢", "—", "输", "全部成交才 −$3.00"], ["KOSPI", "挂跌", "2.0¢", "—", "赢", "全部成交才 +$294.00"],
                                         ["恒生指数", "吃涨", "76.5¢", "300", "赢", "+$70.50"], ["恒生指数", "吃跌", "9.2¢", "50", "输", "−$4.60"]], rows[1:]
    assert r["keys"][:2] == ["", ""] and r["keys"][2:] == [None, None], ("a bid's cell sorts last: it is no P&L", r["keys"])
    head = await page.evaluate("document.getElementById('anabox').querySelector('summary,.hd,h2').parentElement.textContent")
    assert "被拦下的吃单若买入 +$65.90" in head and "被拦下的若买入" not in head, head[:400]
    # the takers' rows alone: no line for the bids; none settled: the count alone, nothing in the head
    r = await page.evaluate("""() => { const keep = data.analysis.blocked, tk = {n: 1, settled: 1, wins: 0, losses: 1, ties: 0, unsized: 0, pnl: -4.6};
        data.analysis.blocked = {n: 1, settled: 1, shares: 300, wins: 0, losses: 1, ties: 0, pnl: -4.6, taker: tk, maker: {n: 0, settled: 0, wins: 0, losses: 0, ties: 0, pnl: 0},
          rows: [{at: Date.now(), item: '恒生指数', label: '吃跌', price: 0.092, why: '组上限', payout: 0, maker: false, shares: 50, sized: true, pnl: -4.6}]};
        analysis(); const one = [...document.querySelectorAll('#a-blocked p')].map(p => p.textContent);
        data.analysis.blocked = {n: 2, settled: 0, shares: 300, wins: 0, losses: 0, ties: 0, pnl: 0, taker: {n: 1, settled: 0, wins: 0, losses: 0, ties: 0, unsized: 0, pnl: 0},
          maker: {n: 1, settled: 0, wins: 0, losses: 0, ties: 0, pnl: 0}, rows: []};
        analysis(); const none = [...document.querySelectorAll('#a-blocked p')].map(p => p.textContent), head = document.getElementById('anabox').textContent.includes('被拦下的吃单若买入');
        data.analysis.blocked = {n: 0, settled: 0, shares: 300, rows: []}; analysis(); const empty = document.getElementById('a-blocked').textContent;
        data.analysis.blocked = keep; analysis(); return {one, none, head, empty} }""")
    assert r["one"] == ["最近一周被拦下 1 次（吃单 1、挂单 0），其中市场已出结果的 1 次", "吃单 1 次：赢 0 输 1，若当时买入 −$4.60（按当时盘口能买到的份数）"], r["one"]
    assert r["none"] == ["最近一周被拦下 2 次（吃单 1、挂单 1），其中市场已出结果的 0 次"] and r["head"] is False, r
    assert r["empty"] == "最近一周没有被拦下的买入", r["empty"]
    # 1.155.50: those made after all said apart; 统计与风险 counts the group cap's own
    r = await page.evaluate("""() => { const keep = data.analysis.blocked, none = {n: 0, settled: 0, wins: 0, losses: 0, ties: 0, pnl: 0};
        data.analysis.blocked = {n: 1, went: 2, settled: 0, shares: 300, taker: {...none, n: 1}, maker: none, kinds: [{key: 'hold', name: '优势没保持够久', n: 1, taker: 1, settled: 0, pnl: 0}], rows: []};
        analysis(); const one = document.querySelector('#a-blocked p').textContent, row = [...document.querySelectorAll('#a-blocked table tr')].pop().textContent;
        data.analysis.blocked = {n: 0, went: 2, settled: 0, shares: 300, rows: []}; analysis(); const late = document.getElementById('a-blocked').textContent;
        data.analysis.blocked = keep; analysis();
        const kb = data.blocks, risks = [[{why: '超过组上限 $300'}, {why: '超过组上限 $300', went: true}, {why: '结束前 2 分钟不交易'}], [{why: '结束前 2 分钟不交易'}], [{why: '超过组上限 $300', went: true}]].map(b => { data.blocks = b; risk();
          return (document.getElementById('risk').textContent.match(/最近一周[^：]*：/) || [''])[0] });
        data.blocks = kb; risk(); return {one, row, late, risks} }""")
    assert r["one"] == "最近一周被拦下 1 次（吃单 1、挂单 0），其中市场已出结果的 0 次；另有 2 次几分钟内就买成或挂上了，不算" and r["row"] == "优势没保持够久110——", r
    assert r["late"] == "最近一周没有被拦下的买入（2 次几分钟内就买成或挂上了）", r["late"]
    assert r["risks"] == ["最近一周被组上限拦下 1 次，因别的原因没下成 1 次：", "最近一周没有被组上限拦下的买入，因别的原因没下成 1 次：", ""], r["risks"]
    assert not errors, errors
    await ctx.close()


async def browser_part(bot) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("browser checks skipped (no Playwright)")
        return
    chrome = A6.chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser checks skipped (no Chromium)")
        return
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            await the_page(browser, f"http://127.0.0.1:{port}/p/{TOKEN}/journal")
            await browser.close()
    finally:
        await web.stop()
    print("browser ok")


def kept_through_the_pruning() -> None:
    """The review of 12-24: a refused resting bid placed two minutes later and quoted again thirty times — the empty attempt that shows it was
    only late goes with the hourly pruning (the newest twenty stay): it stays known, on the refusal itself."""
    now = [1_798_000_000_000]
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
    bot = m.Bot(cfg, m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: now[0], book={}, quotes={}), None)
    at, tid = now[0] - 50 * 60_000, "777|up|挂"
    note = {"at": at, "market": "777", "item": "BTC", "label": "挂涨", "price": 0.4, "why": "超过组上限 $300", "first": at, "kind": "updown", "key": "BTC1D"}
    card = types.SimpleNamespace(kind="updown", key="BTC1D", settle={}, item="BTC", market="777")
    driver, name = m.market_driver(card.kind, card.key, card.settle, card.item)
    bot.store.put(f"simblock:{driver}", {"name": name, "blocked": {tid: note, "888|up|挂": {**note, "market": "888"}}})
    attempt = lambda opened: {"market": "777", "item": "BTC", "label": "挂涨", "side": "up", "maker": True, "price": 0.4, "order": 100, "shares": 0.0, "status": "cancelled",
                              "opened": opened, "kind": "updown", "key": "BTC1D", "fair": .5, "edge": .1, "settle": {"end": now[0] + 3_600_000}}
    bot.store.put_many((f"sim:{tid}" + (f"#{i}" if i < 31 else ""), attempt(at + 120_000 + i * 90_000)) for i in range(1, 32))

    def counted() -> tuple[int, int]:
        out = m.sim_blocked_outcomes(bot.sim_blocks(), list(bot.sim_trades().values()), 100.0)
        return out["n"], out["went"]
    before = bot.store.touched.get("simblock", 0)
    assert counted() == (1, 1) and [b["market"] for b in bot.sim_report()["blocks"]] == ["888"]
    assert bot.sim_prune() == 10 and len(bot.sim_trades()) == 21
    assert counted() == (1, 1) and [b["market"] for b in bot.sim_report()["blocks"]] == ["888"], counted()
    kept = bot.store.get(f"simblock:{driver}")
    assert kept["name"] == name and kept["blocked"][tid] == {**note, "went": True} and "went" not in kept["blocked"]["888|up|挂"], kept
    written = bot.store.touched.get("simblock", 0)
    assert written > before and bot.sim_blocks_kept([attempt(at + 60_000)]) == [], "said once"
    # refused anew: a refusal of its own
    bot.sim_note_block(tid, card, "挂涨", 0.41, "超过组上限 $300", now[0])
    assert counted() == (2, 0), counted()
    bot.store.close()


def main() -> None:
    the_outcomes()
    kept_through_the_pruning()
    the_kinds()
    asyncio.run(the_note())
    the_code()
    bot = journal_bot()
    asyncio.run(browser_part(bot))
    the_file(bot)
    bot.store.close()
    print("BLOCKED_OK")


if __name__ == "__main__":
    main()
