"""1.155.25 — the review page's data made a slice at a time, and the page reading it by itself (the owner, 12-16: "现在打开复盘
切换过来网页，要手动刷新网页，数据才会变动").

A build of the review's data walked every record on the bot's one event loop — seconds, nothing placed or withdrawn meanwhile —
so it was rationed (a body kept a hundred times what it cost: five to ten minutes), and the page polled every five minutes,
read on coming back only when its last good read was over a minute old and never tried a failed read again. Now:

  * the heavy figures are made ahead of the build in slices (main.Steps: a worker that runs only while its caller stands still,
    changing over at pause points), the loop's turn between any two — the body is the same, byte for byte, as one built in one
    piece, and the build itself finds everything made (no "miss");
  * a warm-up is one a body whoever asks; it keeps out of the rule taker's stretch and a pre-open cancel's way, is done again
    once when the archive or the day moved under it, and lets go of what it made — and the collector — however it ends;
  * a request without the control key sets nothing counting; the page's first read (soft=1) is shown what is kept at once
    while the new body is made (X-Warming), and every answer says how long it stays kept (X-Kept-Seconds);
  * the page plans its next read by that, tries a failed read again, and reads at once — when a newer body can be had — as the
    tab is shown again, the window focused, the device back online or the page restored from the browser's history.

Offline. The page's part runs in Chromium when Playwright is there.

Run: python tests/test_review_refresh.py
"""
import asyncio
import contextlib
import datetime as dt
import gc
import json
import logging
import os
import pathlib
import random
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import live as L  # noqa: E402
import main as m  # noqa: E402
import preopen as P  # noqa: E402

BJ = m.BEIJING
NOW = int(dt.datetime(2026, 12, 16, 10, 2, 30, tzinfo=BJ).timestamp() * 1000)  # a Wednesday morning
TOKEN = "t" * 24
KEY = "demo-key-123456"
PATH = f"/p/{TOKEN}/journal.json"
WEI = 10 ** 18
rnd = random.Random(20261216)


# --- main.Steps: a run a slice at a time ---------------------------------------------------------------------------------------------
def steps_unit() -> None:
    assert m.PAUSE is None
    m.pause()  # (no stepped run: nothing)
    items = [1, 2, 3]
    assert m.paced(items) is items, "outside a stepped run a walk is the list itself: nothing added"
    pace, m.PACE = m.PACE, 3
    try:
        seen: list = []
        threads: list = []

        def make() -> str:
            threads.append(threading.current_thread().name)
            walk = m.paced(list(range(10)))
            assert isinstance(walk, m.Paced) and len(walk) == 10 and walk[4] == 4 and m.paced(walk) is walk
            for i in walk:
                seen.append(i)
            return "made"
        run = m.Steps(make)
        assert not run.done and run.thread is None, "nothing runs before the first step"
        with contextlib.suppress(RuntimeError):
            run.result()
            raise AssertionError("a result before the end")
        assert run.step(0.0) is False and seen == [0, 1, 2] and m.PAUSE is None, (seen, m.PAUSE)  # to the first pause point
        assert run.step(0.0) is False and seen == [0, 1, 2, 3, 4, 5]
        still = list(seen)
        time.sleep(0.02)
        assert seen == still, "between two slices the worker stands at its pause point"
        assert run.step(0.0) is False and seen == list(range(9))
        assert run.step(0.0) is True and seen == list(range(10)) and run.result() == "made" and run.step(0.0) is True
        assert run.slices == 4 and run.spent > 0 and 0 < run.longest <= run.spent, (run.slices, run.spent, run.longest)
        assert threads == ["review-steps"] and threading.current_thread().name != "review-steps"
        run.thread.join(2)
        assert not run.thread.is_alive()
        # a slice with time to spare goes on past the pause points
        seen.clear()
        run = m.Steps(make)
        assert run.step(60.0) is True and seen == list(range(10)) and run.slices == 1
        # what it raises is the caller's, at result()
        def bad() -> None:
            m.pause()
            raise ValueError("boom")
        run = m.Steps(bad)
        assert run.step(0.0) is False and run.step(0.0) is True and isinstance(run.error, ValueError) and m.PAUSE is None
        try:
            run.result()
            raise AssertionError("result() swallowed the error")
        except ValueError as error:
            assert str(error) == "boom"
        # closed midway: the worker unwinds from its pause point — its finally runs, an "except Exception" does not catch it
        marks: list = []

        def long() -> None:
            try:
                for i in m.paced(list(range(100))):
                    try:
                        marks.append(i)
                    except Exception:  # (never: StepsDropped is no Exception — it passes through every such handler)
                        marks.append("swallowed")
            finally:
                marks.append("unwound")
        run = m.Steps(long)
        assert run.step(0.0) is False and marks == [0, 1, 2]
        run.close()
        run.thread.join(2)
        assert run.done and run.dropped and not run.thread.is_alive() and marks == [0, 1, 2, "unwound"] and run.error is None, marks
        run.close()  # (again: nothing)
        # closed before its first step: nothing ever runs
        ran: list = []
        run = m.Steps(lambda: ran.append(1))
        run.close()
        assert run.thread is None and run.step(0.0) is True and ran == [] and run.result() is None
        # the worker sees the request's own context (the forced flag, the kept seconds) as it was when the run was made
        token = m.WEB_FORCE.set(True)
        try:
            run = m.Steps(lambda: m.WEB_FORCE.get())
        finally:
            m.WEB_FORCE.reset(token)
        assert run.step(1.0) is True and run.result() is True and not m.WEB_FORCE.get()
        # a pause hook that was there before the step is back after it (a run inside a run's slice)
        m.PAUSE = outer = lambda: None
        try:
            run = m.Steps(lambda: m.pause())
            run.step(1.0)
            assert m.PAUSE is outer
        finally:
            m.PAUSE = None
        assert P.Steps is m.Steps and P.pause is m.pause and P.paced is m.paced and P.StepsDropped is m.StepsDropped, "one set of primitives"
        assert issubclass(m.StepsDropped, BaseException) and not issubclass(m.StepsDropped, Exception)
    finally:
        m.PACE = pace
    another_thread()
    print("steps ok")


def another_thread() -> None:
    """1.155.50: a pause point reached on a thread that is not the run's own — since 1.155.49 the archive's counts are made on one, through
    the same walks — is no pause at all: the caller never goes on beside its worker, and the other thread never stands still."""
    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    try:
        inside, beside, stop, walked = [False], [], threading.Event(), [0]

        def work() -> None:
            for _ in range(200):
                inside[0] = True
                until = time.perf_counter() + 0.0003
                while time.perf_counter() < until:
                    pass
                inside[0] = False
                m.pause()

        def other() -> None:
            while not stop.is_set():
                m.pause()
                walked[0] += 1
        thread = threading.Thread(target=other, daemon=True)
        run = m.Steps(work)
        thread.start()
        while not run.step(0.0001):
            if inside[0]:
                beside.append(run.slices)
        run.close()
        before = walked[0]
        time.sleep(0.01)
        assert walked[0] > before, "the other thread goes on after the run's last slice"
        stop.set()
        thread.join(5)
        assert not thread.is_alive(), "the other thread never came back from a pause point that was not its own"
        assert not beside, f"the caller went on beside its worker {len(beside)} times"
        assert run.slices >= 100 and run.done and run.error is None and m.PAUSE is None, run.slices
    finally:
        sys.setswitchinterval(switch)


# --- a real account's bot with pre-open records and model-trader records ---------------------------------------------------------------
class Clock:
    config = None

    def __init__(self) -> None:
        self.now = NOW

    def now_ms(self) -> int:
        return self.now


class FakeApi:
    def __init__(self) -> None:
        self.jwt, self.jwt_exp, self.auth_error, self.lookup = "t", 0, "", ""
        self.open, self.closed, self.calls, self.positions_rows, self.markets = {}, {}, [], [], {}

    async def ensure_auth(self) -> None:
        pass

    async def market(self, mid):
        return self.markets[str(mid)]

    async def remove_orders(self, ids):
        return {"removed": [], "noop": list(ids)}

    async def orders(self, status="OPEN", **params):
        return []

    async def order(self, oid, hash_=""):
        return None

    async def positions(self):
        return []


class FakeChain:
    async def usdt_balance(self, owner=None):
        return 3812 * WEI

    async def bnb_balance(self, owner=None):
        return 10 ** 17

    async def allowance(self, key, owner=None):
        return 10 ** 30


CARDS = (("BTC-5M", "BTC 5分涨跌", 5, ((0.47, 30), (0.43, 160), (0.40, 160))), ("ETH-15M", "ETH 15分涨跌", 15, ((0.46, 30), (0.45, 40))),
         ("NVDA-15M", "英伟达 15分涨跌", 15, ((0.47, 30), (0.43, 160))), ("XAU-15M", "黄金 15分涨跌", 15, ((0.47, 30), (0.43, 160))))


def hhmm(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, BJ).strftime("%H:%M")


def preopen_rows() -> list[dict]:
    """A day and a half of finished windows (a fill here and there) and the next day's quotes, four cards."""
    rows: list[dict] = []
    first = NOW - 36 * 3_600_000
    for key, name, minutes, ladder in CARDS:
        step = minutes * 60_000
        start = first - first % step
        while start < NOW + 20 * 3_600_000:
            past, ended = start - 60_000 < NOW, start + step + 120_000 < NOW
            result = rnd.choice(("up", "down")) if ended else ""
            payout = {"up": 1.0, "down": 0.0}.get(result)
            for level, (price, shares) in enumerate(ladder):
                rate = 0.15 / (1 + level * 0.3)
                up = shares if past and rnd.random() < rate else 0
                down = shares if past and rnd.random() < rate else 0
                pnl = (payout - price) * up + ((1 - payout) - price) * down if payout is not None and (up or down) else 0.0
                orders = {side: {"state": "final" if past else "open", "filled": float(f), "order_id": str(900000 + len(rows) * 2 + (side == "down")),
                                 "hash": "0x%064x" % (len(rows) * 2 + (side == "down")), **({"fill_ms": start - rnd.randrange(3, 900) * 1000} if f else {})}
                          for side, f in (("up", up), ("down", down))}
                rows.append({"slug": f"{key.lower()}-{start // 1000}" + (f"#{level}" if level else ""), "key": key, "name": f"{name} {hhmm(start)}",
                             "start_ms": start, "end_ms": start + step, "cancel_ms": start - 3000, "expires": start // 1000 - 2,
                             "market_id": str(60000 + len(rows)), "day": dt.datetime.fromtimestamp(start / 1000, BJ).date().isoformat(),
                             "phase": "closed" if past else "active", "accounted": ended, "result": result, "pnl": pnl,
                             "price": str(price), "shares": str(shares), "level": level, "attempt": 0, "created_ms": start - 86_000_000, "orders": orders})
            start += step
    return rows


def trade(i: int, opened: int) -> dict:
    item, key = rnd.choice((("恒生指数", "HSI"), ("上证指数", "SSE"), ("KOSPI", "KOSPI"), ("长鑫 CXMT｜CXMTUSDT", "CXMTUSDT")))
    maker, side = rnd.random() < 0.7, rnd.choice(("up", "down"))
    price = round(rnd.uniform(0.2, 0.8), 2)
    fair = min(0.97, price + rnd.uniform(0.02, 0.1))
    settled = rnd.random() < 0.4
    shares = float(rnd.choice((30, 50, 100)))
    t = {"v": 2, "market": f"dm{i}", "slug": f"demo-market-{i}", "market_id": str(40000 + i), "item": item, "kind": "close", "key": key, "side": side,
         "label": ("挂" if maker else "吃") + ("涨" if side == "up" else "跌"), "maker": maker, "fair": fair, "opened": opened, "settle": {}, "order": shares,
         "fills": [], "revisions": [], "entry": {}, "version": {"code": m.VERSION}, "price": price, "signal": fair - price, "edge": fair - price,
         "shares": shares, "status": "settled" if settled else "cancelled", "filled": None, "live": {"state": "done", "order_id": str(770000 + i), "events": []}}
    if settled:
        t.update(filled=opened + 30_000, fill_fair=fair, payout=1.0 if rnd.random() < price + 0.03 else 0.0, settled=opened + 3_600_000, confirm="confirmed")
    else:
        t.update(shares=0.0, note="撤单", withdrawn={"at": opened + 40_000, "why": "买1 被顶到 46.0¢，改挂 47.0¢", "unfilled": shares})
    return t


async def make_bot(tmp: str, trades: int = 160):
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "WEB_CONTROL_KEY": KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k", "SIM_MARKETS": "all",
           "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREOPEN_15M": "on", "PREOPEN_DB": str(pathlib.Path(tmp, "preopen.db")),
           "PREOPEN_MARKETS": "btc5,eth", "PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "30", "PREOPEN_LEVELS": "43x160,40x160",
           "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "2", "PREOPEN_AHEAD_MINUTES": "1440"}
    bot = L.LiveBot(m.Config.from_env(env), m.Store(":memory:"), Clock(), None)
    bot.live.api, bot.live.chain = FakeApi(), FakeChain()
    for i in range(trades):
        t = trade(i, NOW - (trades - i) * 900_000)
        bot.store.put(f"sim:{t['market']}|{t['side']}|{'挂' if t['maker'] else '吃'}", t)
    with contextlib.suppress(Exception):
        await bot.live_prepare()
    controller = P.Controller(bot)
    controller.ledger.save_many(preopen_rows())
    bot.preopen = controller
    web = m.WebServer(bot, 0, TOKEN)
    bot.web = web
    bot.sim_trades()
    return bot, web


def strip(body: bytes) -> dict:
    """A review body without its clock: what two builds of the same records must agree on."""
    payload = json.loads(body)
    for key in ("server_ms", "generated_at"):
        payload.pop(key, None)
    return payload


QUERIES = (("list", ""), ("cards today", "cards=1&range=today"), ("cards 7d", "cards=1&range=7d"), ("ev today", "ev=1&range=today"), ("ev 7d", "ev=1&range=7d"),
           ("levels picked", "levels=1&range=7d&cards=BTC-5M,ETH-15M"), ("weekend", "weekend=1"), ("all", "all=1"))


def name_of(web, query: str) -> str:
    plan: dict = {}
    web.journal_json(query, plan)
    return plan["name"]


class Jobs:
    """The warm-up jobs a bot makes, kept for the checks (its review_warm wrapped)."""

    def __init__(self, bot) -> None:
        self.bot, self.made, self.plain = bot, [], bot.review_warm
        bot.review_warm = self.make

    def make(self, parts):
        job = self.plain(parts)
        self.made.append(job)
        return job

    def undo(self) -> None:
        self.bot.review_warm = self.plain


async def the_same_bodies() -> None:
    """Every body of the review's data made by a warm-up is the one a build in one piece gives; the build after the slices makes
    nothing itself; the loop has its turn between any two slices."""
    pace, m.PACE = m.PACE, 16  # (pause points every 16 items: hundreds of slices over these few thousand records)
    with tempfile.TemporaryDirectory() as tmp:
        bot, web = await make_bot(tmp)
        web.WARM_STEP_S = 0.0  # (a slice: to the worker's very next pause point)
        jobs = Jobs(bot)
        holders = m.GC_WATCH.holders
        try:
            assert web.warm_line() == "", "nothing said in /diag before the first warm-up"
            for label, query in QUERIES:
                name = name_of(web, query)
                web.cache.clear(); web.built.clear()
                status, _, plain = web.journal_json(query)
                assert status == 200, (label, status)
                web.cache.clear(); web.built.clear()
                bot.preopen.ledger.shifts.clear()  # (1.155.58: the sums the build in one piece left are not found made — the slices make their own)
                misses, made, ticks = getattr(bot, "review_misses", 0), web.warms[0], [0]

                async def tick() -> None:
                    while True:
                        await asyncio.sleep(0)
                        ticks[0] += 1
                pulse = asyncio.ensure_future(tick())
                await web.warm_for(PATH, query)
                pulse.cancel()
                job = jobs.made[-1]
                assert name in web.cache and web.warms[0] == made + 1, (label, web.warms)
                built = web.built[name]
                status, _, warm = web.journal_json(query)
                assert status == 200 and web.built[name] == built, f"{label}: the route found the body kept — no second build"
                assert strip(plain) == strip(warm), f"{label}: the stepped body is not the one a build in one piece gives"
                assert getattr(bot, "review_misses", 0) == misses, f"{label}: the build made a figure itself"
                assert job.closed and not job.quotes[1] and not job.kept and m.GC_WATCH.holders == holders and gc.isenabled(), label
                job.steps.thread.join(2)
                assert job.steps.done and not job.steps.thread.is_alive() and job.steps.slices >= (20 if not query else 3), (label, job.steps.slices)
                assert ticks[0] >= job.steps.slices - 2, f"{label}: {ticks[0]} turns of the loop for {job.steps.slices} slices"
                assert web.warms[3] == job.spent and web.warms[2] >= job.longest > 0
                assert web.warming == {} or all(t.done() for t in web.warming.values())
            line = web.warm_line()
            assert line.startswith(f"本次启动分段预算 {len(QUERIES)} 次；单段最长占主循环 ") and "放弃" not in line and "⚠️" not in line, line
            assert any(text.startswith("📑 复盘数据：本次启动分段预算") for text in bot.diag_state(NOW)), "/diag's line"
            # what the plan leaves out the build makes itself — counted and said (the check above means something)
            web.cache.clear(); web.built.clear()
            name = name_of(web, "")
            job = bot.review_warm([("today",)])
            while not job.step(1.0):
                pass
            assert job.fits()
            before = getattr(bot, "review_misses", 0)
            logged: list = []
            handler = logging.Handler()
            handler.emit = lambda record: logged.append(record.getMessage())
            m.LOG.addHandler(handler)
            try:
                plan: dict = {}
                web.journal_json("", plan)
                body = web.cached(name, plan["build"], job)
            finally:
                m.LOG.removeHandler(handler)
                job.close()
            assert bot.review_misses > before and strip(body) == strip(web.journal_json("")[2])
            assert any("有一块统计没提前分段算好" in text for text in logged), logged
            assert "⚠️ 有 " in web.warm_line() and "在主循环里现算了" in web.warm_line()
            assert m.GC_WATCH.holders == holders and gc.isenabled()
        finally:
            jobs.undo()
            m.PACE = pace
    print("the same bodies ok")


async def without_the_counts() -> None:
    """1.155.50: right after a start the archive's counts are not made yet: the review is the working records' alone, and said — made in the
    slices too (it was the one figure left to the build: 0.9 s of the event loop at 43,000 records). A small archive is the build's to read."""
    with tempfile.TemporaryDirectory() as tmp:
        bot, web = await make_bot(tmp)
        web.WARM_STEP_S = 0.0
        plain, made = P.review, []
        P.review = lambda *a, **k: (made.append(threading.current_thread().name), plain(*a, **k))[1]
        bot.preopen_share_now = lambda rows: None  # (as while the keeper counts)
        try:
            name = name_of(web, "")
            for walk, many, ahead in ((2_000, 9_000, True), (2_000, -1, True), (2_000, 40, False)):
                bot.PREOPEN_ARCHIVE_WALK, bot.preopen_archive_rows = walk, lambda many=many: many
                web.cache.clear(); web.built.clear(); made.clear()
                body = web.journal_json("")[2]
                assert len(made) == 1 and made[0] != "review-steps", made
                note = (json.loads(body)["analysis"]["preopen"] or {}).get("archive_note") or ""
                assert (("归档的 9,000 条旧记录" if many > 0 else "归档的旧记录") in note) if ahead else not note, note
                web.cache.clear(); web.built.clear(); made.clear()
                misses = getattr(bot, "review_misses", 0)
                await asyncio.sleep(0)  # (the warm-up before it given back by its name: a loop's turn after its end — asked in that very turn, the ended one was found)
                await web.warm_for(PATH, "")
                assert name in web.cache and getattr(bot, "review_misses", 0) == misses
                assert made == (["review-steps"] if ahead else [threading.current_thread().name]), (many, made)
                assert strip(web.journal_json("")[2]) == strip(body), many
            # the counts come ready under the slices: begun again with them, nothing of the short figures left
            share = P.archive_share(bot.preopen.ledger, list(bot.preopen.ledger.rows.values()))
            bot.preopen_archive_rows = lambda: 9_000
            job = bot.review_warm([("review",)])
            while not job.step(1.0):
                pass
            assert "preopen-bare" in job.kept and "preopen" not in job.kept
            del bot.preopen_share_now
            bot.preopen_share = share
            assert not job.fits(), "the counts changed under the slices"
            job.close()
            job = bot.review_warm([("review",)])
            while not job.step(1.0):
                pass
            assert "preopen" in job.kept and "preopen-bare" not in job.kept and job.fits()
            job.close()
        finally:
            P.review = plain
    print("without the counts ok")


async def the_memo() -> None:
    """review_part: once a build, over the very objects it was made of; the inputs kept by a stepped build alone."""
    with tempfile.TemporaryDirectory() as tmp:
        bot, web = await make_bot(tmp, trades=20)
        calls: list = []
        make = lambda: calls.append(1) or len(calls)
        assert bot.review_part(("x",), make) == 1 and bot.review_part(("x",), make) == 2, "outside a build: made each time"
        a, b = [1, 2], [1, 2]
        with bot.review_scope():
            calls.clear()
            assert bot.review_part(("x",), make, (a,)) == 1 and bot.review_part(("x",), make, (a,)) == 1 and len(calls) == 1
            assert bot.review_part(("x",), make, (b,)) == 2, "an equal list that is another object: made again"
            assert bot.review_part(("x",), make, (b,)) == 2 and bot.review_part(("x",), make, (b, a)) == 3
            assert bot.review_part(("y",), make) == 4 and bot.review_part(("y",), make) == 4
            # stepped-only figures are made every time in a build in one piece (an /export 全部 shares one scope among its files)
            n = len(calls)
            assert bot.review_part(("in",), make, stepped=True) == n + 1 and bot.review_part(("in",), make, stepped=True) == n + 2
            first, second = bot.journal_inputs(), bot.journal_inputs()
            assert first[2] is not second[2], "the records read anew at each asking in a plain build"
            assert not getattr(bot, "review_misses", 0), "no miss is counted in a build that was not warmed"
        assert bot.review_held() is None
        job = L.ReviewWarm(bot, [("model",), ("today",)])
        try:
            with bot.review_scope(job):
                first, second = bot.journal_inputs(), bot.journal_inputs()
                assert first is second and first[2] is second[2], "a stepped build's inputs: read once, the slices' and the build's the same"
                calls.clear()
                assert bot.review_part(("in",), make, stepped=True) == 1 and bot.review_part(("in",), make, stepped=True) == 1
            assert bot.review_held() is None and job.kept.get("stepped") is True and "warmed" not in job.kept
            assert not job.fits(), "not before its last slice"
            while not job.step(1.0):
                pass
            assert job.fits() and job.kept.get("warmed") is True
            # 1.155.55: a setting saved under the slices withdrew resting pairs: not theirs to stand for — but in the last go
            bot.preopen.ledger.taken_off += 2
            assert not job.fits() and job.fits(last=True)
            bot.preopen.ledger.taken_off -= 2
            assert job.fits()
            bot.preopen.ledger.levels_moved += 1
            assert not job.fits() and not job.fits(last=True), "a record moved to another key: never"
            bot.preopen.ledger.levels_moved -= 1
        finally:
            job.close()
        assert job.closed and not job.kept and not job.quotes[1] and not job.fits(), "closed: nothing of it stands"
        # the paper bot: no scope, no memo, no warm-up
        paper = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                      m.Store(":memory:"), Clock(), None)
        calls.clear()
        with paper.review_scope():
            assert paper.review_part(("x",), make, (a,)) == 1 and paper.review_part(("x",), make, (a,)) == 2
        assert paper.review_warm([("today",), ("model",)]) is None and paper.review_held() is None
        # no pre-open mode, or no record of it: nothing to make ahead
        held, bot.preopen = bot.preopen, None
        assert bot.review_warm([("today",)]) is None
        bot.preopen = held
        assert bot.review_warm([]) is None
        rows, held.ledger.rows = held.ledger.rows, {}
        assert bot.review_warm([("today",)]) is None
        held.ledger.rows = rows
        assert m.GC_WATCH.holders == 0 and gc.isenabled()
    print("the memo ok")


async def get(port: int, target: str, key: str = KEY, extra: str = "") -> tuple[int, dict, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {target} HTTP/1.1\r\nHost: x\r\n{('X-Control-Key: ' + key + chr(13) + chr(10)) if key else ''}{extra}\r\n".encode())
    await writer.drain()
    raw = await asyncio.wait_for(reader.read(), 30)
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    return int(lines[0].split()[1]), {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}, body


async def over_http() -> None:
    """The request's road: the key first; the answer's X-Kept-Seconds; the page's first read shown what is kept while the new body
    is made; the rule taker's stretch; a warm-up waited out or given up; one that moved under its slices done again."""
    pace, m.PACE = m.PACE, 128
    with tempfile.TemporaryDirectory() as tmp:
        bot, web = await make_bot(tmp)
        # (slices of the server's own length — a few hundred a warm-up — and the rule taker's stretch seen at every one: busy()
        # walks the pending quotes, 0.2 ms here; asked at each of tens of thousands of slices it was most of this check's time)
        web.WARM_POLL_S, web.BUSY_SEEN_S = 0.005, 0.0
        jobs = Jobs(bot)
        builds: list = []
        plain_payload = bot.journal_payload
        bot.journal_payload = lambda *a, **k: builds.append(1) or plain_payload(*a, **k)
        port = await web.start()
        target = PATH
        try:
            # --- no key, a wrong key: refused before anything is made --------------------------------------------------------------
            for key, said in (("", "需要控制口令"), ("wrong-key-000", "口令错误")):
                status, heads, body = await get(port, target, key)
                assert status == 403 and said in json.loads(body)["message"] and "x-kept-seconds" not in heads and "x-warming" not in heads, (status, heads)
            assert jobs.made == [] and builds == [] and web.warming == {} and "journal.json" not in web.cache, "nobody without the key sets the bot counting"
            assert sum(len(v) for v in web.control_failures.values()) == 1, f"the wrong key counted once: {web.control_failures}"
            # --- the right key: made in slices, kept, said how long -----------------------------------------------------------------
            status, heads, first = await get(port, target)
            assert status == 200 and "x-warming" not in heads and 30 <= int(heads["x-kept-seconds"]) <= 600, heads
            assert len(jobs.made) == 1 and web.warms[:2] == [1, 0] and builds == [1], (jobs.made, web.warms, builds)
            status, heads, again = await get(port, target)
            assert status == 200 and again == first and len(jobs.made) == 1 and builds == [1] and 0 < int(heads["x-kept-seconds"]) <= 600
            # ...by what it cost: the slices' seconds times WARM_KEEP_FACTOR over the build's own times HEAVY_KEEP_FACTOR, HEAVY_KEEP_MAX_S at the most
            for warm_factor, heavy_factor, want in ((1e9, 0.0, 600), (0.0, 0.0, 30), (0.0, 1e9, 600)):
                web.cache.clear(); web.built.clear()
                web.WARM_KEEP_FACTOR, web.HEAVY_KEEP_FACTOR = warm_factor, heavy_factor
                status, heads, _ = await get(port, target)
                assert status == 200 and int(heads["x-kept-seconds"]) == want, (warm_factor, heavy_factor, heads)
            web.WARM_KEEP_FACTOR, web.HEAVY_KEEP_FACTOR = m.WebServer.WARM_KEEP_FACTOR, m.WebServer.HEAVY_KEEP_FACTOR
            # other answers carry neither header
            status, heads, _ = await get(port, f"/p/{TOKEN}/data.json")
            assert status == 200 and "x-kept-seconds" not in heads and "x-warming" not in heads, heads
            status, heads, _ = await get(port, f"/p/{TOKEN}/journal")
            assert status == 200 and "x-kept-seconds" not in heads

            # --- the page's first read (soft=1): the kept body at once while a warm-up runs, X-Warming; then the new one --------------
            def expire(name: str = "journal.json") -> bytes:
                kept = web.cache[name][1]
                web.cache[name] = (time.monotonic() - 1.0, kept)
                bot.preopen.ledger.shifts.clear()  # (1.155.58: with the sums kept there would be next to nothing left to make in slices)
                return kept
            status, heads, fresh = await get(port, target + "?soft=1")
            assert status == 200 and "x-warming" not in heads and int(heads["x-kept-seconds"]) > 0, "kept and not due: served as it is"
            old = expire()
            hold = {"on": True, "spins": 0}
            plain_make = jobs.make

            def held_job(parts):
                job = plain_make(parts)
                plain_step = job.step

                def step(seconds):
                    if hold["on"]:  # (the slices stand still: the warm-up is under way for as long as the check needs)
                        hold["spins"] += 1
                        return False
                    return plain_step(seconds)
                job.step = step
                return job
            bot.review_warm = held_job
            made, n_builds = len(jobs.made), len(builds)
            status, heads, body = await get(port, target + "?soft=1")
            assert status == 200 and body == old and heads.get("x-warming") == "1" and heads["x-kept-seconds"] == "0", heads
            assert len(jobs.made) == made + 1 and len(builds) == n_builds and "journal.json" in web.warming and not web.warming["journal.json"].done()
            # a second soft read meanwhile: the same warm-up, the kept body again
            status, heads, body = await get(port, target + "?soft=1")
            assert status == 200 and body == old and heads.get("x-warming") == "1" and len(jobs.made) == made + 1
            # the page reads again, plain: it waits for the warm-up and has the new body
            waiting = asyncio.ensure_future(get(port, target))
            await asyncio.sleep(0.05)
            assert not waiting.done() and hold["spins"] > 0, "the plain read waits for the body being made"
            hold["on"] = False
            status, heads, body = await waiting
            assert status == 200 and "x-warming" not in heads and int(heads["x-kept-seconds"]) > 0 and len(builds) == n_builds + 1, heads
            assert strip(body) == strip(old) and len(jobs.made) == made + 1 and web.warming.get("journal.json") is None
            # forced: never the kept one first
            expire()
            hold["on"] = True
            forced = asyncio.ensure_future(get(port, target + "?soft=1&force=1"))
            await asyncio.sleep(0.05)
            assert not forced.done(), "a forced read waits for what it forced"
            hold["on"] = False
            status, heads, _ = await forced
            assert status == 200 and "x-warming" not in heads
            # however old it is, while it is of the same day (1.155.58; before, ten minutes at the most)
            old = expire()
            web.built["journal.json"] = time.monotonic() - web.day_gone() + 60  # (a minute after the last midnight)
            hold["on"] = True
            status, heads, body = await get(port, target + "?soft=1")
            assert status == 200 and body == old and heads.get("x-warming") == "1" and heads["x-kept-seconds"] == "0", heads
            hold["on"] = False
            status, heads, _ = await get(port, target)
            assert status == 200 and "x-warming" not in heads
            # another day's is not shown first: its 今天 is not today
            expire()
            web.built["journal.json"] = time.monotonic() - web.day_gone() - 60
            hold["on"] = True
            stale = asyncio.ensure_future(get(port, target + "?soft=1"))
            await asyncio.sleep(0.05)
            assert not stale.done()
            hold["on"] = False
            status, heads, _ = await stale
            assert status == 200 and "x-warming" not in heads
            bot.review_warm = jobs.make

            # --- the rule taker's stretch -----------------------------------------------------------------------------------------
            busy = {"on": True}
            bot.rules_clear = lambda seconds: not busy["on"]
            old = expire()
            made, n_builds = len(jobs.made), len(builds)
            status, heads, body = await get(port, target)
            assert status == 200 and body == old and heads["x-kept-seconds"] == "0" and "x-warming" not in heads, "the last one built, said to be that"
            status, heads, body = await get(port, target + "?soft=1")
            assert status == 200 and body == old and "x-warming" not in heads, "nothing is being made: not said to be"
            web.cache.clear(); web.built.clear()
            status, heads, body = await get(port, target)
            assert status == 503 and json.loads(body)["busy"] is True and "x-kept-seconds" not in heads, (status, heads)
            assert len(jobs.made) == made and len(builds) == n_builds and web.warming == {}, "nothing made in the taker's stretch"
            busy["on"] = False

            # --- the stretch begins under a warm-up: it waits, then goes on ---------------------------------------------------------
            status, heads, kept = await get(port, target)  # (a body to serve meanwhile)
            assert status == 200
            old = expire()
            slices = {"n": 0}

            def counted_job(parts):
                job = plain_make(parts)
                plain_step = job.step

                def step(seconds):
                    slices["n"] += 1
                    if slices["n"] == 5:
                        busy["on"] = True
                    return plain_step(seconds)
                job.step = step
                return job
            bot.review_warm = counted_job
            made, n_builds, given = len(jobs.made), len(builds), web.warms[1]
            status, heads, body = await get(port, target)
            # (warm_for let the request go on when the stretch began; the body is the kept one — never one built in one piece meanwhile)
            assert status == 200 and body == old and heads["x-kept-seconds"] == "0" and len(builds) == n_builds, heads
            task = web.warming.get("journal.json")
            assert task is not None and not task.done() and slices["n"] == 5, "the warm-up waits where it stands"
            await asyncio.sleep(0.03)
            assert slices["n"] == 5 and not task.done()
            # ...and a request in that wait whose stretch has just ended finds the warm-up under way: the kept body, no build of its own
            plain_busy_seen = web.busy_seen
            web.busy_seen = lambda: True
            busy["on"] = False
            status, heads, body = await get(port, target)
            assert status == 200 and body == old and heads["x-kept-seconds"] == "0" and len(builds) == n_builds, "no build in one piece beside a warm-up"
            web.cache.pop("journal.json")
            status, heads, body = await get(port, target)
            assert status == 503 and json.loads(body)["busy"] is True and len(builds) == n_builds
            web.busy_seen = plain_busy_seen
            await asyncio.wait_for(task, 20)
            assert web.warms[1] == given and len(builds) == n_builds + 1 and "journal.json" in web.cache and slices["n"] > 5
            status, heads, body = await get(port, target)
            assert status == 200 and int(heads["x-kept-seconds"]) > 0 and strip(body) == strip(old) and len(builds) == n_builds + 1

            # --- ...or is given up after WARM_WAIT_S: what it made let go, the collector on again ------------------------------------
            expire()
            slices["n"] = 0
            web.WARM_WAIT_S = 0.03
            made, n_builds, given = len(jobs.made), len(builds), web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and heads["x-kept-seconds"] == "0"
            task = web.warming.get("journal.json")
            await asyncio.wait_for(task, 20)
            job = jobs.made[-1]
            assert web.warms[1] == given + 1 and len(builds) == n_builds and job.closed and not job.quotes[1] and m.GC_WATCH.holders == 0 and gc.isenabled()
            assert "、放弃 1 次" in web.warm_line(), web.warm_line()
            web.WARM_WAIT_S = m.WebServer.WARM_WAIT_S
            busy["on"] = False
            bot.review_warm = jobs.make

            # --- the archive (or the day) moved under the slices: done again, once -------------------------------------------------
            plain_stamp = bot.review_stamp
            moves = {"left": 1, "asked": 0}

            def stamp():
                moves["asked"] += 1
                if moves["left"] and moves["asked"] % 2 == 0:  # (asked when the job is made, and again by fits())
                    moves["left"] -= 1
                    return ("moved",)
                return plain_stamp()
            bot.review_stamp = stamp
            expire()
            made, n_builds, done, given = len(jobs.made), len(builds), web.warms[0], web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and int(heads["x-kept-seconds"]) > 0 and len(jobs.made) == made + 2 and len(builds) == n_builds + 1, (len(jobs.made) - made, heads)
            assert web.warms[0] == done + 1 and web.warms[1] == given and all(job.closed for job in jobs.made[made:])
            # ...twice too (1.155.55: settings saved a few in a row)
            moves.update(left=2, asked=0)
            expire()
            made, n_builds, done, given = len(jobs.made), len(builds), web.warms[0], web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and len(jobs.made) == made + 3 and len(builds) == n_builds + 1 and web.warms[0] == done + 1 and web.warms[1] == given
            assert strip(body) == strip(old) and int(heads["x-kept-seconds"]) > 0
            # ...and a third time: given up, the body built by the route in one piece as it always was
            moves.update(left=3, asked=0)
            expire()
            made, n_builds, done, given = len(jobs.made), len(builds), web.warms[0], web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and len(jobs.made) == made + 3 and len(builds) == n_builds + 1 and web.warms[0] == done and web.warms[1] == given + 1
            assert strip(body) == strip(old) and int(heads["x-kept-seconds"]) > 0
            bot.review_stamp = plain_stamp
            # 1.155.55: resting pairs withdrawn by a setting saved under every go: begun again, and taken as counted the last time — not one piece
            plain_off = L.ReviewWarm.off_book
            off = {"n": 0}

            def off_book(job):
                off["n"] += 1
                return off["n"]
            L.ReviewWarm.off_book = off_book
            try:
                expire()
                made, n_builds, done, given = len(jobs.made), len(builds), web.warms[0], web.warms[1]
                status, heads, body = await get(port, target)
            finally:
                L.ReviewWarm.off_book = plain_off
            assert status == 200 and len(jobs.made) == made + 3 and len(builds) == n_builds + 1 and web.warms[0] == done + 1 and web.warms[1] == given
            assert strip(body) == strip(old) and int(heads["x-kept-seconds"]) > 0 and all(job.closed for job in jobs.made[made:])

            # --- a warm-up that fails: said in the log, the route builds ------------------------------------------------------------
            def broken(parts):
                raise RuntimeError("no warm-up today")
            bot.review_warm = broken
            expire()
            n_builds, given = len(builds), web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and len(builds) == n_builds + 1 and web.warms[1] == given + 1 and strip(body) == strip(old)

            def failing(parts):
                job = plain_make(parts)
                job.step = lambda seconds: 1 / 0
                return job
            bot.review_warm = failing
            expire()
            n_builds, given = len(builds), web.warms[1]
            status, heads, body = await get(port, target)
            assert status == 200 and len(builds) == n_builds + 1 and web.warms[1] == given + 1 and jobs.made[-1].closed
            assert m.GC_WATCH.holders == 0 and gc.isenabled()

            # --- the request gone, the server stopping: a warm-up cancelled lets go all the same -------------------------------------
            bot.review_warm = held_job
            hold["on"] = True
            expire()
            pending = asyncio.ensure_future(get(port, target))
            await asyncio.sleep(0.05)
            task = web.warming.get("journal.json")
            job = jobs.made[-1]
            assert task is not None and not task.done() and not job.closed and m.GC_WATCH.holders == 1 and not gc.isenabled()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            assert job.closed and not job.quotes[1] and not job.kept and m.GC_WATCH.holders == 0 and gc.isenabled()
            job.steps.thread.join(2) if job.steps.thread is not None else None
            assert job.steps.thread is None or not job.steps.thread.is_alive()
            hold["on"] = False
            bot.review_warm = jobs.make
            status, heads, body = await pending  # (its warm-up gone: the route's build, in one piece)
            assert status == 200 and strip(body) == strip(old)

            # --- busy(), asked between every two slices, is asked once every BUSY_SEEN_S ---------------------------------------------
            asks: list = []
            plain_busy = web.busy
            web.busy = lambda sliced=False: asks.append(bool(m.WEB_FORCE.get())) or not sliced
            web.BUSY_SEEN_S = 30.0
            web.__dict__.pop("busy_said", None)
            assert [web.busy_seen() for _ in range(50)] == [False] * 50 and asks == [False]
            token = m.WEB_FORCE.set(True)
            try:
                assert not web.busy_seen() and not web.busy_seen() and asks == [False, True], "a forced request's answer is its own"
            finally:
                m.WEB_FORCE.reset(token)
            web.BUSY_SEEN_S = 0.0
            assert not web.busy_seen() and not web.busy_seen() and len(asks) == 4
            web.busy = plain_busy
        finally:
            jobs.undo()
            m.PACE = pace
            await web.stop()
    print("over http ok")


async def no_mode() -> None:
    """A bot with nothing to make ahead (the paper trader; no pre-open mode): the route's build in one piece, as it was — and the
    page's first read is not handed an old body for a new one that is a moment's work."""
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                m.Store(":memory:"), Clock(), None)
    bot.sim_markets = lambda now: []
    web = m.WebServer(bot, 0, TOKEN)
    port = await web.start()
    try:
        status, heads, first = await get(port, PATH + "?soft=1", "")
        assert status == 200 and "x-warming" not in heads and int(heads["x-kept-seconds"]) == 30, heads
        web.cache["journal.json"] = (time.monotonic() - 1.0, b"old")
        status, heads, body = await get(port, PATH + "?soft=1", "")
        assert status == 200 and body != b"old" and "x-warming" not in heads and int(heads["x-kept-seconds"]) == 30, heads
        assert web.warms == [0, 0, 0.0, 0.0] and web.warm_line() == "" and web.warming == {}
        assert not any(text.startswith("📑") for text in bot.diag_state(NOW))
    finally:
        await web.stop()
    # a server made without __init__ (some checks do): the cache works without the warm-ups' own fields
    bare = m.WebServer.__new__(m.WebServer)
    bare.bot, bare.cache, bare.built, bare.zips = bot, {}, {}, {}
    assert bare.cached("data.json", lambda: b"x") == b"x" and bare.busy_seen() is False and bare.warm_line() == ""
    print("no mode ok")


# --- the page ------------------------------------------------------------------------------------------------------------------------
def page_source() -> None:
    page = m.JOURNAL_PAGE
    for want in ("const RETRY=[1500,5000,15000,30000],FLOOR_MS=15000,SLOW_MS=300000,IDLE_MS=900000,OLD_MS=180000;",
                 'ask=[wantAll?"all=1":"",okAt?"":"soft=1"].filter(Boolean).join("&")',
                 'hk=head("X-Kept-Seconds"),kept=hk===null||hk===""?NaN:Number(hk),warming=head("X-Warming")==="1"',
                 "if(warming)plan(300,0);",
                 "const fresh=Math.min(SLOW_MS,Math.max(FLOOR_MS,(isFinite(kept)?kept:60)*1000+1500));",
                 "plan(Date.now()-seenAt>IDLE_MS?SLOW_MS:kept===0?Math.min(SLOW_MS,FLOOR_MS*2**Math.min(same,5)):fresh,fresh)}",
                 "if(e.wait){fails=0;wait=e.wait}else{fails++;wait=e.starting||e.soon?3000:e.busy?10000:Math.min(e.down?10000:1/0,RETRY[Math.min(fails,RETRY.length)-1])}plan(wait)}",
                 'addEventListener("pageshow",e=>{if(e.persisted){pageNew=true;seenAt=Date.now();back(true)}});',
                 'addEventListener("focus",()=>{seenAt=Date.now();back()});', 'addEventListener("online",()=>back());',
                 "if(load.began<hidAt&&Date.now()-hidAt>3000){load.again=true;if(load.ctl){load.ctl.gone=true;load.ctl.abort()}}return}"):
        assert want in page, want
    assert "setInterval(" not in page[page.index("async function load(){"):], "no fixed interval: the next read by what the server said"
    assert page.count('addEventListener("visibilitychange"') == 1
    print("page source ok")


async def wait_until(test, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        await asyncio.sleep(0.02)
    return bool(test())


async def the_page() -> None:
    """The review page in Chromium, its clock in the check's hand: the first read soft, the next by X-Kept-Seconds, X-Warming read
    again at once, a failed read tried again, a hidden tab reading nothing and reading as it is shown again."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"]
                   if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                m.Store(":memory:"), Clock(), None)
    bot.sim_markets = lambda now: []
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {**web.CACHE_SECONDS, "journal.json": 3600.0}  # (one body for the whole check: its clock stands)
    port = await web.start()
    url = f"http://127.0.0.1:{port}/p/{TOKEN}/journal"
    asked: list[str] = []
    plan: dict = {"heads": {"x-kept-seconds": "40"}, "status": 200, "body": None, "hang": False, "age_ms": 0}
    hung: list = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            page = await browser.new_page(viewport={"width": 390, "height": 900})
            errors: list = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            async def answer(route) -> None:
                query = route.request.url.partition("journal.json")[2]
                asked.append(query)
                if plan["hang"]:
                    hung.append(route)  # (never answered)
                    return
                if plan["status"] != 200:
                    await route.fulfill(status=plan["status"], content_type="application/json", body=json.dumps(plan["body"] or {}))
                    return
                real = await route.fetch()
                heads = {k: v for k, v in real.headers.items() if k.lower() not in ("x-kept-seconds", "x-warming", "content-length", "content-encoding")}
                body = await real.body()
                if plan["age_ms"]:
                    payload = json.loads(body)
                    payload["server_ms"] = plan["now"] - plan["age_ms"]
                    body = json.dumps(payload).encode()
                await route.fulfill(status=200, headers={**heads, **plan["heads"]}, body=body)
            await page.route(lambda u: "/journal.json" in u and "cards=" not in u and "ev=" not in u and "levels=" not in u and "rows=" not in u, answer)
            # (the page's clock two hours before the bot's NOW, whatever the real date: a body's server_ms (NOW) never reads as minutes
            # old where the check means a fresh one — on 12-16 after 10:02 the real clock made every body "137 分钟前算的")
            await page.clock.install(time=(NOW - 2 * 3_600_000) / 1000)
            await page.goto(url)
            assert await wait_until(lambda: len(asked) >= 1)
            state = "({fresh:freshAt-Date.now(),fails,same,busy:!!load.busy,timer:!!nextT,meta:document.getElementById('meta').textContent,force:!!document.getElementById('forcebtn')})"

            async def settled(n: int) -> dict:
                assert await wait_until(lambda: len(asked) >= n), (n, asked)
                for _ in range(200):
                    s = await page.evaluate(state)
                    if not s["busy"]:
                        return s
                    await asyncio.sleep(0.02)
                raise AssertionError(f"the read did not end: {s}")
            # the first read is soft; the next is planned by the answer's X-Kept-Seconds
            s = await settled(1)
            assert asked == ["?soft=1"] and s["meta"].startswith("数据 ") and s["fails"] == 0 and s["timer"], (asked, s)
            await page.clock.pause_at((await page.evaluate("Date.now()") + 1000) / 1000)  # (seconds; from here its timers fire only as the check runs the clock)
            s = await page.evaluate(state)
            assert 39_000 <= s["fresh"] <= 41_600, s  # 40 s + 1.5 s, a second of it gone
            await page.clock.run_for(38_000)
            assert asked == ["?soft=1"], "not before its body's time is up"
            await page.clock.run_for(3_000)
            s = await settled(2)
            assert asked == ["?soft=1", ""] and s["meta"].startswith("数据 "), (asked, s)
            # floors and ceilings: 5 s kept → 15 s; an hour kept → five minutes; no header → a minute
            for heads, low, high in (({"x-kept-seconds": "5"}, 14_000, 15_100), ({"x-kept-seconds": "3600"}, 299_000, 300_100), ({}, 60_000, 61_600)):
                plan["heads"] = heads
                n = len(asked)
                await page.evaluate("void load()")
                s = await settled(n + 1)
                assert low <= s["fresh"] <= high, (heads, s)
            # X-Warming: the kept body shown, 更新中…, and read again at once — without soft
            plan["heads"] = {"x-kept-seconds": "0", "x-warming": "1"}
            n = len(asked)
            await page.evaluate("void load()")
            s = await settled(n + 1)
            assert "更新中…" in s["meta"] and s["fresh"] <= 0 and not s["force"], s
            plan["heads"] = {"x-kept-seconds": "40"}
            await page.clock.run_for(350)
            s = await settled(n + 2)
            assert asked[-1] == "" and "更新中…" not in s["meta"] and s["meta"].startswith("数据 "), (asked[-2:], s)
            # a read that fails is tried again by itself: 1.5 s, 5 s, 15 s … — and the line says so
            plan.update(status=500)
            n = len(asked)
            await page.evaluate("void load()")
            for i, (wait, said) in enumerate(((1_500, "2 秒后自动重试"), (5_000, "5 秒后自动重试"), (15_000, "15 秒后自动重试"))):
                s = await settled(n + 1 + i)
                assert "读取失败：HTTP 500" in s["meta"] and said in s["meta"] and "旧数据" in s["meta"] and s["fails"] == i + 1 and s["force"], s
                await page.clock.run_for(wait - 200)
                assert len(asked) == n + 1 + i, "not before its time"
                await page.clock.run_for(400)
            s = await settled(n + 4)
            plan.update(status=200)
            await page.clock.run_for(30_100)
            s = await settled(n + 5)
            assert s["meta"].startswith("数据 ") and s["fails"] == 0 and "读取失败" not in s["meta"], s
            # the server's "busy" (nothing kept, the rule taker first): ten seconds
            plan.update(status=503, body={"ok": False, "busy": True, "message": "规则吃单正在优先时段"})
            n = len(asked)
            await page.evaluate("void load()")
            s = await settled(n + 1)
            assert "规则吃单正在优先时段" in s["meta"] and "10 秒后自动重试" in s["meta"] and s["force"], s
            plan.update(status=200, body=None)
            await page.clock.run_for(10_100)
            s = await settled(n + 2)
            assert s["meta"].startswith("数据 ") and s["fails"] == 0
            # ...a pre-open cancel's seconds (soon, 1.155.58): three
            plan.update(status=503, body={"ok": False, "busy": True, "soon": True, "message": "开盘前预挂马上到撤单时间"})
            n = len(asked)
            await page.evaluate("void load()")
            s = await settled(n + 1)
            assert "开盘前预挂马上到撤单时间" in s["meta"] and "3 秒后自动重试" in s["meta"], s
            plan.update(status=200, body=None)
            await page.clock.run_for(3_100)
            s = await settled(n + 2)
            assert s["meta"].startswith("数据 ") and s["fails"] == 0
            # locked for wrong keys: read again when the lock ends, not hammered meanwhile, no key asked for
            plan.update(status=429, body={"ok": False, "locked": True, "message": "口令错误次数过多，120 秒后再试"})
            n = len(asked)
            await page.evaluate("void load()")
            s = await settled(n + 1)
            assert "口令错误次数过多，120 秒后再试" in s["meta"] and "自动重试" not in s["meta"] and s["fails"] == 0 and 121_000 <= s["fresh"] <= 122_100, s
            assert await page.evaluate("!load.keyBad&&!document.querySelector('.kdlg')")
            await page.clock.run_for(100_000)
            assert len(asked) == n + 1
            plan.update(status=200, body=None)
            await page.clock.run_for(22_500)
            s = await settled(n + 2)
            assert s["meta"].startswith("数据 ")
            # a hidden tab reads nothing; shown again it reads at once — when a newer body can be had, not before
            hide = "v=>{Object.defineProperty(document,'visibilityState',{value:v,configurable:true});document.dispatchEvent(new Event('visibilitychange'))}"
            n = len(asked)
            await page.evaluate(hide, "hidden")
            await page.clock.run_for(120_000)
            assert len(asked) == n, "a tab that is not looked at reads nothing"
            await page.evaluate(hide, "visible")
            s = await settled(n + 1)
            assert s["meta"].startswith("数据 ") and 39_000 <= s["fresh"] <= 41_600, s
            await page.evaluate(hide, "hidden")
            await page.clock.run_for(5_000)
            await page.evaluate(hide, "visible")
            await page.evaluate("window.dispatchEvent(new Event('focus'))")
            await page.evaluate("window.dispatchEvent(new Event('online'))")
            await asyncio.sleep(0.3)
            assert len(asked) == n + 1, "back within its body's time: the server has nothing newer"
            # ...but always when the page is brought back from the browser's history
            await page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
            s = await settled(n + 2)
            await page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:false}))")
            await asyncio.sleep(0.3)
            assert len(asked) == n + 2
            # a read that failed is read again as the window is focused, whatever its wait
            plan.update(status=500)
            await page.evaluate("void load()")
            s = await settled(n + 3)
            assert s["fails"] == 1
            plan.update(status=200)
            await page.evaluate("window.dispatchEvent(new Event('focus'))")
            s = await settled(n + 4)
            assert s["fails"] == 0 and s["meta"].startswith("数据 ")
            # nobody touching the page for a quarter of an hour: every five minutes; a touch reads at once when a newer body can be had
            n = len(asked)
            await page.evaluate("seenAt=Date.now()-16*60000;void load()")
            s = await settled(n + 1)
            assert 39_000 <= s["fresh"] <= 41_600
            await page.clock.run_for(120_000)
            assert len(asked) == n + 1, "an idle page waits five minutes"
            await page.evaluate("window.dispatchEvent(new Event('pointerdown'))")
            s = await settled(n + 2)
            await page.evaluate("window.dispatchEvent(new Event('pointerdown'))")
            await asyncio.sleep(0.3)
            assert len(asked) == n + 2, "a touch on a page that is looked at reads nothing by itself"
            # nothing rebuilt (kept 0, the same body again): 15 s, 30 s, 60 s … — and the line says why once it is minutes old
            plan.update(heads={"x-kept-seconds": "0"}, age_ms=240_000, now=await page.evaluate("Date.now()"))
            n = len(asked)
            await page.evaluate("same=0;lastMs=0;void load()")
            s = await settled(n + 1)
            assert "4 分钟前算的：规则吃单的优先时段和预挂撤单前后不重算，过后自动更新" in s["meta"] and s["force"] and 14_000 <= s["fresh"] <= 15_100, s
            for i, wait in enumerate((15_000, 30_000, 60_000)):
                await page.clock.run_for(wait - 500)
                assert len(asked) == n + 1 + i, (i, asked[n:])
                await page.clock.run_for(600)
                s = await settled(n + 2 + i)
                assert s["same"] == i + 1 and 14_000 <= s["fresh"] <= 15_100, s
            # ...a body kept and minutes old says the other reason
            plan.update(heads={"x-kept-seconds": "200"})
            n = len(asked)
            await page.evaluate("void load()")
            s = await settled(n + 1)
            assert "分钟前算的：重算一次要占机器人几秒，所以隔几分钟才重算" in s["meta"] and s["force"], s
            plan.update(heads={"x-kept-seconds": "40"}, age_ms=0)
            await page.evaluate("void load()")
            s = await settled(n + 2)
            assert "分钟前算的" not in s["meta"] and not s["force"], s
            # a read the tab was hidden over (a phone freezes the page): given up as the tab is shown again, read anew, nothing said
            plan["hang"] = True
            n = len(asked)
            await page.evaluate("void load()")
            assert await wait_until(lambda: len(asked) == n + 1 and len(hung) == 1)
            await page.clock.run_for(700)
            assert "更新中…" in await page.evaluate("document.getElementById('meta').textContent"), "a read that waits says so"
            await page.evaluate(hide, "hidden")
            await page.clock.run_for(4_000)
            plan["hang"] = False
            await page.evaluate(hide, "visible")
            s = await settled(n + 2)
            assert s["meta"].startswith("数据 ") and "读取失败" not in s["meta"] and s["fails"] == 0, s
            assert not errors, errors
            await browser.close()
    finally:
        await web.stop()
    print("the page ok")


async def run() -> None:
    steps_unit()
    await the_same_bodies()
    await without_the_counts()
    await the_memo()
    await over_http()
    await no_mode()
    page_source()
    await the_page()
    assert m.GC_WATCH.holders == 0 and gc.isenabled() and m.PAUSE is None
    print("REVIEW_REFRESH_OK")


asyncio.run(run())
