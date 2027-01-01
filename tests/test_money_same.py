"""1.155.62 — the control page's real money and the review page's are one set of figures.

The owner, 01-02: "为什么控制台跟复盘页显示的盈亏不一样", and then "改成一致". Two things differed:

  * the control page's bar said 已结算 of the model trader's real orders alone, beside a 今日 of all three strategies; the review page's
    累计 · 真实 is all three. The bar's is now all three (LiveBot.control_money), its parts named in a line of their own;
  * the pre-open mode's day: the control page's 今日 counts a record on the day it was accounted (the day's stop's own day), the review
    page's 今天 counted it on the day its window began — a window of 23:55 settled after midnight was today's on the one and yesterday's on
    the other, and a change learned of an older record today was nowhere in the other's today. The tiles now count by the day accounted
    (preopen.money_lines, Ledger.money; core.Bot.real_more).

What is checked here: the sums themselves against the review's own total and the day's stop's own figure; that the ledger keeps them as
its records are saved, deleted, renamed, archived and read back (never by a walk of every record: 0.29 s of the event loop with 70,000 of
them, and the control page asks every five seconds); the two pages of one bot, the mode off (its file) and running; and the pages
themselves in Chromium when Playwright is there.
Offline. Run: python tests/test_money_same.py
"""
import asyncio
import copy
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402
import rules as R  # noqa: E402
import test_level_pick as lp  # noqa: E402
from test_page_shows import candles, until  # noqa: E402
from test_review_page import KEY, TOKEN, Phone  # noqa: E402

make_bot = lp.TRADING["make_bot"]


def at(month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(dt.datetime(2027, month, day, hour, minute, tzinfo=m.BEIJING).timestamp() * 1000)


NOW = at(3, 10, 12)
AT = time.monotonic()
TODAY, YEST = "2027-03-10", "2027-03-09"
WEEK = [(dt.date(2027, 3, 10) - dt.timedelta(days=k)).isoformat() for k in range(7)]  # 03-10 back to 03-04
COUNTS = ("settled", "wins", "losses", "ties")


def rec(start: int, up: float, down: float, result: str, price: float = 0.47, tag: str = "", day: str = "", **more) -> dict:
    """A pre-open record of BTC 5 分钟's window at ``start`` (test_level_pick's), accounted on ``day`` — its window's own unless said."""
    r = lp.rec("BTC-5M", start, up, down, result, price, 30.0)
    r = {**r, "slug": r["slug"] + tag, **more}
    if r.get("accounted"):
        r["accounted_day"] = day or m.beijing_day(start / 1000)
    return r


A = rec(at(3, 10, 9), 30, 0, "up")                                  # today: Up 30 at 47¢ won, +15.90
B = rec(at(3, 10, 9, 5), 30, 0, "down")                             # today: lost, −14.10
C = rec(at(3, 9, 23, 55), 0, 30, "down", day=TODAY)                 # yesterday's 23:55 window, settled after midnight: +15.90 — today's money
D = rec(at(3, 9, 10), 30, 10, "up", late=[{"day": TODAY, "pnl": -4.7}])  # yesterday's +15.90; 10 more of the loser read today: −4.70 today, 11.20 in all
E = rec(at(3, 10, 9, 10), 30, 30, "split", 0.50)                    # today: both sides at 50¢, a 50/50 result: nothing made — even
F = rec(at(3, 4, 9), 30, 0, "up")                                   # six days back, the week's first day: +15.90
G = rec(at(3, 3, 9), 30, 0, "down")                                 # seven days back, out of the week: −14.10
H = rec(at(3, 10, 9, 15), 0, 0, "")                                 # withdrawn with nothing filled: accounted, no money
I = {**rec(at(3, 10, 11, 50), 30, 0, ""), "accounted": False, "phase": "closing"}  # filled, its result not in: a position, no money yet
J = {**rec(at(3, 10, 15), 0, 0, ""), "accounted": False, "phase": "active", "cancel_ms": at(3, 10, 15) - 3000, "expires": at(3, 10, 15) // 1000 - 1,  # resting, three hours ahead
     "orders": {side: {"id": side + "-j", "hash": "0x" + side, "state": "open", "filled": 0.0, "index_set": 1 + (side == "up")} for side in ("up", "down")}}
ROWS = [A, B, C, D, E, F, G, H, I, J]
OLD = {k: v for k, v in rec(at(3, 10, 8), 30, 0, "up", tag="-old").items() if k != "accounted_day"}  # settled before its day was kept: +15.90, of no day
SETTLED = [A, B, C, D, E, F, G]


def near(a: float, b: float, by: float = 1e-9) -> bool:
    return abs(a - b) <= by


# --- the sums ---------------------------------------------------------------------------------------------------------------------------
def the_sums() -> None:
    got = P.money_lines(ROWS, WEEK)
    total = P.review(ROWS, NOW)["total"]
    # every settled record once: the review's own 全部
    assert got["total"]["settled"] == total["settled"] == 7 and near(got["total"]["pnl"], total["pnl"]) and round(got["total"]["pnl"], 4) == 30.7, (got["total"], total)
    assert set(got["days"]) == set(WEEK)
    for day in WEEK:  # each day's P&L the day's stop's own figure, to the last digit
        assert got["days"][day]["pnl"] == P.file_day_pnl(ROWS, day), day
    today, yest = got["days"][TODAY], got["days"][YEST]
    # today: A won, B lost, the 23:55 window won, E even; and the 4.70 learned of yesterday's record
    assert {k: today[k] for k in COUNTS} == {"settled": 4, "wins": 2, "losses": 1, "ties": 1} and round(today["pnl"], 4) == 13.0, today
    assert near(today["rebate"], sum(P.pair_rebate(r) for r in (A, B, C, E)), 1e-12) and today["rebate"] > 0, today
    # yesterday: D by what it gave that day (+15.90: a win), not by what it stands at now
    assert {k: yest[k] for k in COUNTS} == {"settled": 1, "wins": 1, "losses": 0, "ties": 0} and round(yest["pnl"], 4) == 15.9, yest
    assert {k: got["days"]["2027-03-04"][k] for k in COUNTS} == {"settled": 1, "wins": 1, "losses": 0, "ties": 0} and "2027-03-03" not in got["days"]
    assert got["days"]["2027-03-07"] == {"settled": 0, "wins": 0, "losses": 0, "ties": 0, "pnl": 0.0, "rebate": 0.0}
    # ...where the review's own days are the windows': the 23:55 window and the late change are yesterday's there — the two pages' 今天 apart
    daily = P.review(ROWS, NOW)["daily"]["days"]
    assert round(daily[TODAY]["pnl"], 4) == 1.8 and round(daily[YEST]["pnl"], 4) == 27.1, (daily[TODAY], daily[YEST])
    # the days together are every record's P&L once
    days = sorted({r["accounted_day"] for r in ROWS if r.get("accounted")})
    every = P.money_lines(ROWS, days)
    assert round(sum(v["pnl"] for v in every["days"].values()), 4) == 30.7 and sum(v["settled"] for v in every["days"].values()) == 7, every
    # no day asked for: the total alone; no record: nothing
    assert P.money_lines(ROWS) == {"total": got["total"], "days": {}} and P.money_lines([], [TODAY])["total"] == {"settled": 0, "pnl": 0.0}
    # which records are settled: the review's own rule (quote_made) — accounted, a fill on either side
    for r in ROWS:
        assert (P.settled_pnl(r) is not None) == bool(P.quote_made(r)["settled"]) == (r in SETTLED), r["slug"]
    assert P.settled_pnl(D) == 11.2 and P.settled_pnl(E) == 0.0 and P.settled_pnl(H) is None and P.settled_pnl(I) is None
    assert P.settled_pnl({"accounted": True, "orders": {"up": {"filled": "x"}}}) is None and P.settled_pnl({"accounted": True}) is None
    # a day's two late changes of one record are one term, as the day's stop adds them (file_day_pnl)
    two = rec(at(3, 8, 9), 30, 0, "up", late=[{"day": TODAY, "pnl": 0.1}, {"day": TODAY, "pnl": 0.2}, {"day": YEST, "pnl": -1.0}], pnl=15.2)
    rows = [*ROWS, two]
    for day in WEEK:
        assert P.money_lines(rows, WEEK)["days"][day]["pnl"] == P.file_day_pnl(rows, day), day
    # a day's line counts a record by what it gave THAT day: won +15.90 on 03-08, 20 taken from it today (more of the loser read) — a win
    # of 03-08's still, though it stands at −4.10 now; today's money is 20 less
    flipped = rec(at(3, 8, 9), 30, 0, "up", tag="-k", late=[{"day": TODAY, "pnl": -20.0}], pnl=-4.1)
    got = P.money_lines([*ROWS, flipped], WEEK)
    assert {k: got["days"]["2027-03-08"][k] for k in COUNTS} == {"settled": 1, "wins": 1, "losses": 0, "ties": 0}, got["days"]["2027-03-08"]
    assert round(got["days"]["2027-03-08"]["pnl"], 4) == 15.9 and round(got["days"][TODAY]["pnl"], 4) == -7.0 and round(got["total"]["pnl"], 4) == 26.6, got
    assert got["days"][TODAY]["settled"] == 4, "the record is its own day's, not today's"
    print("sums ok")


# --- the ledger keeps them ------------------------------------------------------------------------------------------------------------------
def the_ledger() -> None:
    made: list = []
    real_line = P.day_line

    def counted(rows):
        rows = list(rows)
        made.append(len(rows))
        return real_line(rows)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(pathlib.Path(tmp) / "a.sqlite3")
        ledger = P.Ledger(path)

        def same(why: str) -> dict:
            want = P.money_lines(list(ledger.rows.values()), WEEK)
            got = ledger.money(WEEK)
            assert got["total"]["settled"] == want["total"]["settled"] and near(got["total"]["pnl"], want["total"]["pnl"]), (why, got["total"], want["total"])
            for day in WEEK:
                g, w = got["days"][day], want["days"][day]
                assert g["pnl"] == ledger.day_pnl(day) and near(g["pnl"], w["pnl"]), (why, day, g, w)
                assert all(g[k] == w[k] for k in COUNTS) and near(g["rebate"], w["rebate"], 1e-12), (why, day, g, w)
            assert ledger.money() == {"total": got["total"], "days": {}}, why
            return got
        assert same("empty")["total"] == {"settled": 0, "pnl": 0.0}
        for n, r in enumerate(ROWS):
            ledger.save(copy.deepcopy(r))
            same(f"saved {n}")
        assert round(same("all")["total"]["pnl"], 4) == 30.7 and ledger.money()["total"]["settled"] == 7
        # a day's line is worked out when a record of the day was saved, and not otherwise (the review page asks at every build)
        P.day_line = counted
        try:
            made.clear()
            ledger.money(WEEK)
            ledger.money(WEEK)
            assert made == [], made  # (same() made them)
            ledger.save(ledger.rows[A["slug"]])
            ledger.money(WEEK)
            ledger.money(WEEK)
            assert made == [4], made  # today's four, once; the other six days' lines stand
            ledger.save(ledger.rows[D["slug"]])
            ledger.money(WEEK)
            assert made == [4, 1], made  # (yesterday's)
            ledger.money()
            assert made == [4, 1], "the total alone makes no line"
        finally:
            P.day_line = real_line
        # the result of the waiting one comes in: settled from then, on the day it is accounted
        row = ledger.rows[I["slug"]]
        row.update(accounted=True, accounted_day=TODAY, phase="closed", result="up", pnl=15.9)
        ledger.save(row)
        got = same("accounted")
        assert got["total"]["settled"] == 8 and round(got["total"]["pnl"], 4) == 46.6 and got["days"][TODAY]["settled"] == 5 and got["days"][TODAY]["wins"] == 3, got
        # more of a settled record read the next day (Controller.late_fill): on the day learned, and the record's own day as it was
        row = ledger.rows[F["slug"]]
        row["orders"]["down"]["filled"] = 10.0
        row.update(pnl=11.2, late=[{"day": TODAY, "pnl": -4.7}])
        ledger.save(row)
        got = same("late")
        assert round(got["total"]["pnl"], 4) == 41.9 and round(got["days"]["2027-03-04"]["pnl"], 4) == 15.9 and got["days"]["2027-03-04"]["wins"] == 1, got
        assert round(got["days"][TODAY]["pnl"], 4) == round(13.0 + 15.9 - 4.7, 4), got["days"][TODAY]
        # a fill taken back to nothing: not settled any more (accounted, no fill)
        row = ledger.rows[B["slug"]]
        row["orders"]["up"]["filled"] = 0.0
        row["pnl"] = 0.0
        ledger.save(row)
        got = same("no fill")
        assert got["total"]["settled"] == 7 and got["days"][TODAY]["losses"] == 0, got
        # renamed (a superseded attempt), deleted
        ledger.rename(A["slug"], A["slug"] + "@1")
        assert same("renamed")["total"]["settled"] == 7
        ledger.delete(C["slug"])
        got = same("deleted")
        assert got["total"]["settled"] == 6 and got["days"][TODAY]["settled"] == 3, got
        # the archive takes what filled nothing: none of the settled
        before = ledger.money(WEEK)
        assert ledger.archive_old(NOW + 5 * 86_400_000) >= 1 and same("archived") == before
        # read back from the file: as it was
        ledger.close()
        ledger = P.Ledger(path)
        assert same("read back") == before
        # records put in by hand (a test's): every index made again
        ledger.rows["by-hand"] = {**copy.deepcopy(G), "slug": "by-hand", "accounted_day": TODAY}
        got = same("by hand")
        assert got["total"]["settled"] == 7 and got["days"][TODAY]["losses"] == 1
        # ...and records taken out by hand: nothing of them left in the sums (the settled are made anew with every other index)
        for slug in ("by-hand", A["slug"] + "@1"):
            del ledger.rows[slug]
        got = same("taken out by hand")
        assert got["total"]["settled"] == 5 and got["days"][TODAY]["settled"] == 2, got
        # a record settled before its day was kept (no ``accounted_day``): in the lifetime on both pages' terms, and in no day's line
        # (the independent review, 01-02: no suite walked it) — saved, and read back from the file
        ledger.close()
        other = str(pathlib.Path(tmp) / "b.sqlite3")
        ledger = P.Ledger(other)
        for r in ROWS:
            ledger.save(copy.deepcopy(r))
        got = same("a file of its own")
        ledger.save(copy.deepcopy(OLD))
        after = same("no day kept")
        assert after["total"]["settled"] == 8 and near(after["total"]["pnl"], 30.7 + 15.9), after["total"]
        assert after["days"] == got["days"], (after["days"], got["days"])
        assert [day for day, held in ledger.settled_days.items() if OLD["slug"] in held] == [""], "filed among the settled, under no day"
        ledger.close()
        ledger = P.Ledger(other)
        assert same("no day kept, read back") == after
        ledger.close()
    print("ledger ok")


# --- a bot: the model trader's real orders, the rule taker's windows ------------------------------------------------------------------------
def order(store, tid: str, opened: int, payout: float, real: bool = True) -> None:
    """A record of the model trader's, 100 shares at 47¢ settled an hour after it was opened: +53 or −47."""
    t = {"market": tid, "slug": tid, "market_id": "", "item": "上证指数 03-10", "kind": "close", "key": "SSE", "side": "up", "label": "吃涨", "maker": False, "fair": 0.55,
         "signal": 0.08, "opened": opened, "settle": {}, "price": 0.47, "shares": 100.0, "order": 100.0, "edge": 0.08, "version": {"code": m.VERSION}, "status": "settled",
         "fills": [{"at": opened + 1000, "shares": 100.0, "fair": 0.55}], "revisions": [], "filled": opened + 1000, "fill_fair": 0.55, "payout": payout,
         "settled": opened + 3_600_000}
    if real:
        t["live"] = {"state": "done", "order_id": "999", "events": [], "want": {}}
    store.put(f"sim:{tid}|up|吃", t)


def window(slug: str, settled_ms: int | None, pnl: float | None) -> dict:
    """A real window of the rule taker's (test_review_check's): 10 shares at 60¢."""
    r = {"slug": slug, "rule": R.RULES[0].key, "mode": "on", "name": f"黄金 {slug}", "side": "up", "start_ms": (settled_ms or NOW) - 3_600_000,
         "orders": [{"filled": 10.0, "avg": 0.6, "state": "filled"}], "result": "", "pnl": None}
    if settled_ms is not None:
        r.update(pnl=pnl, result="up" if pnl > 0 else "down", settled_ms=settled_ms, settled_day=R.day_of(settled_ms))
    return r


WINDOWS = {r["slug"]: r for r in (window("a", at(3, 10, 9), 4.0), window("b", at(3, 10, 10), -6.0), window("c", at(3, 7, 22), 4.0),
                                  window("d", at(2, 20, 9), -6.0), window("e", None, None))}


def trader(bot) -> None:
    """Both strategies beside the pre-open mode: the model trader's real orders (+53 and −47 today — the second opened yesterday 23:30 —
    +53 in the week, −47 before it; a paper one apart) and the rule taker's windows (+4 −6 today, +4 in the week, −6 before it, one open)."""
    order(bot.store, "r1", at(3, 10, 8), 1.0)
    order(bot.store, "r2", at(3, 9, 23, 30), 0.0)
    order(bot.store, "r3", at(3, 5, 9), 1.0)
    order(bot.store, "r4", at(2, 20, 9), 0.0)
    order(bot.store, "p1", at(3, 10, 8), 1.0, real=False)
    bot.rules_records = lambda: WINDOWS
    bot.sim_markets = lambda now: []


def pages(bot) -> tuple[dict, dict]:
    """What the two pages are sent: the control page's data and the review page's, as JSON."""
    bot.__dict__.pop("control_money_held", None)
    return (json.loads(json.dumps(bot.control_payload(), default=str)), json.loads(json.dumps(bot.journal_payload(), default=str)))


def tiles(journal: dict) -> dict:
    """The review page's tiles as the page adds them up (realView, tiles): each part's today, last 7 days and lifetime, and their sums."""
    none = {"settled": 0, "wins": 0, "losses": 0, "ties": 0, "pnl": 0}
    mt = journal.get("real")
    recent = {r["name"]: r for r in (mt or {}).get("recent") or []}
    more = list(journal.get("real_more") or [])
    parts = ([{"name": "原策略", "today": recent.get("今天", none), "week": recent.get("近 7 天", none), "total": mt["total"]}] if mt else []) + [p for p in more if not p.get("short")]
    out = {"parts": {p["name"]: p for p in parts}, "gap": next((p["name"] for p in more if p.get("short")), None)}  # (a part that did not read: none of its figures — realView)
    for k in ("today", "week", "total"):
        out[k] = {"settled": sum(int(p[k]["settled"]) for p in parts), "pnl": round(sum(float(p[k]["pnl"]) for p in parts), 2)}
    return out


def one_set(control: dict, journal: dict, running: bool) -> None:
    """The two pages' figures against each other, and against what the records are."""
    money, live, t = control["money"], control["live"], tiles(journal)
    # the lifetime: the control page's 已结算 is the review page's 累计 · 真实, part by part
    assert [p["name"] for p in money["parts"]] == ["原策略", "预挂", "规则吃单"] == list(t["parts"]), (money, list(t["parts"]))
    for p in money["parts"]:
        other = t["parts"][p["name"]]["total"]
        assert p["settled"] == other["settled"] and round(p["pnl"], 2) == round(other["pnl"], 2), (p, other)
    assert (money["settled"], round(money["pnl"], 2)) == (t["total"]["settled"], t["total"]["pnl"]) == (15, 38.7) and money["note"] == "", (money, t["total"])
    assert [(p["settled"], p["pnl"]) for p in money["parts"]] == [(4, 12.0), (7, 30.7), (4, -4.0)], money
    assert control["real"]["settled"] == 4 and control["real"]["pnl"] == 12.0  # (the list's own line stays the model trader's)
    # the days: the review page's, by the day the money came in
    pre = t["parts"]["预挂"]
    assert pre["by"] == "accounted" and {k: pre["today"][k] for k in (*COUNTS, "pnl")} == {"settled": 4, "wins": 2, "losses": 1, "ties": 1, "pnl": 13.0}, pre
    assert {k: pre["week"][k] for k in (*COUNTS, "pnl")} == {"settled": 6, "wins": 4, "losses": 1, "ties": 1, "pnl": 44.8}, pre["week"]
    assert round(pre["today"]["rebate"], 4) == round(sum(P.pair_rebate(r) for r in (A, B, C, E)), 4) > 0
    assert (t["today"], t["week"]) == ({"settled": 8, "pnl": 17.0}, {"settled": 12, "pnl": 105.8}), (t["today"], t["week"])
    # ...and the control page's 今日: the same three parts, the day's stop's figure
    assert (live["daily_pnl"], live["rules_pnl"]) == (6.0, -2.0), live
    if running:
        assert round(live["preopen_pnl"], 4) == 13.0 and round(live["day_pnl"], 2) == t["today"]["pnl"] == 17.0 and not live.get("day_note"), live
    else:  # the mode not running: its gain is not in the stop's figure, and the page says so — and where it is counted
        assert live["preopen_pnl"] == 0.0 and round(live["day_pnl"], 2) == 4.0, live
        assert live["day_note"] == "预挂没在运行：它今天赚的 +$13.00 不算进这个数（止损线只计它的亏损；复盘页的“今天”算了它）", live["day_note"]


async def the_old_record(tmp: str) -> None:
    """A record settled before its day was kept, in the file: both pages count it in the lifetime, neither in a day."""
    path = str(pathlib.Path(tmp) / "old.preopen.sqlite3")
    ledger = P.Ledger(path)
    for r in (*ROWS, OLD):
        ledger.save(copy.deepcopy(r))
    ledger.close()
    bot = make_bot(PREOPEN_DB=path, WEB_CONTROL_KEY=KEY)
    bot.market.now = NOW
    try:
        await bot.live_prepare()
        trader(bot)
        control, journal = pages(bot)
        t = tiles(journal)
        pre = next(p for p in control["money"]["parts"] if p["name"] == "预挂")
        other = t["parts"]["预挂"]
        assert (pre["settled"], round(pre["pnl"], 2)) == (other["total"]["settled"], round(other["total"]["pnl"], 2)) == (8, 46.6), (pre, other["total"])
        assert (control["money"]["settled"], round(control["money"]["pnl"], 2)) == (t["total"]["settled"], t["total"]["pnl"]) == (16, 54.6), (control["money"], t["total"])
        assert other["by"] == "accounted" and (other["today"]["settled"], round(other["today"]["pnl"], 2)) == (4, 13.0), other["today"]
        assert (other["week"]["settled"], round(other["week"]["pnl"], 2)) == (6, 44.8) and round(control["live"]["day_pnl"], 2) == 4.0, (other["week"], control["live"])
    finally:
        bot.stopping.set()
        bot.store.close()
    print("old record ok")


async def the_file(tmp: str) -> None:
    """The mode off: the pre-open records are its file's."""
    path = str(pathlib.Path(tmp) / "off.preopen.sqlite3")
    ledger = P.Ledger(path)
    for r in ROWS:
        ledger.save(copy.deepcopy(r))
    ledger.close()
    bot = make_bot(PREOPEN_DB=path, WEB_CONTROL_KEY=KEY)
    bot.market.now = NOW
    try:
        await bot.live_prepare()
        trader(bot)
        reads: list = []
        plain = bot.preopen_file_rows

        def rows():
            reads.append(1)
            return plain()
        bot.preopen_file_rows = rows
        control = json.loads(json.dumps(bot.control_payload(), default=str))
        assert len(reads) == 1, "one read of the file for the day's stop and for the pages: " + str(len(reads))
        for _ in range(3):  # (the page asks every five seconds: kept for the day)
            bot.__dict__.pop("control_money_held", None)
            assert bot.control_payload()["money"] == control["money"]
        assert len(reads) == 1, reads
        bot.preopen_file_rows = plain
        one_set(*pages(bot), running=False)
        # asked before the day's stop looked (no read yet): a read of its own, kept likewise
        bot.preopen_day_read = bot.preopen_money_read = None
        bot.preopen_file_rows = rows
        del reads[:]
        assert bot.preopen_money(NOW)["total"] == {"settled": 7, "pnl": bot.preopen_money(NOW)["total"]["pnl"]} and len(reads) == 1, reads
        assert bot.preopen_money(NOW, days=False)["total"]["settled"] == 7 and len(reads) == 1, reads
        # midnight: the days are other days — read again
        bot.market.now = at(3, 11, 0, 1)
        assert set(bot.preopen_money(bot.market.now)["days"]) == {(dt.date(2027, 3, 11) - dt.timedelta(days=k)).isoformat() for k in range(7)} and len(reads) == 2
        bot.market.now = NOW
        bot.preopen_file_rows = plain
        # the file does not read: the bar's sum says what it leaves out, the review page's days are its windows' — and says so
        bot.preopen_day_read = bot.preopen_money_read = None

        def broken():
            raise RuntimeError("database disk image is malformed")
        bot.preopen_file_rows = broken
        bot.__dict__.pop("control_money_held", None)
        money = bot.control_money(bot.control_payload()["real"], NOW)
        assert [p["name"] for p in money["parts"]] == ["原策略", "规则吃单"] and (money["settled"], money["pnl"]) == (8, 8.0), money
        assert money["note"] == "预挂的记录现在读不出来，这个合计先不含预挂", money
        assert bot.preopen_money(NOW) is None and bot.preopen_money_read[2] is None and bot.preopen_money_read[3] < float("inf")  # (tried again a minute on)
        bot.preopen_file_rows = plain
        bot.preopen_day_read = bot.preopen_money_read = None
        bot.preopen_pnl()  # (the file reads again: the hold of the unread day is over)
        assert bot.__dict__.get("preopen_unread") is None
        # the pages' sums are never the day's stop's business: they fail, the stop has its figure, no order is held for it — and the
        # control page comes, its total without the pre-open's and saying so
        real_lines = P.money_lines

        def no_lines(rows, days=()):
            raise ValueError("a record the sums cannot take")
        P.money_lines = no_lines
        try:
            bot.preopen_day_read = bot.preopen_money_read = None
            assert bot.preopen_file_day() == P.file_day_pnl(ROWS, TODAY) and round(bot.preopen_file_day(), 4) == 13.0
            assert bot.__dict__.get("preopen_unread") is None and bot.preopen_pnl() == 0.0 and bot.preopen_day_read[3] == float("inf")
            control = bot.control_payload()
            assert control["money"]["note"] == "预挂的记录现在读不出来，这个合计先不含预挂" and control["live"]["day_note"].startswith("预挂没在运行：它今天赚的 +$13.00"), control["money"]
            assert bot.real_more(NOW)[0]["by"] == "window"  # (the review page: its days the windows', and said)
        finally:
            P.money_lines = real_lines
        bot.preopen_day_read = bot.preopen_money_read = None
        # ...nor the control page's: whatever the sum does, the page and its stop buttons come
        def no_sum(own, now_ms):
            raise RuntimeError("no sum")
        bot.control_money = no_sum
        control = bot.control_payload()
        assert control["money"] is None and control["real"]["settled"] == 4 and control["live"]["mode"] == "on", control.get("money")
        del bot.control_money
        # the day's stop counts the model trader's day strictly — and where that is not its records' own (the review page's 今天), the control
        # page says which part, with both figures: shares a guess put on a record (their gain is left out), a result corrected today of a
        # record settled yesterday (its loss is today's)
        note = "预挂没在运行：它今天赚的 +$13.00 不算进这个数（止损线只计它的亏损；复盘页的“今天”算了它）"
        control, journal = pages(bot)
        assert control["live"]["day_note"] == note and note in bot.live_text(NOW).split("\n"), control["live"]["day_note"]
        order(bot.store, "g1", at(3, 10, 9), 1.0)
        guessed = bot.store.get("sim:g1|up|吃")
        guessed["live"]["adopted"] = {"guess": True, "by": "按持仓推测"}
        bot.store.put("sim:g1|up|吃", guessed)
        control, journal = pages(bot)
        own = "原策略今天按记录是 +$59.00，止损线从严只认 +$6.00（推测认领的份数赚的不算，今天才更正的旧记录的亏损算在今天；复盘页的“今天”按记录）"
        assert control["live"]["day_note"] == note + "；" + own and control["live"]["daily_pnl"] == 6.0, control["live"]["day_note"]
        assert tiles(journal)["parts"]["原策略"]["today"]["pnl"] == 59.0 and [note, own] == [x for x in bot.live_text(NOW).split("\n") if x in (note, own)]
        order(bot.store, "c1", at(3, 9, 9), 0.0)
        fixed = bot.store.get("sim:c1|up|吃")
        fixed["revisions"] = [{"at": at(3, 10, 7), "from": 1.0, "to": 0.0, "shares": 100.0}]  # (settled a win yesterday, Predict's result today: lost)
        bot.store.put("sim:c1|up|吃", fixed)
        control, journal = pages(bot)
        assert control["live"]["daily_pnl"] == -94.0 and tiles(journal)["parts"]["原策略"]["today"]["pnl"] == 59.0, control["live"]["daily_pnl"]
        assert control["live"]["day_note"].endswith("原策略今天按记录是 +$59.00，止损线从严只认 −$94.00（推测认领的份数赚的不算，今天才更正的旧记录的亏损算在今天；复盘页的“今天”按记录）")
        bot.store.delete_keys([f"sim:{tid}|up|吃" for tid in ("g1", "c1")])
        control, journal = pages(bot)
        assert control["live"]["day_note"] == note and control["live"]["daily_pnl"] == 6.0
        # the review of the mode there, its days not: the tiles go by the windows, as before, and the part says which
        bot.preopen_money = lambda now_ms, days=True: None
        more = {p["name"]: p for p in bot.real_more(NOW)}
        assert more["预挂"]["by"] == "window" and more["预挂"]["today"]["pnl"] == 1.8 and more["预挂"]["total"]["pnl"] == 30.7, more["预挂"]
        del bot.preopen_money
        # the rule taker's sum is a walk of its windows: at most every MONEY_SECONDS, and anew after an action of the page's
        asked: list = []
        plain_rules = bot.rules_money

        def rules_money(now_ms):
            asked.append(now_ms)
            return plain_rules(now_ms)
        bot.rules_money = rules_money
        bot.__dict__.pop("control_money_held", None)
        own = bot.control_payload()["real"]
        first = bot.control_money(own, NOW)
        assert bot.control_money(own, NOW) == first and len(asked) == 1, asked  # (the page's own asking; none since)
        held = bot.__dict__["control_money_held"]
        bot.__dict__["control_money_held"] = (held[0], held[1] - bot.MONEY_SECONDS - 1, *held[2:])
        assert bot.control_money(own, NOW) == first and len(asked) == 2, asked
        bot.__dict__["control_money_held"] = ("2027-03-09", *bot.__dict__["control_money_held"][1:])  # (another day: anew)
        assert bot.control_money(own, NOW) == first and len(asked) == 3, asked

        assert "control_money_held" in bot.__dict__
        await bot.control_action({"action": "nothing-of-the-kind"})
        assert "control_money_held" not in bot.__dict__, "whatever an action did shows at the page's next asking"

        def no_rules(now_ms):
            raise RuntimeError("no such table: rules")
        bot.rules_money = no_rules
        bot.__dict__.pop("control_money_held", None)
        money = bot.control_money(own, NOW)
        assert [p["name"] for p in money["parts"]] == ["原策略", "预挂"] and money["note"] == "规则吃单的记录现在读不出来，这个合计先不含它", money
        del bot.rules_money
        bot.rules_records = lambda: WINDOWS
        # a bot without the real-trading module: nothing to add up (the page's totals are its records', as before)
        assert m.Bot.control_payload(bot)["money"] is None and m.Bot.preopen_money(bot, NOW) is None
    finally:
        bot.stopping.set()
        bot.store.close()
    print("the file ok")


async def the_mode(tmp: str) -> tuple:
    """The mode running: its controller's ledger, read from the same file."""
    path = str(pathlib.Path(tmp) / "on.preopen.sqlite3")
    ledger = P.Ledger(path)
    for r in ROWS:
        ledger.save(copy.deepcopy(r))
    ledger.close()
    bot = make_bot(PREOPEN_15M="on", PREOPEN_DB=path, PREOPEN_MARKETS="btc,btc5", WEB_CONTROL_KEY=KEY)
    bot.market.now = NOW
    await bot.live_prepare()
    trader(bot)
    ctl = bot.preopen = P.Controller(bot)
    ctl.alive = True

    def no_file():
        raise AssertionError("the file is the controller's: never read beside it")
    bot.preopen_file_rows = no_file
    one_set(*pages(bot), running=True)
    # a window's result comes in: both pages at their next asking, with no walk of the records
    walked: list = []
    plain = P.money_lines

    def walk(rows, days=()):
        walked.append(1)
        return plain(rows, days)
    P.money_lines = walk
    try:
        row = ctl.ledger.rows[I["slug"]]
        row.update(accounted=True, accounted_day=TODAY, phase="closed", result="down", pnl=-14.1)
        ctl.ledger.save(row)
        control, journal = pages(bot)
        t = tiles(journal)
        assert not walked, "the ledger keeps the sums"
    finally:
        P.money_lines = plain
    pre = next(p for p in control["money"]["parts"] if p["name"] == "预挂")
    assert (pre["settled"], pre["pnl"]) == (8, 16.6) and (control["money"]["settled"], control["money"]["pnl"]) == (16, 24.6), control["money"]
    assert (t["total"], t["today"]) == ({"settled": 16, "pnl": 24.6}, {"settled": 9, "pnl": 2.9}) and round(control["live"]["day_pnl"], 2) == 2.9, (t, control["live"]["day_pnl"])
    assert t["parts"]["预挂"]["today"]["losses"] == 2 and t["parts"]["预挂"]["open"] == 0
    # 1.155.62 (the independent review, 01-02): the review page's own read of the pre-open records fails — its tiles are without them. Both
    # pages said their figures were the other's all the same; now the review page holds a part with no figure (``short``: said there)
    # and the control page says which page is without, from its next asking on — until a build of the review page reads them again
    sheet = bot.preopen_sheet

    def broken():
        raise OSError("disk I/O error")
    bot.preopen_sheet = broken
    try:
        journal = json.loads(json.dumps(bot.journal_payload(), default=str))
        assert bot.preopen_review_fault == "disk I/O error" and journal["real_more"][0] == {"name": "预挂", "short": True}, journal["real_more"][0]
        assert [p["name"] for p in journal["real_more"]] == ["预挂", "规则吃单"] and journal["real"]["total"]["settled"] == 4
        control, _ = pages(bot)
    finally:
        bot.preopen_sheet = sheet
    money = control["money"]
    assert money["note"] == "复盘页上一次没读出预挂的记录，那边的数这时不含预挂" and (money["settled"], money["pnl"]) == (16, 24.6), money
    control, journal = pages(bot)  # (the control page is asked first: the review page's build after it reads them again)
    assert bot.preopen_review_fault == "" and journal["real_more"][0]["name"] == "预挂" and "short" not in journal["real_more"][0]
    assert pages(bot)[0]["money"]["note"] == ""
    # ...the archive's records failing as the review walks them (a small archive, read record by record): the same
    def torn():
        yield from ()
        raise OSError("database disk image is malformed")
    kept = (bot.preopen_share_now, bot.preopen_archive_rows, ctl.ledger.archived)
    bot.preopen_share_now, bot.preopen_archive_rows, ctl.ledger.archived = (lambda rows: None), (lambda: 1), torn
    try:
        journal = json.loads(json.dumps(bot.journal_payload(), default=str))
    finally:
        bot.preopen_share_now, bot.preopen_archive_rows, ctl.ledger.archived = kept
    assert bot.preopen_review_fault == "database disk image is malformed" and journal["real_more"][0] == {"name": "预挂", "short": True}
    t = tiles(journal)
    assert t["gap"] == "预挂" and list(t["parts"]) == ["原策略", "规则吃单"] and t["total"] == {"settled": 8, "pnl": 8.0}, t
    assert pages(bot)[1]["real_more"][0].get("by") == "accounted" and bot.preopen_review_fault == ""
    return bot, ctl


async def the_switch(tmp: str) -> None:
    """The mode switched on and off while the bot runs: the figures kept of its file are let go when a controller takes the file and
    when it lets it go — what the controller booked is in the pages' sums after it, and the day's stop's."""
    path = str(pathlib.Path(tmp) / "switch.preopen.sqlite3")
    ledger = P.Ledger(path)
    for r in ROWS:
        ledger.save(copy.deepcopy(r))
    ledger.close()
    bot = make_bot(PREOPEN_15M="on", PREOPEN_DB=path, PREOPEN_MARKETS="btc,btc5", WEB_CONTROL_KEY=KEY)
    bot.market.now = NOW
    try:
        await bot.live_prepare()
        trader(bot)
        assert bot.preopen is None and bot.preopen_money(NOW)["total"]["settled"] == 7 and round(bot.preopen_file_day(), 4) == 13.0
        assert bot.preopen_money_read[3] == float("inf") and bot.preopen_day_read[3] == float("inf")  # (kept for the day: nothing writes the file)
        made: list = []

        def factory(owner):
            ctl = P.Controller(owner)

            async def run():
                ctl.alive = True
                await ctl.stop.wait()
            ctl.run = run
            made.append(ctl)
            return ctl
        bot.preopen_factory = factory
        bot.preopen_start()
        await asyncio.sleep(0.05)
        ctl = made[0]
        assert bot.preopen is ctl and bot.preopen_money_read is None and bot.preopen_day_read is None
        row = ctl.ledger.rows[I["slug"]]
        row.update(accounted=True, accounted_day=TODAY, phase="closed", result="up", pnl=15.9)
        ctl.ledger.save(row)
        assert bot.preopen_money(NOW)["total"] == {"settled": 8, "pnl": bot.preopen_money(NOW)["total"]["pnl"]} and round(bot.preopen_money(NOW)["total"]["pnl"], 4) == 46.6
        assert round(bot.preopen_pnl(), 4) == 28.9
        await bot.preopen_stop("test", keep=True)
        assert bot.preopen is None and bot.preopen_money_read is None and bot.preopen_day_read is None
        money = bot.preopen_money(NOW)  # the file's, read anew: with what the controller booked
        assert money["total"]["settled"] == 8 and round(money["total"]["pnl"], 4) == 46.6 and round(money["days"][TODAY]["pnl"], 4) == 28.9, money
        assert round(bot.preopen_file_day(), 4) == 28.9
        control, journal = pages(bot)
        assert (control["money"]["settled"], control["money"]["pnl"]) == (16, 54.6) and tiles(journal)["total"] == {"settled": 16, "pnl": 54.6}
    finally:
        bot.stopping.set()
        if bot.preopen is not None:
            bot.preopen.ledger.close()
        bot.store.close()
    print("the switch ok")


# --- the pages themselves ---------------------------------------------------------------------------------------------------------------------
async def the_pages(bot) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    now = lambda: int(NOW + (time.monotonic() - AT) * 1000)

    async def spot(what, **k):
        return candles(k["startTime"], k["limit"], now())
    real, m.binance_spot = m.binance_spot, spot
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}  # (every read a new body)
    base = f"http://127.0.0.1:{await web.start()}/p/{TOKEN}"
    errors: list = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            # the review page on a phone
            phone = await (await Phone(browser, base, errors, int(now() - time.time() * 1000)).new()).open()
            text = await phone.js("document.getElementById('tiles').innerText")
            for want in ("今天 · 真实\n+$2.90\n已结算 9 笔 · 赢 4 输 4 平 1", "原策略 +$6.00 · 预挂 −$1.10 · 规则吃单 −$2.00", "近 7 天 · 真实\n+$91.70",
                         "累计 · 真实\n+$24.60\n已结算 16 笔", "原策略 +$12.00 · 预挂 +$16.60 · 规则吃单 −$4.00", "模拟另计 +$53.00（已结算 1 笔）"):
                assert want in text, (want, text)
            hint = await phone.js("""(()=>{const h=document.getElementById('tilehint');h.open=true;const r=h.getBoundingClientRect();
                return {hidden:h.hidden,summary:h.querySelector('summary').textContent,note:document.getElementById('tilenote').textContent,
                        fits:r.right<=innerWidth+1&&document.documentElement.scrollWidth<=innerWidth+1,after:h.previousElementSibling.id}})()""")
            assert hint == {"hidden": False, "summary": "这几个数怎么算", "fits": True, "after": "tiles", "note":
                            "今天、近 7 天、累计都按结算入账那天算（原策略、预挂、规则吃单一样），和控制台顶上的“今日”“已结算”是同一套数。"
                            "下面“按市场”和按天的表按下单那天分（预挂按场次开场那天），所以同一天的数可以和这里不一样：0 点前开场、0 点后才结算的场次，这里算在结算那天。"}, hint
            # ...the days' own table below it still by the windows' days: the 23:55 window is yesterday's line there
            shown = await phone.js("""(()=>{const keep=data;const out={};
                data={...keep,real_more:keep.real_more.map(p=>p.name==='预挂'?{...p,by:'window'}:p)};tiles();out.window=document.getElementById('tilenote').textContent;
                data={...keep,live:null};tiles();out.paper=document.getElementById('tilehint').hidden;
                data=keep;tiles();out.back=document.getElementById('tilehint').hidden;return out})()""")
            assert shown["window"] == ("今天、近 7 天、累计都按结算入账那天算（原策略、预挂、规则吃单一样）。"
                                       "下面“按市场”和按天的表按下单那天分（预挂按场次开场那天），所以同一天的数可以和这里不一样：0 点前开场、0 点后才结算的场次，这里算在结算那天。"
                                       "预挂的入账日现在读不出来，这里的“今天”“近 7 天”暂时按场次开场那天算，和控制台的“今日”可以不一样。"), shown["window"]
            assert shown["paper"] is True and shown["back"] is False, shown
            # 1.155.62 (the independent review, 01-02): the page says its figures are the control page's only where they are —
            # not with a part whose records did not read, and not where that page shows neither figure
            said = await phone.js("""(()=>{const keep=data,out={};const note=()=>document.getElementById('tilenote').textContent,text=()=>document.getElementById('tiles').innerText;
                data={...keep,real_more:[{name:'预挂',short:true}].concat(keep.real_more.filter(p=>p.name!=='预挂'))};tiles();out.gap=[note(),text()];
                data={...keep,live_mode:'off'};tiles();out.off=note();
                data={...keep,live_mode:'off',real:null};tiles();out.none=[note(),document.getElementById('tilehint').hidden];
                const zero={settled:0,wins:0,losses:0,ties:0,pnl:0,rebate:0};
                const late=(pnl,own)=>({...keep,real:{...keep.real,recent:keep.real.recent.map(r=>r.name==='今天'?{...r,...own}:r)},
                    real_more:keep.real_more.map(p=>p.name==='预挂'?{...p,today:{...zero,pnl}}:{...p,today:zero})});
                data=late(-4.7,zero);tiles();out.late=text();
                data=late(-4.7,{settled:1,wins:1,losses:0,ties:0,pnl:153});tiles();out.both=text();
                data=late(0.004,zero);tiles();out.dust=text();
                data=keep;tiles();out.back=note();return out})()""")
            assert said["gap"][0] == ("今天、近 7 天、累计都按结算入账那天算（原策略、预挂、规则吃单一样）。"
                                      "下面“按市场”和按天的表按下单那天分（预挂按场次开场那天），所以同一天的数可以和这里不一样：0 点前开场、0 点后才结算的场次，这里算在结算那天。"
                                      "预挂的记录这次没读出来，这几个数先不含预挂，和控制台顶上的数可以不一样。"), said["gap"][0]
            assert "预挂" not in said["gap"][1].split("进行中")[0] and "累计 · 真实\n+$8.00\n已结算 8 笔" in said["gap"][1], said["gap"][1]
            assert "，累计和控制台顶上的“已结算”是同一个数（真实交易现在关着，控制台不显示“今日”）。下面“按市场”" in said["off"] and "同一套数" not in said["off"], said["off"]
            assert said["none"][1] is False and "规则吃单一样）。真实交易现在关着，控制台顶上不显示这几个数。下面“按市场”" in said["none"][0], said["none"]
            assert "同一套数" not in said["none"][0] and "同一个数" not in said["none"][0], said["none"][0]
            assert "同一套数" in said["back"]
            # ...and a day whose money is a change learned today of a record accounted before it, nothing settled on it: the money, not "—"
            assert said["late"].startswith("今天 · 真实\n−$4.70\n没有新结算的交易 · 是以前结算的后来有更正（算在更正那天）\n预挂 −$4.70\n"), said["late"][:120]
            assert said["both"].startswith("今天 · 真实\n+$148.30\n已结算 1 笔 · 赢 1 输 0\n原策略 +$153.00 · 预挂 −$4.70\n"), said["both"][:120]
            assert said["dust"].startswith("今天 · 真实\n—\n没有结算的交易\n"), said["dust"][:80]
            review = {"total": text.split("累计 · 真实\n")[1].split("\n")[0], "today": text.split("今天 · 真实\n")[1].split("\n")[0]}
            await phone.ctx.close()
            # the control page on the same phone
            ctx = await browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page = await ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.add_init_script(f"sessionStorage.setItem('ctlkey','{KEY}');sessionStorage.setItem('ctlkeyat',Date.now());")
            await page.goto(base + "/control")
            await page.wait_for_function("document.querySelector('#bar [data-k=all]')&&document.querySelector('#bar [data-k=day]')", timeout=20000)
            seen = await page.evaluate("""(()=>{const all=document.querySelector('#bar [data-k=all]'),day=document.querySelector('#bar [data-k=day]'),who=document.querySelector('#bar .who');
                const rows={};document.querySelectorAll('#livelines dt, #livelines .k').forEach(k=>{const v=k.nextElementSibling;if(v)rows[k.textContent.trim()]=v.textContent.trim()});
                return {all:all.innerText.replace(/\\s+/g,' '),title:all.title,cls:all.className,day:day.innerText.replace(/\\s+/g,' '),dayTitle:day.title,who:who.textContent,whoTitle:who.title,
                        bar:document.getElementById('bar').innerText.replace(/\\s+/g,' '),rows,simline:document.getElementById('simline').innerText,
                        fits:document.documentElement.scrollWidth<=innerWidth+1}})()""")
            assert seen["all"] == "已结算 16 笔 +$24.60" and seen["cls"] == "chip", seen  # (a gain is in the page's plain colour: red is for a loss)
            assert seen["title"] == "累计已结算盈亏：原策略 +$12.00 + 预挂 +$16.60 + 规则吃单 −$4.00。和复盘页的“累计 · 真实”是同一个数", seen["title"]
            assert seen["day"] == "今日 +$2.90" and seen["dayTitle"].endswith("按结算入账那天算，亏损停机按这个数；和复盘页的“今天 · 真实”是同一个数"), seen
            noted = await page.evaluate("""(()=>{const keep=data;data={...keep,live:{...keep.live,day_note:'预挂没在运行：它今天赚的 +$13.00 不算进这个数'}};render();
                const out=document.querySelector('#bar [data-k=day]').title;data=keep;render();return out})()""")
            assert noted.endswith("亏损停机按这个数；和复盘页的“今天 · 真实”差在：预挂没在运行：它今天赚的 +$13.00 不算进这个数"), noted
            assert seen["who"] == "真实" and seen["whoTitle"] == "真实的钱：持仓、挂单中是原策略在 Predict 下的单；已结算是原策略、预挂、规则吃单的累计，和复盘页的“累计 · 真实”是同一个数", seen
            assert seen["rows"].get("累计") == "已结算盈亏 +$24.60（16 笔：原策略 +$12.00 + 预挂 +$16.60 + 规则吃单 −$4.00），和复盘页的“累计 · 真实”是同一个数", seen["rows"]
            assert seen["rows"]["今日"].startswith("已结算盈亏 +$2.90（原策略 +$6.00 + 预挂 −$1.10 + 规则吃单 −$2.00）"), seen["rows"]["今日"]
            assert seen["simline"].startswith("原策略的真实订单：记录 4 笔｜已结算 4 笔，盈亏 +$12.00｜"), seen["simline"]
            assert seen["fits"], "the control page is no wider than the phone"
            # the two pages, side by side: one number each
            assert seen["all"].split(" 笔 ")[1] == review["total"] == "+$24.60" and seen["day"].split(" ")[1] == review["today"] == "+$2.90", (seen["all"], seen["day"], review)
            # what is left out is said where the sum is, and the bar's chip warns of nothing by itself; without the sum: as before
            more = await page.evaluate("""(()=>{const keep=data,out={};const row=()=>{let v='';document.querySelectorAll('#livelines dt, #livelines .k').forEach(k=>{if(k.textContent.trim()==='累计')v=k.nextElementSibling.textContent.trim()});return v};
                data={...keep,money:{...keep.money,note:'预挂的记录现在读不出来，这个合计先不含预挂'}};render();
                out.note=[row(),document.querySelector('#bar [data-k=all]').title,document.querySelector('#bar [data-k=day]').title,document.querySelector('#bar .who').title];
                data={...keep,live:{...keep.live,day_note:'预挂没在运行：它今天赚的 +$13.00 不算进这个数'},money:{...keep.money,note:'复盘页上一次没读出预挂的记录，那边的数这时不含预挂'}};render();
                out.both=document.querySelector('#bar [data-k=day]').title;
                data={...keep,money:{settled:4,pnl:12,parts:[{name:'原策略',settled:4,pnl:12}],note:''}};render();out.alone=[row(),document.querySelector('#bar [data-k=all]').title];
                data={...keep,money:{settled:9,pnl:-35.5,parts:[{name:'原策略',settled:4,pnl:12},{name:'预挂',settled:5,pnl:-47.5}],note:''}};render();
                out.loss=[row(),document.querySelector('#bar [data-k=all]').className,document.querySelector('#bar [data-k=all]').innerText.replace(/\\s+/g,' ')];
                data={...keep,money:null};render();out.none=[row(),!!document.querySelector('#bar [data-k=all]'),document.getElementById('bar').innerText.replace(/\\s+/g,' '),document.getElementById('simline').innerText,document.querySelector('#bar .who').title];
                data=keep;render();return out})()""")
            # (the independent review, 01-02: both went on saying 是同一个数 with a part left out — and the day's chip too)
            gone = "预挂的记录现在读不出来，这个合计先不含预挂（和复盘页的“累计 · 真实”这时可以不一样）"
            assert more["note"][0] == f"已结算盈亏 +$24.60（16 笔：原策略 +$12.00 + 预挂 +$16.60 + 规则吃单 −$4.00）；{gone}", more["note"][0]
            assert more["note"][1] == f"累计已结算盈亏：原策略 +$12.00 + 预挂 +$16.60 + 规则吃单 −$4.00。{gone}", more["note"][1]
            assert more["note"][2].endswith("亏损停机按这个数；和复盘页的“今天 · 真实”：有记录现在读不出来，两边这时可以不一样（见下面“累计”一行）"), more["note"][2]
            assert more["note"][3] == f"真实的钱：持仓、挂单中是原策略在 Predict 下的单；已结算是原策略、预挂、规则吃单的累计，{gone}", more["note"][3]
            assert all("同一个数" not in x for x in more["note"]), more["note"]
            assert more["both"].endswith("和复盘页的“今天 · 真实”差在：预挂没在运行：它今天赚的 +$13.00 不算进这个数；另外有记录现在读不出来，两边这时可以不一样（见下面“累计”一行）"), more["both"]
            assert more["alone"] == ["已结算盈亏 +$12.00（4 笔），和复盘页的“累计 · 真实”是同一个数", "累计已结算盈亏。和复盘页的“累计 · 真实”是同一个数"], more["alone"]
            assert more["loss"] == ["已结算盈亏 −$35.50（9 笔：原策略 +$12.00 + 预挂 −$47.50），和复盘页的“累计 · 真实”是同一个数", "chip bad", "已结算 9 笔 −$35.50"], more["loss"]
            assert more["none"][:2] == ["", False] and "已结算 4 笔 +$12.00" in more["none"][2] and more["none"][3].startswith("真实：记录 4 笔｜已结算 4 笔，盈亏 +$12.00｜"), more["none"]
            assert more["none"][4] == "真实订单：原策略在 Predict 下的单（预挂和规则吃单的累计在复盘页）", more["none"]
            await ctx.close()
            await browser.close()
        assert not errors, errors
    finally:
        m.binance_spot = real
        await web.stop()
    print("browser ok")


async def run() -> None:
    the_sums()
    the_ledger()
    with tempfile.TemporaryDirectory() as tmp:
        await the_file(tmp)
        await the_old_record(tmp)
        await the_switch(tmp)
        bot, ctl = await the_mode(tmp)
        try:
            bot.market.now_ms = lambda: int(NOW + (time.monotonic() - AT) * 1000)
            await the_pages(bot)
        finally:
            bot.stopping.set()
            ctl.ledger.close()
            bot.store.close()
    print("MONEY_SAME_OK")


if __name__ == "__main__":
    asyncio.run(run())
