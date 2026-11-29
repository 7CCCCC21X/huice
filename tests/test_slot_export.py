"""1.154.88 — /export 周末时段 (the owner, with three other traders' weekend_idle_combined.csv: "如何导出我的数据 对比下"): the round-the-clock
cards' windows by Saturday's and Sunday's Beijing half hours (preopen.slot_table) — the windows of the cards quoted that day by
their schedule, those filled, what the fills cost and made — beside the weekdays' of the same half hour, in that file's shape
(dow, slot_bj first), the cards together and then each card.

Run: python tests/test_slot_export.py
"""
import asyncio
import csv
import datetime as dt
import io
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


def pair(key, name, start, price=0.47, up=0.0, down=0.0, result="", level=0, placed=True):
    payout = {"up": 1.0, "down": 0.0, "split": 0.5}.get(result)
    pnl = (payout - price) * up + ((1 - payout) - price) * down if payout is not None else 0.0
    state = "final" if placed else "not_sent"
    return {"slug": f"{key.lower()}-{start // 1000}" + (f"#{level}" if level else ""), "key": key, "name": f"{name} x", "start_ms": start,
            "phase": "closed", "accounted": payout is not None or not (up or down), "result": result, "pnl": pnl if (up or down) else 0.0,
            "price": str(price), "shares": "30", "level": level, "attempt": 0, "created_ms": start - 3_600_000,
            "orders": {"up": {"state": state, "filled": float(up)}, "down": {"state": state, "filled": float(down)}}}


SAT, MON = (11, 28), (11, 23)
ROWS = [
    # BTC 5-minute, Saturday 11-28: 00:05 filled Up (won), 00:10 two levels filled Down (lost), 00:40 nothing filled
    pair("BTC-5M", "BTC 5分涨跌", BJ(*SAT, 0, 5), up=30, result="up"),
    pair("BTC-5M", "BTC 5分涨跌", BJ(*SAT, 0, 10), down=30, result="up"),
    pair("BTC-5M", "BTC 5分涨跌", BJ(*SAT, 0, 10), price=0.43, down=40, result="up", level=4),
    pair("BTC-5M", "BTC 5分涨跌", BJ(*SAT, 0, 40)),
    # BTC 15-minute, Saturday: one window filled at 00:15
    pair("BTC-15M", "BTC 15分涨跌", BJ(*SAT, 0, 15), down=30, result="down"),
    # BTC 5-minute on a Monday (a weekday) 00:20: filled, won
    pair("BTC-5M", "BTC 5分涨跌", BJ(*MON, 0, 20), down=30, result="down"),
    # a stock card's Saturday morning window (US Friday afternoon): not a round-the-clock card, left out
    pair("NVDA-15M", "英伟达 15分涨跌", BJ(*SAT, 1, 0), up=30, result="up"),
    # an order never sent: no quote at all
    pair("ETH-5M", "ETH 5分涨跌", BJ(*SAT, 0, 5), up=30, result="up", placed=False),
]
NOW = BJ(11, 29, 12, 0)
QS = [P.quote_of(p) for p in ROWS if any(o["state"] != "not_sent" for o in p["orders"].values())]

lines, days = P.slot_table(QS, "", "9999-12-31", NOW)
assert days == {"Sat": 1, "Sun": 0, "weekday": 1}, days
assert [x["card"] for x in lines][::96] == ["全部加密", "BTC 5分", "BTC 15分"], "the cards together, then each card, the most bought first"
assert len(lines) == 3 * 96 and [(x["dow"], x["slot"]) for x in lines[:3]] == [("Sat", "00:00"), ("Sat", "00:30"), ("Sat", "01:00")]
assert [(x["dow"], x["slot"]) for x in lines[94:97]] == [("Sun", "23:00"), ("Sun", "23:30"), ("Sat", "00:00")], "Saturday's 48, Sunday's 48"
at = {(x["card"], x["dow"], x["slot"]): x for x in lines}
btc5 = at[("BTC 5分", "Sat", "00:00")]["weekend"]
assert (btc5["avail"], btc5["part"]) == (6, 2), btc5  # six 5-minute windows in a half hour; 00:05 and 00:10 filled (00:10's two levels: one window)
assert abs(btc5["usd"] - (0.47 * 30 + 0.47 * 30 + 0.43 * 40)) < 1e-9 and abs(btc5["pnl"] - (0.53 * 30 - 0.47 * 30 - 0.43 * 40)) < 1e-9, btc5
btc15 = at[("BTC 15分", "Sat", "00:00")]["weekend"]
assert (btc15["avail"], btc15["part"]) == (2, 1) and abs(btc15["pnl"] - 0.53 * 30) < 1e-9, btc15
together = at[("全部加密", "Sat", "00:00")]["weekend"]
assert (together["avail"], together["part"]) == (8, 3), together
assert at[("BTC 5分", "Sat", "00:30")]["weekend"] == {"avail": 6, "part": 0, "usd": 0.0, "pnl": 0.0, "cost": 0.0}, "00:40 quoted, nothing filled"
assert sum(x["weekend"]["avail"] for x in lines if x["card"] == "BTC 5分") == 288 and sum(x["weekend"]["avail"] for x in lines if x["card"] == "BTC 15分") == 96
assert sum(x["weekend"]["avail"] for x in lines if x["card"] == "BTC 5分" and x["dow"] == "Sun") == 0, "no Sunday quoted"
wd = at[("BTC 5分", "Sat", "00:00")]["weekday"]
assert wd == at[("BTC 5分", "Sun", "00:00")]["weekday"] and (wd["avail"], wd["part"]) == (6, 1) and abs(wd["pnl"] - 0.53 * 30) < 1e-9, wd
assert ("英伟达 15分", "Sat", "01:00") not in at, "a stock card: not one of these"
# the days asked for, a moment yet to come, the archive's days
assert P.slot_table(QS, "2026-11-24", "2026-11-28", NOW)[1] == {"Sat": 1, "Sun": 0, "weekday": 0}
early, _ = P.slot_table(QS, "", "9999-12-31", BJ(*SAT, 0, 12))
e = {(x["card"], x["dow"], x["slot"]): x for x in early}
assert (e[("BTC 5分", "Sat", "00:00")]["weekend"]["avail"], e[("BTC 5分", "Sat", "00:00")]["weekend"]["part"]) == (3, 2), "only the windows started by then"
share = types.SimpleNamespace(lines={"cdate": {("BTC 5分涨跌", "2026-11-29"): {}, ("ETH 5分涨跌", "2026-11-29"): {}}})
arch, days2 = P.slot_table(QS, "", "9999-12-31", NOW, share)
assert days2["Sun"] == 1 and sum(x["weekend"]["avail"] for x in arch if x["card"] == "BTC 5分" and x["dow"] == "Sun") == 12 * 12 + 1, \
    "the archive's Sunday counted to now (00:00 to 12:00, the 12:00 window started: 145); ETH 5-minute unknown to the records: left out"
assert P.slot_lines(ROWS, "", "9999-12-31", NOW) == (lines, days), "slot_lines: the same over the records"


# --- /export 周末时段 ----------------------------------------------------------------------------------------------------------------------
class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


async def export() -> None:
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
    bot = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
    bot.rules_clear = lambda seconds: True
    bot.preopen_rows = lambda: ROWS
    req = lambda *args: m.Request("/export", list(args), 1, 0, 42)
    doc = await bot.cmd_export(req("周末时段"))
    assert doc.filename.startswith("preopen-slots-") and doc.caption.startswith("预挂周末每半小时（全部日期：周六 1 天、周日 0 天，工作日 1 天）"), doc.caption
    rows = list(csv.reader(io.StringIO(doc.data.decode("utf-8-sig"))))
    assert rows[0] == list(m.Bot.SLOT_COLUMNS) and rows[0][:2] == ["dow", "slot_bj"] and len(rows) == 1 + 3 * 96, len(rows)
    first = dict(zip(rows[0], rows[1]))
    assert (first["dow"], first["slot_bj"], first["卡片"], first["周末可挂场次"], first["周末有成交场次"], first["周末成交率（%）"]) == ("Sat", "00:00", "全部加密", "8", "3", "37.5"), first
    assert first["工作日可挂场次"] == "6" and first["工作日有成交场次"] == "1" and first["工作日成交率（%）"] == "16.7", first  # (Monday: BTC 5-minute alone quoted)
    assert float(first["周末盈亏率（%）"]) == round((0.53 * 30 - 0.47 * 30 - 0.43 * 40 + 0.53 * 30) / (0.47 * 30 * 3 + 0.43 * 40) * 100, 1), first
    quiet = dict(zip(rows[0], rows[2]))
    assert (quiet["周末可挂场次"], quiet["周末有成交场次"], quiet["周末成交率（%）"], quiet["周末盈亏率（%）"]) == ("8", "0", "0.0", ""), quiet
    sun = dict(zip(rows[0], rows[49]))
    assert (sun["dow"], sun["slot_bj"], sun["周末可挂场次"], sun["周末成交率（%）"]) == ("Sun", "00:00", "0", ""), sun
    assert (await bot.cmd_export(req("时段", "2026-11-28"))).caption.startswith("预挂周末每半小时（11-28 至 11-28：周六 1 天")
    bot.preopen_rows = lambda: []
    assert await bot.cmd_export(req("周末时段")) == "预挂没有加密卡（BTC、ETH、BNB）的记录"
    assert "/export 周末时段 [范围]" in bot.export_menu() and m.Bot.EXPORT_KINDS["周末时段"] == "slots"
    bot.store.close()


asyncio.run(export())
print("SLOT_EXPORT_OK")
