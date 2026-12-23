"""1.155.42 (the owner's pick, 12-23: "三个慢命令改成分片"): the three passes over the kept data that held the event loop for
seconds — /samples and samples.csv (14–20 s at 304,000 samples where measured), /calib all (7.6–9.5 s), the day's pruning of
the samples (3.0–3.6 s) — made a piece at a time, the loop's turn between any two. What must hold: the same rows, the same
file, the same text, the same samples dropped and the same σ factors as the passes in one piece; one such pass at a time;
nothing of the table held between two pieces; and a pass given up half-way has changed nothing."""
import asyncio, copy, gc, itertools, logging, math, os, random, sys, tempfile, threading, time, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

NOW = int(dt.datetime(2026, 12, 23, 12, 0, tzinfo=m.BEIJING).timestamp() * 1000)
ENV = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}
TOKEN = "t" * 24


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def make_bot(store=None, **env):
    return m.Bot(m.Config.from_env({**ENV, **env}), store if store is not None else m.Store(":memory:"), FM(NOW), None)


ST = 0.5 * math.sqrt(2.7e-5)


LATE_CLOSES = ("101", "99", "100.02", "100.4", "99.1")


def end_late(store) -> None:
    """The kept ends of the five markets that ended while the bot was down: from here on a pass settles their samples."""
    for i, close in enumerate(LATE_CLOSES):
        store.put(f"updown:late{i}-updown-15m:end", {"open": NOW - (i + 70) * 900_000 + 840_000, "close": close})


def fill(store, old=False, odd=False, ends=True) -> None:
    """The samples of a bot that has run a while: 57 settled 15-minute markets of two cards — their keys' order not their
    times', every fifth market's four samples at one time (ties in the order) — nine daily ones (pooled), five that ended
    while the bot was down (a kept end: settled by whichever pass reads them), three still running, a record that is no
    sample; ``old``: seven markets past the sixty days and one with a sample on either side; ``odd``: a sample without a time."""
    rnd = random.Random(42)
    for i in range(57):
        key, card, stem = (("UNITREE-15M", "宇树 15分涨跌", "u") if i % 3 else ("BTC-15M", "BTC 15分涨跌", "b"))
        slug, start, z = f"{stem}{(i * 37) % 101:03d}-updown-15m", NOW - (i + 3) * 900_000, rnd.uniform(-2, 2)
        base = {"start": start, "end": start + 900_000, "slug": slug, "key": key, "kind": "window", "card": card, "up": round(rnd.uniform(0.2, 0.8), 3),
                "mkt": round(rnd.uniform(0.2, 0.8), 2), "sigma": 0.5, "sigma_raw": 0.5, "calib": 1.0, "model": 3, "tau": 2.7e-5, "line": 100.0,
                "result": 1.0 if z > 0 else 0.0, "final": 100.0 * math.exp(z * ST)}
        for left in (840, 600, 300, 120):
            store.put(f"wsample:{slug}:{left}", {**base, "t": start if not i % 5 else start + (900 - left) * 1000, "left": left, "move": z * ST * left / 840})
    for i in range(9):
        slug, start, z = f"d{i}-updown-day", NOW - (i + 2) * m.DAY_MS, rnd.uniform(-2, 2)
        for left in (43200, 21600, 7200, 1800):
            store.put(f"wsample:{slug}:{left}", {"t": start + m.DAY_MS - left * 1000, "start": start, "end": start + m.DAY_MS, "slug": slug, "key": f"C{i % 3}-DAY", "kind": "day",
                                                 "card": f"币 {i % 3} 日涨跌", "left": left, "up": 0.55, "sigma": 0.6, "sigma_raw": 0.6, "model": 2, "tau": left / 31_557_600,
                                                 "line": 50.0, "move": z * 0.01, "result": 1.0 if z > 0 else 0.0, "final": 50.0 * math.exp(z * 0.01)})
    for i in range(5):  # ended while the bot was down
        slug, start = f"late{i}-updown-15m", NOW - (i + 70) * 900_000
        for left in (840, 300):
            store.put(f"wsample:{slug}:{left}", {"t": start + (900 - left) * 1000, "start": start, "end": start + 900_000, "slug": slug, "key": "UNITREE-15M", "kind": "window",
                                                 "card": "宇树 15分涨跌", "left": left, "up": 0.6, "sigma": 0.5, "sigma_raw": 0.5, "model": 3, "tau": 2.7e-5, "line": 100.0})
    if ends:
        end_late(store)
    for i in range(3):  # still running: no end kept
        slug = f"run{i}-updown-15m"
        store.put(f"wsample:{slug}:840", {"t": NOW - 60_000, "start": NOW - 120_000, "end": NOW + 780_000, "slug": slug, "key": "BTC-15M", "kind": "window",
                                          "card": "BTC 15分涨跌", "left": 840, "up": 0.5, "sigma": 0.5, "sigma_raw": 0.5, "model": 3, "tau": 2.7e-5, "line": 100.0})
    store.put("wsample:zz-odd:840", "not a sample")
    if old:
        for i in range(7):
            slug, start, z = f"old{i}-updown-15m", NOW - 61 * m.DAY_MS - i * 900_000, 1.5 - i * 0.4
            for left in (840, 120):
                store.put(f"wsample:{slug}:{left}", {"t": start + (900 - left) * 1000, "start": start, "end": start + 900_000, "slug": slug, "key": "UNITREE-15M", "kind": "window",
                                                     "card": "宇树 15分涨跌", "left": left, "up": 0.6, "sigma": 0.5, "sigma_raw": 0.5, "model": 3, "tau": 2.7e-5, "line": 100.0,
                                                     "move": z * ST * left / 840, "result": 1.0, "final": 101.0})
        # one market with a sample on either side of the sixty days (never the bot's own: a market lasts a day at the most): its
        # earliest counted sample goes, the later one is the market's from then on
        for left, age, z in ((840, 60 * m.DAY_MS + 5_000, 2.0), (120, 60 * m.DAY_MS - 5_000, 0.5)):
            store.put(f"wsample:edge-updown-15m:{left}", {"t": NOW - age, "start": NOW - age, "end": NOW - age + 900_000, "slug": "edge-updown-15m", "key": "BTC-15M", "kind": "window",
                                                          "card": "BTC 15分涨跌", "left": left, "up": 0.6, "sigma": 0.5, "sigma_raw": 0.5, "model": 3, "tau": 2.7e-5,
                                                          "line": 100.0, "move": z * ST, "result": 1.0, "final": 101.0})
    if odd:
        store.put("wsample:odd-updown-15m:840", {"t": "x", "slug": "odd-updown-15m", "kind": "window", "left": 840})


def twin(old=False, odd=False, small=True, ends=True, **env):
    store = m.Store(":memory:")
    fill(store, old, odd, ends)
    bot = make_bot(store, **env)
    if small:  # a few samples a piece: the boundaries of pages, lots and pieces all met with a few hundred samples
        bot.WSAMPLE_PAGE, bot.WSAMPLE_LOT, bot.WSAMPLE_CSV_LOT, bot.STORE_PAGE, bot.RESULTS_STEP_S = 6, 7, 3, 4, 0.0
    return bot


def kept(bot) -> list:
    return sorted((k, repr(v)) for k, v in bot.store.items("wsample:"))


def factors(bot):
    return copy.deepcopy(bot.sigma_moves), dict(bot.sigma_calib_cache)


class Row(dict):
    """A record that notes it was read (get) — how many of them a stretch of the loop went through (Turns.most). The main
    thread's reads alone: a report's lines are made of the rows in a worker thread, the loop free meanwhile."""
    seen: set = set()

    def get(self, key, default=None):
        if threading.current_thread() is threading.main_thread():
            Row.seen.add(id(self))
        return dict.get(self, key, default)


def counted(bot) -> None:
    """The records ``bot`` reads a page at a time (Store.page: every pass in slices) handed out as Rows."""
    page = bot.store.page
    bot.store.page = lambda prefix, start="", limit=m.PARSE_CHUNK: [(k, Row(v) if isinstance(v, dict) else v) for k, v in page(prefix, start, limit)]


class Turns:
    """The event loop's turns as a pass takes them (loop_turn), counted — whether anything else ran in each, and the most
    records (Row) one stretch between two turns read."""
    def __init__(self):
        self.n, self.events, self.real, self.most = 0, [], m.loop_turn, 0

    def stretch(self):
        self.most = max(self.most, len(Row.seen))
        Row.seen.clear()

    async def turn(self):
        self.n += 1
        self.events.append("turn")
        self.stretch()
        await self.real()

    def __enter__(self):
        m.loop_turn = self.turn
        Row.seen.clear()
        return self

    def __exit__(self, *exc):
        m.loop_turn = self.real
        self.stretch()

    def apart(self, what: str) -> bool:
        """No two ``what`` events without the loop's turn between them."""
        return all(not (a == what and b == what) for a, b in zip(self.events, self.events[1:])) and what in self.events


# --- Store.page: a page of each()'s records, and nothing of the table held after it --------------------------------------------
def store_page() -> None:
    store = m.Store(":memory:")
    for i in range(23):
        store.put(f"p:{i:03d}", {"i": i})
    store.put("q:other", 1)
    whole = store.items("p:")
    assert len(whole) == 23 and store.page("p:", "", 1000) == whole and store.page("p:") == whole, "a page larger than what there is: all of it"
    for limit in (1, 2, 5, 7, 23, 24):
        got, start, pages = [], "", 0
        while True:
            page = store.page("p:", start, limit)
            got += page
            pages += 1
            if len(page) < limit:
                break
            start = page[-1][0] + "\x00"
        assert got == whole and pages == 23 // limit + 1, (limit, pages)
    assert [k for k, _ in store.page("p:", "p:021", 5)] == ["p:021", "p:022"] and store.page("p:", "p:999", 5) == [] and store.page("zz:", "", 5) == []
    assert [k for k, _ in store.page("p:", "", 0)] == ["p:000"], "never less than a record a page"
    store.close()
    with tempfile.TemporaryDirectory() as folder:  # a database on disk: the read of a pass left open, and a page's
        store = m.Store(os.path.join(folder, "s.sqlite3"))
        for i in range(3 * m.PARSE_CHUNK):
            store.put(f"p:{i:04d}", {"i": i})
        assert store.flush(5.0)
        long_read = store.each("p:")
        assert next(long_read)[0] == "p:0000"
        store.put("q:a", 1)
        assert store.flush(5.0)
        assert store.get("q:a") is None and store.keys("q:") == [], "each() left open: this thread's reads see the table as it stood at the pass's first row"
        long_read.close()
        assert store.get("q:a") == 1
        assert [k for k, _ in store.page("p:", "", 3)] == ["p:0000", "p:0001", "p:0002"]
        store.put("q:b", 2)
        assert store.flush(5.0)
        assert store.get("q:b") == 2 and store.keys("q:") == ["q:a", "q:b"], "a page holds nothing of the table once it is returned"
        assert store.page("p:", "", 3 * m.PARSE_CHUNK + 5) == store.items("p:")
        store.close()
    print("store_page ok")


# --- sorted_later: sorted()'s order, the rows of one key as they came ------------------------------------------------------------
async def sorted_pieces() -> None:
    rnd = random.Random(7)
    for n, lot in ((0, 4), (1, 4), (3, 4), (4, 4), (5, 4), (8, 4), (9, 4), (23, 4), (64, 1), (3000, 1024), (2048, 1024), (2049, 1024)):
        rows = [[rnd.randrange(5), i] for i in range(n)]  # five keys: most rows share theirs with others
        want = sorted(rows, key=lambda r: r[0])
        given = list(rows)
        with Turns() as turns:
            got = await m.sorted_later(given, lambda r: r[0], lot)
        assert len(got) == n and all(a is b for a, b in zip(got, want)), (n, lot)
        assert given == [], "the list given is emptied on the way: its rows are the returned list's"
        # the loop's turn after every lot sorted, after every half lot merged, and as the lots are let go (32,768 rows' worth a time)
        lots = -(-n // lot)
        assert turns.n == (lots + -(-n // max(lot // 2, 1)) + -(-lots // max(32768 // lot, 1)) if n > lot else 0), (n, lot, turns.n)
    got = await m.sorted_later([[2, "a"], [1, "b"], [2, "c"], [1, "d"]], lambda r: r[0])
    assert got == [[1, "b"], [1, "d"], [2, "a"], [2, "c"]]
    print("sorted_pieces ok")


# --- loop_turn: a timer that came due during a slice runs its task before the next slice -------------------------------------------
async def letting_go() -> None:
    """window_drop: a pass's rows let go a lot at a time, the loop's turn between two — whatever else refers to a row keeps it."""
    bot = twin()  # (a lot of 7)
    row = {"x": 1}
    a, b, c, none = list(range(20)), list(range(7)), [row], []
    with Turns() as turns:
        await bot.window_drop(a, none, b, c)
    assert a == b == c == none == [] and row == {"x": 1} and turns.n == 3 + 0 + 1 + 1, turns.n
    print("letting_go ok")


async def turns_of_the_loop() -> None:
    assert m.LOOP_TURNS == 3
    order: list[str] = []

    async def waiter():
        await asyncio.sleep(0.001)
        order.append("the timer's task")
        await asyncio.sleep(0)
        order.append("its next step")

    async def passing():
        for n in range(3):
            if not n:
                time.sleep(0.01)  # (the slice during which the timer comes due)
            order.append(f"slice {n}")
            await m.loop_turn()
    task = asyncio.ensure_future(waiter())
    await asyncio.sleep(0)
    await passing()
    await task
    assert order == ["slice 0", "the timer's task", "slice 1", "its next step", "slice 2"], order
    print("turns_of_the_loop ok")


# --- window_page: window_items a page at a time, no market in two pages ---------------------------------------------------------------
def pages() -> None:
    one, paged = twin(), twin()
    for bot in (one, paged):  # a market with more samples than a page holds
        for left in range(100, 115):
            bot.store.put(f"wsample:many-updown-15m:{left}", {"t": NOW - 1000 - left, "slug": "many-updown-15m", "kind": "window", "left": left, "key": "X", "final": 1.0, "result": 1.0})
    late_one, late_paged = set(), set()
    whole = list(one.window_items(late_one))
    got, start, n, sizes = [], "", 0, []
    while True:
        page, start = paged.window_page(start, late_paged)
        assert page, "no page without a sample"
        markets = [key.rpartition(":")[0] for key, _ in page]
        assert not got or got[-1][0].rpartition(":")[0] != markets[0], "a market's samples are all in one page"
        got += page
        sizes.append(len(page))
        n += 1
        if not start:
            break
        assert start > page[-1][0] and start.startswith("wsample:")
    assert got == whole and len(whole) == 57 * 4 + 9 * 4 + 5 * 2 + 3 + 15, len(whole)
    assert n > 30 and max(sizes) == 15 and sorted(set(sizes) - {15}) and max(set(sizes) - {15}) <= 6, sizes
    assert late_one == late_paged == {f"late{i}-updown-15m" for i in range(5)}, late_paged  # (late2 ends within the tie band: its move kept, no result — settled all the same)
    assert paged.store.get("wsample:late2-updown-15m:840")["result"] is None and paged.store.get("wsample:late2-updown-15m:840")["final"] == 100.02
    assert kept(one) == kept(paged) and paged.store.get("wsample:late0-updown-15m:840")["result"] == 1.0 and paged.store.get("wsample:late1-updown-15m:300")["result"] == 0.0
    assert paged.window_page("wsample:zzzz") == ([], "") and make_bot().window_page() == ([], "")
    print("pages ok")


# --- /samples: the same file, counts, store and factors as in one piece -------------------------------------------------------------
async def samples() -> None:
    for small in (True, False):
        one, sliced = twin(small=small, ends=False), twin(small=small, ends=False)
        for bot in (one, sliced):
            bot.sigma_measure()
            end_late(bot.store)  # (ended since the factors were measured: the pass settles them and counts them in)
        before = factors(one)
        rows = one.window_rows()
        text = one.window_csv(rows).encode("utf-8")
        counts = (len(rows), sum(r.get("result") is not None for r in rows), len({r.get("slug") for r in rows}))
        assert counts == (277, 272, 74) and factors(one) != before, (counts, "the late ones settled and counted in")
        seen: dict = {"collector": [], "rows": None}
        page, csv_later, texts = sliced.window_page, sliced.window_csv_later, sliced.window_csv_texts
        with Turns() as turns:
            def window_page(start="", late=None):
                turns.events.append("page")
                seen["collector"].append(gc.isenabled())
                return page(start, late)

            def window_csv_texts(rows, lot=0):
                for piece in texts(rows, lot):
                    turns.events.append("piece")
                    yield piece

            async def window_csv_later(rows):
                seen["rows"] = rows
                return await csv_later(rows)
            sliced.window_page, sliced.window_csv_texts, sliced.window_csv_later = window_page, window_csv_texts, window_csv_later
            sliced.window_rows = lambda: 1 / 0  # (never in one piece)
            counted(sliced)
            ticks = [0]

            async def ticker():
                while True:
                    ticks[0] += 1
                    await asyncio.sleep(0)
            other = asyncio.ensure_future(ticker())
            assert gc.isenabled()
            data, n, done, markets = await sliced.samples_file()
            other.cancel()
        assert data == text and (n, done, markets) == counts, (n, done, markets)
        assert kept(sliced) == kept(one) and factors(sliced) == factors(one), "the same samples settled late, the same factors"
        assert gc.isenabled() and not any(seen["collector"]) and seen["collector"], "no automatic collection while the rows are held; on again after"
        assert seen["rows"] == [] and seen["rows"] is not None, "the rows let go before the pass is over"
        if small:
            assert turns.apart("page") and turns.apart("piece") and turns.events.count("page") > 40 and turns.events.count("piece") == 277 // 3 + 1, turns.events.count("piece")
            assert ticks[0] > 3 * turns.events.count("page"), (ticks[0], turns.n)
            # no stretch of the loop goes through the samples: a page's (6), a lot's (7) — and, as the 40 lots are first merged,
            # the first of each
            assert 7 <= turns.most <= -(-277 // 7) + 7 + 6, turns.most
        # the command: the same file, made of the slices (window_rows still refuses) — its pieces joined off the loop
        threads, to_thread = [], asyncio.to_thread

        async def recorded(func, *args):
            threads.append(getattr(func, "__name__", ""))
            return await to_thread(func, *args)
        asyncio.to_thread = recorded
        try:
            doc = await sliced.cmd_samples(m.Request("/samples", [], 1, 0, 42))
        finally:
            asyncio.to_thread = to_thread
        assert isinstance(doc, m.Document) and doc.data == text and doc.filename.startswith("model-samples-") and threads == ["join"], (threads, doc.filename)
        assert doc.caption == "模型样本 277 条（已有结果 272 条），74 个市场；列的含义见 README", doc.caption
        del sliced.window_page, sliced.window_csv_texts, sliced.window_csv_later, sliced.store.page
    # the pieces themselves: joined, window_csv's text — whatever the lot
    bot = twin()
    rows = bot.window_rows()
    whole = bot.window_csv(rows)
    for lot in (0, 1, 2, 3, 276, 277, 278, 1000):
        pieces = list(bot.window_csv_texts(rows, lot))
        assert "".join(pieces) == whole and len(pieces) == (1 if not lot else 277 // lot + 1) and len(rows) == 277, (lot, len(pieces))
    assert await bot.window_csv_later(list(rows)) == whole.encode("utf-8") and whole.startswith("\ufeff")
    # no sample: the heading alone, and /samples says so
    empty = make_bot()
    assert await empty.samples_file() == (empty.window_csv([]).encode("utf-8"), 0, 0, 0) and empty.window_csv([]).startswith("\ufefftime,card,kind,market,")
    assert (await empty.cmd_samples(m.Request("/samples", [], 1, 0, 42))).startswith("还没有样本")
    print("samples ok")


# --- one pass over the samples at a time ----------------------------------------------------------------------------------------------
async def one_at_a_time() -> None:
    bot, alone = twin(old=True), twin(old=True)
    for b in (bot, alone):
        b.sigma_measure()
    page, who = bot.window_page, []

    def window_page(start="", late=None):
        who.append(asyncio.current_task().get_name())
        return page(start, late)
    bot.window_page = window_page
    assert not bot.window_gate().locked() and bot.window_gate() is bot.window_gate()
    file, report, pruned = await asyncio.gather(*(asyncio.create_task(coro, name=name) for name, coro in (
        ("file", bot.samples_file()), ("report", bot.window_report_later()), ("prune", bot.window_prune_later(NOW)))))
    runs = [name for name, _ in itertools.groupby(who)]
    assert runs == ["file", "report", "prune"] and len(who) > 120, runs
    assert not bot.window_gate().locked() and gc.isenabled()
    assert file == await alone.samples_file() and report == await alone.window_report_later() and pruned == await alone.window_prune_later(NOW) == 15
    assert kept(bot) == kept(alone) and factors(bot) == factors(alone)
    print("one_at_a_time ok")


# --- the day's pruning: the same samples dropped, the same factors; nothing changed by a pass given up half-way -------------------------
async def pruning() -> None:
    one, sliced, given_up = (twin(old=True, odd=True, ends=False) for _ in range(3))
    for bot in (one, sliced, given_up):
        bot.sigma_measure()
        end_late(bot.store)  # (ended since: settled by the pruning's pass on its way, counted in at its end)
    before, keys_before = factors(one), {k for k, _ in kept(one)}
    assert one.window_prune(NOW) == 15 and factors(one) != before
    page, ends = sliced.window_page, []
    real_end = sliced.window_prune_end
    with Turns() as turns:
        def window_page(start="", late=None):
            turns.events.append("page")
            return page(start, late)

        def window_prune_end(old, again):
            ends.append((turns.events.count("page"), len(old), sorted(slug for slug, _ in again), {k for k, _ in kept(sliced)} >= set(old), factors(sliced) == before))
            return real_end(old, again)
        sliced.window_page, sliced.window_prune_end = window_page, window_prune_end
        assert await sliced.window_prune_later(NOW) == 15
    pages_n = turns.events.count("page")
    assert turns.apart("page") and pages_n > 40
    # put into effect once, at the pass's end: nothing dropped and no factor touched before it
    assert len(ends) == 1 and ends[0][0] == pages_n and ends[0][1] == 15 and ends[0][3] and ends[0][4], ends
    assert ends[0][2] == sorted(["edge-updown-15m"] + [f"old{i}-updown-15m" for i in range(7)] + [f"late{i}-updown-15m" for i in range(5)]), ends[0][2]
    assert kept(sliced) == kept(one) and factors(sliced) == factors(one), "the same samples left, the same factors"
    left = {k for k, _ in kept(sliced)}
    assert keys_before - left == {f"wsample:old{i}-updown-15m:{left_s}" for i in range(7) for left_s in (840, 120)} | {"wsample:edge-updown-15m:840"}
    assert "wsample:odd-updown-15m:840" in left and "wsample:edge-updown-15m:120" in left, "a sample without a time is kept; the market on the edge keeps its later one"
    moves = sliced.sigma_moves
    assert not any(f"old{i}-updown-15m" in moves["UNITREE-15M"] for i in range(7)) and abs(moves["BTC-15M"]["edge-updown-15m"] - m.sample_z(sliced.store.get("wsample:edge-updown-15m:120"), raw=True) ** 2) < 1e-12
    assert await sliced.window_prune_later(NOW) == 0 and factors(sliced) == factors(one)
    # given up half-way (the bot stopping): nothing dropped, no factor touched — the next pass does it all
    start_factors = factors(given_up)
    task = asyncio.ensure_future(given_up.window_prune_later(NOW))
    for _ in range(60):
        await asyncio.sleep(0)
    assert not task.done()
    task.cancel()
    try:
        await task
        assert False, "the pass was cancelled"
    except asyncio.CancelledError:
        pass
    assert {k for k, _ in kept(given_up)} == keys_before and factors(given_up) == start_factors and not given_up.window_gate().locked() and gc.isenabled()
    assert await given_up.window_prune_later(NOW) == 15 and kept(given_up) == kept(one) and factors(given_up) == factors(one)
    # the factors never measured (SIGMA_CALIB off, nothing priced yet): the samples dropped, nothing to count
    fresh_one, fresh = twin(old=True), twin(old=True)
    assert fresh_one.window_prune(NOW) == await fresh.window_prune_later(NOW) == 15 and fresh.sigma_moves is None and kept(fresh) == kept(fresh_one)
    print("pruning ok")


# --- sigma_note_many: the factors of several markets' notes, one after another ------------------------------------------------------------
def notes() -> None:
    one, many = twin(old=True, small=False), twin(old=True, small=False)
    for bot in (one, many):
        bot.sigma_measure()
    before = factors(one)
    row = lambda slug, key, left, z, kind="window": {"slug": slug, "key": key, "kind": kind, "left": left, "move": z * ST, "sigma": 0.5, "sigma_raw": 0.5, "tau": 2.7e-5,
                                                     "model": 3 if kind == "window" else 2, "result": 1.0, "final": 101.0}
    changes = [("old0-updown-15m", []),                                                                   # its samples gone
               ("old1-updown-15m", [row("old1-updown-15m", "UNITREE-15M", 120, 0.3)]),                       # its earliest gone: the later one counts
               ("new-updown-15m", [row("new-updown-15m", "BTC-15M", 300, 1.1), row("new-updown-15m", "BTC-15M", 840, -0.7)]),  # a market not counted before
               ("old2-updown-15m", [row("old2-updown-15m", "BTC-15M", 840, 0.9)]),                           # counted for another card from now on
               ("d0-updown-day", []), ("d1-updown-day", [row("d1-updown-day", "C1-DAY", 1800, 2.2, "day")]),  # the pooled daily ones
               ("never-there", []),
               ("old0-updown-15m", [row("old0-updown-15m", "UNITREE-15M", 840, 1.9)])]                       # the same market again: the last word counts
    for slug, rows in changes:
        one.sigma_note(slug, rows)
    calls, real = [0], many.sigma_factor

    def sigma_factor(moves):
        calls[0] += 1
        return real(moves)
    many.sigma_factor = sigma_factor
    many.sigma_note_many(changes)
    del many.sigma_factor
    assert factors(many) == factors(one) != before
    assert calls[0] == 3, f"each key touched gets its factor once ({calls[0]}): UNITREE-15M, BTC-15M, the daily pool"
    moves = many.sigma_moves
    assert abs(moves["UNITREE-15M"]["old0-updown-15m"] - 1.9 ** 2) < 1e-9 and abs(moves["UNITREE-15M"]["old1-updown-15m"] - 0.3 ** 2) < 1e-9
    assert abs(moves["BTC-15M"]["new-updown-15m"] - 0.7 ** 2) < 1e-9 and "old2-updown-15m" in moves["BTC-15M"] and "old2-updown-15m" not in moves["UNITREE-15M"]
    assert "d0-updown-day" not in moves[m.CRYPTO_DAY_CALIB] and abs(moves[m.CRYPTO_DAY_CALIB]["d1-updown-day"] - 2.2 ** 2) < 1e-9
    assert many.sigma_calib_cache["BTC-15M"] == many.sigma_factor(moves["BTC-15M"])
    # a sample that cannot be read as one: nothing half counted — every key measured again at the next call
    logged = []
    for bot, call in ((one, lambda: one.sigma_note("bad", bad)), (many, lambda: many.sigma_note_many([("old3-updown-15m", []), ("bad", bad)]))):
        bad = [row("bad", "BTC-15M", 300, 1.0), dict(row("bad", "BTC-15M", 300, 1.0), left="x")]
        bot.log_limited = lambda key, text, *a, **k: logged.append((key, text))
        call()
        assert bot.sigma_moves is None and bot.sigma_calib_cache == {}
    assert [key for key, _ in logged] == ["sigma-note"] * 2 and "bad 的样本读不出来" in logged[1][1] and logged[0][1] == logged[1][1], logged
    del many.log_limited
    many.sigma_note_many(changes)  # nothing before the first measure
    assert many.sigma_moves is None and many.sigma_calib_cache == {}
    many.sigma_measure()
    assert "old3-updown-15m" in many.sigma_moves["UNITREE-15M"], "measured again from the samples: nothing of the failed batch counted"
    print("notes ok")


# --- window_sample: the running bot prunes in a task of its own, a one-off run here and now ----------------------------------------------
async def the_job() -> None:
    running, once, failing = twin(old=True), twin(old=True), twin(old=True)
    logs: list[str] = []

    class Logged(logging.Handler):
        def emit(self, record):
            logs.append(record.getMessage())
    handler, level = Logged(), m.LOG.level
    m.LOG.addHandler(handler)
    m.LOG.setLevel(logging.INFO)
    try:
        assert once.reference_tasks == [] and once.window_sample(NOW) == 0
        assert "wsample:old0-updown-15m:840" not in {k for k, _ in kept(once)} and once.__dict__.get("wsample_job") is None, "no loop of the bot's running: pruned here, in one piece"
        assert once.window_sample(NOW) == 0 and logs == [f"模型样本整理：清掉 15 条 {m.WSAMPLE_KEEP_DAYS} 天前的"], logs
        running.reference_tasks = [object()]
        assert running.window_sample(NOW) == 0
        job = running.wsample_job
        assert isinstance(job, asyncio.Task) and job.get_name() == "wsample-prune" and not job.done() and job in running.loose_tasks()
        assert "wsample:old0-updown-15m:840" in {k for k, _ in kept(running)}, "nothing dropped yet: the pass is the task's, in slices"
        assert running.window_sample(NOW) == 0 and running.wsample_job is job, "one pruning a day"
        await job
        assert kept(running) == kept(once) and logs == [f"模型样本整理：清掉 15 条 {m.WSAMPLE_KEEP_DAYS} 天前的"] * 2, logs
        # a pass that fails: said, not raised — the next one a day on
        failing.reference_tasks = [object()]

        async def broken(now_ms):
            raise RuntimeError("disk I/O error")
        failing.window_prune_later = broken
        said: list = []
        failing.log_limited = lambda key, text, *a, **k: said.append((key, text))
        failing.window_sample(NOW)
        await failing.wsample_job
        assert said == [("wsample-prune", "模型样本整理没做成（明天再做）：disk I/O error")] and failing.wsample_job.exception() is None, said
    finally:
        m.LOG.removeHandler(handler)
        m.LOG.setLevel(level)
    print("the_job ok")


# --- /calib all: the three other parts, each the lines of the report in one piece ----------------------------------------------------------
def with_marks(bot) -> None:
    kinds = list(m.SIM_KINDS)
    for i in range(40):
        market = f"mk{i % 13}"
        bot.store.put(f"mark:{market}:{i:03d}", {"kind": kinds[(i % 13) % len(kinds)], "key": "K", "market": market, "up": round(0.3 + (i % 7) * 0.07, 2), "mkt": round(0.35 + (i % 5) * 0.06, 2), "t": NOW - i * 3_600_000})
    bot.store.put("mark:nothing:000", {"kind": kinds[0], "market": "nothing"})      # no fair price: not a snapshot the report scores
    bot.store.put("mark:text:000", "x")
    for i in range(31):
        market = f"sh{i % 9}"
        bot.store.put(f"shadow:{market}:{i:03d}", {"kind": "day", "key": "C0-DAY", "market": market, "side": "up" if i % 2 else "down", "edge": round(0.02 + (i % 6) * 0.01, 3),
                                                   "need": 0.02, "cost": round(0.4 + (i % 4) * 0.05, 2), "t": NOW - i * 600_000})
    bot.store.put("shadow:none:000", {"market": "none"})

    def sim_result(pseudo, now_ms):  # the markets' results as the bot's own settlement would give them: some decided, some not, one unreadable
        n = int("".join(ch for ch in str(pseudo["market"]) if ch.isdigit()) or 0)
        if n % 4 == 3:
            return None
        if n == 6:
            raise KeyError("a market the bot no longer prices")
        return (1.0 if n % 2 else 0.0, "x")
    bot.sim_result = sim_result


async def reports() -> None:
    one, sliced = twin(), twin()
    for bot in (one, sliced):
        with_marks(bot)
        bot.sigma_measure()
    marks, shadow, window = one.mark_report(), one.shadow_report(), one.window_report()
    assert len(marks) > 3 and len(shadow) > 3 and len(window) > 10 and any("已出结果" in line for line in marks) and any("门槛" in line for line in shadow)
    threads: list = []
    scored: list = []
    for name in ("mark_lines", "shadow_lines", "window_lines"):
        def lines(*args, name=name, real=getattr(sliced, name)):
            threads.append((name, threading.current_thread() is threading.main_thread()))
            if name == "window_lines":
                scored.append((args[0], len(args[0])))
            return real(*args)
        setattr(sliced, name, lines)
    with Turns() as turns:
        page = sliced.store.page

        collector: list = []

        def paged(prefix, start="", limit=m.PARSE_CHUNK):
            turns.events.append(prefix)
            collector.append((prefix, gc.isenabled()))
            return [(k, Row(v) if isinstance(v, dict) else v) for k, v in page(prefix, start, limit)]
        sliced.store.page = paged
        results = sliced.market_result

        def market_result(pseudo, now_ms):
            turns.events.append("result")
            return results(pseudo, now_ms)
        sliced.market_result = market_result
        assert await sliced.mark_report_later() == marks and await sliced.shadow_report_later() == shadow and await sliced.window_report_later() == window
        assert len(scored) == 1 and scored[0][0] == [] and scored[0][1] > 200, "the samples' rows let go a lot at a time once the lines are made"
        assert turns.apart("mark:") and turns.apart("shadow:") and turns.apart("wsample:") and turns.apart("result")
        assert turns.events.count("mark:") == 42 // 4 + 1 and turns.events.count("shadow:") == 32 // 4 + 1 and turns.events.count("result") == 13 + 9
        assert 7 <= turns.most <= -(-277 // 7) + 7 + 6, f"no stretch of the loop goes through the rows ({turns.most})"
        assert {prefix for prefix, on in collector if on} == {"mark:", "shadow:"} and not any(on for prefix, on in collector if prefix == "wsample:"), "a part by itself: the samples' pass alone holds the collector off"
        del turns.events[:], threads[:], collector[:]
        assert gc.isenabled() and await sliced.calibration_more_later() == marks + shadow + window and gc.isenabled()
        assert len(collector) > 60 and not any(on for _, on in collector), "no automatic collection while the whole report's other parts hold their rows"
        assert threads == [("mark_lines", False), ("shadow_lines", False), ("window_lines", False)], threads
    del sliced.store.page, sliced.market_result
    assert kept(sliced) == kept(one) and factors(sliced) == factors(one)
    # the records read in pages: store.items' in the same order, whatever the page — a last page that is full is followed by an empty one
    for size in (1, 3, 4, 5, 7, 42, 1000):
        sliced.STORE_PAGE = size
        assert await sliced.store_rows_later("mark:", sliced.mark_kept) == [v for _, v in sliced.store.items("mark:") if sliced.mark_kept(v)], size
        assert await sliced.store_rows_later("mark:", lambda v: True) == [v for _, v in sliced.store.items("mark:")] and await sliced.store_rows_later("none:", lambda v: True) == []
    # the factors never measured: measured for the report on the way — window_report's figures — and not kept as the bot's own
    for env in ({}, {"SIGMA_CALIB": "off"}):
        fresh_one, fresh = twin(**env), twin(**env)
        want = fresh_one.window_report()
        assert fresh_one.sigma_moves is not None and fresh.sigma_moves is None
        got = await fresh.window_report_later()
        assert got == want and fresh.sigma_moves is None and fresh.sigma_calib_cache == {}, "measured for the report alone"
        assert any(("SIGMA_CALIB=off，卡片不用它" if env else "卡片按它定价") in line for line in got) and any("σ 校准系数：×" in line and "×1.00（按 0 个" not in line for line in got)
    empty = make_bot()
    assert await empty.window_report_later() == [] and await empty.mark_report_later() == [] and await empty.shadow_report_later() == [] and await empty.calibration_more_later() == []
    # the whole text, and the daily cards' alone: calibration_text's — the snapshots sifted off the loop, old ones told of
    for bot in (one, sliced):
        for i in range(9):
            bot.store.put(f"pred:OLD:{i}", {"key": "OLD", "t": NOW - i * 1_800_000, "up": 0.5})  # (from before 1.14: without the fit's inputs)
        bot.store.put("pred:TEXT:0", "x")
        bot.store.put("outcome:OLD:20261222", "101.5")
    sliced.STORE_PAGE = 4
    where: list = []
    real = m.calibration_report

    def report(preds, outcomes):
        where.append((len(preds), dict(outcomes), threading.current_thread() is threading.main_thread()))
        return real(preds, outcomes)
    m.calibration_report = report
    try:
        whole, daily = one.calibration_text(True), one.calibration_text(False)
        del where[:]
        sifted = sliced.calibration_preds
        given: list = []

        def calibration_preds(saved, full):
            where.append(("sift", len(saved), threading.current_thread() is threading.main_thread()))
            given.append(saved)
            return sifted(saved, full)
        sliced.calibration_preds = calibration_preds
        for name in ("mark_report", "shadow_report", "window_report"):  # (the whole report's other parts: never in one piece)
            setattr(sliced, name, lambda: 1 / 0)
        page = sliced.store.page
        with Turns() as turns:
            def paged(prefix, start="", limit=m.PARSE_CHUNK):
                turns.events.append(prefix)
                return page(prefix, start, limit)
            sliced.store.page = paged
            assert await sliced.calibration_text_later(True) == whole and await sliced.calibration_text_later(False) == daily
            # (9 snapshots and the record that is none: 10 under pred:, read 4 at a time — three pages a report)
            assert turns.apart("pred:") and turns.events.count("pred:") == 2 * 3, turns.events.count("pred:")
        del sliced.store.page
        assert where == [("sift", 9, False), (0, {"OLD:20261222": 101.5}, False)] * 2, where
        assert given == [[], []], "the snapshots let go once they are sifted"
    finally:
        m.calibration_report = real
    assert "（忽略 9 条旧格式快照）" in whole.splitlines()[0] and "（忽略 9 条旧格式快照）" in daily.splitlines()[0] and whole.endswith("\n".join(window)) and "/calib all" in daily
    assert one.calibration_inputs(True) == ([], {"OLD:20261222": 101.5}, "（忽略 9 条旧格式快照）")
    # the snapshots' file: its rows the oldest first, those of one time and card as the store keeps them
    for bot in (one, sliced):
        for i in range(11):
            bot.store.put(f"pred:K{i % 2}:{i:02d}", {"key": f"K{i % 2}", "t": str(NOW - (i % 3) * 1_800_000), "n": i})
        bot.store.put("pred:BAD:0", {"key": "", "t": "5"})
        bot.store.put("pred:BAD:1", {"key": "K", "t": "soon"})
    page, read = sliced.store.page, []
    sliced.store.page = lambda prefix, start="", limit=m.PARSE_CHUNK: read.append((prefix, limit)) or page(prefix, start, limit)
    for size in (1, 4, 1000):
        sliced.STORE_PAGE = size
        del read[:]
        assert await sliced.calib_rows_later() == one.calib_rows() and len(one.calib_rows()[0]) == 20
        assert read == [("pred:", size)] * (23 // size + 1), (size, read)  # (23 records under pred:, 20 of them rows; a last page that is full is followed by one more)
    del sliced.store.page
    tabled: list = []
    table = sliced.calib_table

    def calib_table(rows, outcomes):
        tabled.append((rows, threading.current_thread() is threading.main_thread()))
        return table(rows, outcomes)
    sliced.calib_table = calib_table
    files = await sliced.calib_files(True)
    assert files[1].data == one.calib_csv()[0] and files[0].data.decode("utf-8-sig") == one.calibration_text(True)
    assert len(tabled) == 1 and tabled[0][0] == [] and not tabled[0][1], "the table made off the loop; its rows let go after"
    print("reports ok")


# --- samples.csv over the web: made in slices before its route, kept, one at a time ----------------------------------------------------------
async def over_the_web() -> None:
    bot = twin()
    bot.sim_has_real = lambda: False  # (a paper bot with no control key: the page's link alone reads its files)
    state = {"clear": True}
    bot.rules_clear = lambda seconds: state["clear"]
    want = bot.window_csv().encode("utf-8")
    made, built = [], []
    file = bot.samples_file

    async def samples_file():
        made.append(len(made))
        return await file()
    bot.samples_file = samples_file
    one_piece = bot.window_csv
    bot.window_csv = lambda rows=None: built.append(1) or one_piece(rows)
    web = m.WebServer(bot, 0, TOKEN)
    web.WARM_KEEP_FACTOR = 1e9  # (kept by what its slices took — here whatever they took: HEAVY_KEEP_MAX_S, the most)
    path = f"/p/{TOKEN}/samples.csv"
    await asyncio.gather(web.warm_for(path, ""), web.warm_for(path, ""), web.warm_for(path, ""))
    assert made == [0] and not web.warming, "whoever asks meanwhile waits for the same one"
    assert web.CACHE_SECONDS["samples.csv"] + 5 < web.HEAVY_KEEP_MAX_S and abs(web.cache["samples.csv"][0] - time.monotonic() - web.HEAVY_KEEP_MAX_S) < 5, "kept as a body made in slices is"
    status, ctype, body = web.route("GET", path, "")
    assert (status, ctype) == (200, "text/csv; charset=utf-8") and body == want and built == [], "the route finds it kept: nothing built in one piece"
    assert web.warms[0] == 1 and web.warms[1] == 0 and web.warms[3] > 0 and web.cache["samples.csv"][1] is body
    await web.warm_for(path, "")
    assert made == [0] and web.route("GET", path, "")[2] is body, "kept: not made again"
    web.cache.clear()
    state["clear"] = False  # the rule taker goes first: nothing begun — the route says so, as ever
    await web.warm_for(path, "")
    assert made == [0] and web.route("GET", path, "")[0] == 503 and built == []
    state["clear"] = True
    await web.warm_for(f"/p/{TOKEN}/other.csv", "")
    assert made == [0]
    # a warm-up that fails: said once, and the route builds the file in one piece, as it always did

    async def broken():
        raise RuntimeError("database is locked")
    said: list = []
    bot.samples_file, bot.log_limited = broken, lambda key, text, *a, **k: said.append((key, text))
    await web.warm_for(path, "")
    assert said == [("web-warm", "样本文件分段生成没做成（这次照旧一次做完）：database is locked")] and web.warms[1] == 1 and "samples.csv" not in web.cache
    assert web.route("GET", path, "")[2] == want and built == [1]
    # a bot without samples_file: the route's own build
    web.cache.clear()
    bot.samples_file = None
    await web.warm_for(path, "")
    assert web.route("GET", path, "")[2] == want and built == [1, 1] and web.warms[0] == 1
    print("over_the_web ok")


store_page()
asyncio.run(sorted_pieces())
asyncio.run(letting_go())
asyncio.run(turns_of_the_loop())
pages()
asyncio.run(samples())
asyncio.run(one_at_a_time())
asyncio.run(pruning())
notes()
asyncio.run(the_job())
asyncio.run(reports())
asyncio.run(over_the_web())
print("SLICES_OK")
