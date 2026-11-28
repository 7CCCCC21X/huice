"""1.154.82 — the third outside audit (11-28, two reports on 1.154.81), the findings that held besides 周末数据's
(test_audit_weekend.py):

- rules: a removed order's rest held in pending_usd through "closing" too, not the one read of "cancelling" (1.154.76's hold
  lasted a second); a record with more shares and no price stated: the new shares at the limit, not at the price stated for
  the earlier ones.

Run: python tests/test_audit_ext4.py
"""
import asyncio
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import live as L
import rules as R
import test_rules as TR  # (its taker, its fake Predict: a suite of its own, run only as __main__)


# --- rules: the stated price stands for the shares it was stated for ------------------------------------------------------------------------
def stale_price() -> None:
    t, api, clock, x = TR.taker("on")
    rec = {"mode": "on", "name": "x", "rule": "gold_shut", "side": "up", "orders": [{"state": "open", "shares": 100.0, "filled": 0.0, "limit": 0.58}]}
    o = rec["orders"][0]
    t.take_fills(rec, o, {"amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(10)), "averagePrice": "0.40", "status": "OPEN"})
    assert (o["filled"], o["avg"], o["avg_stated"]) == (10.0, 0.40, True), o
    t.take_fills(rec, o, {"amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(100)), "status": "FILLED"})  # no price
    assert o["filled"] == 100.0 and abs(o["avg"] - 0.562) < 1e-9 and o["avg_stated"] is False, o
    assert abs(R.cost(rec) - 56.20) < 1e-9, R.cost(rec)  # (1.154.81: 40.00 — the day's loss stop $16.20 late)
    t.take_fills(rec, o, {"amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(100)), "averagePrice": "0.55", "status": "FILLED"})
    assert o["avg"] == 0.55 and o["avg_stated"] is True, "a price stated for all of them: taken as it is"
    # never a price stated: the limit, as ever
    rec2 = {"mode": "on", "name": "y", "rule": "gold_shut", "side": "up", "orders": [{"state": "open", "shares": 100.0, "filled": 0.0, "limit": 0.58}]}
    o2 = rec2["orders"][0]
    t.take_fills(rec2, o2, {"amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(40)), "status": "OPEN"})
    t.take_fills(rec2, o2, {"amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(100)), "status": "FILLED"})
    assert o2.get("avg") is None and abs(R.cost(rec2) - 58.0) < 1e-9, o2
    x.owner.store.close()


# --- rules: a removed order's rest held until its last read -----------------------------------------------------------------------------
async def closing_held() -> None:
    t, api, clock, x = TR.taker("on", RULE_GOLD_SHARES="50", RULE_GOLD_SHUT_CENTS="58", **TR.IN)
    x.state.usd = 60.0
    x.owner.live.balance = (L.to_wei(60), 0, time.time() - 5)  # the chain's balance as last read, before the order
    slug = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
    api.markets["901"] = TR.gold_market(TR.GOLD_0600)
    api.listed.add(slug)
    api.books["901"] = {"bids": [], "asks": [[0.58, 50]]}
    api.fill[1] = 20.0
    api.price = 0.58
    await t.tick()
    clock.ms += R.FILL_READ_MS
    await t.tick()  # 20 filled; the rest withdrawn (cancelling)
    o = t.record(slug)["orders"][0]
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()  # 30 unfilled × 58¢ held + 20 bought since the balance's read
    clock.ms += R.FOLLOW_EVERY_MS
    await t.tick()
    assert o["state"] == "closing", o["state"]
    assert abs(t.pending_usd() - 29.0) < 1e-9, t.pending_usd()  # (1.154.81: 11.60 — the rest let go a second after the removal)
    clock.ms += 30_000
    await t.tick()
    assert abs(t.pending_usd() - 29.0) < 1e-9 and t.block(40.0, net=True), "half a minute on, still held: $40 more is not there"
    api.rows[o["hash"]]["amountFilled"] = str(L.to_wei(50))  # 30 more matched just before the removal, shown at the last read
    clock.ms = o["left_ms"] + R.LATE_FILL_MS
    await t.tick()
    assert o["state"] == "final" and o["filled"] == 50.0 and abs(t.pending_usd() - 29.0) < 1e-9, (o["state"], o["filled"], t.pending_usd())
    assert len(api.removed) == 1, "one removal, as before"
    x.owner.store.close()


stale_price()
asyncio.run(closing_held())
assert R.PENDING_STATES >= {"placing", "open", "unknown", "cancelling", "closing"}


# --- the review page: a line's records under a version chosen; the rules taker's table is the last 90 days ------------------------------
import datetime as dt  # noqa: E402
import json  # noqa: E402
import main as m  # noqa: E402

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW, TOKEN = BJ(11, 28, 12), "t" * 20


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def trade(opened, payout, price=0.47):
    slug = f"t{opened}"
    return slug, {"market": slug, "slug": slug, "item": "BTC 日涨跌", "kind": "updown", "key": "BTC-DAY", "side": "up", "label": "吃涨", "maker": False,
                  "fair": 0.55, "signal": 0.15, "opened": opened, "settle": {}, "price": price, "shares": 100, "status": "settled",
                  "filled": opened, "fill_fair": 0.55, "edge": 0.15, "payout": payout, "settled": opened + 3_600_000, "note": ""}


cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_MARKETS": "all"})
bot = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
for opened, payout in ((BJ(11, 20, 10), 1.0), (BJ(11, 26, 9, 40), 1.0), (BJ(11, 27, 10), 0.0)):
    slug, t = trade(opened, payout)
    bot.store.put(f"sim:{slug}|up|吃", t)
bot.preopen_cards = lambda first, last, since_ms=0, week="": []
bot.preopen_levels = lambda first, last, since_ms=0, week="": None
web = m.WebServer(bot, 0, TOKEN)
since = BJ(11, 26, 23, 30)  # a version's first run
ask = lambda q: json.loads(web.route("GET", f"/p/{TOKEN}/journal.json", q)[2])
line = ask(f"cards=1&since={since}")
(card,) = [r for r in line["rows"] if not r.get("preopen")]
assert card["records"] == 1 and abs(card["pnl"] + 47.0) < 1e-9, card
rows = ask(f"rows=1&lean=1&since={since}&card={card['name'].split(' · ')[0]}")
assert len(rows["trades"]) == 1 and abs(rows["total"]["pnl"] + 47.0) < 1e-9, (len(rows["trades"]), rows["total"]["pnl"])  # (1.154.81: all 3, +$59)
assert rows["from"] == "2026-11-26" and rows["to"] == "2026-11-28"
every = ask(f"rows=1&lean=1&card={card['name'].split(' · ')[0]}")
assert len(every["trades"]) == 3, "no days, no version: every record of the card, as before"
week7 = ask(f"rows=1&lean=1&range=7d&card={card['name'].split(' · ')[0]}")
assert len(week7["trades"]) == 2 and not any(k.startswith("journal.json?rows") and "since=" in k and str(since) not in k for k in web.cache)
# a weekend's Monday hours with its Sunday in 按市场 too (main.at_span, preopen.in_span): the 7 days from Monday 11-23 leave the 11-21
# weekend's Monday 03:00 out of 仅周末 — the line and its records alike
assert m.at_span(BJ(11, 23, 3), dt.date(2026, 11, 23), dt.date(2026, 11, 29), "weekend") is False
assert m.at_span(BJ(11, 23, 3), dt.date(2026, 11, 23), dt.date(2026, 11, 29), "") is True
assert m.at_span(BJ(11, 23, 3), dt.date(2026, 11, 16), dt.date(2026, 11, 22), "weekend") is True
page = m.JOURNAL_PAGE
assert f"<h3>规则吃单 · 近 {R.KEEP_DAYS} 天</h3>" in page and f"近 {R.KEEP_DAYS} 天内的场次" in page, "the table's span said, as rules.KEEP_DAYS keeps it"
bot.store.close()
print("AUDIT_EXT4_OK")
