"""Telegram delivery: sends run beside the sampling loop, every message re-checks its data right before it goes out
(also after a cool-down in the send queue), and nothing is recorded as sent before Telegram accepted it."""
import asyncio, sys, time, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
D = m.D


class RecTelegram(m.Telegram):
    """The real queue (lock, pacing, cool-down, freshness check); the network is faked."""
    def __init__(self):
        super().__init__("1:x"); self.sent, self.fail, self.flood, self.calls, self.wait = [], {}, {}, 0, 1
    async def call(self, method, payload=None, timeout=15):
        chat = (payload or {}).get("chat_id")
        self.calls += 1
        if self.fail.get(chat):
            self.fail[chat] -= 1
            raise m.RemoteError("HTTP 502: Bad Gateway")
        if self.flood.get(chat):
            self.flood[chat] -= 1
            raise m.RemoteError(f"HTTP 429: Too Many Requests: retry after {self.wait}", self.wait)
        self.sent.append((chat, payload["text"]))
        return True


class Market:  # a fixed clock (Tuesday 09-29 10:00 Beijing) so no run straddles midnight
    def __init__(self, cfg):
        self.config, self.price = cfg, "76"
        self.clock = int(dt.datetime(2026, 9, 29, 10, 0, tzinfo=m.BEIJING).timestamp() * 1000)
    def now_ms(self): return self.clock
    async def sync_clock(self): pass
    async def prices(self): return {s: {"symbol": s, "price": self.price, "time": self.clock} for s in self.config.symbols}


async def run():
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual",
                             "MIN_ALERT_GAP_SECONDS": "0", "MAX_PRICE_AGE_SECONDS": "120", "PROBABILITY": "off"})
    tg = RecTelegram(); market = Market(cfg)
    bot = m.Bot(cfg, m.Store(":memory:"), market, tg)
    day = m.beijing_day(market.clock / 1000)
    bot.store.put(f"manual:UNITREEUSDT:{day}", {"value": "75", "valid_date": day})
    bot.store.put("subscriptions", {"1:0": {"chat": 1, "thread": 0, "active": True}})
    bot.reference_tasks = [object()]  # production mode: deliveries run in the background

    # --- the review's case: a cool-down in Telegram's queue outlived the quote -> dropped, never sent late ---------
    tg.next_send = time.monotonic() + 0.6  # e.g. retry_after from a 429 a moment ago
    started = time.monotonic()
    await bot.one_cycle()
    assert time.monotonic() - started < 0.3, "sampling must not wait for Telegram"
    assert bot.delivering("alert:1:0:UNITREEUSDT") and not tg.sent
    await bot.one_cycle()  # the next sample runs at once; the alert in flight is not planned twice
    assert len([t for t in bot.deliveries.values() if not t.done()]) == 1
    market.clock += 180_000                # the queue's wait lasts ~3 minutes of market time
    market.price = "76.10"
    await bot.drain_deliveries()
    assert not tg.sent, tg.sent            # the 180-second-old quote was not delivered
    assert "side" not in bot.store.get("alert:1:0:UNITREEUSDT", {}) or bot.store.get("alert:1:0:UNITREEUSDT")["side"] == 0
    await bot.one_cycle(); await bot.drain_deliveries()  # the next sample re-plans with the fresh quote
    assert len(tg.sent) == 1 and "币安 <b>76.1</b>" in tg.sent[0][1] and "（0 秒前）" in tg.sent[0][1], tg.sent
    assert bot.store.get("alert:1:0:UNITREEUSDT")["side"] == 1

    # --- the move that triggered an alert is gone by the time its turn comes: dropped -------------------------------
    market.price = "73"                     # reverse: -2.67% -> a new alert is planned
    tg.next_send = time.monotonic() + 0.4
    await bot.one_cycle()
    assert bot.delivering("alert:1:0:UNITREEUSDT")
    market.price, market.clock = "75.2", market.clock + 5_000   # back inside the band before it is sent
    await bot.one_cycle()                   # the sampler keeps the latest reading
    await bot.drain_deliveries()
    assert len(tg.sent) == 1, tg.sent       # nothing about a -2.67% move that no longer holds

    # --- a failed send is not recorded: the next cycle tries again ----------------------------------------------------
    market.price = "72.9"; market.clock += 5_000
    tg.fail[1] = 1
    await bot.one_cycle(); await bot.drain_deliveries()
    assert len(tg.sent) == 1 and bot.store.get("alert:1:0:UNITREEUSDT")["side"] != -1
    tg.next_send = 0
    await bot.one_cycle(); await bot.drain_deliveries()
    assert len(tg.sent) == 2 and "下跌超过" in tg.sent[1][1] and bot.store.get("alert:1:0:UNITREEUSDT")["side"] == -1, tg.sent

    # --- closing-auction reminder: per subscription, recorded only after Telegram accepted it -----------------------
    bj = lambda h, mi, s=0: int(dt.datetime(2026, 9, 29, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)
    acfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
    atg = RecTelegram(); amarket = Market(acfg); amarket.clock = bj(14, 57, 10)
    abot = m.Bot(acfg, m.Store(":memory:"), amarket, atg)
    abot.store.put("subscriptions", {"1:0": {"chat": 1, "thread": 0, "active": True}, "2:0": {"chat": 2, "thread": 0, "active": True}})
    sse = m.close_odds("上证指数", D("3823.62"), D("3830.10"), 0.01, 0.002, dt.date(2026, 9, 29), D("0.01"), "09-28 收盘", "x", "σ")
    abot.odds_items = lambda ms: [("上证指数", sse)]
    atg.fail[1] = 1                                     # chat 1's copy fails once
    await abot.auction_reminders(amarket.clock); await abot.drain_deliveries()
    assert [c for c, _ in atg.sent] == [2], atg.sent    # chat 2 got it; chat 1 did not, and is not marked as sent
    assert abot.store.get("auction:sh:2026-09-29:2:0") and not abot.store.get("auction:sh:2026-09-29:1:0")
    atg.next_send = 0; amarket.clock = bj(14, 57, 15)
    await abot.auction_reminders(amarket.clock); await abot.drain_deliveries()
    assert [c for c, _ in atg.sent] == [2, 1], atg.sent  # the retry goes to chat 1 only
    await abot.auction_reminders(bj(14, 57, 20)); await abot.drain_deliveries()
    assert len(atg.sent) == 2                           # nobody gets it twice
    # a copy that waited in the queue past the auction's useful life is dropped (the next cycle builds a new one)
    abot.store.delete_prefix("auction:")
    atg.sent.clear(); atg.next_send = time.monotonic() + 0.3; amarket.clock = bj(14, 57, 30)
    await abot.auction_reminders(amarket.clock)
    amarket.clock = bj(14, 58, 45)                      # 75 s later when the queue frees up
    await abot.drain_deliveries()
    assert not atg.sent and not abot.store.get("auction:sh:2026-09-29:1:0"), atg.sent
    await abot.auction_reminders(amarket.clock); await abot.drain_deliveries()
    assert sorted(c for c, _ in atg.sent) == [1, 2]     # rebuilt with current data, still inside the 2-minute window
    # a record from an older version (one key for everybody) is honoured
    old = m.Bot(acfg, m.Store(":memory:"), amarket, atg); old.odds_items = abot.odds_items
    old.store.put("subscriptions", abot.subscriptions()); old.store.put("auction:sh:2026-09-29", bj(14, 57, 5))
    n = len(atg.sent)
    await old.auction_reminders(amarket.clock); await old.drain_deliveries()
    assert len(atg.sent) == n

    # --- notices go through the same queue and are recorded only once delivered --------------------------------------
    m.NOTICE_GRACE_SECONDS = 0
    ntg = RecTelegram(); nbot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), ntg)
    sub = {"chat": 5, "thread": 0, "active": True}
    ntg.fail[5] = 1
    nbot.notice("5:0", sub, "X", "boom"); await nbot.drain_deliveries()
    assert not ntg.sent and nbot.store.get("notice:5:0:X") is None
    ntg.next_send = 0; ntg.chat_next.clear()
    nbot.notice("5:0", sub, "X", "boom"); await nbot.drain_deliveries()
    assert len(ntg.sent) == 1 and nbot.store.get("notice:5:0:X")["active"]

    # --- a fault is announced only once it has lasted the grace period; a blip (fault, then fine) says nothing ------
    m.NOTICE_GRACE_SECONDS = 0.2
    gtg = RecTelegram(); gbot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), gtg)
    gbot.notice("5:0", sub, "X", "timeout"); await gbot.drain_deliveries()
    gbot.notice("5:0", sub, "X", None); await gbot.drain_deliveries()      # recovered before anyone heard of it
    assert not gtg.sent and not gbot.faults
    gbot.notice("5:0", sub, "X", "timeout"); await gbot.drain_deliveries()
    assert not gtg.sent
    await asyncio.sleep(0.25)
    gbot.notice("5:0", sub, "X", "timeout"); await gbot.drain_deliveries()  # still broken after the grace: announced
    assert len(gtg.sent) == 1 and "行情监控异常" in gtg.sent[0][1], gtg.sent
    gbot.notice("5:0", sub, "X", None); await gbot.drain_deliveries()
    assert len(gtg.sent) == 2 and "数据恢复" in gtg.sent[1][1], gtg.sent
    m.NOTICE_GRACE_SECONDS = 0

    # --- 1.155.51: told to slow down (429), Telegram did not take the message: it goes out once the cool-down is over -----------
    assert m.telegram_flood(m.RemoteError("HTTP 429: Too Many Requests: retry after 9", 9)) and m.telegram_flood(m.RemoteError("Telegram: Too Many Requests: retry after 1", 1))
    assert not m.telegram_flood(m.RemoteError("HTTP 502: Bad Gateway")) and not m.telegram_flood(m.RemoteError("HTTP 503: x", 30))
    assert not m.telegram_flood(m.RemoteError("HTTP 429: x")) and not m.telegram_flood(ValueError("429"))
    assert m.Telegram.FLOOD_TRIES == 4
    m.Telegram.CHAT_GAP = 0.01
    ftg = RecTelegram(); fbot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), ftg)
    ftg.flood[7] = 1
    began = time.monotonic()
    got = await asyncio.gather(fbot.tell(7, 0, "the answer"), fbot.tell(7, 0, "the next one"), fbot.tell(8, 0, "another chat"))
    assert got == [True, True, True] and [x for x in ftg.sent if x[0] == 7] == [(7, "the answer"), (7, "the next one")], ftg.sent  # in its place, not behind
    assert ftg.sent[0] == (8, "another chat") and 1.0 <= time.monotonic() - began < 3.0, (ftg.sent, time.monotonic() - began)
    # ...a price that no longer holds by then is not sent late, and what it says of "now" is of the moment it goes out
    ftg.sent.clear(); ftg.flood[7] = 1; asked = []
    assert not await fbot.tell(7, 0, "old", fresh=lambda: asked.append(1) or len(asked) < 3) and not ftg.sent and len(asked) == 3, (asked, ftg.sent)
    ftg.flood[7] = 1; made = []
    assert await fbot.tell(7, 0, "", render=lambda: made.append(1) or f"rendering {len(made)}")
    assert ftg.sent == [(7, f"rendering {len(made)}")] and len(made) == 3, (made, ftg.sent)  # (planned, tried, sent)
    # ...a long message: only the part it refused is sent again
    ftg.sent.clear(); body = "\n".join(f"line {i:04d}" for i in range(500))
    ftg.flood[7] = 1
    assert await fbot.tell(7, 0, body) and "\n".join(text for _, text in ftg.sent) == body and len(ftg.sent) == 2, [len(x[1]) for x in ftg.sent]
    # ...a card's edits stay in order: the last press' text is the one that stands
    ftg.sent.clear(); ftg.flood[7] = 1
    await asyncio.gather(ftg.edit(7, 1, "first press"), ftg.edit(7, 1, "second press"))
    assert ftg.sent == [(7, "first press"), (7, "second press")], ftg.sent
    # ...refused again and again: given up after FLOOD_TRIES, the reason kept
    m.Telegram.FLOOD_TRIES = 2
    ftg.sent.clear(); ftg.flood[7] = 5; ftg.calls = 0
    assert not await fbot.tell(7, 0, "no luck") and ftg.calls == 2 and not ftg.sent and "429" in fbot.last_send_error, (ftg.calls, fbot.last_send_error)
    ftg.flood[7] = 0
    m.Telegram.FLOOD_TRIES = 4

    # --- 1.155.51: a message not to be waited with past a time (SEND_BY: a notice kept by its sender) — refused as soon as it is known that its
    # chat's cool-down runs on past it, sent when it does not
    async def by(seconds: float, text: str, after: float = 0.0) -> tuple[bool, float]:
        """``text`` to chat 7, ``after`` seconds from now, not to be waited with longer than ``seconds``: sent?, how long it took."""
        await asyncio.sleep(after)
        began = time.monotonic()
        m.SEND_BY.set(began + seconds)
        return await fbot.tell(7, 0, text), time.monotonic() - began
    assert m.Telegram.SOON == 5 and m.SEND_BY.get() == 0

    async def cooling(wait: float, *what):
        """``what`` with chat 7 cooling down for ``wait`` seconds."""
        ftg.sent.clear(); ftg.calls = 0; ftg.chat_next[7] = time.monotonic() + wait
        return await asyncio.gather(*what)
    ((got, took),) = await cooling(30, by(1, "x"))
    assert not got and took < 0.2 and ftg.calls == 0 and "Telegram 限流中，还要等 30 秒" in fbot.last_send_error, (got, took, fbot.last_send_error)
    ((got, took),) = await cooling(1, by(0.2, "x"))
    assert got and took > 0.9 and ftg.sent == [(7, "x")], (got, took)  # (a chat's own pace, however little is left)
    m.Telegram.SOON = 0.1
    try:
        ((got, took),) = await cooling(0.6, by(1, "x"))
        assert got and 0.5 < took < 1, (got, took)  # over in time
        ((got, took),) = await cooling(1, by(0.5, "x"))
        assert not got and took < 0.2, (got, took)
        # ...its own 429
        ftg.wait, ftg.flood[7] = 30, 1
        ((got, took),) = await cooling(0, by(1, "x"))
        assert not got and took < 0.3 and ftg.calls == 1, (got, took, ftg.calls)
        # ...behind one that waits the cool-down out (a command's answer): refused at once, the answer still waiting
        ftg.wait, ftg.flood[7] = 1, 1
        answer, (got, took) = await cooling(0, fbot.tell(7, 0, "the answer"), by(0.4, "x", after=0.2))
        assert answer and not got and took < 0.2 and ftg.sent == [(7, "the answer")], (answer, got, took, ftg.sent)
        # ...behind one whose request is on its way: as long as it may, whatever comes of that
        real = ftg.call

        async def slow(method, payload=None, timeout=15):
            if payload["text"] == "the answer":
                await asyncio.sleep(0.6)
            return await real(method, payload, timeout)
        ftg.call = slow
        ftg.wait, ftg.flood[7] = 1, 0
        answer, (got, took) = await cooling(0, fbot.tell(7, 0, "the answer"), by(0.3, "x", after=0.1))
        assert answer and got and 0.4 < took < 1 and [x for _, x in ftg.sent] == ["the answer", "x"], (answer, got, took, ftg.sent)
        ftg.flood[7] = 1
        answer, (got, took) = await cooling(0, fbot.tell(7, 0, "the answer"), by(0.8, "x", after=0.1))
        assert answer and not got and 0.7 < took < 1 and ftg.sent == [(7, "the answer")], (answer, got, took, ftg.sent)
        assert "Telegram 限流中，还要等 " in fbot.last_send_error, fbot.last_send_error
        # ...the cool-down begun only after its time was up: known within SOON, not once the one before it has waited it out
        ftg.flood[7] = 1
        answer, (got, took) = await cooling(0, fbot.tell(7, 0, "the answer"), by(0.2, "x", after=0.1))
        assert answer and not got and 0.4 < took < 0.9 and ftg.sent == [(7, "the answer")], (answer, got, took, ftg.sent)
        # ...its time up with no cool-down known — what is before it slow, not refused: it waits on in its place. Asked for anew, it went
        # behind what had come after it (the second independent read): "stopped" after "goes on", the wrong last word in the chat

        async def each_slow(method, payload=None, timeout=15):
            await asyncio.sleep(0.15)
            return await real(method, payload, timeout)
        ftg.call = each_slow
        ftg.flood[7] = 0
        got = await cooling(0, *(fbot.tell(7, 0, f"answer {i}") for i in range(4)), by(0.3, "stopped", after=0.05), by(3, "goes on", after=0.2))
        assert [x for _, x in ftg.sent] == [*(f"answer {i}" for i in range(4)), "stopped", "goes on"] and all(x is True or x[0] for x in got), (ftg.sent, got)
        ftg.call = real
        assert not ftg.chat_locks[7].locked()
        # ...cut off while it waits its turn: the turn is not taken
        ftg.wait, ftg.flood[7] = 0.5, 1
        answer = asyncio.create_task(fbot.tell(7, 0, "the answer"))
        await asyncio.sleep(0.1)
        waiting = asyncio.create_task(by(3, "x"))
        await asyncio.sleep(0.1)
        waiting.cancel()
        assert isinstance((await asyncio.gather(waiting, return_exceptions=True))[0], asyncio.CancelledError) and await answer
        assert await asyncio.wait_for(fbot.tell(7, 0, "the next"), 2)
    finally:
        m.Telegram.SOON = 5.0
    # ...a delivery begun from another's has not its time
    seen = []

    async def inner():
        seen.append(m.SEND_BY.get())

    async def outer():
        m.SEND_BY.set(1.0)
        fbot.deliver("inner", inner)
    fbot.deliver("outer", outer)
    await fbot.drain_deliveries()
    assert seen == [0.0], seen
    ftg.wait = 1; ftg.sent.clear(); ftg.chat_next.clear()
    # ...any other failure once, as before: whether it was taken is not known
    ftg.fail[7] = 1; ftg.calls = 0
    assert not await fbot.tell(7, 0, "lost") and ftg.calls == 1 and not ftg.sent
    # ...and a file (/samples, /export)
    posts, real = [], m.http_multipart

    async def multipart(url, fields, files, timeout=60):
        posts.append(fields["chat_id"])
        if len(posts) in floods:
            raise m.RemoteError(f"HTTP 429: Too Many Requests: retry after {ftg.wait}", ftg.wait)
        if len(posts) in others:
            raise m.RemoteError("HTTP 502: Bad Gateway")
        return {"ok": True}
    m.http_multipart = multipart
    try:
        doc = m.Document("a.csv", b"1,2\n", "text/csv", "x")
        m.Telegram.FLOOD_TRIES = 4
        for floods, others, n in ((set(), set(), 1), ({1}, set(), 2)):  # taken: once, the time Telegram asked for waited out
            posts.clear()
            began = time.monotonic()
            await ftg.send_document(7, 0, doc)
            assert posts == ["7"] * n and n - 1 <= time.monotonic() - began < n, (posts, time.monotonic() - began)
        m.Telegram.FLOOD_TRIES = 2
        for floods, others, n in (({1, 2, 3}, set(), 2), (set(), {1}, 1)):
            posts.clear()
            try:
                await ftg.send_document(7, 0, doc)
            except m.RemoteError:
                assert len(posts) == n, (posts, n)
            else:
                raise AssertionError("a file never taken passed for sent")

        # ...by the chat's own clock: a file waits a cool-down out that a text met, a text one that a file met; so do two files on end
        m.Telegram.FLOOD_TRIES = 4
        floods, others = set(), set()
        for first, then in ((lambda: ftg.send(7, 0, "t"), lambda: ftg.send_document(7, 0, doc)), (lambda: ftg.send_document(7, 0, doc), lambda: ftg.send(7, 0, "t"))):
            posts.clear(); ftg.sent.clear(); ftg.chat_next.clear()
            ftg.wait, ftg.flood[7], floods = 1, 1, {1}
            began, one = time.monotonic(), asyncio.create_task(first())
            await asyncio.sleep(0.05)
            asked = len(posts) + ftg.calls
            two = asyncio.create_task(then())
            await asyncio.sleep(0.2)
            assert len(posts) + ftg.calls == asked, "nothing sent into the cool-down"
            floods, ftg.flood[7] = set(), 0
            await asyncio.gather(one, two)
            assert 0.9 < time.monotonic() - began < 1.5 and ftg.sent == [(7, "t")] and len(posts) in (1, 2), (ftg.sent, posts)
        ftg.chat_next.clear(); m.Telegram.CHAT_GAP = 0.3
        began = time.monotonic()
        await ftg.send_document(7, 0, doc); await ftg.send_document(7, 0, doc)
        assert 0.25 < time.monotonic() - began < 0.6
        m.Telegram.CHAT_GAP = 0.01
        # --- 1.155.51: the process stops while a chat cools down: what could go out only once it is gone is given up at once (what has to
        # be told is kept for the next start: test_walk_notices) — a stop stood its whole grace for it, the orders behind it
        assert m.SHUTDOWN_GRACE_SECONDS == 8 and m.Telegram("1:x").stopping is None
        m.Telegram.FLOOD_TRIES = 4

        async def stopped(what, wait: float, after: float = 0.05):
            """``what(bot, its Telegram)`` under way, chat 7 cooling down for ``wait`` seconds, the bot stopped ``after`` seconds in: the answers, how
            long the stop waited for them."""
            nonlocal ftg, floods, others
            ftg = RecTelegram()
            ftg.wait, ftg.flood[7], floods, others = wait, 1, {1}, set()
            posts.clear()
            bot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), ftg)
            assert ftg.stopping is bot.stopping
            jobs = asyncio.gather(*what(bot, ftg), return_exceptions=True)
            await asyncio.sleep(after)
            bot.stopping.set()
            at = time.monotonic()
            return await jobs, time.monotonic() - at, bot
        got, took, bot = await stopped(lambda b, t: (b.tell(7, 0, "the answer"), b.tell(7, 0, "the next one"), b.tell(8, 0, "another chat")), 30)
        assert got == [False, False, True] and took < 0.5 and ftg.sent == [(8, "another chat")] and ftg.calls == 2, (got, took, ftg.sent, ftg.calls)
        assert bot.last_send_error.endswith("chat 7：Telegram 限流中，进程停止前发不出去"), bot.last_send_error
        assert await bot.tell(8, 0, "in the stop's grace") and not await bot.tell(7, 0, "still cooling"), "the other chats' go on"
        # ...one that ends within the grace is waited for
        turns = 0

        async def others_go_on():
            nonlocal turns
            while True:
                await asyncio.sleep(0.01)
                turns += 1
        ticking = asyncio.create_task(others_go_on())
        got, took, _ = await stopped(lambda b, t: (b.tell(7, 0, "the answer"), b.tell(7, 0, "the next one")), 1)
        ticking.cancel()
        assert got == [True, True] and 0.5 < took < 2 and [x for _, x in ftg.sent] == ["the answer", "the next one"], (got, took, ftg.sent)
        assert turns > 30, f"the wait holds nobody up: {turns} turns of the loop meanwhile"
        grace, m.SHUTDOWN_GRACE_SECONDS = m.SHUTDOWN_GRACE_SECONDS, 0.5
        try:
            got, took, _ = await stopped(lambda b, t: (b.tell(7, 0, "x"),), 1)
            assert got == [False] and took < 0.3 and not ftg.sent, (got, took)
            got, took, _ = await stopped(lambda b, t: (b.tell(7, 0, "x"),), 1, after=0.7)  # (0.3 s of it left)
            assert got == [True] and 0.1 < took < 0.6, (got, took)
        finally:
            m.SHUTDOWN_GRACE_SECONDS = grace
        # ...a file as well
        got, took, _ = await stopped(lambda b, t: (t.send_document(7, 0, doc),), 30)
        assert isinstance(got[0], m.RemoteError) and str(got[0]) == "Telegram 限流中，进程停止前发不出去" and took < 0.5 and posts == ["7"], (got, took, posts)
        got, took, _ = await stopped(lambda b, t: (t.send_document(7, 0, doc),), 1)
        assert got == [None] and 0.5 < took < 1.5 and posts == ["7", "7"], (got, took, posts)
    finally:
        m.http_multipart, m.Telegram.FLOOD_TRIES, m.Telegram.CHAT_GAP = real, 4, 1.1

    # --- a chat Telegram refuses for good pauses its subscription instead of being retried every cycle --------------
    class GoneTelegram(RecTelegram):
        async def call(self, method, payload=None, timeout=15):
            if (payload or {}).get("chat_id") == 9:
                raise m.RemoteError("HTTP 403: Forbidden: bot was blocked by the user")
            return await super().call(method, payload, timeout)
    stg = GoneTelegram()
    scfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "1", "SYMBOLS": "UNITREEUSDT", "PROBABILITY": "off"})
    sbot = m.Bot(scfg, m.Store(":memory:"), Market(scfg), stg)
    sbot.store.put("subscriptions", {"9:0": {"chat": 9, "thread": 0, "active": True}, "1:0": {"chat": 1, "thread": 0, "active": True}})
    assert not await sbot.tell(9, 0, "hello"); await sbot.drain_deliveries()
    subs = sbot.subscriptions()
    assert not subs["9:0"]["active"] and subs["9:0"]["suspended"] == "bot was blocked by the user" and subs["1:0"]["active"], subs
    assert [c for c, _ in stg.sent] == [1] and "已自动暂停" in stg.sent[0][1], stg.sent  # the administrator was told
    assert "已自动暂停" in sbot.status("9:0")
    print("DELIVERY_OK")


asyncio.run(run())
