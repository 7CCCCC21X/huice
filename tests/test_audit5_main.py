"""1.154.85 — an outside audit (11-28, its reports on 1.154.81 and 1.154.82), the model trader's and the pages' findings that
held:

- the request pacer: the pace saved as 0 while a request waited for its token — a division by zero, the request (an order, a
  cancel) failed unsent; now it goes, as with the pacing off;
- resolution_up: a daily market listed 跌 / No first, its winner named neither way, was read by its place alone — the other way
  round from the names the card and the real trader go by;
- sim_prune: a 15- or 5-minute card's every window is a slot of its own with 20 attempts at most — none ever pruned, the records
  grew for ever; now a market over for SIM_ATTEMPTS_OVER_DAYS keeps nothing that filled nothing (the review's totals counted);
- Telegram: an update acknowledged (its offset on disk) before it is acted on — a command cut by a stop was run again by the
  next process, over what the owner had decided meanwhile on the control page;
- the control page's lock: Railway's edge (100.64.0.0/10, not "private" to ipaddress) made every viewer one address, and a
  second X-Forwarded-For line ahead of the proxy's was the one read; fifty wrong keys from anybody shut the owner out, the
  emergency stop included — now an address the key came from within a day is let by the lock for all (its own lock holds);
- /tally's 预挂按前面连涨 / 连跌: judged on the run right before each window, which no pre-open order of it could know, and booked
  by the candles where Predict's own result was known.

Run: python tests/test_audit5_main.py
"""
import asyncio
import contextlib
import datetime as dt
import json
import pathlib
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(11, 28, 12)
KEY = "control-key-1234567"
TOKEN = "t" * 24


class FM:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def bot_of(store=None, **env) -> m.Bot:
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **env})
    return m.Bot(cfg, store or m.Store(":memory:"), FM(NOW), None)


# --- the pacer: the pace set to 0 while a request waits ---------------------------------------------------------------------------
async def pace_to_nothing() -> None:
    pacing, m.PREDICT_PACING = m.PREDICT_PACING, True  # (the suites run unpaced: tests/offline.py)
    try:
        pacer = m.PredictPacer(600.0)  # ten a second, an empty bucket: a read waits a tenth of a second for its first token
        cancel = m.PredictPacer(600.0)
        cancel.tokens = -m.PredictPacer.BURST - 1  # a burst of orders and cancels borrowed ahead: the next one waits too

        async def saved_as_nothing() -> None:
            await asyncio.sleep(0.02)
            pacer.per_min = cancel.per_min = 0.0  # PREDICT_RATE_PER_MIN saved as 0 (no pacing): predict_pacer sets it in place
        later = asyncio.create_task(saved_as_nothing())
        began = time.monotonic()
        await asyncio.wait_for(asyncio.gather(pacer.take(), cancel.take(write=True)), 2)  # (1.154.84: ZeroDivisionError, both unsent)
        await later
        assert time.monotonic() - began < 1.0 and pacer.per_min == 0.0
        assert len(pacer.sent) == len(cancel.sent) == 1, "each let through once"
        await asyncio.wait_for(pacer.take(), 1)  # and from then on, unpaced as with the pacing off
        assert len(pacer.sent) == 2
    finally:
        m.PREDICT_PACING = pacing


# --- resolution_up: a daily market listed 跌 / No first ------------------------------------------------------------------------------
async def flipped_listing() -> None:
    bot = bot_of()
    close = {"kind": "close"}
    up = lambda names, index, name: bot.resolution_up(close, {"index": index, "name": name, "split": False, "outcomes": names})
    # the one named No first: the other one is 涨, whatever it is called (second_outcome_up, live.outcome_for_side)
    assert up(["No", "Higher close"], 1, "Higher close") == 1.0  # (1.154.84: 0.0 — read by its place)
    assert up(["No", "Higher close"], 0, "No") == 0.0
    assert up(["Lower close", "Yes"], 0, "Lower close") == 0.0  # (1.154.84: 1.0)
    assert up(["Lower close", "Yes"], 1, "Yes") == 1.0
    # the names as ever: listed 涨 first, or saying neither way — by the place, as before; no names kept — the same
    assert up(["Yes", "Flat or down"], 1, "Flat or down") == 0.0 and up(["Higher", "Lower"], 0, "Higher") == 1.0
    assert up(["A", "B"], 0, "A") == 1.0 and up(["A", "B"], 1, "B") == 0.0
    assert bot.resolution_up(close, {"index": 0, "name": "?", "split": False}) == 1.0
    assert m.second_outcome_up(["No", "Higher close"]) and m.second_outcome_up(["Lower close", "Yes"]) and not m.second_outcome_up(["A", "B"])
    # end to end: Predict's answer for a record on such a market (sim_confirm hands resolution_up the market's names)
    tid = "hang-seng-index-up-or-down-on-november-27-2026|up|挂"
    rec = {"v": 2, "market": tid.split("|")[0], "market_id": "101", "item": "恒生指数", "kind": "close", "key": "HSI", "side": "up",
           "label": "挂涨", "maker": True, "fair": 0.7, "price": 0.55, "edge": 0.15, "shares": 100.0, "order": 100.0,
           "status": "settled", "payout": 1.0, "opened": NOW - 6 * 3_600_000, "settled": NOW - 3_600_000,
           "settle": {"key": "HSI", "target": "2026-11-27", "line": 26000.0, "close_ms": NOW - 2 * 3_600_000},
           "fills": [{"at": NOW - 6 * 3_600_000, "shares": 100.0, "fair": 0.7}], "revisions": [], "confirm": "local",
           "local": {"up": 1.0, "note": "11-27 收盘 26,100，对 26,000", "at": NOW - 3_600_000}}
    bot.sim_save([(tid, rec)])
    market = {"id": 101, "status": "RESOLVED", "outcomes": [{"name": "No", "indexSet": 1, "status": "LOST"},
                                                             {"name": "Higher close", "indexSet": 2, "status": "WON"}]}

    async def details(mid: str) -> dict:
        return {"outcomes": ["No", "Higher close"], "status": "RESOLVED", "resolved": m.predict_resolution(market)}
    bot.predict.market_details = details
    await bot.sim_confirm(bot.sim_trades(), NOW)
    held = bot.sim_trades()[tid]
    assert held["final"]["up"] == 1.0 and held["payout"] == 1.0 and held["confirm"] == "confirmed", (held.get("final"), held["payout"])  # (1.154.84: 0, 结果不一致)
    bot.store.close()


# --- sim_prune: the windows of a 15-minute card ----------------------------------------------------------------------------------------
def windows_pruned() -> None:
    bot = bot_of()
    bot.sim_markets = lambda now: []
    base = {"v": 2, "item": "BTC 15分涨跌", "kind": "updown", "key": "BTC-15M", "driver": "BTCUSDT", "driver_name": "BTC", "side": "up",
            "label": "挂涨", "maker": True, "fair": 0.55, "price": 0.5, "edge": 0.05, "order": 50.0, "fills": [], "revisions": []}
    rows, start = [], NOW - 30 * m.DAY_MS
    windows = 120  # every 6 hours over 30 days: each window a slot of its own, 8 attempts in it that filled nothing
    for w in range(windows):
        s = start + w * 6 * 3_600_000
        market = f"btc-updown-15m-{s // 1000}"
        rec = {**base, "market": market, "slug": market, "market_id": str(5000 + w), "settle": {"start": s, "end": s + 14 * 60_000, "window": "15m"}}
        for n in range(1, 9):
            rows.append((f"{market}|up|挂#{n}", {**rec, "opened": s - (9 - n) * 60_000, "status": "cancelled", "shares": 0.0,
                                                  "withdrawn": {"at": s - (9 - n) * 60_000 + 30_000, "why": "买1 已到 49¢，跟过去", "unfilled": 50.0}}))
        rows.append((f"{market}|up|挂", {**rec, "opened": s - 30_000, "status": "expired", "shares": 0.0, "settled": s + 15 * 60_000}))  # the slot's last: lapsed
        if w % 10 == 0:  # a fill now and then: kept for ever, as ever
            rows.append((f"{market}|down|挂", {**rec, "side": "down", "label": "挂跌", "opened": s - 60_000, "status": "settled", "shares": 50.0,
                                               "filled": s - 30_000, "payout": 1.0, "settled": s + 15 * 60_000}))
    bot.sim_save(rows)
    before = len(bot.sim_trades())
    makers = bot.journal_analysis()["analysis"]["makers"]
    pruned = bot.sim_prune()
    # (1.154.84: 0 — no slot holds more than SIM_ATTEMPTS_KEEP, and every window is a slot: the records grew by each window's quotes)
    assert pruned > 0, "the windows over for a week: what filled nothing in them goes"
    over = [w for w in range(windows) if start + w * 6 * 3_600_000 + 14 * 60_000 < NOW - bot.SIM_ATTEMPTS_OVER_DAYS * m.DAY_MS]
    assert pruned == len(over) * 9 and len(bot.sim_trades()) == before - pruned and bot.store.count("sim:") == before - pruned, (pruned, len(over))
    kept = bot.sim_trades()
    assert all(f"btc-updown-15m-{(start + w * 6 * 3_600_000) // 1000}|down|挂" in kept for w in range(0, windows, 10)), "every fill kept"
    recent = windows - 1
    s = start + recent * 6 * 3_600_000
    assert f"btc-updown-15m-{s // 1000}|up|挂#1" in kept and f"btc-updown-15m-{s // 1000}|up|挂" in kept, "a market over less than a week: all of it kept"
    assert bot.journal_analysis()["analysis"]["makers"] == makers, "the review's figures over the attempts: counted before they went"
    assert bot.sim_prune() == 0
    # a market still open, or with no end on its records, is never pruned this way; a real order not at its final word neither
    old = NOW - 40 * m.DAY_MS
    bot.sim_save([("x-open|up|挂#1", {**base, "market": "x-open", "opened": old, "status": "cancelled", "shares": 0.0, "settle": {"end": NOW + 3_600_000}}),
                  ("x-none|up|挂", {**base, "market": "x-none", "opened": old, "status": "expired", "shares": 0.0, "settle": {}}),
                  ("x-live|up|挂#1", {**base, "market": "x-live", "opened": old, "status": "cancelled", "shares": 0.0, "settle": {"end": old},
                                     "live": {"state": "cancelling", "want": {}}})])
    assert bot.sim_prune() == 0 and {"x-open|up|挂#1", "x-none|up|挂", "x-live|up|挂#1"} <= set(bot.sim_trades())
    bot.store.close()


# --- Telegram: acknowledged before acted on ----------------------------------------------------------------------------------------------
async def offset_first() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = str(pathlib.Path(tmp) / "bot.sqlite3")
        store = m.Store(path)
        bot = bot_of(store, ADMIN_USER_ID="42")
        bot.telegram_ok = True
        seen: dict = {}
        acting = asyncio.Event()

        async def process_update(update: dict) -> None:  # a /live resume, say, still going when the stop comes
            con = sqlite3.connect(path)
            try:
                row = con.execute("SELECT v FROM records WHERE k='telegram_offset'").fetchone()
            finally:
                con.close()
            seen["on_disk"] = json.loads(row[0]) if row else None
            acting.set()
            await asyncio.sleep(3600)
        bot.process_update = process_update

        class Tg:
            def __init__(self):
                self.polls = 0

            async def call(self, method, payload=None, timeout=None):
                if method == "getUpdates":
                    self.polls += 1
                    if self.polls == 1:
                        return [{"update_id": 41, "message": {"text": "/live resume", "chat": {"id": 42}, "from": {"id": 42}, "date": time.time()}}]
                    await asyncio.sleep(3600)
                return {}
        bot.telegram = Tg()
        loop = asyncio.create_task(bot.commands_loop())
        await asyncio.wait_for(acting.wait(), 5)
        assert seen["on_disk"] == 42, seen  # on disk before the command acts (1.154.84: None — saved after, and only once it was done)
        loop.cancel()  # the shutdown's grace over: the commands loop cancelled in the middle of the command
        with contextlib.suppress(asyncio.CancelledError):
            await loop
        store.close()
        again = m.Store(path)  # the next process
        assert again.get("telegram_offset") == 42, "the next process asks from the update after it: the command is not run twice"
        again.close()


# --- the control page: who is asking, and the lock for all ----------------------------------------------------------------------------
class Peer:
    def __init__(self, ip: str):
        self.ip = ip

    def get_extra_info(self, name: str):
        return (self.ip, 40000) if name == "peername" else None


def who_asks() -> None:
    of = m.WebServer.client_of
    xff = lambda *values: "".join(f"X-Forwarded-For: {v}\r\n" for v in values)
    import os
    kept = os.environ.get("WEB_TRUST_PROXY")
    # (1.155.18, P2-15: a private peer is the proxy only where one is known to be — on Railway or said so; 1.155.27, the seventh
    # outside audit A3: a peer in the shared space too — tests/test_audit9_sec.py. Here, said so)
    os.environ["WEB_TRUST_PROXY"] = "on"
    try:
        # Railway's edge connects from the shared space (100.64.0.0/10): its X-Forwarded-For is the viewer (1.154.84: the edge's own address)
        assert of("Host: x\r\n" + xff("203.0.113.9"), Peer("100.64.0.2")) == "203.0.113.9"
        assert of(xff("203.0.113.9"), Peer("::ffff:100.64.0.7")) == "203.0.113.9"
        assert of(xff("6.6.6.6, 203.0.113.9"), Peer("100.127.255.254")) == "203.0.113.9", "the entry the proxy appended"
        # a line of the client's own ahead of the proxy's: every line in order, the last entry (1.154.84: the client's 6.6.6.6)
        assert of(xff("6.6.6.6", "203.0.113.9"), Peer("10.0.0.5")) == "203.0.113.9"
        assert of(xff(""), Peer("10.0.0.5")) == "10.0.0.5"
        assert of(xff("6.6.6.6, 7.7.7.7", "203.0.113.9"), Peer("100.64.0.2")) == "203.0.113.9"
        assert of("Host: x\r\n", Peer("100.64.0.2")) == "100.64.0.2"  # (no header: the peer)
    finally:
        if kept is None:
            os.environ.pop("WEB_TRUST_PROXY", None)
        else:
            os.environ["WEB_TRUST_PROXY"] = kept
    # as before: a peer that is no proxy is itself, whatever the header says
    assert of(xff("6.6.6.6"), Peer("8.8.4.4")) == "8.8.4.4"
    assert of(xff("203.0.113.9"), Peer("127.0.0.1")) == "203.0.113.9"
    # 1.155.18 (the sixth outside audit, P2-15): ...and a private peer, not on Railway nor told: itself — a viewer on the same LAN, whose
    # own X-Forwarded-For was taken (a new address at each guess, past the per-address lock)
    if not m.WebServer.private_proxy():
        assert of(xff("6.6.6.6"), Peer("10.0.0.5")) == "10.0.0.5" and of(xff("6.6.6.6"), Peer("172.17.0.2")) == "172.17.0.2"


async def lock_for_all() -> None:
    bot = bot_of(WEB_CONTROL_KEY=KEY)
    bot.control_action = lambda data: asyncio.sleep(0, result={"ok": True, "message": "已暂停"})  # (the emergency stop's answer, here)
    web = m.WebServer(bot, 0, TOKEN)
    head = lambda key: f"Host: x\r\nX-Control-Key: {key}\r\n"

    async def post(key: str, client: str) -> tuple[int, dict]:
        body = json.dumps({"key": key, "action": "stop"}).encode()
        reader = asyncio.StreamReader()
        reader.feed_data(body)
        reader.feed_eof()
        # (1.155.10, B P1-12: the control page's own request — JSON — alone is taken)
        status, _, out = await web.control(reader, f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", client)
        return status, json.loads(out)
    owner, stranger = "203.0.113.9", "198.51.100.77"
    assert web.key_check(head(KEY), owner) is None  # the owner's page: control.json with the key
    for i in range(m.WebServer.CONTROL_GLOBAL_TRIES):  # fifty wrong keys from fifty addresses: the route locked for all
        assert web.key_check(head("wrong-key-123456"), f"10.1.{i // 200}.{i % 200 + 1}") is not None
    assert web.control_global_lock_until > time.monotonic()
    # the owner, who gave the key within the day, is let by: the page and its emergency stop (1.154.84: 429 全站, ten minutes, again)
    assert web.key_check(head(KEY), owner) is None
    assert await post(KEY, owner) == (200, {"ok": True, "message": "已暂停"})
    # anybody else waits, the right key from an address it never came from included: the guesses' count for all holds
    status, message = web.key_check(head(KEY), stranger)
    assert status == 429 and "全站" in message
    assert (await post(KEY, stranger))[0] == 429
    # ...and the owner's address keeps its own lock: five wrong keys from it, and it waits like any other
    for _ in range(m.WebServer.CONTROL_TRIES):
        web.key_check(head("wrong-key-123456"), owner)
    assert web.key_check(head(KEY), owner)[0] == 429 and (await post(KEY, owner))[0] == 429
    # trust lapses after CONTROL_TRUST_SECONDS
    web.control_lock_until.clear()
    web.control_known[owner] = time.monotonic() - m.WebServer.CONTROL_TRUST_SECONDS - 1
    assert web.key_check(head(KEY), owner)[0] == 429
    bot.store.close()


# --- /tally: the run known as the window opens; Predict's result over the candles' ------------------------------------------------------
def streak_as_known() -> None:
    five = 300_000
    # ups in fours, a missing candle after each: the window after three ups (i % 5 == 3) went up, the one after the gap (i % 5 == 0) too
    rows = [{"s": i * five, "e": (i + 1) * five, "r": "x" if i % 5 == 4 else "u"} for i in range(200)]
    fill = lambda i, up, down, lead: {"s": i * five, "up": up, "down": down, "price": 0.47, "result": "", "at": i * five - lead}
    bets = lambda lead: [fill(i, 10, 0, lead) if i % 5 == 3 else fill(i, 0, 10, lead) for i in range(200) if i % 5 in (0, 3)]
    # 1.154.84 grouped the window after three ups under 连 3 场 and read 翻倍有数据支持 — by the run right before it, whose last window
    # ends as this one starts: nothing decided before the open knows it. Known as it opens is the run one window sooner: two ups
    known = m.tally_streaks(rows, bets(4 * 60_000))
    assert "翻倍有数据支持" not in known["verdict"], known["verdict"]
    assert known["groups"][2]["windows"] == 40 and known["groups"][2]["one"]["won"] == 40, "after three ups the run known at the open was two"
    assert known["double"]["windows"] == 39 and known["double"]["one"]["won"] == 0 and known["unknown"] == 1, known["double"]  # (window 0: before the range)
    assert known["verdict"].startswith("连 3 场以上的场次每份赚得比其余少")
    # 1.155.42: whenever the orders were decided — as the window starts, minutes ahead (1.154.85 grouped by that moment: right for
    # those), a day ahead as a card quoted at publication has them, or with no moment on the record at all (1.154.85: all 80 unknown)
    day = m.DAY_MS
    for made in (bets(0), bets(24 * 3_600_000), [{**f, "at": 0} for f in bets(0)], [{k: v for k, v in f.items() if k != "at"} for f in bets(0)]):
        assert m.tally_streaks(rows, made) == known, "the run known as a window opens does not depend on when its orders went out"
    # the owner's /tally of 12-17 to 12-23: BTC 5 分 quoted 24 hours ahead. A day of ups, then a day of up and down in turn — the second
    # day's windows grouped by the run known at their orders were all 连 4 场以上 (the day before's), while each opened on a single turn
    quiet = [{"s": i * five, "e": (i + 1) * five, "r": "u" if i < 288 or i % 2 else "d"} for i in range(576)]
    late = [{"s": i * five, "up": 10, "down": 0, "price": 0.47, "result": "", "at": (i - 288) * five} for i in range(300, 576)]
    turn = m.tally_streaks(quiet, late)
    assert turn["double"]["windows"] == 0 and turn["groups"][1]["windows"] == 276 and turn["unknown"] == 0, (turn["double"], turn["groups"][1]["windows"])
    # a daily market the same: three days of ups known as the fifth opens (the fourth ends then)
    daily = [{"s": i * day, "e": (i + 1) * day, "r": "u"} for i in range(6)]
    assert m.tally_open_runs(daily) == {0: None, day: None, 2 * day: ("u", 1), 3 * day: ("u", 2), 4 * day: ("u", 3), 5 * day: ("u", 4)}
    assert not hasattr(m, "tally_known_runs") and not hasattr(m, "tally_lag"), "the run known at the order, and its minute's lag, are gone with it"
    # Predict's 跌 where the bot holds it (the row's "o": tally_summary from tally_official), an up fill at 49¢ whose own record kept none
    w = [{"s": 0, "e": five, "r": "u"}, {"s": five, "e": 2 * five, "r": "u"}]
    m.tally_summary(w, {five: "d"})  # (as tally_payload runs it, before the fills)
    got = m.tally_window_fills(w, [{"s": five, "up": 100.0, "down": 0.0, "price": 0.49, "result": "", "at": five - 60_000}])
    assert got[five]["o"] == "d" and abs(got[five]["pnl"] + 49.0) < 1e-9, got  # (1.154.84: +$51 — booked by the candles' 涨)
    sides = m.tally_fills(w, [{"s": five, "up": 100.0, "down": 0.0, "price": 0.49, "result": "", "at": five - 60_000}])
    assert (sides["up"]["decided"], sides["up"]["won"], sides["kline"]) == (1, 0, 0), sides
    # the texts say what the run is now
    assert "这一场开场前已经结束的最近几场，紧挨着的上一场到开场才结束、不算" in m.Bot.TALLY_STREAK_HEAD and "只按开场前已经出了结果的场次算" in m.JOURNAL_PAGE
    assert "下单那一刻" not in m.Bot.TALLY_STREAK_HEAD and "下单那一刻" not in m.JOURNAL_PAGE and "下单时前面连了几场" not in m.JOURNAL_PAGE
    assert "这一场开场前已经结束的最近几场，紧挨着的上一场不算" in m.JOURNAL_PAGE and "开场前最近结束的那一场平、没数据，或中间隔着休市" in m.JOURNAL_PAGE
    line = m.Bot.tally_verdict_line(known)
    assert "另有 1 场排在这段时间的最前面，前面连了几场要看更早的场次，没算进去" in line, line
    # ...and the several cards' text when none of their fills has a group yet: the windows left out are told of there too
    none = m.Bot.tally_cards_text(m.Bot, [], {"double": {"windows": 0}, "rest": {"windows": 0}, "pending": 0, "unknown": 2}, "近 7 天", [])
    assert none.endswith("没有可统计的（另有 2 场排在这段时间的最前面，前面连了几场要看更早的场次）") and none.count("\n") == 1, none


asyncio.run(pace_to_nothing())
asyncio.run(flipped_listing())
windows_pruned()
asyncio.run(offset_first())
who_asks()
asyncio.run(lock_for_all())
streak_as_known()
print("AUDIT5_MAIN_OK")
