"""1.155.14 — an outside audit's findings (12-07, E) that held:

- /sim answered with the review page's link — the private page token in its path — wherever it was typed, a group included,
  where /web asks for the private chat (E1);
- journal.json?rows kept its body by the query's raw day: every word that is no date was a build of its own (E3);
- the Telegram token in Telegram's own path (/bot<id>:<token>/…, with or without the host before it) went through clean_error;
  the RPC node's address (which can carry a provider's key) was in Config's repr; the price streams' log lines gave a relay's
  whole path; and the log's lines, LOG.exception's tracebacks among them, were never redacted at all (E4);
- the state databases were readable to any user in the container (umask 022, files 0644); railway.json gave its numbers as
  strings (E7);
- a market's slug went into its link unquoted; a formula behind a leading blank passed csv_safe (E8).

The redirects (E5) are checked in tests/test_http.py, the hash-locked installs (E6) by the image's build itself.

Run: python tests/test_audit7_web.py
"""
import asyncio
import contextlib
import datetime as dt
import io
import json
import logging
import os
import pathlib
import stat
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(12, 7, 12)
TOKEN = "t" * 24
BASE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_MARKETS": "all"}
TG = "123456789:AAbbCCddEEffGGhhIIjjKKllMMnnOOpp"  # (a made-up token: the shape of one)


class FM:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def bot_of(store=None, **env) -> m.Bot:
    bot = m.Bot(m.Config.from_env({**BASE, **env}), store or m.Store(":memory:"), FM(NOW), None)
    bot.sim_markets = lambda now: []
    return bot


def settled(bot: m.Bot, tid: str = "sse-up-or-down-on-december-4-2026") -> None:
    """One settled model-trader record (the shape tests/test_audit6_web.py's rec gives): /sim then has totals and the link line."""
    opened = BJ(12, 4, 10)
    bot.store.put(f"sim:{tid}|up|吃", {
        "market": tid, "slug": tid, "market_id": "", "item": "上证指数 12-04", "kind": "close", "key": "SSE", "side": "up", "label": "吃涨",
        "maker": False, "fair": 0.55, "signal": 0.08, "opened": opened, "settle": {}, "price": 0.47, "shares": 100.0, "order": 100.0,
        "edge": 0.08, "version": {"code": m.VERSION}, "status": "settled", "fills": [{"at": opened + 1000, "shares": 100.0, "fair": 0.55}],
        "revisions": [], "filled": opened + 1000, "fill_fair": 0.55, "payout": 100.0, "settled": opened + 3_600_000})


# --- E1: /sim in a group answers without the review page's link (the private page token): /web's rule ---------------------------
def sim_link() -> None:
    env = {"PORT": "8080", "WEB_BASE_URL": "https://bot.example.com", "WEB_TOKEN": "Tok" + "x" * 20, "ADMIN_USER_ID": "42"}
    group, private = m.Request("sim", [], -100123, 0, 42), m.Request("sim", [], 42, 0, 42)
    for bot in (bot_of(**env), L.LiveBot(m.Config.from_env({**BASE, **env, "PREDICT_PRIVATE_KEY": "a" * 64}), m.Store(":memory:"), FM(NOW), None)):
        bot.sim_markets = lambda now: []
        settled(bot)
        link = f"{bot.web_url()}/journal"
        in_group, in_private, in_code = (bot.cmd_sim(req).text for req in (group, private, None))
        assert bot.web_token not in in_group and "/p/" not in in_group and "不在群里发" in in_group, in_group
        assert link in in_private and link in in_code, (in_private, in_code)  # a private chat, and a call with no request (as before)
        assert in_group.replace("完整复盘的链接含私密令牌，不在群里发：请在和机器人的私聊里发 /sim 或 /web。", "") == \
            in_private.replace(f"完整复盘（每笔的判断依据、来源、成交与结算证据，可导出）：{link}", ""), "the rest of the answer the same"
    assert "LIVE=off" in in_group, in_group  # (LiveBot's own lines after it: sim_text passes the choice on)
    print("SIM_LINK_OK")


# --- E3: journal.json?rows — one body a day, whatever the words for it ------------------------------------------------------------
def day_keys() -> None:
    today = dt.datetime.fromtimestamp(NOW / 1000, m.BEIJING).date().isoformat()
    assert [m.journal_day(v, NOW) for v in ("today", " TODAY ", today, "2026-12-01", " 2026-12-01", "x", "", None, "2026-13-45")] == \
        [today, today, today, "2026-12-01", "2026-12-01", "", "", "", ""]
    bot = bot_of()
    web = m.WebServer(bot, 0, TOKEN)
    days = []
    bot.journal_rows = lambda flt, day, lean, *a: days.append(day) or {"trades": [], "day": day}
    for q in ("rows=1&day=junk1", "rows=1&day=junk2", "rows=1&day=", "rows=1", "rows=1&day=2026-13-45", "rows=1&day=%00%00"):
        assert web.journal_json(q)[0] == 200
    for q in ("rows=1&day=today", f"rows=1&day={today}", "rows=1&day=TODAY", "rows=1&day=%20today%20"):
        web.journal_json(q)
    for q in ("rows=1&day=2026-12-01", "rows=1&day=%202026-12-01"):
        web.journal_json(q)
    assert days == ["", today, "2026-12-01"], days  # as journal_rows reads them: any day, today's date, that date
    print("DAY_KEYS_OK")


# --- E4: the token in Telegram's path; the RPC address out of the repr; the streams' log lines; every log line redacted ------------
async def secrets_kept_out() -> None:
    for text, want in ((f"/bot{TG}/sendMessage", "/bot[TOKEN REDACTED]/sendMessage"),
                       (f"POST api.telegram.org/bot{TG}/getUpdates: 502", "POST api.telegram.org/bot[TOKEN REDACTED]/getUpdates: 502"),
                       (f"Max retries exceeded with url: /bot{TG}/getUpdates?offset=5", "Max retries exceeded with url: /bot[TOKEN REDACTED]/getUpdates?offset=5"),
                       (f"https://api.telegram.org/bot{TG}/sendMessage failed", "[URL] failed"),  # (the URL whole: not cut at a mark's space)
                       (f"Authorization: Bearer {TG} sent", "Authorization: Bearer [REDACTED] sent"),
                       ("bot 123456:AAbbCCddEEffGGhhIIjjKKllMMnn denied", "bot [TOKEN REDACTED] denied")):  # (what it redacted before)
        assert m.clean_error(text) == want == m.redact_secrets(text), (text, m.clean_error(text))
    for text in ("12:30 收盘", "order 1234567 at 0.47", "2026-12-07 08:00:00", "id 12345:short", "x1234567:abc"):
        assert m.redact_secrets(text) == text, text  # no token: as it was
    assert len(m.redact_secrets("a" * 1000)) == 1000 and len(m.clean_error("a" * 1000)) == 280  # the log's lines are not cut
    rpc = "https://bsc.example.test/v1/rpc-secret-0123456789"
    config = m.Config.from_env({**BASE, "BSC_RPC_URL": rpc})
    assert config.live_rpc == rpc and "rpc-secret" not in repr(config), repr(config)
    # every log line through redact_secrets: the message, its arguments and an exception's traceback
    formatter = m.RedactingFormatter("%(levelname)s %(message)s")
    try:
        raise m.RemoteError(f"send: https://api.telegram.org/bot{TG}/sendMessage via /bot{TG}/x")
    except m.RemoteError:
        record = logging.LogRecord("close-alert", logging.ERROR, __file__, 1, "push %s failed", (f"/bot{TG}/getUpdates",), sys.exc_info())
    line = formatter.format(record)
    assert TG.split(":")[1] not in line and "Traceback" in line and "push /bot[TOKEN REDACTED]/getUpdates failed" in line, line
    assert "RemoteError: send: [URL] via /bot[TOKEN REDACTED]/x" in line, line
    # ...installed by main() (its first lines; --calib on a path with no database: back at once)
    root, saved = logging.getLogger(), logging.getLogger().handlers[:]
    argv, state = sys.argv, os.environ.get("STATE_DB")
    with tempfile.TemporaryDirectory() as folder:
        try:
            root.handlers[:] = []
            os.environ["STATE_DB"], sys.argv = os.path.join(folder, "none.sqlite3"), ["main.py", "--calib"]
            with contextlib.redirect_stdout(io.StringIO()):
                assert m.main() == 1
            assert [type(h.formatter) for h in root.handlers] == [m.RedactingFormatter], root.handlers
        finally:
            root.handlers[:] = saved
            sys.argv = argv
            if state is None:
                os.environ.pop("STATE_DB", None)
            else:
                os.environ["STATE_DB"] = state
    # the price streams' log lines: the host alone (a relay's path, its query, a user and password in the address are not)
    url = "wss://user:PASSW0RD@relay.example.test:8443/v1/RELAYKEY123/stream?key=QUERYKEY"
    stopping, lines = asyncio.Event(), []

    class Catch(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
            if "断开" in record.getMessage():
                stopping.set()

    class WS:
        async def recv(self):
            raise ConnectionError("gone")

        async def close(self):
            return None

    async def connect(address, headers):
        return WS()
    stream = m.PushStream(connect)
    stream.urls = lambda: [url]
    catch, level = Catch(), m.LOG.level
    m.LOG.addHandler(catch)
    m.LOG.setLevel(logging.INFO)
    try:
        await asyncio.wait_for(stream.run(stopping), 5)
    finally:
        m.LOG.removeHandler(catch)
        m.LOG.setLevel(level)
    assert len(lines) == 2 and all("relay.example.test:8443" in x for x in lines), lines
    assert not [x for x in lines if "RELAYKEY" in x or "QUERYKEY" in x or "PASSW0RD" in x], lines
    # (1.155.18, the sixth outside audit, P2-14: /diag too — a relay's address with its path cut to the endpoint, no account in it)
    assert stream.host() == "relay.example.test:8443" and stream.address() == "wss://relay.example.test:8443/…/stream", stream.address()
    print("SECRETS_KEPT_OUT_OK")


# --- E7: the state files the owner's alone (umask 077 first, the files made before it 0600); railway.json's numbers -----------------
def private_state() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db, ledger = os.path.join(folder, "bot.sqlite3"), os.path.join(folder, "bot.preopen.sqlite3")
        made = (db, db + "-wal", db + "-shm", ledger, ledger + "-wal")  # (no -shm of the ledger: nothing to do for it)
        for name in made:
            pathlib.Path(name).write_bytes(b"SQLite format 3\x00")  # (1.155.57: one that is none is told by its first bytes — main.state_other)
            os.chmod(name, 0o644)
        os.chmod(ledger + "-wal", 0o640)
        m.private_state(db, ledger, ":memory:", "")
        assert {n: stat.S_IMODE(os.stat(n).st_mode) for n in made} == dict.fromkeys(made, 0o600)
        # a file that cannot be changed: said in the log, never raised (the bot starts all the same)
        warned, chmod = [], os.chmod

        class Catch(logging.Handler):
            def emit(self, record):
                warned.append(record.getMessage())

        def refuse(name, mode):
            raise PermissionError(1, "Operation not permitted")
        os.chmod(db, 0o644)
        catch = Catch()
        m.LOG.addHandler(catch)
        os.chmod = refuse
        try:
            m.private_state(db)
        finally:
            os.chmod = chmod
            m.LOG.removeHandler(catch)
        assert len(warned) == 1 and db in warned[0] and "Operation not permitted" in warned[0], warned
        # main(): the umask first, then the files of the state as configured — before the database is opened (stopped there)
        os.chmod(db, 0o644)
        os.chmod(ledger, 0o604)
        root, saved_handlers, argv, store = logging.getLogger(), logging.getLogger().handlers[:], sys.argv, m.Store
        saved_env = {k: os.environ.get(k) for k in ("STATE_DB", "TELEGRAM_BOT_TOKEN", "PREOPEN_DB")}
        opened = []

        def stop(path, *a, **k):
            opened.append((path, stat.S_IMODE(os.stat(path).st_mode)))
            raise RuntimeError("stopped before the bot")
        mask = os.umask(0o022)
        try:
            root.handlers[:] = []
            os.environ.update(STATE_DB=db, TELEGRAM_BOT_TOKEN="123456:" + "A" * 30)
            os.environ.pop("PREOPEN_DB", None)
            sys.argv, m.Store = ["main.py"], stop
            with contextlib.redirect_stderr(io.StringIO()):
                assert m.main() == 1
            assert os.umask(0o022) == 0o077, "main() set the umask"
        finally:
            os.umask(mask)
            root.handlers[:] = saved_handlers
            sys.argv, m.Store = argv, store
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        assert opened == [(db, 0o600)] and stat.S_IMODE(os.stat(ledger).st_mode) == 0o600, opened
    railway = ROOT / "railway.json"
    if railway.exists():  # (not in the image: the Dockerfile copies the code and the tests alone, and its build runs this suite)
        deploy = json.loads(railway.read_text(encoding="utf-8"))["deploy"]
        assert (deploy["overlapSeconds"], deploy["drainingSeconds"], deploy["healthcheckPath"]) == (0, 45, None), deploy
        assert type(deploy["overlapSeconds"]) is int and type(deploy["drainingSeconds"]) is int, deploy  # numbers, as the schema has them
    print("PRIVATE_STATE_OK")


# --- E8: a slug one path segment of its link; formulas behind leading blanks --------------------------------------------------------
def links_and_cells() -> None:
    for slug in ("cxmt-up-or-down-on-september-28-2026", "hang-seng-index-up-or-down-on-october-5-2026", "btc-updown-15m-1793867400",
                 "strc-hits-100-by-20260618001620693", "what-fdv-will-ai-hit-before-nov-2026", "bitcoin-up-or-down-march-14-2027-1am-et",
                 "btc-up-down-october-2026", "unitree-updown-15m-1793761200"):
        assert m.predict_url(slug) == m.PREDICT_SITE + slug and m.predict_url(slug, "B00EA") == f"{m.PREDICT_SITE}{slug}?ref=B00EA", slug
    assert m.predict_url("../../account?tab=1#x") == m.PREDICT_SITE + "..%2F..%2Faccount%3Ftab%3D1%23x"
    assert m.predict_url("a b/c", "R&x=1") == m.PREDICT_SITE + "a%20b%2Fc?ref=R%26x%3D1"
    cells = (" =1+1", "\n=HYPERLINK(\"x\")", "\u3000@SUM(A1)", "  +cmd", " -1.5", "-1.5", "-3", " 12", "=1+1", "\t=1", "-", "plain", 5, None, "", "  ")
    assert [m.csv_safe(c) for c in cells] == ["' =1+1", "'\n=HYPERLINK(\"x\")", "'\u3000@SUM(A1)", "'  +cmd", " -1.5", "-1.5", "-3", " 12",
                                              "'=1+1", "'\t=1", "'-", "plain", 5, None, "", "  "], [m.csv_safe(c) for c in cells]
    out = io.StringIO()
    m.CsvSafeWriter(out).writerow([" =1+1", " -1.5", "x"])
    assert out.getvalue() == "' =1+1, -1.5,x\r\n", out.getvalue()
    print("LINKS_AND_CELLS_OK")


async def run() -> None:
    sim_link()
    day_keys()
    await secrets_kept_out()
    private_state()
    links_and_cells()


if __name__ == "__main__":
    asyncio.run(run())
    print("AUDIT7_WEB_OK")
