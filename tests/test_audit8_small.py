"""1.155.18 — the sixth outside audit (12-09), its P3 items (the smaller ones): P3-01 the pre-open file's markets named while the
mode is off; P3-02 the day's P&L figure made afresh when a settled record's changes today and when the mode stops; P3-04 a redeem
of a multi-outcome market with an outcome number that is neither 1 nor 2 not sent, and a forget whose look-up failed says so;
P3-07 a salt under MAX_SALT, an order still working in any open status withdrawn from a decided market, a test's order left
resting looked after from the sync; P3-09 Telegram's bold always balanced; P3-10 the node's error words without the keys;
P3-11 the rollback journal and the rule taker's journal made private; P3-12 an export cell, a market link and the pages'
links; P3-14 a category answer that is no record, readers in line on a key, the receipt polled inside the keep-alive, a refused
topic forgotten, Yahoo's 0 and NaN, the watchdog's own clock, the docs on PREOPEN_US_HOURS. Fakes only, offline.

Run: python tests/test_audit8_small.py
"""
import asyncio
import json
import math
import os
import pathlib
import stat
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (FakeApi, make_bot, step, hsi …) without its suites
make_bot, tstep, hsi, TNOW, tworld, KEY, PA = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["world"], T["KEY"], T["PA"]
HSI_SLUG = T["HSI_SLUG"]
TID = f"{HSI_SLUG}|up|吃"


async def taker():
    """A 100-share taker on 恒生 涨 sent at TNOW (limit 50¢), open: the bot, its record (as test_audit8_live's)."""
    card = lambda at: hsi(0.70, [("0.45", "300")], [("0.50", "400")], at)
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare()
    tworld["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, card(TNOW))
    t = bot.sim_trades()[TID]
    assert t["live"]["state"] == "open" and t["order"] == 100.0, t["live"]
    return bot, t


# --- P3-01 -------------------------------------------------------------------------------------------------------------------------
async def the_file_names_the_modes_markets() -> None:
    """The pre-open mode switched off (after a crash, say) with an order of its own left on the book: its market was nobody's to
    the orphan sweep (only the running mode's ledger named it), taken for a manual order, never swept. Its file names it now."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "state.preopen.sqlite3")
        ledger = P.Ledger(path)
        ledger.save({"slug": "btc-updown-15m-1", "market_id": "777", "name": "BTC 15分", "accounted": True,
                     "orders": {"up": {"body": {"data": {"order": {"tokenId": "9001"}}}}}})
        ledger.close()
        bot = make_bot(PREOPEN_DB=path)
        assert bot.preopen is None and bot.config.preopen.db == path
        ids, tokens = bot.live_known_markets()
        assert ids.get("777") == "BTC 15分" and tokens.get("9001") == "BTC 15分", (ids, tokens)
        assert bot.live_known_markets() == (ids, tokens)  # (kept: the file is read once while it is unchanged)
        bot.preopen_file_named = (bot.preopen_file_named[0] - 1, *bot.preopen_file_named[1:])  # the file changed since
        assert bot.live_known_markets()[0].get("777") == "BTC 15分"
    assert make_bot().live_known_markets() == ({}, {})  # (no file: nothing, and nothing read)
    print("FILE_NAMES_THE_MODES_MARKETS_OK")


# --- P3-02 -------------------------------------------------------------------------------------------------------------------------
async def the_day_figure_made_afresh() -> None:
    """The rule taker keeps the day's P&L for PNL_FRESH_MS by live_pnl_epoch (with the settlements' count): a record settled today whose
    figure a later read changed, and the pre-open mode stopping (its day then counted from its file), moved the figure — and no epoch."""
    bot = make_bot()
    epoch = lambda: bot.__dict__.get("live_pnl_epoch", 0)
    trade = {"status": "settled", "payout": 0.0, "price": 0.5, "shares": 100.0, "settled": TNOW - 60_000, "live": {"events": []}}
    was = epoch()
    bot.live_note_late(trade, -40.0, TNOW)  # booked −$40 (80 shares), now −$50: settled today, counted whole — its figure moved
    assert epoch() == was + 1 and "late" not in trade, trade
    bot.live_note_late(trade, -50.0, TNOW)  # unchanged: nothing
    assert epoch() == was + 1
    closed = []
    bot.preopen = types.SimpleNamespace(keep_on_stop=False, stop=asyncio.Event(), ledger=types.SimpleNamespace(close=lambda: closed.append(1)))
    bot.preopen_task = None
    await bot.preopen_stop("测试")
    assert bot.preopen is None and closed == [1] and epoch() == was + 2
    print("DAY_FIGURE_MADE_AFRESH_OK")


# --- P3-04 -------------------------------------------------------------------------------------------------------------------------
async def a_redeem_of_no_outcome() -> None:
    """The neg-risk adapter's amounts are by outcome: an index set other than 1 or 2 read as the second's — the wrong side redeemed.
    Not sent; and a forget whose look-up of the transaction failed says so in its reply (it was let go in silence)."""
    chain = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, PA))
    sent = []

    async def rpc(method, params):
        sent.append(method)
        raise AssertionError("nothing is asked of the node")
    chain.rpc = rpc
    for index_set in (0, 3, 4):
        try:
            await chain.redeem("0x" + "c" * 64, index_set, 10 ** 18, True, False)
        except L.TxNotSent as error:
            assert "不是 1 或 2" in str(error), error
        else:
            raise AssertionError(index_set)
    assert sent == [], sent
    bot = make_bot()

    async def lookup(tx):
        raise m.RemoteError("HTTP 503: 节点不可用")
    bot.live.chain.lookup = lookup
    bot.store.put(f"{bot.REDEEM_SENT}55:1", {"tx": "0xfeed", "at": TNOW})
    said = await bot.live_redeem_forget(["55"])
    assert "已放掉市场 55" in said and "⚠️ 节点没能查到它的状态" in said and "HTTP 503" in said, said
    assert bot.store.items(f"{bot.REDEEM_SENT}55:") == []
    bot.store.put(f"{bot.REDEEM_SENT}56:1", {"tx": "0xbeef", "at": TNOW})

    async def unknown(tx):
        return "unknown"
    bot.live.chain.lookup = unknown
    said = await bot.live_redeem_forget(["56"])
    assert "已放掉市场 56" in said and "⚠️" not in said, said  # (read, and not known to the node: as before)
    print("REDEEM_OF_NO_OUTCOME_OK")


# --- P3-07 -------------------------------------------------------------------------------------------------------------------------
async def a_salt_an_open_status_and_a_tests_order() -> None:
    kept = L.random.SystemRandom

    class Top:
        def randint(self, low, high):
            return high
    L.random.SystemRandom = Top
    try:
        order = L.build_order(L.Wallet(KEY, 56, PA), "1", 10, 20, 200, 0)
    finally:
        L.random.SystemRandom = kept
    assert int(order["salt"]) == L.MAX_SALT - 1, order["salt"]  # under MAX_SALT, as the SDKs make it
    # an order the list still holds, PARTIALLY_FILLED, on a market already decided: withdrawn (only "OPEN" was)
    bot, t = await taker()
    st = t["live"]
    t["status"] = "settled"
    st["state"] = "done"
    bot.sim_save([(TID, t)])
    oid = st["order_id"]
    row = {"id": oid, "status": "PARTIALLY_FILLED", "amount": str(L.to_wei(100)), "amountFilled": str(L.to_wei(40))}
    bot.live_readopt([row], {oid: row}, {}, TNOW + 60_000)
    st = bot.sim_trades()[TID]["live"]
    assert st["state"] == "cancelling" and st["cancel_why"] == "市场已出结果，订单仍挂在 Predict 上", st
    # a test's order whose cancel went unconfirmed: looked up beside the sync, every LIVE_TEST_SWEEP_SECONDS, never beside a test
    bot = make_bot()
    await bot.live_prepare()
    looked = []

    async def leftovers(now_ms):
        looked.append(now_ms)
        return ["测试单 0x1 已撤"]
    bot.live_test_leftovers = leftovers
    await bot.live_sync(TNOW)
    assert getattr(bot, "live_test_sweeping", None) is None and looked == []  # nothing kept: nothing looked up
    bot.store.put(bot.LIVE_TEST_OPEN, {"d1": {"hash": "0x1", "expires": TNOW // 1000 + 600}})
    await bot.live_sync(TNOW + 1_000)
    await bot.live_test_sweeping
    assert looked == [TNOW + 1_000] and not bot.live_test_busy, looked
    await bot.live_sync(TNOW + 2_000)
    assert looked == [TNOW + 1_000], "not again before LIVE_TEST_SWEEP_SECONDS"
    bot.live_test_swept -= bot.LIVE_TEST_SWEEP_SECONDS + 1
    bot.live_test_busy = True  # a /live test is looking at them
    await bot.live_sync(TNOW + 3_000)
    assert looked == [TNOW + 1_000], "never beside a test"
    bot.live_test_busy = False
    await bot.live_sync(TNOW + 4_000)
    await bot.live_test_sweeping
    assert looked == [TNOW + 1_000, TNOW + 4_000], looked
    assert bot.live_test_sweeping not in bot.loose_tasks()  # (done: nothing left over at a stop)
    print("SALT_OPEN_STATUS_TESTS_ORDER_OK")


# --- P3-09, P3-10, P3-11, P3-12 ---------------------------------------------------------------------------------------------------
def words_and_files() -> None:
    b0, b1 = m.B0, m.B1
    assert m.to_html(f"{b0}恒生{b1} 涨") == "<b>恒生</b> 涨"
    assert m.to_html(f"{b1}a{b0}b") == "a<b>b</b>"                       # a close with nothing open: dropped; an open left: closed
    assert m.to_html(f"{b0}x{b0}y{b1}{b1}z") == "<b>xy</b>z"              # an open inside an open, a second close: dropped
    assert m.to_html("a < b & c") == "a &lt; b &amp; c"
    # the node's error words: no key in them, whoever shows them
    for error in ({"code": -32000, "message": "forbidden: x-api-key: sk_live_123456 not allowed"}, "upstream said X-Control-Key=abc123def"):
        text = L.rpc_error_text(error)
        assert "sk_live_123456" not in text and "abc123def" not in text and "[REDACTED]" in text, text
    assert "s3cr3t" not in m.redact_secrets('headers {"x-control-trust": "s3cr3t", "a": 1}')
    # the rollback journal and the rule taker's journal: the owner's alone
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "state.sqlite3")
        names = [path, f"{path}-journal", f"{path}.rule-orders"]
        for name in names:
            pathlib.Path(name).write_text("x")
            os.chmod(name, 0o644)
        m.private_state(path)
        assert [stat.S_IMODE(os.stat(name).st_mode) for name in names] == [0o600] * 3
    # the image: the tests run in a stage of their own, and the image that runs holds none of them
    docker = ROOT / "Dockerfile"
    if docker.exists():
        text = docker.read_text(encoding="utf-8")
        last = text[text.rindex("\nFROM "):]
        assert "AS test" in text and "COPY tests" in text and "COPY tests" not in last and "run_all.py" not in last, last
    # an export cell: a formula behind a byte-order mark, a NUL, a zero-width space, after a "|"; a "number" Python reads and a
    # spreadsheet app does not
    risky = ("﻿=1+1", "\x00=1+1", "​@SUM(A1)", "|cmd", "\t-1", "+inf", "-inf", "-nan", "+Infinity", "-1_0", "-1.5\n")
    assert [m.csv_safe(v) for v in risky] == ["'" + v for v in risky], [m.csv_safe(v) for v in risky]
    plain = ("-0.234568", "+3", "-5", "1e3", "-1.5e-05", " -1.5", " 12", "nan", "plain", "", "  ", 5, None, -3.5)
    assert [m.csv_safe(v) for v in plain] == list(plain), [m.csv_safe(v) for v in plain]
    # a market link: a dot segment is no market ("this folder", "one up" to a browser, written as %2e too)
    assert m.predict_url(".") == m.predict_url("..") == m.predict_url("", "B00EA") == ""
    assert m.predict_url("...") == m.PREDICT_SITE + "..." and m.predict_url("a.b", "R") == m.PREDICT_SITE + "a.b?ref=R"
    # the pages' links to other sites: no referrer (the policy header says so too)
    for page in (m.WEB_PAGE, m.JOURNAL_PAGE, m.CONTROL_PAGE):
        assert 'rel="noopener"' not in page and 'rel="noopener noreferrer"' in page
    print("WORDS_AND_FILES_OK")


# --- P3-14 -------------------------------------------------------------------------------------------------------------------------
async def a_category_answer_that_is_no_record() -> None:
    """An answer under HTTP 200 that is no category's record (an error in an envelope, null, a list) read as "not listed": a window
    known listed was put aside for a minute. A failed read now; a record with no market in it yet is still "not listed"."""
    class Api:
        def __init__(self, answer):
            self.answer = answer

        async def call(self, method, path, **kwargs):
            return self.answer

        async def market(self, mid):
            raise AssertionError("no details read")
    for bad in ({"success": False, "message": "Too many requests"}, None, [], "busy", {"data": []}, {"success": True, "data": {}}):
        try:
            await P.category_market(Api(bad), "btc-updown-15m-1")
        except m.RemoteError as error:
            assert "类别记录" in str(error), error
        else:
            raise AssertionError(bad)
    assert await P.category_market(Api({"success": True, "data": {"slug": "s", "markets": []}}), "s") is None
    print("CATEGORY_NO_RECORD_OK")


async def readers_in_line() -> None:
    """Every read waiting on a key slept for the same deficit: each token let out woke every one of them, one got it, the rest
    slept again — n²/2 wake-ups for n reads. In line now: one sleeper, the others behind it, in the order they came."""
    kept = m.PREDICT_PACING
    m.PREDICT_PACING = True
    try:
        pacer = m.PredictPacer(6000)  # 100 a second, empty
        refills, real = [0], pacer.refill

        def counting():
            refills[0] += 1
            real()
        pacer.refill = counting
        order, n = [], 40

        async def reader(i):
            await pacer.take()
            order.append(i)
        began = time.monotonic()
        await asyncio.gather(*(reader(i) for i in range(n)))
        assert order == list(range(n)), order
        assert refills[0] <= 4 * n, refills[0]  # (before: ~n²/2, 800 here)
        assert time.monotonic() - began >= (n - 1) / 100 * 0.9  # (the pace as it was)
        assert len(pacer.waits) == n and pacer.waited_last()[0] == n  # (each one's wait, its turn in line included: /diag 等节拍)
        # an order or a cancel still passes the reads waiting; the trader's read still passes the feed's low ones
        pacer.tokens, pacer.at = 0.0, time.monotonic()
        seen = []

        async def one(name, **kind):
            await pacer.take(**kind)
            seen.append(name)
        await asyncio.gather(one("feed", low=True), one("read"), one("read2"), one("order", write=True))
        assert seen[0] == "order" and seen.index("read") < seen.index("feed"), seen
    finally:
        m.PREDICT_PACING = kept
    print("READERS_IN_LINE_OK")


async def small_ones() -> None:
    # the receipt polled inside the window a POST reuses its connection in
    assert L.Chain.RECEIPT_POLL_SECONDS <= m.KEEPALIVE_POST_IDLE_SECONDS - 0.4, L.Chain.RECEIPT_POLL_SECONDS
    # a refused topic no longer wanted is forgotten; one still wanted is kept (asked for again after the retry wait)
    stream = m.PredictStream(types.SimpleNamespace())
    frames = []

    class Ws:
        async def send(self, text):
            frames.append(json.loads(text))
    stream.wanted = {"1": ("k1", False)}
    stream.refused = {"1": ("拒绝", time.monotonic()), "2": ("拒绝", time.monotonic())}
    await stream.sync(Ws())
    assert set(stream.refused) == {"1"} and frames == [], (stream.refused, frames)
    # Yahoo's sleeping symbol: 0 and NaN are no price
    raw = json.dumps({"chart": {"error": None, "result": [{"meta": {"regularMarketPrice": 0, "regularMarketTime": 1_700_000_000, "gmtoffset": 0},
                      "timestamp": [1, 2, 3, 4], "indicators": {"quote": [{"open": [1.5, 0, 2.0, float("nan")], "high": [1.6, 0, 2.1, 3.0],
                                                                         "low": [1.4, 0, 1.9, 2.0], "close": [1.5, 0, float("nan"), 2.5]}]}}]}}).encode()
    meta, bars = m.parse_yahoo_chart(raw)
    assert meta["price"] is None and bars == [(1000, 1.5, 1.6, 1.4, 1.5), (4000, None, 3.0, 2.0, 2.5)], (meta, bars)
    meta, _ = m.parse_yahoo_chart(raw.replace(b'"regularMarketPrice": 0', b'"regularMarketPrice": NaN'))
    assert meta["price"] is None
    meta, _ = m.parse_yahoo_chart(raw.replace(b'"regularMarketPrice": 0', b'"regularMarketPrice": 101.25'))
    assert meta["price"] == 101.25 and meta["time_ms"] == 1_700_000_000_000
    # the docs on PREOPEN_US_HOURS say what the code does: an unknown word is regular
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_US_HOURS": "全天"})
    assert cfg.preopen.us_hours == "regular"
    for name in (".env.example", "PREOPEN.md"):
        doc = ROOT / name
        if doc.exists():
            text = doc.read_text(encoding="utf-8")
            assert "写错按 23h" not in text and "Any other value is read as 23h" not in text, name
    print("SMALL_ONES_OK")


async def the_watchdog_keeps_its_own_clock() -> None:
    """A wall clock set forward past WATCHDOG_SECONDS (an NTP step) ended a healthy process; the watchdog's stamps are monotonic."""
    kept = m.WATCHDOG_SECONDS
    m.WATCHDOG_SECONDS = 5

    async def wait(seconds):
        await asyncio.sleep(min(seconds, 0.01))
    try:
        bot = types.SimpleNamespace(stopping=asyncio.Event(), wait=wait, WATCHDOG_TICK=0.01, disk_watch=lambda now: None, stall_watch=lambda now: None,
                                    market=types.SimpleNamespace(now_ms=lambda: 0), started=time.time() - 3600, last_cycle=time.time() - 3600,
                                    started_mono=time.monotonic(), last_cycle_mono=time.monotonic())
        task = asyncio.create_task(m.Bot.watchdog(bot))
        await asyncio.sleep(0.1)
        assert not task.done(), "the wall clock an hour on: nothing ends"
        bot.started_mono = bot.last_cycle_mono = time.monotonic() - 10  # ten seconds with no cycle begun, by the clock that does not jump
        await asyncio.wait_for(task, 1)
    finally:
        m.WATCHDOG_SECONDS = kept
    print("WATCHDOG_OWN_CLOCK_OK")


async def run() -> None:
    await the_file_names_the_modes_markets()
    await the_day_figure_made_afresh()
    await a_redeem_of_no_outcome()
    await a_salt_an_open_status_and_a_tests_order()
    words_and_files()
    await a_category_answer_that_is_no_record()
    await readers_in_line()
    await small_ones()
    await the_watchdog_keeps_its_own_clock()


if __name__ == "__main__":
    asyncio.run(run())
    print("AUDIT8_SMALL_OK")
