"""1.154.82 — an outside audit (11-28) of 1.154.80's 周末数据; three of its findings held:

- a span of weekends begins on a Monday, and its first hours — the weekend before's — were taken in: a fifth weekend's line in
  逐个周末 and its P&L in the weekend's (preopen.in_span: a weekend's Monday hours go with its Sunday). The latest weekend alone
  ended on the Monday after, that Monday's hours past 08:00 among the weekdays it is weighed against: it ends on its Sunday.
  The model trader's weekend beside it takes its records the same way.
- 有成交 / 场次（成交率） counted the records with a fill over the windows: three levels of one window filled, 300%
  (review_summary's windows_filled: the windows with one).
- A Monday-morning window filled on one level (the weekend's line) and archived its other levels on Monday (the weekdays'
  date): one window, counted on both lines.

Run: python tests/test_audit_weekend.py
"""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(11, 25, 10)  # a Wednesday: the latest weekend 11-21, the 4 weekends back from it begin Monday 10-26


def pair(key, name, start, price=0.47, shares=30, up=0.0, down=0.0, result="", level=0):
    payout = {"up": 1.0, "down": 0.0, "split": 0.5}.get(result)
    pnl = (payout - price) * up + ((1 - payout) - price) * down if payout is not None else 0.0
    orders = {side: {"state": "final", "filled": float(f)} for side, f in (("up", up), ("down", down))}
    return {"slug": f"{key.lower()}-{start // 1000}" + (f"#{level}" if level else ""), "key": key, "name": f"{name} x", "start_ms": start,
            "phase": "closed", "accounted": True, "result": result, "pnl": pnl if (up or down) and payout is not None else 0.0,
            "price": str(price), "shares": str(shares), "level": level, "attempt": 0, "created_ms": start - 3_600_000, "orders": orders}


OLD_TAIL, SAT, MON0330, MON0900, WED = BJ(10, 26, 3), BJ(11, 21, 10), BJ(11, 23, 3, 30), BJ(11, 23, 9), BJ(11, 25, 9)
ROWS = [
    pair("BTC-5M", "BTC 5分涨跌", OLD_TAIL, up=30, result="down"),                          # −14.10: the weekend of 10-24's Monday hours
    pair("BTC-5M", "BTC 5分涨跌", SAT, up=30, result="up"),                                 # +15.90
    pair("BTC-5M", "BTC 5分涨跌", SAT, price=0.45, up=30, result="up", level=1),            # +16.50 — the same window's second level
    pair("BTC-5M", "BTC 5分涨跌", SAT, price=0.43, up=30, result="up", level=2),            # +17.10 — ...and its third
    pair("ETH-15M", "ETH 15分涨跌", MON0330, up=30, down=30, result="down"),               # +1.80: the weekend of 11-21's Monday hours
    pair("BTC-5M", "BTC 5分涨跌", MON0900, down=30, result="down"),                         # +15.90: the weekday after it
    pair("BTC-5M", "BTC 5分涨跌", WED, down=30, result="up"),                               # −14.10: a weekday
]
WEEKEND_PNL = 0.53 * 30 + 0.55 * 30 + 0.57 * 30 + 0.06 * 30

# --- in_span: a weekend's Monday hours go with its Sunday -------------------------------------------------------------------------------
assert not P.in_span(OLD_TAIL, "2026-10-26", "2026-10-26", "2026-11-25", "weekend"), "days beginning on that Monday: the weekend before's hours"
assert P.in_span(OLD_TAIL, "2026-10-26", "2026-10-26", "2026-11-25", ""), "no week: by the date, as ever (按市场's days)"
assert P.in_span(MON0330, "2026-11-23", "2026-11-16", "2026-11-22", "weekend"), "days ending on its Sunday take them in"
assert P.in_span(MON0330, "2026-11-23", "2026-11-22", "2026-11-22", "weekend") and not P.in_span(MON0330, "2026-11-23", "2026-11-23", "2026-11-29", "weekend")
assert not P.in_span(MON0330, "2026-11-23", "2026-11-16", "2026-11-25", "weekday"), "a weekend's hours are no weekday's"
assert not P.in_span(MON0900, "2026-11-23", "2026-11-16", "2026-11-22", "weekday") and P.in_span(MON0900, "2026-11-23", "2026-11-16", "2026-11-23", "weekday")
assert P.in_span(SAT, "2026-11-21", "2026-11-21", "2026-11-21", "weekend") and not P.in_span(SAT, "2026-11-21", "2026-11-22", "2026-11-29", "weekend")

# --- the 4 weekends back: the weekend of 10-24's Monday hours left out -------------------------------------------------------------------
d0, d1, since, _ = m.weekend_span("4w", "", "", "", NOW)
assert (d0, d1, since) == (dt.date(2026, 10, 26), dt.date(2026, 11, 25), 0), (d0, d1)
wr = P.weekend_review(ROWS, d0.isoformat(), d1.isoformat())
weekend, weekdays = wr["compare"]
assert [w["sat"] for w in wr["weekends"]] == ["2026-11-21"], [w["sat"] for w in wr["weekends"]]  # (1.154.80: a 10-24 line of its Monday hours alone)
assert abs(weekend["pnl"] - WEEKEND_PNL) < 1e-9, weekend["pnl"]  # (1.154.80: −14.10 more)
assert abs(weekdays["pnl"] - (0.53 * 30 - 0.47 * 30)) < 1e-9 and weekdays["records"] == 2, weekdays
assert all(q["start_ms"] != OLD_TAIL for q in wr["recent"]) and [h["name"] for h in wr["hours"]] == ["周六 10 时", "周一 03 时"]
assert sum(c["records"] for c in wr["cards"]) == 4 and sum(x["records"] for x in wr["levels"]["levels"]) == 4, "by card and by level alike"
assert sum(c["records"] for c in P.cards_between(ROWS, "2026-10-26", "2026-11-25", week="weekend")) == 4
assert sum(c["records"] for c in P.cards_between(ROWS, "2026-10-26", "2026-11-25")) == 7, "every day: by the date, the Monday hours in"

# --- 有成交 / 场次: windows with a fill, not records ---------------------------------------------------------------------------------------
assert (weekend["records"], weekend["windows"], weekend["filled_windows"], weekend["windows_filled"]) == (4, 2, 4, 2), weekend
(w1,) = wr["weekends"]
assert (w1["windows"], w1["windows_filled"]) == (2, 2) and w1["cards"][0]["windows_filled"] == 1 and w1["cards"][0]["filled_windows"] == 3, w1["cards"]
assert all(s["windows_filled"] <= s["windows"] for s in w1["slots"] + w1["cards"]) and P.review_summary("x", [])["windows_filled"] == 0
page = m.JOURNAL_PAGE
assert "fw=r.windows_filled??r.filled_windows??0" in page and 'pc(fw,r.windows||0)' in page and "pc(r.filled_windows" not in page
assert 'p("有成交",(t.windows_filled??t.filled_windows)+" 场 · "' in page

# --- the latest weekend alone: weighed against the weekdays before it ------------------------------------------------------------------
d0, d1, _, label = m.weekend_span("last", "", "", "", NOW)
assert (d0, d1) == (dt.date(2026, 11, 16), dt.date(2026, 11, 22)) and label.startswith("上个周末（11-21，对照它前面的工作日"), (d0, d1, label)
assert m.weekend_span("last", "", "", "", BJ(11, 23, 7))[:2] == (dt.date(2026, 11, 16), dt.date(2026, 11, 22)), "Monday 07:00: this weekend, to its Sunday"
assert m.weekend_span("last", "", "", "", BJ(11, 21, 12))[:2] == (dt.date(2026, 11, 16), dt.date(2026, 11, 21)), "Saturday: to today"
wl = P.weekend_review(ROWS, "2026-11-16", "2026-11-22")
assert wl["compare"][0]["records"] == 4 and abs(wl["compare"][0]["pnl"] - WEEKEND_PNL) < 1e-9, "its Monday hours in"
assert wl["compare"][1]["records"] == 0, "the Monday after, past 08:00, is no weekday before it (1.154.80 took it in)"

# --- the archive: a Monday-morning window counted on one line --------------------------------------------------------------------------
eth = next(p for p in ROWS if p["start_ms"] == MON0330)
old = P.ArchiveShare()
line = P.ArchiveLine()
line.records, line.windows = 6, 1  # MON0330's six other levels, nothing filled, archived on Monday: the weekdays' date
old.lines["cdate"][("ETH 15分涨跌", "2026-11-23")] = line
old.known = {P.quote_of(p)["window"]: () for p in ROWS}
old.known[P.quote_of(eth)["window"]] = (line,)
wa = P.weekend_review(ROWS, "2026-11-16", "2026-11-25", old)
we, wd = wa["compare"]
assert (we["windows"], we["records"]) == (2, 4), we
assert (wd["windows"], wd["records"]) == (2, 2 + 6), wd  # (1.154.80: 3 windows — MON0330's again; its records go by their date, as said)

# --- the model trader's weekend beside it: its records the same way ----------------------------------------------------------------------
class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def trade(opened, payout, price=0.40):
    slug = f"t{opened}"
    return slug, {"market": slug, "slug": slug, "item": "BTC 日涨跌", "kind": "updown", "key": "BTC-DAY", "side": "up", "label": "吃涨", "maker": False,
                  "fair": 0.55, "signal": 0.15, "opened": opened, "settle": {}, "price": price, "shares": 100, "status": "settled",
                  "filled": opened, "fill_fair": 0.55, "edge": 0.15, "payout": payout, "settled": opened + 3_600_000, "note": ""}


cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_MARKETS": "all"})
bot = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
for opened, payout in ((OLD_TAIL + 60_000, 0.0), (SAT + 60_000, 1.0), (MON0330 + 60_000, 0.0), (MON0900 + 60_000, 1.0)):
    slug, t = trade(opened, payout)
    bot.store.put(f"sim:{slug}|up|吃", t)
bot.preopen_weekend = lambda first, last, since_ms=0, scope="crypto": P.weekend_review(ROWS, first, last, None, since_ms, scope)
j = bot.journal_weekend("4w")
sw, swd = j["sim"]["compare"]
assert (sw["records"], swd["records"]) == (2, 1) and [w["sat"] for w in j["sim"]["weekends"]] == ["2026-11-21"], (sw, swd, j["sim"]["weekends"])
assert abs(sw["pnl"] - (60.0 - 40.0)) < 1e-9, sw["pnl"]  # (1.154.80: the 10-24 Monday's −40 in, and a line of it)
jl = bot.journal_weekend("last")
assert (jl["sim"]["compare"][0]["records"], jl["sim"]["compare"][1]["records"]) == (2, 0) and jl["to"] == "2026-11-22", jl["sim"]["compare"]
assert [w["sat"] for w in jl["preopen"]["weekends"]] == ["2026-11-21"] and jl["preopen"]["compare"][1]["records"] == 0

print("AUDIT_WEEKEND_OK")
