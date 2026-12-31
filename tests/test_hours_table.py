"""1.154.86 — 预挂按开始小时 (the owner: "复盘可以看主要盈利都在哪个时间段不" — "要，加上按小时的盈亏表"): under 按市场, on its
days, every card's windows grouped by the Beijing hour they start (preopen.hours_between: week_line's figures — what filled, the
settled P&L against a coin toss, its deviation, the hedged windows and the one-sided ones); journal.json?cards=1 carries it
(preopen_hours), today's comes with the analysis (preopen_hours_today); the page shows it under 预挂按价格档位, with the hours that
made and lost the most.

Run: python tests/test_hours_table.py
"""
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW, TOKEN = BJ(11, 27, 20), "t" * 20


def pair(key, name, start, price=0.47, shares=30, up=0.0, down=0.0, result="", level=0):
    payout = {"up": 1.0, "down": 0.0, "split": 0.5}.get(result)
    pnl = (payout - price) * up + ((1 - payout) - price) * down if payout is not None else 0.0
    orders = {side: {"state": "final", "filled": float(f)} for side, f in (("up", up), ("down", down))}
    return {"slug": f"{key.lower()}-{start // 1000}" + (f"#{level}" if level else ""), "key": key, "name": f"{name} x", "start_ms": start,
            "phase": "closed", "accounted": True, "result": result, "pnl": pnl if (up or down) and payout is not None else 0.0,
            "price": str(price), "shares": str(shares), "level": level, "attempt": 0, "created_ms": start - 3_600_000, "orders": orders}


ROWS = [
    pair("BTC-15M", "BTC 15分涨跌", BJ(11, 25, 9, 15), up=30, result="up"),                  # 09 时 +15.90
    pair("ETH-15M", "ETH 15分涨跌", BJ(11, 26, 9, 45), down=30, result="up"),                # 09 时 −14.10 (another day, same hour)
    pair("BTC-15M", "BTC 15分涨跌", BJ(11, 26, 14, 0), up=30, down=30, result="down"),       # 14 时 both: +1.80
    pair("BTC-5M", "BTC 5分涨跌", BJ(11, 26, 14, 5), price=0.43, up=50, result="up"),        # 14 时 +28.50
    pair("NVDA-15M", "英伟达 15分涨跌", BJ(11, 26, 23, 0), up=30, result="down"),            # 23 时 −14.10 (a stock card)
    pair("BTC-15M", "BTC 15分涨跌", BJ(11, 26, 3, 0)),                                       # 03 时: nothing filled
    pair("BTC-15M", "BTC 15分涨跌", BJ(11, 20, 9, 0), up=30, result="up"),                   # 09 时, a day before the range
]

hours = P.hours_between(ROWS, "2026-11-24", "2026-11-27")
by = {r["name"]: r for r in hours}
assert [r["name"] for r in hours] == ["03 时", "09 时", "14 时", "23 时"], [r["name"] for r in hours]
assert [r["hour"] for r in hours] == [3, 9, 14, 23]
assert abs(by["09 时"]["pnl"] - (0.53 * 30 - 0.47 * 30)) < 1e-9 and by["09 时"]["windows_filled"] == 2, by["09 时"]  # two days' 09 时 together
assert abs(by["14 时"]["pnl"] - (0.06 * 30 + 0.57 * 50)) < 1e-9 and by["14 时"]["both"]["windows"] == 1 and by["14 时"]["one"]["windows"] == 1, by["14 时"]
assert abs(by["14 时"]["ev"] - (0.03 * 60 + 0.07 * 50)) < 1e-9, by["14 时"]["ev"]  # a coin toss bought at the price: 3¢ a share at 47¢, 7¢ at 43¢
assert by["09 时"]["one"] == {"windows": 2, "won": 1, "pnl": round(0.53 * 30 - 0.47 * 30, 4)}, by["09 时"]["one"]
assert by["03 时"]["windows_filled"] == 0 and by["03 时"]["settled_shares"] == 0
assert abs(by["23 时"]["pnl"] + 0.47 * 30) < 1e-9
# the card scope, a week, a version's first run: as cards_between takes them
assert [r["name"] for r in P.hours_between(ROWS, "2026-11-24", "2026-11-27", scope="crypto")] == ["03 时", "09 时", "14 时"], "仅加密: the stock card out"
assert [r["name"] for r in P.hours_between(ROWS, "2026-11-24", "2026-11-27", since_ms=BJ(11, 26, 12))] == ["14 时", "23 时"]
assert P.hours_between(ROWS, "2026-11-24", "2026-11-27", week="weekend") == [], "the 25th to the 27th: weekdays"
assert P.hours_between([], "2026-11-24", "2026-11-27") == []


# --- journal.json?cards=1 carries it; the page shows it ----------------------------------------------------------------------------------------
class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_MARKETS": "all"})
bot = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
assert bot.preopen_hours("2026-11-24", "2026-11-27") is None, "no pre-open mode here: the block is not shown"
asked = []
bot.preopen_cards = lambda first, last, since_ms=0, week="": []
bot.preopen_levels = lambda first, last, since_ms=0, week="": None
bot.preopen_hours = lambda first, last, since_ms=0, week="": asked.append((first, last, since_ms, week)) or P.hours_between(ROWS, first, last, since_ms, week)
web = m.WebServer(bot, 0, TOKEN)
got = json.loads(web.route("GET", f"/p/{TOKEN}/journal.json", "cards=1&range=7d")[2])
assert [r["name"] for r in got["preopen_hours"]] == ["03 时", "09 时", "14 时", "23 时"], got.get("preopen_hours")
assert asked[-1] == ("2026-11-21", "2026-11-27", 0, ""), asked
got = json.loads(web.route("GET", f"/p/{TOKEN}/journal.json", "cards=1&range=7d&kind=updown")[2])
assert got["preopen_hours"] is None, "the filter bar on: the model trader's records alone, the mode's block not shown"
page = m.JOURNAL_PAGE
for want in ('id="phbox"', 'id="p-hours"', "function hoursView(", "label=\"今天\",bad=\"\",pl=a.preopen_levels_today,ph=a.preopen_hours_today;",
             "pl=j.preopen_levels;ph=j.preopen_hours}", "levelsView(pl,label);hoursView(ph,label)}", "赚得最多：", "亏得最多：", "预挂按开始小时"):
    assert want in page, want
assert page.index('id="plbox"') < page.index('id="phbox"'), "under 预挂按价格档位"
node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")
if node:
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp, "page.js")
        js.write_text("\n;\n".join(re.findall(r"<script>(.*?)</script>", page, re.S)), encoding="utf-8")
        assert subprocess.run([node, "--check", str(js)], capture_output=True).returncode == 0, "the review page's script does not parse"
bot.store.close()
print("HOURS_TABLE_OK")
