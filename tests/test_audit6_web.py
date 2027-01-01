"""1.155.10 — outside audits (12-04), the web server's, the exports' and the review's findings that held (fix agent F5):

- the control route took any POST: a page elsewhere could post guesses (a no-cors text/plain request) and lock the owner out of
  the console, the emergency stop included — now JSON from the console page alone, refused before the key is counted (B P1-12);
- connections were unbounded (no cap, 64 KiB headers buffered, the soft file limit as the container gave it) and samples.csv was
  built whole on every request (B P1-13);
- the exports wrote cells a spreadsheet runs as formulas, and a review link's card was written back unchecked (B P1-14);
- the control page's "" for the pre-open ladders and 默认 for SIM_MARKET_BLEND brought the environment's value back (B P1-15);
- the review's span bodies were cached by the query's own words (B P2-08);
- WEB_TOKEN set never retired the stored token: removing it again revived the first link (A §4); /web answered in a group (B P2-05);
- the stop left the bot's own tasks running past the pools' close, and the control route acted while the bot stopped (B P1-11);
- tests/run_all.py passed a suite whose browser check was skipped, in silence (B P1-16);
- hardening: secrets in Config's repr, clean_error's gaps, the CSP, one address holding every event stream (B P2-06);
- --calib on a path with no database made one (and a folder) and printed an empty report (A §4);
- journal.csv built a row of every record before its filter (A §4); nothing said how full the database's volume was (B P2-07);
- the EV comparison pooled paper and real records, valued EV at the decision's edge and the fills at untrimmed shares; the rule
  taker's CSV had no net shares (B P2-03);
- /export json <筛选> kept the whole ledger's header; journal.csv could not tell a real order from its paper twin (A §4);
- the live tiles counted the model trader's records by the result's direction, the other parts by their P&L's sign (A §4);
- plain words for a whole-number setting, the check with the pre-open mode off, PREOPEN_KEEP_PLACED's "yes", and a message
  Telegram cannot parse as HTML sent as plain text (B P3-02).

Run: python tests/test_audit6_web.py
"""
import asyncio
import contextlib
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import pathlib
import resource
import sqlite3
import subprocess
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import rules  # noqa: E402

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(12, 4, 12)
KEY = "control-key-1234567"
TOKEN = "t" * 24
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_MARKETS": "all"}
PREOPEN_ON = {"PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}


class FM:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def bot_of(store=None, **env) -> m.Bot:
    bot = m.Bot(m.Config.from_env({**BASE, **env}), store or m.Store(":memory:"), FM(NOW), None)
    bot.sim_markets = lambda now: []
    return bot


def rec(tid: str, opened: int, payout=None, real=False, status="settled", shares=100.0, price=0.47, maker=False, fair=0.55,
        market_id="", item="上证指数 12-04", key="SSE", order_id="999") -> tuple[str, dict]:
    """A model-trader record (the shape tests/test_review_check.py's helper gives)."""
    t = {"market": tid, "slug": tid, "market_id": market_id, "item": item, "kind": "close", "key": key, "side": "up",
         "label": ("挂" if maker else "吃") + "涨", "maker": maker, "fair": fair, "signal": fair - price, "opened": opened, "settle": {},
         "price": price, "shares": shares, "order": shares, "edge": fair - price, "version": {"code": m.VERSION}, "status": status,
         "fills": [{"at": opened + 1000, "shares": shares, "fair": fair}] if shares else [], "revisions": [],
         **({"filled": opened + 1000, "fill_fair": fair} if shares else {})}
    if status == "settled":
        t.update(payout=payout, settled=opened + 3_600_000)
    if real:
        t["live"] = {"state": "done", "order_id": order_id, "events": [], "want": {}}
    return f"{tid}|up|{'挂' if maker else '吃'}", t


def put(bot: m.Bot, *records: tuple[str, dict]) -> None:
    bot.store.put_many((f"sim:{tid}", t) for tid, t in records)


def body_of(reader_bytes: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(reader_bytes)
    reader.feed_eof()
    return reader


def table(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))


class Writer:
    """A connection's writer, for WebServer.stream called by itself."""
    def __init__(self):
        self.data, self.closed = bytearray(), False

    def write(self, b):
        self.data.extend(b)

    async def drain(self):
        pass

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass


async def http(port: int, raw: bytes, wait: float = 5.0) -> bytes:
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(raw)
    await w.drain()
    try:
        return await asyncio.wait_for(r.read(), wait)
    finally:
        w.close()


# --- B P1-12: the control route takes the console page's own requests alone --------------------------------------------------------
async def control_page_only() -> None:
    bot = bot_of(WEB_CONTROL_KEY=KEY)
    acted = []

    async def act(data):
        acted.append(data)
        return {"ok": True, "message": "已暂停"}
    bot.control_action = act
    web = m.WebServer(bot, 0, TOKEN)

    async def post(key: str, head: str, client: str = "203.0.113.9") -> tuple[int, dict]:
        body = json.dumps({"key": key, "action": "stop"}).encode()
        status, _, out = await web.control(body_of(body), f"Content-Length: {len(body)}\r\n" + head, client)
        return status, json.loads(out)
    # a page elsewhere the owner has open: its no-cors POST is text/plain — refused before the key is looked at, nothing counted
    for _ in range(m.WebServer.CONTROL_TRIES + 2):
        assert await post("wrong-key-123456", "Content-Type: text/plain;charset=UTF-8\r\n") == (403, {"ok": False, "message": "只接受控制台页面自己发出的请求"})
    assert (await post("wrong-key-123456", "Content-Type: application/json\r\nSec-Fetch-Site: cross-site\r\n"))[0] == 403
    assert (await post(KEY, ""))[0] == 403 and (await post(KEY, "Content-Type: application/x-www-form-urlencoded\r\n"))[0] == 403
    assert not web.control_failures and not web.control_lock_until and not acted, "nothing counted against the owner's address"
    # the console's own: JSON, from the page itself (a browser says same-origin; a script that sends no Sec-Fetch-Site is let by too)
    assert await post(KEY, "Content-Type: application/json\r\nSec-Fetch-Site: same-origin\r\n") == (200, {"ok": True, "message": "已暂停"})
    assert await post(KEY, "content-type: Application/JSON; charset=utf-8\r\n") == (200, {"ok": True, "message": "已暂停"})
    assert len(acted) == 2
    # a wrong key in the page's own request is counted as before
    assert await post("wrong-key-123456", "Content-Type: application/json\r\n") == (403, {"ok": False, "message": "口令错误"}) and web.control_failures
    # (the console page sends that type: the one POST of the three pages)
    assert m.CONTROL_PAGE.count('method:"POST",headers:{"Content-Type":"application/json",...trustHead()}') == 1  # (1.155.18: the trust mark)
    print("CONTROL_PAGE_ONLY_OK")


# --- B P1-13: connections bounded; samples.csv kept as the review data is --------------------------------------------------------
async def connections_bounded() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    bot = bot_of()
    web = m.WebServer(bot, 0, TOKEN)
    web.CONN_MAX = 2
    low = min(soft, 256)
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_NOFILE, (low, hard))
    port = await web.start()
    try:
        # the soft limit of open files raised to the hard one as the server starts
        want = hard if hard != resource.RLIM_INFINITY else max(low, m.FILE_LIMIT_WANTED)
        assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] == want, (resource.getrlimit(resource.RLIMIT_NOFILE), want)
        idle = [await asyncio.open_connection("127.0.0.1", port) for _ in range(2)]
        for _ in range(50):
            if web.conns == 2:
                break
            await asyncio.sleep(0.02)
        assert web.conns == 2
        began = time.monotonic()
        r, w = await asyncio.open_connection("127.0.0.1", port)  # (one more: answered and closed at once, before it says a word)
        answer = await asyncio.wait_for(r.read(), 3)
        w.close()
        assert answer.startswith(b"HTTP/1.1 503") and b"Retry-After: 5" in answer and time.monotonic() - began < 2, answer
        for _, w in idle:
            w.close()
        for _ in range(100):
            if web.conns == 0:
                break
            await asyncio.sleep(0.05)
        assert web.conns == 0
        assert (await http(port, b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")).startswith(b"HTTP/1.1 200")
        # a header that will not end: refused once past 2 x MAX_HEADER_BYTES, not held until the 10-second read gives up
        began = time.monotonic()
        answer = await http(port, b"GET /health HTTP/1.1\r\nX-Pad: " + b"a" * (3 * m.WebServer.MAX_HEADER_BYTES), 4)
        assert answer.startswith(b"HTTP/1.1 400") and time.monotonic() - began < 3, answer
    finally:
        await web.stop()
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    # samples.csv: built once per CACHE_SECONDS, whoever asks and however often
    made = []
    bot.window_csv = lambda rows=None: (made.append(1), "a,b\n1,2\n")[1]
    web = m.WebServer(bot, 0, TOKEN)
    for _ in range(3):
        status, ctype, body = web.route("GET", f"/p/{TOKEN}/samples.csv")
        assert (status, body) == (200, b"a,b\n1,2\n") and ctype.startswith("text/csv")
    assert len(made) == 1
    print("CONNECTIONS_BOUNDED_OK")


# --- B P1-14: no export cell a formula; a review link's card checked --------------------------------------------------------------
def no_formulas() -> None:
    for v in ('=HYPERLINK("http://x","点我")', "+cmd", "-x", "@SUM(A1)", "\tlead", "\rlead"):
        assert m.csv_safe(v) == "'" + v, v
    for v in ("-0.234568", "+3", "-5", "1e3", "abc", "", "上证", 12, -3.5, None):
        assert m.csv_safe(v) == v, v
    bot = bot_of()
    evil = '=HYPERLINK("http://evil.example","点我")'
    put(bot, rec("a", NOW - 7_200_000, payout=0.0, item=evil, key="EVIL"), rec("b", NOW - 3_600_000, payout=1.0))
    rows = list(csv.reader(io.StringIO(bot.journal_csv().lstrip("\ufeff"))))
    cells = [c for r in rows[1:] for c in r]
    assert "'" + evil in cells and not any(c.startswith("=") for c in cells), [c for c in cells if "HYPERLINK" in c]
    assert any(c.startswith("-") and c[1:2].isdigit() for c in cells), "a negative P&L stays a number"
    out = m.Bot.export_csv(("a", "b"), [["=1+1", "-2.5"]]).decode("utf-8-sig")
    assert list(csv.reader(io.StringIO(out)))[1] == ["'=1+1", "-2.5"]
    card = m.card_of(bot.sim_trades()["a|up|吃"])
    summary = [c for r in csv.reader(io.StringIO(bot.journal_summary_csv({"card": card}).lstrip("\ufeff"))) for c in r]
    assert "'" + card in summary and not any(c.startswith("=") for c in summary)  # (the 筛选 line, and every table's names)
    window = list(csv.reader(io.StringIO(bot.window_csv([{"card": "=1+2", "slug": "-cmd", "note": "@x", "price": -0.5}]).lstrip("\ufeff"))))[1]
    assert {"'=1+2", "'-cmd", "'@x", "-0.5"} <= set(window) and not any(c.startswith(("=", "@")) for c in window), window
    # the review page's card: one the records were traded under, else dropped (it was written into the exports and the cache's keys)
    web = m.WebServer(bot, 0, TOKEN)
    assert web.filter_of({"card": ["=cmd|' /C calc'!A0"], "way": ["maker"]}) == {"way": "maker"}
    assert web.filter_of({"card": [card], "kind": ["close"]}) == {"card": card, "kind": "close"}
    put(bot, rec("c", NOW - 60_000, payout=1.0, item="恒生指数 12-04", key="HSI"))  # a card traded since: known after a moment
    new = m.card_of(bot.sim_trades()["c|up|吃"])
    bot.__dict__["_journal_cards"] = (time.monotonic() - m.Bot.JOURNAL_CARDS_AGAIN_S - 1, bot.__dict__["_journal_cards"][1])
    assert web.filter_of({"card": [new]}) == {"card": new}
    print("NO_FORMULAS_OK")


# --- B P1-15: "" for a pre-open ladder and 默认 for SIM_MARKET_BLEND hold over the environment ----------------------------------------
def empty_choices_hold() -> None:
    store = m.Store(":memory:")
    bot = bot_of(store, WEB_CONTROL_KEY=KEY, PREOPEN_LEVELS="48x20,47x40", PREOPEN_BTC5_LEVELS="47x10,43x40",
                 SIM_MARKET_BLEND="SSE:0.3,HK0625USDT:0.5")
    assert len(bot.config.preopen.levels) == 3 and bot.config.sim_market_blend == (("HK0625USDT", 0.5), ("SSE", 0.3))
    r = bot.control_set({"PREOPEN_LEVELS": "", "PREOPEN_BTC5_LEVELS": ""})
    assert r["ok"] and {k: store.get("control:env")[k] for k in ("PREOPEN_LEVELS", "PREOPEN_BTC5_LEVELS")} == {"PREOPEN_LEVELS": "", "PREOPEN_BTC5_LEVELS": ""}, r
    assert len(bot.config.preopen.levels) == 1, "只挂第一档: the environment's deeper levels did not come back"
    r = bot.control_set({"SIM_MARKET_BLEND": ""})
    assert r["ok"] and store.get("control:env")["SIM_MARKET_BLEND"] == "SSE:0.8" and bot.config.sim_market_blend == m.DEFAULT_SIM_MARKET_BLEND, r  # (1.155.26: 0.8)
    # the restore link (null) brings the environment's back
    assert bot.control_set({"PREOPEN_LEVELS": None, "SIM_MARKET_BLEND": None})["ok"]
    assert len(bot.config.preopen.levels) == 3 and bot.config.sim_market_blend == (("HK0625USDT", 0.5), ("SSE", 0.3))
    # no variable: "" is the default itself, nothing saved
    plain = bot_of(WEB_CONTROL_KEY=KEY)
    assert plain.control_set({"SIM_MARKET_BLEND": "", "PREOPEN_LEVELS": ""})["ok"]
    assert not {"SIM_MARKET_BLEND", "PREOPEN_LEVELS"} & set(plain.store.get("control:env") or {})
    assert {k for k in m.CONTROL_CLEARABLE if k.startswith("PREOPEN_")} == {"PREOPEN_LEVELS", "PREOPEN_BTC5_LEVELS",  # (1.155.17: every card's)
                                                                             *(f"PREOPEN_{s}_DEEP_LEVELS" for _, s, _, _ in m.preopen_own_table()),
                                                                             "PREOPEN_BTC5_WATCH_ADDRESSES"}  # (1.155.60: nobody watched, over the environment's)
    print("EMPTY_CHOICES_HOLD_OK")


# --- B P2-08: the span bodies kept by the span they cover ------------------------------------------------------------------------
def span_keys() -> None:
    bot = bot_of()
    web = m.WebServer(bot, 0, TOKEN)
    today = dt.datetime.fromtimestamp(NOW / 1000, m.BEIJING).date().isoformat()
    built = {"cards": 0, "ev": 0, "weekend": 0}

    def count(name, body):
        def build(*a, **k):
            built[name] += 1
            return body
        return build
    bot.journal_cards, bot.journal_ev, bot.journal_weekend = count("cards", {"cards": []}), count("ev", {"ev": {}}), count("weekend", {"w": 1})
    for q in ("cards=1&from=2026-11-1", "cards=1&from=junk", f"cards=1&from={today}", f"cards=1&from={today}&to={today}", "cards=1&range=bogus&from=zz",
              "cards=1&to=nonsense"):
        assert web.journal_json(q)[0] == 200
    assert built["cards"] == 1, built
    for q in ("cards=1&range=7d&from=a", "cards=1&range=7d&from=b&to=c", "cards=1&range=7d"):
        web.journal_json(q)
    assert built["cards"] == 2, built
    for q in ("ev=1", "ev=1&since=abc", "ev=1&since=99999999999999", f"ev=1&from={today}&to={today}"):
        web.journal_json(q)
    assert built["ev"] == 1, built
    for q in ("weekend=1&from=junk1", "weekend=1&from=junk2"):
        web.journal_json(q)
    assert built["weekend"] == 1, built
    print("SPAN_KEYS_OK")


# --- A §4: WEB_TOKEN set retires the stored token; B P2-05: /web not in a group ---------------------------------------------------
def token_kept() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "state.sqlite3")

        def start(**env) -> str:
            store = m.Store(path)
            try:
                return bot_of(store, PORT="8080", **env).web_token
            finally:
                store.close()
        first = start()
        chosen = "NewToken1234567890abcd"
        assert first and start(WEB_TOKEN=chosen) == chosen
        assert start() == chosen != first, "the variable removed: the link set stays, the first one does not come back"
    bot = bot_of(PORT="8080", WEB_BASE_URL="https://bot.example.com", WEB_TOKEN="Tok" + "x" * 20, ADMIN_USER_ID="42")
    assert bot.cmd_web(m.Request("web", [], -100123, 0, 42)) == "🔒 网页链接含私密令牌，不在群里发。请在和机器人的私聊里发 /web。"
    assert bot.web_token in bot.cmd_web(m.Request("web", [], 42, 0, 42))
    print("TOKEN_KEPT_OK")


# --- B P1-11: the stop — nothing acted on while stopping; the bot's own tasks cancelled before the pools close ----------------------
async def stopping() -> None:
    bot = bot_of(WEB_CONTROL_KEY=KEY)
    acted = []

    async def act(data):
        acted.append(data)
        return {"ok": True, "message": "x"}
    bot.control_action = act
    web = m.WebServer(bot, 0, TOKEN)
    bot.stopping.set()
    body = json.dumps({"key": KEY, "action": "set", "values": {"SIM_SHARES": "20"}}).encode()
    status, _, out = await web.control(body_of(body), f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", "203.0.113.9")
    assert status == 503 and "正在停止" in json.loads(out)["message"] and not acted
    # the review after the merge: what only takes risk off is carried out all the same — the emergency stop, the pause, a withdrawal
    # (refused, a stop pressed during a redeploy did nothing, the new process back unpaused); the pause said to outlast the restart
    for action in ("stop", "pause", "cancel"):
        body = json.dumps({"key": KEY, "action": action}).encode()
        status, _, out = await web.control(body_of(body), f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", "203.0.113.9")
        said = json.loads(out)["message"]
        assert status == 200 and acted[-1]["action"] == action and ("重新启动后仍然有效" in said) == (action != "cancel"), (action, status, said)
    assert len(acted) == 3

    # ...and a look of the express lane cancelled at the stop (Bot.loose_tasks) with its key marked for one more look is not started
    # again (it ran on past the pools' and the store's close); a look that ends is, as before
    feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
    looks, done = [], asyncio.Event()

    async def look(key):
        looks.append(key)
        await done.wait()
    feed.on_update = look
    feed.updated("k")
    await asyncio.sleep(0)
    feed.updated("k")  # a book in meanwhile: one more look marked
    assert feed.express_dirty == {"k"} and len(feed.express_tasks) == 1
    for task in list(feed.express_tasks):
        task.cancel()
    await asyncio.sleep(0.01)
    assert looks == ["k"] and not feed.express_tasks and not feed.express_dirty, (looks, feed.express_tasks, feed.express_dirty)
    feed.updated("j")
    await asyncio.sleep(0)
    feed.updated("j")
    done.set()
    await asyncio.sleep(0.01)
    assert looks == ["k", "j", "j"] and not feed.express_tasks, (looks, feed.express_tasks)

    class Market(m.Binance):
        def now_ms(self):
            return int(time.time() * 1000)

        async def sync_clock(self):
            pass

        async def prices(self):
            return {"UNITREEUSDT": {"symbol": "UNITREEUSDT", "price": "73.13", "time": self.now_ms()}}

        async def get(self, path, **p):
            return []

    class Tg:
        async def call(self, method, payload=None, timeout=15):
            if method == "getWebhookInfo":
                return {"url": ""}
            if method == "getMe":
                return {"username": "F5Bot"}
            if method == "getUpdates":
                await asyncio.sleep(0.2)
                return []
            return True

        async def send(self, *a, **k):
            pass
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual", "HSI_FUTURES": "off",
           "KOSPI_INDEX": "off", "SSE_INDEX": "off", "PREDICT": "off", "BNB_TOUCH": "off", "SIM": "off", "PROBABILITY": "off", "WEB": "off",
           "POLL_SECONDS": "3"}
    cfg = m.Config.from_env(env)
    bot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), Tg())
    sleepers: list[asyncio.Task] = []
    seen = {}
    closing = m.predict_pools_close

    def close_pools():
        seen["done at the pools' close"] = [t.done() for t in sleepers]
        closing()
    m.predict_pools_close = close_pools
    try:
        runner = asyncio.create_task(bot.run())
        await asyncio.sleep(0.5)
        sleepers.extend(asyncio.create_task(asyncio.sleep(60)) for _ in range(3))
        bot.price_look, bot.tally_job, bot.stock_kr_task = sleepers  # (a price look, a /tally report, the Korean stock round)
        assert set(bot.loose_tasks()) == set(sleepers)
        bot.stopping.set()
        await asyncio.wait_for(runner, 30)
    finally:
        m.predict_pools_close = closing
    assert seen["done at the pools' close"] == [True, True, True] and all(t.cancelled() for t in sleepers), seen
    bot.store.close()
    print("STOPPING_OK")


# --- B P1-16: run_all counts the skipped browser checks; REQUIRE_BROWSER=1 fails on them ------------------------------------------
def browser_skips_counted() -> None:
    with tempfile.TemporaryDirectory() as folder:
        tests = pathlib.Path(folder) / "tests"
        tests.mkdir()
        (tests / "run_all.py").write_text((ROOT / "tests" / "run_all.py").read_text(encoding="utf-8"), encoding="utf-8")
        (tests / "test_fake.py").write_text('print("browser check skipped (no Playwright/Chromium)")\nprint("FAKE_OK")\n', encoding="utf-8")
        (tests / "test_page.py").write_text('print("page_script: node not found, script run skipped")\nprint("PAGE_OK")\n', encoding="utf-8")
        (tests / "test_plain.py").write_text('print("all ran")\nprint("PLAIN_OK")\n', encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "REQUIRE_BROWSER"}
        run = lambda extra: subprocess.run([sys.executable, str(tests / "run_all.py")], capture_output=True, text=True, timeout=120, env={**env, **extra})
        plain = run({})
        assert plain.returncode == 0 and "3/3 suites passed" in plain.stdout, plain.stdout
        assert "PASS test_fake.py" in plain.stdout and "[browser check skipped]" in plain.stdout and "PASS test_plain.py" in plain.stdout
        assert "2 suites skipped their browser checks (REQUIRE_BROWSER=1 fails on that): test_fake.py, test_page.py" in plain.stdout, plain.stdout
        strict = run({"REQUIRE_BROWSER": "1"})
        assert strict.returncode == 1 and "FAIL test_fake.py" in strict.stdout and "FAIL test_page.py" in strict.stdout and "PASS test_plain.py" in strict.stdout
        assert "FAILED test_fake.py: REQUIRE_BROWSER=1 but: browser check skipped (no Playwright/Chromium)" in strict.stdout, strict.stdout
    print("BROWSER_SKIPS_COUNTED_OK")


# --- B P2-06: Config's repr, clean_error, the CSP, the event streams a client --------------------------------------------------------
async def hardening() -> None:
    secrets = {"TELEGRAM_BOT_TOKEN": "123456:AAbbCCddEEffGGhhIIjjKKllMMnn", "WEB_TOKEN": "WebTok1234567890abcdefg", "PREDICT_API_KEY": "pk-predict-secret",
               "PREOPEN_API_KEY": "pk-preopen-secret", "RULE_API_KEY": "pk-rule-secret", "PREDICT_BOOK_API_KEY": "pk-book-secret"}
    text = repr(m.Config.from_env({**BASE, **secrets}))
    assert not [k for k, v in secrets.items() if v in text], [k for k, v in secrets.items() if v in text]
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl"
    assert m.clean_error("401 Authorization: Bearer sk-abc.def failed") == "401 Authorization: Bearer [REDACTED] failed"
    assert jwt not in m.clean_error(f"jwt {jwt} expired") and "[JWT REDACTED]" in m.clean_error(f"jwt {jwt} expired")
    assert m.clean_error("connect wss://ws.example.com/stream?key=1 failed") == "connect [URL] failed"
    assert m.clean_error(f"GET /p/{'A' * 24}/journal.json 500") == "GET /p/[TOKEN]/journal.json 500"
    assert m.clean_error("bot 123456:AAbbCCddEEffGGhhIIjjKKllMMnn denied") == "bot [TOKEN REDACTED] denied"
    bot = bot_of()
    web = m.WebServer(bot, 0, TOKEN)
    port = await web.start()
    try:
        answer = await http(port, f"GET /p/{TOKEN} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        csp = next(line for line in answer.split(b"\r\n") if line.startswith(b"Content-Security-Policy:")).decode()
        assert all(x in csp for x in ("base-uri 'none'", "form-action 'none'", "object-src 'none'", "frame-ancestors 'none'")), csp
        # the event streams: STREAM_PER_CLIENT of them from one address, the rest of STREAM_MAX for the others
        held = []
        for _ in range(m.WebServer.STREAM_PER_CLIENT):
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(f"GET /p/{TOKEN}/events HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            await w.drain()
            assert (await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 3)).startswith(b"HTTP/1.1 200")
            held.append(w)
        assert web.stream_by == {"127.0.0.1": m.WebServer.STREAM_PER_CLIENT}
        assert (await http(port, f"GET /p/{TOKEN}/events HTTP/1.1\r\nHost: x\r\n\r\n".encode(), 3)).startswith(b"HTTP/1.1 503")
        for w in held:
            w.close()
    finally:
        bot.stopping.set()
        await web.stop()
    # another address beside one at its limit: served, and its count gone with its stream
    web = m.WebServer(bot, 0, TOKEN)
    web.stream_by = {"198.51.100.7": m.WebServer.STREAM_PER_CLIENT}
    w = Writer()
    await web.stream(w, "198.51.100.7")
    assert bytes(w.data).startswith(b"HTTP/1.1 503")
    w = Writer()
    await web.stream(w, "198.51.100.8")  # (the bot stopping: the stream ends at once)
    assert bytes(w.data).startswith(b"HTTP/1.1 200") and web.stream_by == {"198.51.100.7": m.WebServer.STREAM_PER_CLIENT} and web.streams == 0
    print("HARDENING_OK")


# --- A §4 --calib: a path with no database is said, nothing made; a database is read, not written -------------------------------
def calib_reads_only() -> None:
    with tempfile.TemporaryDirectory() as folder:
        missing = os.path.join(folder, "nope", "state.sqlite3")
        saved = {k: os.environ.get(k) for k in ("STATE_DB", "PORT", "WEB_TOKEN")}
        argv = sys.argv
        out = io.StringIO()
        try:
            os.environ["STATE_DB"] = missing
            os.environ.pop("PORT", None)
            sys.argv = ["main.py", "--calib"]
            with contextlib.redirect_stdout(out):
                code = m.main()
        finally:
            sys.argv = argv
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        assert code == 1 and "找不到数据库文件" in out.getvalue() and "STATE_DB" in out.getvalue(), out.getvalue()
        assert not os.path.exists(os.path.dirname(missing)), "no folder, no database made"
        with contextlib.suppress(sqlite3.OperationalError):
            m.Store(missing, persist=False)
            raise AssertionError("a database that is not there is not made")
        assert not os.path.exists(os.path.dirname(missing))
        # a database in rollback-journal mode: read as it is — no WAL switched on, no table made, its bytes the same
        db = os.path.join(folder, "old.sqlite3")
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE records (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        con.execute("INSERT INTO records VALUES (?, ?)", ("x", json.dumps(1)))
        con.commit()
        con.close()
        digest = hashlib.sha256(pathlib.Path(db).read_bytes()).hexdigest()
        store = m.Store(db, persist=False)
        assert store.get("x") == 1
        store.put("y", 2)
        assert store.get("y") == 2
        store.close()
        assert hashlib.sha256(pathlib.Path(db).read_bytes()).hexdigest() == digest
        assert sqlite3.connect(db).execute("PRAGMA journal_mode").fetchone()[0] == "delete" and not os.path.exists(db + "-wal")
    print("CALIB_READS_ONLY_OK")


# --- A §4: journal.csv makes a row of the records in its filter alone — the same rows ----------------------------------------------
def journal_csv_filter_first() -> None:
    bot = bot_of()
    items = [("上证指数 12-04", "SSE"), ("恒生指数 12-04", "HSI"), ("KOSPI 12-04", "KOSPI")]
    put(bot, *(rec(f"r{i}", NOW - (i + 1) * 600_000, payout=(i % 3) / 2, real=i % 4 == 0, maker=i % 2 == 0, item=items[i % 3][0],
                   key=items[i % 3][1], status="settled" if i % 5 else "filled", order_id=f"{424200 + i}") for i in range(24)))
    made = []
    plain = bot.journal_row
    bot.journal_row = lambda tid, *a: (made.append(tid), plain(tid, *a))[1]
    whole = list(csv.reader(io.StringIO(bot.journal_csv().lstrip("\ufeff"))))
    for flt in ({"way": "maker"}, {"card": m.card_of(bot.sim_trades()["r1|up|吃"])}, {"card": m.card_of(bot.sim_trades()["r0|up|挂"]), "way": "taker"}):
        made.clear()
        part = list(csv.reader(io.StringIO(bot.journal_csv(flt).lstrip("\ufeff"))))
        kept = [tid for tid, t in bot.sim_trades().items() if m.journal_match(t, flt)]
        assert sorted(made) == sorted(kept), (flt, made, kept)  # a row made for the records in the filter alone
        assert part[0] == whole[0] and part[1:] == [r for r in whole[1:] if r[0] in kept], flt  # the very rows, in the same order
    print("JOURNAL_CSV_FILTER_FIRST_OK")


# --- B P2-07: /diag says how full the database's volume is; the owner is told at 80% and 90% ---------------------------------------
async def disk_volume() -> None:
    with tempfile.TemporaryDirectory() as folder:
        store = m.Store(os.path.join(folder, "state.sqlite3"))
        bot = bot_of(store, ADMIN_USER_ID="42")
        bot.telegram = object()  # (deliver is replaced below: what is planned is run by hand)
        planned, told = [], []
        bot.deliver = lambda key, send: planned.append((key, send))

        async def after_hello():
            return True

        async def tell(chat, thread, text):
            told.append((chat, text))
            return True
        bot.after_hello, bot.tell = after_hello, tell
        statvfs = m.os.statvfs
        full = {"pct": 50}
        m.os.statvfs = lambda path: types.SimpleNamespace(f_blocks=5000, f_frsize=1_000_000, f_bfree=5000 - full["pct"] * 50,
                                                          f_bavail=5000 - full["pct"] * 50)
        try:
            async def at(pct: int) -> str:
                full["pct"] = pct
                bot.disk_checked = -1e18
                before = len(planned)
                text = bot.disk_watch(NOW)
                for _, send in planned[before:]:
                    await send()
                return text
            assert bot.disk_line() == "已用 2.50 GB / 共 5.00 GB（50%）" and "💽 数据盘：已用 2.50 GB / 共 5.00 GB（50%）" in bot.diag_state(NOW)
            assert await at(50) == "" and not planned
            text = await at(82)
            assert "已用 82%" in text and "4.10 GB / 共 5.00 GB" in text and "扩容" in text and planned[-1][0] == "notice:disk-80" and told == [(42, text)]
            assert store.get("disk_notice")["level"] == 80
            assert await at(85) == "" and len(told) == 1
            assert bot.disk_line().endswith("（85%），快满了")
            assert "已用 91%" in await at(91) and planned[-1][0] == "notice:disk-90" and len(told) == 2
            assert await at(86) == "" and await at(84) == "" and store.get("disk_notice")["level"] == 80  # (under 90 − 5: the next time past 90 is said)
            assert "已用 92%" in await at(92) and len(told) == 3
            assert await at(70) == "" and store.get("disk_notice")["level"] == 0
            assert "已用 81%" in await at(81) and len(told) == 4
            bot.disk_checked = time.monotonic()
            full["pct"] = 95
            assert bot.disk_watch(NOW) == "", "every DISK_CHECK_SECONDS at the most"
            mem = bot_of(ADMIN_USER_ID="42")
            assert mem.disk_line() == "" and not any("数据盘" in line for line in mem.diag_state(NOW))  # (a database in memory: nothing to say)
        finally:
            m.os.statvfs = statvfs
        store.close()
    print("DISK_VOLUME_OK")


# --- B P2-03: the EV comparison — the real money's apart; EV at the price paid; the fills' at the shares held; the rules' net shares --
def ev_basis() -> None:
    bot = bot_of()
    k = 0
    for real, wins in ((True, 22), (False, 12)):  # 40 real bets right on the model's line, 40 paper ones far below it, the same week
        for i in range(40):
            k += 1
            put(bot, rec(f"e{k}", NOW - 3 * 3_600_000 - k * 60_000, payout=1.0 if i < wins else 0.0, real=real, market_id=str(1000 + k), fair=0.55, price=0.47))
    ev = bot.sim_ev()
    r = ev["recent"]
    assert ev["basis"] == "real" and (r["bets"], round(r["ev"], 6), round(r["pnl"], 6), r["flag"]) == (40, 320.0, 320.0, False), r
    p = ev["paper"]["recent"]
    assert (p["bets"], round(p["pnl"], 6), p["flag"]) == (40, -680.0, True) and "模拟记录另计：已结算 40 笔" in ev["note"], ev["paper"]
    bot.sim_ev_checked = -1e12
    assert bot.sim_ev_check(NOW) == "", "the real orders were as the model said: no notice"
    line = bot.sim_ev_line()
    assert line.startswith("📐 模型 EV 对实际（近 7 天，真实订单，含预挂）：40 笔｜预期 +$320.00｜实际 +$320.00") and line.endswith("｜模拟另计 40 笔 实际 −$680.00"), line
    assert "if(ev.note)el.append(" in m.JOURNAL_PAGE
    # a real loss and a paper win: the EV's figures are the real one's (the tiles' split)
    two = bot_of()
    put(two, rec("p", NOW - 3 * 3_600_000, payout=1.0, real=False, market_id="501"), rec("q", NOW - 2 * 3_600_000, payout=0.0, real=True, market_id="502"))
    assert round(two.sim_ev()["total"]["pnl"], 6) == -47.0 and round(two.sim_ev()["paper"]["total"]["pnl"], 6) == 53.0
    # no real order at all: the paper records', as before
    paper = bot_of()
    put(paper, *(rec(f"x{i}", NOW - (i + 2) * 3_600_000, payout=float(i % 2), market_id=str(i)) for i in range(6)))
    got = paper.sim_ev()
    trades = list(paper.sim_trades().values())
    assert got.pop("basis") == "paper" and "paper" not in got and got == m.sim_ev_timeline(m.sim_ev_bets(trades), NOW)
    # a taker decided at 51¢ and filled at 54¢ + 1¢ fee: EV over the price paid, not the decision's edge
    _, slipped = rec("s", NOW - 3_600_000, payout=1.0, real=True, price=0.55, fair=0.60)
    slipped["edge"] = 0.60 - 0.51
    assert abs(m.sim_ev_bets([slipped])[0]["ev"] - 5.0) < 1e-9, m.sim_ev_bets([slipped])[0]["ev"]
    _, same = rec("u", NOW - 3_600_000, payout=1.0, fair=0.6123, price=0.4711)
    assert m.sim_ev_bets([same])[0]["ev"] == same["edge"] * same["shares"], "a price that stayed: the very figure as before"
    # a record trimmed to the shares held (the fee taken in shares): its fills counted for their part of them
    _, trimmed = rec("v", NOW - 3_600_000, payout=1.0, real=True, fair=0.6, price=0.5)
    trimmed.update(shares=98.0, fee_shares=2.0, price=0.5 * 100 / 98, avg=0.5)
    assert trimmed["fills"][0]["shares"] == 100.0 and abs(m.sim_fill_expectation(trimmed) - (0.6 * 98 - 50)) < 1e-9, m.sim_fill_expectation(trimmed)
    _, whole = rec("w", NOW - 3_600_000, payout=1.0, fair=0.6, price=0.5)
    assert m.sim_fill_expectation(whole) == (0.6 - 0.5) * 100.0
    # the rule taker's CSV: the shares held beside those bought (the fee is taken in shares)
    one = {"slug": "xau-updown-15m-1", "rule": rules.RULES[0].key, "mode": "on", "name": "黄金 15分 x", "side": "up", "start_ms": NOW - 86_400_000,
           "orders": [{"filled": 100.0, "avg": 0.50, "fee_bps": 200, "state": "filled"}], "result": "up"}
    one["pnl"] = round(rules.net(one) - rules.cost(one), 6)
    data, n, _ = bot.rules_csv({"a": one})
    row = table(data.decode("utf-8"))[0]
    assert (row["成交份数"], row["成本"], row["净持仓份数"], row["手续费份数"], row["盈亏"]) == ("100.0", "50.0", "98.0", "2.0", "48.0"), row
    head = list(m.Bot.RULES_COLUMNS)
    assert head.index("净持仓份数") == head.index("成本") + 1 and head.index("手续费份数") == head.index("成本") + 2
    print("EV_BASIS_OK")


# --- A §4: /export json <筛选>'s header over the filter's records; journal.csv names a real order and its order id ---------------------
async def filtered_export() -> None:
    bot = bot_of()
    put(bot, rec("mk", NOW - 3 * 3_600_000, payout=1.0, maker=True, market_id="1"),                       # 挂, paper: +53
        rec("tr", NOW - 2 * 3_600_000, payout=0.0, real=True, market_id="2", order_id="424242"),         # 吃, real: −47
        rec("tp", NOW - 1 * 3_600_000, payout=1.0, market_id="3"))                                          # 吃, paper twin: +53
    read = lambda doc: json.loads(gzip.decompress(doc.data))
    whole = read(await bot.export_json([]))
    assert whole["total"]["trades"] == 3 and whole["filter"] == "" and round(whole["real"]["total"]["pnl"], 6) == -47.0
    made = read(await bot.export_json(["挂"]))
    assert made["total"]["trades"] == len(made["trades"]) == 1 and round(made["total"]["pnl"], 6) == 53.0, made["total"]
    assert [x["name"] for x in made["modes"]] == ["挂单"] and "real" not in made and "paper" not in made and made["filter"] == "挂单"
    assert made["summary"] and all(r["records"] == 1 for r in made["summary"]), made["summary"]
    assert made["analysis"]["items"] and sum(x["records"] for x in made["analysis"]["items"]) == 1
    took = read(await bot.export_json(["吃"]))
    assert took["total"]["trades"] == len(took["trades"]) == 2 and [x["name"] for x in took["modes"]] == ["吃单"]
    assert round(took["real"]["total"]["pnl"], 6) == -47.0 and round(took["paper"]["total"]["pnl"], 6) == 53.0
    rows = {r["编号"]: r for r in table(bot.journal_csv())}
    real, twin = rows["tr|up|吃"], rows["tp|up|吃"]
    assert (real["实盘/模拟"], real["订单号"], twin["实盘/模拟"], twin["订单号"]) == ("实盘", "424242", "模拟", ""), (real, twin)
    print("FILTERED_EXPORT_OK")


# --- A §4 平 vs 赢: the live tiles' model trader part counted by its P&L's sign --------------------------------------------------------
def tiles_by_sign() -> None:
    bot = bot_of()
    put(bot, rec("h", NOW - 3 * 3_600_000, payout=0.5, real=True, price=0.40, market_id="1"),   # a 50/50 result bought at 40¢: +$10
        rec("i", NOW - 2 * 3_600_000, payout=0.5, real=True, price=0.50, market_id="2"),         # ...at 50¢: even
        rec("j", NOW - 1 * 3_600_000, payout=0.0, real=True, price=0.45, market_id="3"),         # a loss
        rec("k", NOW - 4 * 3_600_000, payout=0.5, real=False, price=0.40, market_id="4"))        # paper, apart
    pay = bot.journal_payload()
    signs = lambda r: (r["settled"], r["wins"], r["losses"], r["ties"])
    assert signs(pay["real"]["total"]) == (3, 1, 1, 1), pay["real"]["total"]
    today = next(r for r in pay["real"]["recent"] if r["name"] == "今天")
    assert signs(today) == (3, 1, 1, 1) and signs(next(r for r in pay["real"]["recent"] if r["name"] == "近 7 天")) == (3, 1, 1, 1)
    assert signs(pay["paper"]["total"]) == (1, 1, 0, 0)
    assert signs(pay["total"]) == (4, 0, 1, 3), "the records' own tiles (the paper mode, the daily summary): by the result, as before"
    assert m.pnl_signs([{"status": "settled", "payout": 0.5, "price": 0.5, "shares": 7.0}]) == {"wins": 0, "losses": 0, "ties": 1}
    print("TILES_BY_SIGN_OK")


# --- B P3-02: plain words for a whole number; the check with the mode off; KEEP_PLACED's words; HTML Telegram refuses, sent plain ---
async def plain_words() -> None:
    base = {**BASE, **PREOPEN_ON}
    for key, value in (("PREOPEN_PRICE_CENTS", "45.5"), ("PREOPEN_BTC15_PRICE_CENTS", "47.5"), ("PREOPEN_AHEAD_MINUTES", "60m"),
                       ("PREOPEN_ETH5_CANCEL_SECONDS", "3x")):
        try:
            m.Config.from_env({**base, key: value})
            raise AssertionError(key)
        except ValueError as error:
            assert f"{key} 要填整数" in str(error) and "invalid literal" not in str(error), str(error)
    assert m.Config.from_env({**base, "PREOPEN_BTC15_PRICE_CENTS": " ", "PREOPEN_DEEP_AHEAD_MINUTES": ""}).preopen.enabled
    bot = bot_of(WEB_CONTROL_KEY=KEY)  # (the mode off)
    r = bot.control_set({"PREOPEN_PRICE_CENTS": "45.5"})
    assert not r["ok"] and "PREOPEN_PRICE_CENTS 要填整数" in r["message"] and "PREOPEN_PRICE_CENTS" not in (bot.store.get("control:env") or {}), r
    r = bot.control_set({"PREOPEN_BTC15_PRICE_CENTS": "47.5"})
    assert not r["ok"] and "要填整数" in r["message"], r
    assert bot.control_set({"PREOPEN_PRICE_CENTS": "45"})["ok"] and bot.store.get("control:env")["PREOPEN_PRICE_CENTS"] == "45"
    # a value saved before that no longer reads blocks no other save (it is the start's to prune and say)
    stale = bot_of(WEB_CONTROL_KEY=KEY)
    stale.store.put("control:env", {"PREOPEN_SHARES": "1.5"})
    assert stale.control_set({"SIM_SHARES": "20"})["ok"]
    for word, on in (("yes", True), ("1", True), ("TRUE", True), (" on ", True), ("off", False), ("no", False), ("", False)):
        assert m.Config.from_env({**base, "PREOPEN_KEEP_PLACED": word}).preopen.keep_placed is on, word
    # Telegram refuses the markup: the message goes again as plain text, tags dropped, entities written out
    tg = m.Telegram("1:x")
    tg.CHAT_GAP = 0.01
    sent = []

    async def call(method, payload=None, timeout=15):
        sent.append(dict(payload))
        if payload.get("parse_mode") == "HTML":
            raise m.RemoteError("Telegram: Bad Request: can't parse entities: Unsupported start tag \"x\" at byte offset 22")
        return {}
    tg.call = call
    await tg.send(42, 7, "<b>卡片</b> 价格 &lt;5¢&gt; <x>", reply_markup={"inline_keyboard": []}, parse_mode="HTML")
    assert [p.get("parse_mode") for p in sent] == ["HTML", None] and sent[1]["text"] == "卡片 价格 <5¢> ", sent
    assert sent[1]["chat_id"] == 42 and sent[1]["message_thread_id"] == 7 and sent[1]["reply_markup"] == {"inline_keyboard": []}
    # ...rendered again right before it goes, as the first one was (a renderer: Bot.tell's fresh figures)
    sent.clear()
    token = m.SEND_RENDER.set(lambda: "<b>新</b> &amp; 旧")
    try:
        await tg.send(42, 0, "<b>旧</b>", parse_mode="HTML")
    finally:
        m.SEND_RENDER.reset(token)
    assert [(p.get("parse_mode"), p["text"]) for p in sent] == [("HTML", "<b>新</b> &amp; 旧"), (None, "新 & 旧")], sent
    # any other refusal is not retried
    sent.clear()

    async def gone(method, payload=None, timeout=15):
        sent.append(dict(payload))
        raise m.RemoteError("Telegram: Bad Request: chat not found")
    tg.call = gone
    with contextlib.suppress(m.RemoteError):
        await tg.send(42, 0, "<b>x</b>", parse_mode="HTML")
        raise AssertionError("raised")
    assert len(sent) == 1
    print("PLAIN_WORDS_OK")


async def run() -> None:
    await control_page_only()
    await connections_bounded()
    no_formulas()
    empty_choices_hold()
    span_keys()
    token_kept()
    await stopping()
    browser_skips_counted()
    await hardening()
    calib_reads_only()
    journal_csv_filter_first()
    await disk_volume()
    ev_basis()
    await filtered_export()
    tiles_by_sign()
    await plain_words()


if __name__ == "__main__":
    asyncio.run(run())
    print("AUDIT6_WEB_OK")
