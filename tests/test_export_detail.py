"""1.154.87 — /export 预挂's 每场 and 复盘明细 (the owner: "然后可以导出数据看吗，再弄的详细一点 后面方便复盘"): preopen.window_lines — a
window a row, its levels and re-quotes together (each side's fill and average price, the hedged pairs and the larger side's
excess, which side filled first, the result, the P&L against a coin toss) — and preopen.detail_tables — the filled records by card
(the most bought first), start hour, 4-hour stretch, weekday, the weekend against the weekdays, what a window's fills cost and
level, each also by card, and day by day with the running total.

Run: python tests/test_export_detail.py
"""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


def pair(key, name, start, price=0.47, shares=30, up=0.0, down=0.0, result="", level=0, attempt=0, seen=None, phase="closed", accounted=True):
    payout = {"up": 1.0, "down": 0.0, "split": 0.5}.get(result)
    pnl = (payout - price) * up + ((1 - payout) - price) * down if payout is not None else 0.0
    orders = {side: {"state": "final", "filled": float(f)} for side, f in (("up", up), ("down", down))}
    for side, ms in (seen or {}).items():
        orders[side]["fill_ms"] = ms
    return {"slug": f"{key.lower()}-{start // 1000}" + (f"#{level}" if level else "") + (f"@{attempt}" if attempt else ""), "key": key,
            "name": f"{name} x", "start_ms": start, "phase": phase, "accounted": accounted and payout is not None or (accounted and not (up or down)),
            "result": result, "pnl": pnl if (up or down) and payout is not None else 0.0, "price": str(price), "shares": str(shares), "level": level,
            "attempt": attempt, "created_ms": start - 3_600_000, "orders": orders}


MON, SAT = BJ(11, 23, 9, 15), BJ(11, 28, 3, 0)  # a Monday 09:15 (a weekday), a Saturday 03:00 (the weekend)
ROWS = [
    # BTC 15-minute, Monday 09:15: 47¢ both sides 30, 43¢ Up 160 — one window, Down won; Down's fill seen first
    pair("BTC-15M", "BTC 15分涨跌", MON, up=30, down=30, result="down", seen={"up": MON - 60_000, "down": MON - 120_000}),
    pair("BTC-15M", "BTC 15分涨跌", MON, price=0.43, shares=160, up=160, result="down", level=4, seen={"up": MON - 30_000}),
    # BTC 15-minute, Saturday 03:00: 47¢ Up 30, won; both sides seen at once on a re-quote
    pair("BTC-15M", "BTC 15分涨跌", SAT, up=30, result="up", attempt=1, seen={"up": SAT - 90_000}),
    # ETH 5-minute, Saturday 03:00 and Monday 08:00 (still the weekend's) — one-sided, lost; one with both filled at once
    pair("ETH-5M", "ETH 5分涨跌", SAT, down=30, result="up"),
    pair("ETH-5M", "ETH 5分涨跌", BJ(11, 30, 7, 55), up=30, down=30, result="up", seen={"up": BJ(11, 30, 7, 50), "down": BJ(11, 30, 7, 50)}),
    # a window that filled nothing (withdrawn) and one waiting for its result
    pair("ETH-5M", "ETH 5分涨跌", BJ(11, 24, 21, 0)),
    pair("BTC-15M", "BTC 15分涨跌", BJ(11, 24, 23, 30), up=30, accounted=False),
]
QS = [P.quote_of(p) for p in ROWS]

# --- 每场 -------------------------------------------------------------------------------------------------------------------------
wins = P.window_lines(QS)
assert [w["start_ms"] for w in wins] == sorted(w["start_ms"] for w in wins) and len(wins) == 6, [w["window"] for w in wins]
mon = next(w for w in wins if w["start_ms"] == MON)
assert (mon["records"], mon["levels"], mon["levels_filled"], mon["up"], mon["down"]) == (2, 2, 2, 190.0, 30.0), mon
assert (mon["avg_up"], mon["avg_down"], mon["cost"], mon["both"], mon["pairs"], mon["heavy"], mon["excess"]) == (
    round((0.47 * 30 + 0.43 * 160) / 190, 4), 0.47, round(0.47 * 30 + 0.43 * 160 + 0.47 * 30, 4), True, 30.0, "up", 160.0), mon
assert (mon["first"], mon["result"], mon["pnl"], mon["ev"], mon["fill_lead_min"], mon["status"], mon["weekend"], mon["hour"]) == (
    "down", "down", round(0.06 * 30 - 0.43 * 160, 4), round(0.03 * 60 + 0.07 * 160, 4), 2.0, "已结算", False, 9), mon
assert abs(mon["roi"] - round(mon["pnl"] / mon["cost"] * 100, 2)) < 1e-9
sat = [w for w in wins if w["start_ms"] == SAT]
assert {w["card"] for w in sat} == {"BTC 15分涨跌", "ETH 5分涨跌"} and all(w["weekend"] for w in sat), "two cards' windows at one moment: two rows"
monday_early = next(w for w in wins if w["start_ms"] == BJ(11, 30, 7, 55))
assert (monday_early["weekend"], monday_early["first"], monday_early["pnl"]) == (True, "两边同时", round(0.06 * 30, 4)), "Monday before 08:00: the weekend's"
withdrawn = next(w for w in wins if w["start_ms"] == BJ(11, 24, 21, 0))
assert (withdrawn["status"], withdrawn["pnl"], withdrawn["ev"], withdrawn["cost"], withdrawn["first"]) == ("已撤", None, None, 0.0, ""), withdrawn
waiting = next(w for w in wins if w["start_ms"] == BJ(11, 24, 23, 30))
assert (waiting["status"], waiting["pnl"], waiting["roi"]) == ("待结算", None, None), waiting

# --- 复盘明细 -----------------------------------------------------------------------------------------------------------------------
tables = dict(P.detail_tables(QS))
assert list(tables) == ["按卡", "按开始小时", "按时段（每 4 小时）", "按星期几", "周末对工作日", "按每场成交额", "按档位", "按卡和开始小时", "按卡和时段",
                        "按卡和星期几", "按卡：周末对工作日", "按卡和每场成交额", "按卡和档位", "按天（含累计）"], list(tables)
line = lambda table, name: next(r for r in tables[table] if r["name"] == name)
assert [r["name"] for r in tables["按卡"]] == ["BTC 15分涨跌", "ETH 5分涨跌"], "the most bought first"
btc = line("按卡", "BTC 15分涨跌")
assert (btc["windows_filled"], btc["filled"], btc["settled_shares"], btc["pending_shares"]) == (3, 280.0, 250.0, 30.0), btc
assert abs(btc["pnl"] - (0.06 * 30 - 0.43 * 160 + 0.53 * 30)) < 1e-9 and abs(btc["settled_cost"] - (0.47 * 60 + 0.43 * 160 + 0.47 * 30)) < 1e-9
assert abs(btc["roi"] - round(btc["pnl"] / btc["settled_cost"] * 100, 2)) < 1e-9 and btc["one"]["windows"] == 2 and btc["one"]["won"] == 1 and btc["one_rate"] == 50.0
assert [r["name"] for r in tables["按开始小时"]] == ["03 时", "07 时", "09 时", "23 时"], "the hours that filled, in order (21 时 filled nothing)"
assert [r["name"] for r in tables["按时段（每 4 小时）"]] == ["00–04 时", "04–08 时", "08–12 时", "20–24 时"]
assert [r["name"] for r in tables["按星期几"]] == ["周一", "周二", "周六"], "Monday first"
assert line("按星期几", "周一")["windows_filled"] == 2, "Monday 09:15's and Monday 07:55's"
wk = {r["name"]: r for r in tables["周末对工作日"]}
assert list(wk) == ["周末", "工作日"] and wk["周末"]["windows_filled"] == 3 and wk["工作日"]["windows_filled"] == 2, wk
assert [r["name"] for r in tables["按卡：周末对工作日"]] == ["BTC 15分涨跌 · 周末", "BTC 15分涨跌 · 工作日", "ETH 5分涨跌 · 周末"]
assert [r["name"] for r in tables["按每场成交额"]] == ["不到 $20", "$20–50", "$50–100"], [r["name"] for r in tables["按每场成交额"]]  # (Monday's: $97)
assert line("按每场成交额", "$50–100")["windows_filled"] == 1 and line("按每场成交额", "不到 $20")["windows_filled"] == 3, "the 47¢ × 30 windows: $14.10"
assert [r["name"] for r in tables["按档位"]] == ["47¢×30", "43¢×160"], "the dearest first"
assert [r["name"] for r in tables["按卡和档位"]] == ["BTC 15分涨跌 · 47¢×30", "BTC 15分涨跌 · 43¢×160", "ETH 5分涨跌 · 47¢×30"]
assert [r["name"] for r in tables["按卡和开始小时"]][:2] == ["BTC 15分涨跌 · 03 时", "BTC 15分涨跌 · 09 时"]
days = tables["按天（含累计）"]
assert [r["name"] for r in days] == ["2026-11-23 周一", "2026-11-24 周二", "2026-11-28 周六", "2026-11-30 周一"], [r["name"] for r in days]
running = 0.0
for r in days:
    running += r["pnl"]
    assert abs(r["running"] - running) < 1e-9, r
assert abs(days[-1]["running"] - sum(q["pnl"] for q in QS if q["settled"])) < 1e-9 and days[1]["pnl"] == 0 and days[1]["pending_shares"] == 30.0
total_ev = sum(r["ev"] for r in tables["按卡"])
assert abs(total_ev - sum(r["ev"] for r in tables["按开始小时"])) < 1e-9 and abs(total_ev - sum(r["ev"] for r in tables["按星期几"])) < 1e-9, "every table adds up the same"
assert P.detail_tables([]) == [] and P.window_lines([]) == []
assert (P.detail_slot(0), P.detail_slot(7), P.detail_slot(23)) == ("00–04 时", "04–08 时", "20–24 时")
assert [P.detail_cost(c) for c in (0, 19.99, 20, 499.99, 500, 5000)] == ["不到 $20", "不到 $20", "$20–50", "$200–500", "$500 以上", "$500 以上"]
print("EXPORT_DETAIL_OK")
