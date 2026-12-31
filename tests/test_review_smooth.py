"""1.155.58 — the review page opened, and a day tapped, without a wait (the owner, 12-31: "打开复盘页面 感觉不流畅 深度体验一遍 优化下").

The figures are made in well under a second now (tests/test_review_sums.py); this is how they are served:

  * a body made in slices keeps out of a pre-open cancel's last three seconds, not of the fifteen a build in one piece does;
  * a request that comes in such a stretch waits it out with the body being made — it is not told to come back; the questions made in one piece, tenths
    of a second each (a filter's tables, a line's records, 市场涨跌统计), the same: they were refused for the fifteen seconds before every cancel;
  * the page's first read is shown the kept body whatever its age while it is of the same Beijing day, never another day's;
  * the list is kept made: a minute after a start, every ten minutes, just after midnight — never while the start is under way, in the rule
    taker's stretch, by a cancel, or beside another body being made;
  * the list and the bodies of a span of days are made each in their own turn (tests/test_audit9_web.py);
  * the odds page's and the review page's HTML is kept by the browser, which asks each time whether it still stands (304).

Offline. Run: python tests/test_review_smooth.py
"""
import asyncio
import contextlib
import gzip
import json
import os
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402

TOKEN = "t" * 24
PATH = f"/p/{TOKEN}/journal.json"
MIDNIGHT = 1_798_646_400_000  # 2026-12-31 00:00 in Beijing
HOUR = 3_600_000


class Job:
    """A stepped build's work (live.ReviewWarm's shape): five slices, unless held."""
    def __init__(self, bot) -> None:
        self.bot, self.n, self.closed, self.longest, self.spent = bot, 0, False, 0.001, 0.003

    def step(self, seconds: float) -> bool:
        if self.bot.hold:
            return False
        self.n += 1
        return self.n >= 5

    def fits(self, last: bool = False) -> bool:
        return True

    def drop(self, some: bool = False) -> bool:
        return False

    def close(self) -> None:
        self.closed = True


class Bot:
    """What the server asks of a bot for the review's data, and nothing else."""
    def __init__(self) -> None:
        self.now, self.cancel_in, self.clear, self.hold, self.doing, self.broken = MIDNIGHT + 10 * HOUR, None, True, False, "", False
        self.config = types.SimpleNamespace(web_control_key="", web_port=0, web_base="", web_trust_proxy=False)
        self.market = types.SimpleNamespace(now_ms=lambda: self.now)
        self.preopen = types.SimpleNamespace(cancel_soon=lambda within: self.cancel_in is not None and self.cancel_in <= within)
        self.jobs, self.pieces, self.said, self.start_read, self.tally_ready = [], [], [], None, True

    def rules_clear(self, seconds):
        return self.clear

    def rules_quiet(self):
        return 0.0

    def review_warm(self, parts):
        if self.broken:
            raise RuntimeError("no figures today")
        self.jobs.append(Job(self))
        return self.jobs[-1]

    @contextlib.contextmanager
    def review_scope(self, ready=None):
        self.pieces.append("sliced" if ready is not None else "one piece")
        yield

    def journal_payload(self, full=False, history=None):
        return {"n": len(self.pieces), "pad": "x" * 2000}

    def journal_cards(self, flt, *span):
        return {"cards": len(self.pieces)}

    def journal_ev(self, flt, *span):
        return {"ev": len(self.pieces)}

    def journal_analysis(self, flt):
        return {"analysis": len(self.pieces)}

    def journal_rows(self, flt, *what):
        return {"rows": len(self.pieces)}

    def journal_trade(self, tid):
        self.pieces.append("a record")
        return {"id": tid}

    def version_starts(self):
        return []

    def tally_cache_name(self, *what):
        return "|".join(what)

    def tally_payload(self, *what):
        return {"tally": len(self.pieces), "ready": self.tally_ready}

    def starting_text(self):
        return self.doing

    def log_limited(self, key, text):
        self.said.append((key, text))

    def sim_has_real(self):
        return False


def server(bot: Bot) -> m.WebServer:
    web = m.WebServer(bot, 0, TOKEN)
    web.WARM_POLL_S, web.BUSY_SEEN_S = 0.005, 0.0
    web.journal_locked = lambda: False
    return web


async def ask(web: m.WebServer, query: str = "") -> tuple[int, dict, str]:
    """A request as handle takes it: (the status, the answer, "" or "warming")."""
    m.WEB_KEPT.set(-1.0)
    m.WEB_KEPT_FIRST.set("")
    await web.warm_for(PATH, query)
    status, _, body = web.route("GET", PATH, query)
    return status, json.loads(body), "warming" if m.WEB_KEPT_FIRST.get() else ""


def asked(web: m.WebServer, query: str = "") -> asyncio.Task:
    return asyncio.create_task(ask(web, query))  # (its marks its own: a task has its own context)


def expire(web: m.WebServer, name: str = "journal.json", age: float = 1.0) -> None:
    """What is kept of ``name`` past its time, made ``age`` seconds ago."""
    web.cache[name] = (time.monotonic() - 1.0, web.cache[name][1])
    web.built[name] = time.monotonic() - age


async def the_stretch() -> None:
    """A pre-open cancel's: three seconds for a body made in slices, fifteen for one in one piece, waited out."""
    bot = Bot()
    web = server(bot)
    assert (web.PREOPEN_SLICED_MS, web.PREOPEN_CLEAR_MS, web.WARM_HOLD_S) == (3_000, 15_000, 8.0)
    bot.cancel_in = 10_000  # ten seconds to a cancel: slices, and no build in one piece
    assert web.busy() and not web.busy(True) and not web.busy_seen()
    status, body, _ = await asked(web)
    assert status == 200 and bot.pieces == ["sliced"] and len(bot.jobs) == 1 and bot.jobs[0].closed, (status, body, bot.pieces)
    assert web.route("GET", PATH, "all=1")[0] == 503 and bot.pieces == ["sliced"], "in one piece: told to come back"
    # its last seconds, nothing kept: the request waits, and has the body once they are over
    web.cache.clear(); web.built.clear()
    bot.cancel_in = 2_000
    waits = asked(web)
    await asyncio.sleep(0.06)
    assert not waits.done() and len(bot.jobs) == 1 and "journal.json" in web.warming, "the stretch waited out before anything is made for the body"
    bot.cancel_in = None
    status, body, how = await asyncio.wait_for(waits, 5)
    assert status == 200 and bot.pieces == ["sliced"] * 2 and how == "", (status, body, bot.pieces)
    # ...something kept: the same (a page that has shown it asks for the new one)
    expire(web)
    bot.cancel_in = 2_000
    waits = asked(web)
    await asyncio.sleep(0.03)
    assert not waits.done()
    bot.cancel_in = None
    status, body, how = await asyncio.wait_for(waits, 5)
    assert status == 200 and body["n"] == 3 and len(bot.pieces) == 3
    # one that does not end: WARM_HOLD_S at the most — then what is kept, or the word on it, and the body follows by itself
    web.WARM_HOLD_S = 0.04
    expire(web)
    bot.cancel_in = 2_000
    status, body, how = await asyncio.wait_for(asked(web), 5)
    assert status == 200 and body["n"] == 3 and how == "" and "journal.json" in web.warming
    web.cache.clear(); web.built.clear()
    status, body, _ = await asyncio.wait_for(asked(web), 5)
    assert status == 503 and body["busy"] is True and "开盘前预挂马上到撤单时间" in body["message"], body
    assert body["soon"] is True, body
    # ...over just as the request is let go, the body still being made and nothing kept: come back soon as well — it was told of the rule
    # taker's hours, and the page waited for its next read; in those hours it is told of them (its own review, 12-31)
    bot.cancel_in, bot.hold = None, True
    status, _, said = web.route("GET", PATH, "")
    assert status == 503 and json.loads(said)["soon"] is True and json.loads(said)["message"] == web.PREOPEN_BUSY_TEXT, said
    bot.clear = False
    status, _, said = web.route("GET", PATH, "")
    assert status == 503 and json.loads(said)["soon"] is False and json.loads(said)["message"] == web.BUSY_TEXT, said
    bot.clear, bot.hold = True, False
    await asyncio.wait_for(asyncio.wait({web.warming["journal.json"]}), 5)
    assert "journal.json" in web.cache and len(bot.pieces) == 4 and set(bot.pieces) == {"sliced"}
    # the stretch comes between the last slice and the build: the build waits it out too (it holds the loop longest)
    plain, web.busy_seen = web.busy_seen, lambda: False
    expire(web)
    bot.cancel_in = 2_000
    waits = asked(web)
    assert await until(lambda: bot.jobs[-1].n == 5), "every slice made"
    await asyncio.sleep(0.03)
    assert not waits.done() and len(bot.pieces) == 4, "the build held"
    bot.cancel_in = None
    status, body, _ = await asyncio.wait_for(waits, 5)
    assert status == 200 and len(bot.pieces) == 5 and bot.jobs[-1].closed
    web.busy_seen = plain
    # the rule taker's stretch may last hours: not waited for
    web.WARM_HOLD_S = 5.0
    expire(web)
    bot.clear = False
    n = len(bot.jobs)
    began = time.monotonic()
    status, body, how = await asked(web, "soft=1")
    assert status == 200 and body["n"] == 5 and how == "" and len(bot.jobs) == n and time.monotonic() - began < 1.0 and not web.warming
    bot.clear = True
    # ...and one that begins while the request waits: let go at once, with what is kept
    bot.hold = True
    waits = asked(web)
    await asyncio.sleep(0.03)
    assert not waits.done()
    bot.clear = False
    status, body, _ = await asyncio.wait_for(waits, 1.0)
    assert status == 200 and body["n"] == 5
    bot.clear, bot.hold = True, False
    await asyncio.wait_for(asyncio.wait(set(web.warming.values())), 5)
    print("the stretch ok")


async def the_light_ones() -> None:
    """Every other question of the page by a cancel: none refused for its fifteen seconds."""
    way = "&way=taker"
    for query, how in (("analysis=1" + way, "sliced"), ("rows=1&lean=1&day=today", "one piece"), ("rows=1&range=7d" + way, "one piece"), ("tally=BTC-5M&range=7d", "one piece"),
                       ("cards=1&range=7d" + way, "one piece"), ("ev=1&range=7d" + way, "one piece")):
        bot = Bot()
        web = server(bot)
        bot.cancel_in = 10_000
        status, body, _ = await asked(web, query)
        assert status == 200 and bot.pieces == [how], (query, status, body, bot.pieces)
        # its last seconds: waited out, and made then
        web.cache.clear(); web.built.clear()
        bot.cancel_in = 2_000
        waits = asked(web, query)
        await asyncio.sleep(0.05)
        assert not waits.done() and len(bot.pieces) == 1, query
        bot.cancel_in = None
        assert (await asyncio.wait_for(waits, 5))[0] == 200 and bot.pieces == [how] * 2, (query, bot.pieces)
        assert (await asked(web, query))[0] == 200 and len(bot.pieces) == 2, (query, "kept")
        # a stretch that does not end: told to come back soon — the page does, by itself
        web.cache.clear(); web.built.clear()
        web.WARM_HOLD_S = 0.04
        bot.cancel_in = 2_000
        status, body, _ = await asyncio.wait_for(asked(web, query), 5)
        assert status == 503 and body["busy"] is True and body["soon"] is True and "撤单时间" in body["message"], (query, body)
        # the rule taker's, which may last hours: said at once, and no word of soon
        web.WARM_HOLD_S, bot.cancel_in, bot.clear = 5.0, None, False
        began = time.monotonic()
        status, body, _ = await asked(web, query)
        assert status == 503 and body["busy"] is True and body["soon"] is False and time.monotonic() - began < 1.0, (query, body)
        # ...one that begins while a question waits: no longer waited for
        bot.clear, bot.cancel_in = True, 2_000
        for task in list(web.warming.values()):
            task.cancel()
        await asyncio.sleep(0.01)
        waits = asked(web, query)
        await asyncio.sleep(0.03)
        assert not waits.done()
        bot.clear = False
        assert (await asyncio.wait_for(waits, 1))[0] == 503, query
        for task in list(web.warming.values()):
            task.cancel()
    # one record (?id=): no plan and no wait, whatever the moment — and read once
    bot = Bot()
    web = server(bot)
    bot.cancel_in, bot.clear = 1_000, False
    assert (await asyncio.wait_for(asked(web, "id=x"), 1))[:2] == (200, {"version": m.VERSION, "trade": {"id": "x"}}) and bot.pieces == ["a record"], bot.pieces
    # a tally not ready yet is not kept, however it was asked for
    bot = Bot()
    web = server(bot)
    bot.tally_ready = False
    assert (await asked(web, "tally=BTC-5M"))[1] == {"tally": 1, "ready": False} and (await asked(web, "tally=BTC-5M"))[1] == {"tally": 2, "ready": False}
    bot.tally_ready = True
    assert (await asked(web, "tally=BTC-5M"))[1]["tally"] == 3 == (await asked(web, "tally=BTC-5M"))[1]["tally"]
    print("the light ones ok")


async def the_kept_first() -> None:
    """The page's first read: what is kept, whatever its age, of the same Beijing day alone."""
    bot = Bot()
    web = server(bot)
    await asked(web)
    for hours, shown in ((0.2, True), (9.9, True), (10.1, False), (30, False)):  # (it is 10:00)
        bot.hold = True
        expire(web, age=hours * 3600)
        assert web.same_day("journal.json") is shown, hours
        first = asked(web, "soft=1")
        if shown:
            assert await until(first.done), (hours, "shown at once")
        else:
            await asyncio.sleep(0.03)
            assert not first.done(), (hours, "another day's is not shown")
        plain = asked(web)
        await asyncio.sleep(0.02)
        assert not plain.done(), "a plain read waits for the new one"
        n = len(bot.pieces)
        bot.hold = False
        status, body, how = await asyncio.wait_for(first, 5)
        assert status == 200 and (how == "warming") is shown and body["n"] == (n if shown else n + 1), (hours, how, body["n"], n)
        status, body, how = await asyncio.wait_for(plain, 5)
        assert status == 200 and how == "" and body["n"] == n + 1
    assert set(bot.pieces) == {"sliced"}
    # a bot that has no clock: a day is a day long
    del bot.market
    assert web.day_left() == 86_400.0 and web.day_gone() == 86_400.0 and web.same_day("journal.json") and not web.same_day("journal.json?all")
    print("the kept first ok")


async def until(test, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not test():
        await asyncio.sleep(0.002)
    return bool(test())


async def kept_made() -> None:
    """keep_ready: the list made before anyone asks."""
    bot = Bot()
    web = server(bot)
    assert (web.READY_FIRST_S, web.READY_EVERY_S, web.READY_RETRY_S, web.READY_POLL_S) == (60.0, 600.0, 60.0, 5.0)
    web.READY_FIRST_S, web.READY_EVERY_S, web.READY_RETRY_S, web.READY_POLL_S = 0.05, 30.0, 0.01, 0.002
    bot.start_read, bot.doing = asyncio.Event(), "正在读记录"
    await web.start()
    assert web.keeper is not None and not web.keeper.done()
    built = lambda: len(bot.pieces)
    try:
        await asyncio.sleep(0.09)
        bot.start_read.set()
        await asyncio.sleep(0.09)
        assert built() == 0, "nothing while the start is under way"
        bot.start_read.clear()  # (the records still being read: whether the device is known stands in them)
        assert (await fetch(web.port, f"/p/{TOKEN}/device.json"))[0] == 503
        bot.start_read.set()
        status, _, body = await fetch(web.port, f"/p/{TOKEN}/device.json")
        assert status == 200 and json.loads(body) == {"ok": False}, body
        bot.doing, began = "", time.monotonic()
        assert await until(lambda: built() == 1) and time.monotonic() - began >= 0.045, "a while after its end"
        assert await until(lambda: isinstance((web.zips.get("journal.json") or (0, 0))[1], bytes)), "its gzip made with it"
        assert gzip.decompress(web.zips["journal.json"][1]) == web.cache["journal.json"][1]
        await asyncio.sleep(0.05)
        assert built() == 1, "and not again before its time"
        web.built["journal.json"] = time.monotonic() - 31
        expire(web, age=29)
        await asyncio.sleep(0.03)
        assert built() == 1, "what a page had made counts"
        expire(web, age=31)
        assert await until(lambda: built() == 2), "READY_EVERY_S old: made again"
        # midnight: another day's body is made anew at once, however young
        bot.now = MIDNIGHT + 24 * HOUR + 1_000
        expire(web, age=5)
        assert await until(lambda: built() == 3) and web.same_day("journal.json")
        await asyncio.sleep(0.03)
        assert built() == 3
        # ...but one made a moment before it stands its time first (cached: due): slices made for it were made for nothing, over and over
        bot.now += 24 * HOUR
        web.cache["journal.json"] = (time.monotonic() + 0.5, web.cache["journal.json"][1])
        web.built["journal.json"] = time.monotonic() - 5
        # (nor is a go counted that made nothing: the next one would come READY_RETRY_S later — a minute)
        n, gone, plain = len(bot.jobs), [], web.journal_json
        web.journal_json = lambda query, plan=None: gone.append(query) or plain(query, plan)
        assert not web.same_day("journal.json") and not web.due("journal.json")
        await asyncio.sleep(0.04)
        assert built() == 3 and len(bot.jobs) == n and not gone, (built(), len(bot.jobs), n, gone)
        del web.journal_json
        assert await until(lambda: built() == 4) and web.same_day("journal.json")
        # not in the rule taker's stretch, not by a cancel, not beside another body — and as soon as they are over
        for field, on, off in (("clear", False, True), ("cancel_in", 2_000, None), ("doing", "正在重启", "")):
            n = built()
            setattr(bot, field, on)
            expire(web, age=31)
            await asyncio.sleep(0.04)
            assert built() == n and not web.warming, field
            setattr(bot, field, off)
            assert await until(lambda n=n: built() == n + 1), field
        bot.hold = True
        day = asked(web, "cards=1&range=yesterday")
        assert await until(lambda: len(web.warming) == 1)
        n, jobs = built(), len(bot.jobs)
        expire(web, age=31)
        await asyncio.sleep(0.04)
        assert len(bot.jobs) == jobs and list(web.warming) != ["journal.json"], "a day's body being made: the list waits"
        bot.hold = False
        status, body, _ = await asyncio.wait_for(day, 5)
        assert status == 200 and "cards" in body and await until(lambda: built() == n + 2)
        # one that fails is said and tried again; nothing is ever built in one piece for it
        bot.broken = True
        n, given = built(), web.warms[1]
        expire(web, age=31)
        assert await until(lambda: web.warms[1] >= given + 2) and built() == n and not web.keeper.done()
        assert any(key == "web-warm" and "no figures today" in text for key, text in bot.said), bot.said
        # ...READY_RETRY_S after the last go, not at every look
        web.READY_RETRY_S = 1.0
        await asyncio.sleep(0.02)
        given = web.warms[1]
        await asyncio.sleep(0.12)
        assert web.warms[1] == given and web.due("journal.json"), (given, web.warms)
        web.READY_RETRY_S, bot.broken = 0.01, False
        assert await until(lambda: built() == n + 1)
        web.journal_json, plain = (lambda query, plan=None: 1 / 0), web.journal_json
        expire(web, age=31)
        assert await until(lambda: any(key == "web-ready" for key, _ in bot.said)) and not web.keeper.done()
        del web.journal_json
        assert plain and await until(lambda: built() == n + 2) and set(bot.pieces) == {"sliced"}
        # a bot with nothing to make ahead: no body made for nobody
        bot.review_warm = lambda parts: None
        n = built()
        expire(web, age=31)
        await asyncio.sleep(0.05)
        assert built() == n and not web.keeper.done()
    finally:
        keeper = web.keeper
        await web.stop()
    await asyncio.sleep(0.01)
    assert keeper.cancelled() and web.keeper is None
    print("kept made ok")


async def fetch(port: int, target: str, heads: str = "", method: str = "GET") -> tuple[int, dict, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"{method} {target} HTTP/1.1\r\nHost: x\r\n{heads}\r\n".encode())
    raw = await asyncio.wait_for(reader.read(), 10)
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    return int(lines[0].split()[1]), {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}, body


async def the_html() -> None:
    """The two pages' HTML: the browser's to keep, asked about each time; the control page and every answer with data never kept."""
    bot = Bot()
    web = server(bot)
    port = await web.start()
    base = f"/p/{TOKEN}"
    try:
        tags = {}
        for path, page in (("", m.WEB_PAGE), ("/journal", m.JOURNAL_PAGE)):
            page = page.replace('<html lang="zh-CN">', f'<html lang="zh-CN" data-v="{m.VERSION}">')  # (which version it is: tests/test_device.py)
            status, heads, body = await fetch(port, base + path)
            tag = tags[path] = heads["etag"]
            assert status == 200 and body == page.encode() and heads["cache-control"] == "private, no-cache" and tag.startswith('W/"'), heads
            status, zipped, small = await fetch(port, base + path, "Accept-Encoding: gzip\r\n")
            assert status == 200 and gzip.decompress(small) == body and zipped["etag"] == tag and zipped["content-encoding"] == "gzip"
            for sent in (tag, tag.removeprefix("W/"), f'"other", {tag}'):
                status, again, nothing = await fetch(port, base + path, f"Accept-Encoding: gzip\r\nIf-None-Match: {sent}\r\n")
                assert status == 304 and nothing == b"" and again["etag"] == tag and again["cache-control"] == "private, no-cache", (sent, status, again)
                assert "content-length" not in again and "content-encoding" not in again and "content-type" not in again, again
                assert again["content-security-policy"] == heads["content-security-policy"], "the kept page keeps its policy"
            status, _, body = await fetch(port, base + path, 'If-None-Match: W/"0123"\r\n')
            assert status == 200 and len(body) == len(page.encode()), "a copy of another version: the whole page"
            assert (await fetch(port, base + path, f"If-None-Match: {tag}\r\n", "HEAD"))[0] == 304
        assert tags[""] != tags["/journal"]
        for path in ("/control", "/journal.json", "/nothing"):
            status, heads, _ = await fetch(port, base + path, f"If-None-Match: {tags['']}\r\n")
            assert status in (200, 404) and heads["cache-control"] == "no-store" and "etag" not in heads, (path, status, heads)
        assert (await fetch(port, "/p/" + "x" * 24 + "/journal", f"If-None-Match: {tags['/journal']}\r\n"))[0] == 404, "the link first, whatever copy is named"
    finally:
        await web.stop()
    print("the html ok")


async def in_a_browser() -> None:
    """The review page opened a second time in Chromium: its HTML asked about, not read again."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot = Bot()
    web = server(bot)
    port = await web.start()
    answers: list = []
    plain = web.tag_known
    web.tag_known = lambda head, tag: answers.append((tag, plain(head, tag))) or answers[-1][1]
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            page = await browser.new_page()
            url = f"http://127.0.0.1:{port}/p/{TOKEN}/journal"
            for known in (False, True, True):
                answers.clear()
                await page.goto(url)
                assert await page.title() and await page.locator("#tiles").count() == 1
                assert [known] == [k for tag, k in answers if tag == web.tags["journal"]], (known, answers)
            await browser.close()
    finally:
        await web.stop()
    print("in a browser ok")


async def run() -> None:
    await the_stretch()
    await the_light_ones()
    await the_kept_first()
    await kept_made()
    await the_html()
    await in_a_browser()
    print("REVIEW_SMOOTH_OK")


if __name__ == "__main__":
    asyncio.run(run())
