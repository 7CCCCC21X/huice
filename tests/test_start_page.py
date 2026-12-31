"""1.155.48 (the owner, 12-24 11:15, minutes after a deploy, with a photo of the review page: "复盘页面刷新不出来" — HTTP 502): the web pages
open first. Their server was the last thing a start made, after some thirty requests one after another; until then the proxy in front
answered 502, and the page waited two minutes before it asked again.

- the port is held before the database is opened, the server up before anything is waited for: Telegram, the ledger, the sign-in;
- until the records are read their data says so (503, "starting"), then is served with what the start still waits for beside it;
- a stop, a pause, a withdrawal work from there on; anything else on the control page is refused until the loops run, saying why;
- the pages closed at a run's end, however it ends; a port that is taken is tried once more; the bot runs without its pages, as ever;
- /diag: how long the last start took, step by step, how the run before it ended, how many there were in 24 hours;
- the pages tell the proxy's answer (502, 503, 504, a 404 not ours) from the bot's own: said in words, asked again in ten seconds, never
  taken for a dead link.

Run: python tests/test_start_page.py
"""
import asyncio
import http.client
import json
import logging
import os
import pathlib
import re
import socket
import sys
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import test_safe_mode as S

ENV, NOW, Chat, bot_of, Market = S.ENV, S.NOW, S.Chat, S.bot_of, S.Market
LINK, KEY = "t" * 24, ENV["WEB_CONTROL_KEY"]
QUIET = {"PREOPEN_15M": "off", "RULE_TAKER": "off", "LIVE_NOTIFY": "off", "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
         "SSE_INDEX": "off", "BNB_TOUCH": "off", "PROBABILITY": "off", "WEB_TOKEN": LINK}
logging.disable(logging.CRITICAL)


def free() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def ask(port: int, path: str, method: str = "GET", body: dict | None = None, page: bool = True) -> tuple[int, dict, bytes]:
    """One request as the proxy hands it on: (status, headers, body); status 0 = nothing listening (the proxy's 502)."""
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return 0, {}, b""
    data = json.dumps(body).encode() if body is not None else b""
    writer.write((f"{method} {f'/p/{LINK}' if page else ''}{path} HTTP/1.1\r\nHost: x\r\nX-Control-Key: {KEY}\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data)
    raw = await asyncio.wait_for(reader.read(), 20)
    writer.close()
    head, _, rest = raw.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    return int(lines[0].split()[1]), {k.lower(): v for k, _, v in (x.partition(": ") for x in lines[1:])}, rest


async def until(what, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "not within its time"
        await asyncio.sleep(0.005)


def live_bot(port: int, chat=None, **env) -> L.LiveBot:
    bot = bot_of(m.Config.from_env({**ENV, **QUIET, "WEB_PORT": str(port), **env}), chat=chat or Chat())
    bot.market = Market(bot.config)
    return bot


class PortTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_port_is_held_before_anything_answers_on_it(self):
        self.assertIsNone(m.early_port(0), "no port set")
        port = free()
        sock = m.early_port(port)
        self.assertEqual(sock.getsockname()[1], port)
        asked = asyncio.ensure_future(ask(port, "/health", page=False))  # who asks now waits for the answer...
        await asyncio.sleep(0.1)
        self.assertFalse(asked.done())
        self.assertIsNone(m.early_port(port), "taken: None, no error")
        bot = live_bot(port)
        bot.web_socket = sock
        await bot.web_open()
        self.assertEqual((await asked)[0], 200)  # ...and has it once the server is up on that very port
        self.assertEqual((bot.web.port, bot.web_socket), (port, None))
        web = bot.web
        with mock.patch.object(m, "WebServer", side_effect=AssertionError("a second server")):
            await bot.web_open()
        self.assertIs(bot.web, web, "open already: nothing done")
        await bot.web_close()
        self.assertEqual((bot.web, (await ask(port, "/health", page=False))[0]), (None, 0))
        await bot.web_close()  # (nothing open: nothing done)

    async def test_a_port_that_is_taken_is_tried_again_and_stops_nothing(self):
        port = free()
        bot = live_bot(port)
        with socket.create_server(("0.0.0.0", port)):
            await bot.web_open()
            self.assertIsNone(bot.web)
        await bot.web_open()
        self.assertEqual((await ask(port, "/health", page=False))[0], 200)
        await bot.web_close()
        off = live_bot(port, WEB="off")
        await off.web_open()
        self.assertEqual((off.config.web_port, off.web), (0, None), "the pages switched off")

    async def test_a_held_port_that_will_not_serve_is_let_go(self):
        """The server failing on the port held since the process began: given up, so that nobody waits on it, and bound afresh the second time."""
        port = free()
        bot = live_bot(port)
        bot.web_socket = sock = m.early_port(port)
        with mock.patch.object(asyncio, "start_server", side_effect=OSError(98, "in use")):
            await bot.web_open()
        self.assertEqual((bot.web, bot.web_socket, sock.fileno()), (None, None, -1))
        self.assertEqual((await ask(port, "/health", page=False))[0], 0, "nothing listens: the proxy says so at once")
        await bot.web_open()
        self.assertEqual((await ask(port, "/health", page=False))[0], 200)
        await bot.web_close()

    async def test_the_run_itself_tries_it_again(self):
        """The port taken as the start begins (an old process still going), free by the time the loops do: the pages come up then."""
        port = free()
        bot, waiting, said = live_bot(port), socket.create_server(("0.0.0.0", port)), []
        menu = bot.register_menu

        async def freed(*a, **kw):  # (the last thing before the loops)
            said.append((bot.web, bot.starting))
            waiting.close()
            return await menu(*a, **kw)
        bot.register_menu = freed
        self.addCleanup(L.orders_shut, "")
        task = asyncio.ensure_future(bot.run())
        self.addCleanup(task.cancel)
        await until(lambda: not bot.starting and bot.web is not None or task.done(), 20)
        self.assertEqual((task.done(), (await ask(port, "/health", page=False))[0], said), (False, 200, [(None, bot.START_LAST)]))
        bot.stopping.set()
        self.assertEqual(await asyncio.wait_for(task, 30), 0)

    async def test_main_holds_it_before_the_database_is_opened(self):
        port, seen = free(), {}

        def opened(path, *a, **kw):
            with socket.create_connection(("127.0.0.1", port), 1):  # (refused, this raises)
                seen["at the database"] = True
            raise RuntimeError("no database")
        env = {**ENV, **QUIET, "WEB_PORT": str(port), "STATE_DB": ":memory:"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(m, "Store", opened), mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"):
            self.assertEqual(await asyncio.to_thread(m.main), 1)
        self.assertEqual(seen, {"at the database": True})
        self.assertEqual((await ask(port, "/health", page=False))[0], 0, "let go with the process's end")
        held = types.SimpleNamespace(close=lambda: seen.update(closed=True))
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(m, "early_port", lambda port: held), mock.patch.object(m, "Store", side_effect=RuntimeError("no database")), \
                mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"):
            self.assertEqual(await asyncio.to_thread(m.main), 1)
        self.assertTrue(seen.get("closed"), "closed by main itself where no bot took it")
        # ...and hands it to the bot it runs
        got = {}

        async def run(bot):
            got["held"] = bot.web_socket.getsockname()[1]
            return 0
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(L.LiveBot, "run", run), mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"):
            self.assertEqual(await asyncio.to_thread(m.main), 0)
        self.assertEqual(got, {"held": port})


class StartTests(unittest.IsolatedAsyncioTestCase):
    """LiveBot.run on its fakes, its steps held one by one."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    async def start(self, **env):
        """A start whose ledger read (preopen_apply) and account step (live_prepare) wait for the test: (bot, port, those two gates, the run's task)."""
        port = free()
        bot = live_bot(port, **env)
        ledger, account = asyncio.Event(), asyncio.Event()
        apply, prepare = bot.preopen_apply, bot.live_prepare

        async def slow_apply():
            await ledger.wait()
            await apply()

        async def slow_prepare(*a, **kw):
            await account.wait()
            return await prepare(*a, **kw)
        bot.preopen_apply, bot.live_prepare = slow_apply, slow_prepare
        task = asyncio.ensure_future(bot.run())
        self.addCleanup(task.cancel)
        await until(lambda: bot.web is not None or task.done())
        self.assertFalse(task.done(), task)
        return bot, port, ledger, account, task

    async def end(self, bot, task):
        bot.stopping.set()
        self.assertEqual(await asyncio.wait_for(task, 30), 0)

    async def test_the_pages_answer_from_the_first_moment(self):
        bot, port, ledger, account, task = await self.start()
        # the pages themselves, the health check and a dead link: as ever
        self.assertEqual((await ask(port, "/health", page=False))[0], 200)
        for path in ("", "/journal", "/control"):
            status, heads, body = await ask(port, path)
            self.assertEqual((status, heads["content-type"]), (200, "text/html; charset=utf-8"), path)
        for path in ("/p/" + "x" * 24 + "/data.json", "/p/" + "x" * 24 + "/journal.json", "/data.json"):
            status, _, body = await ask(port, path, page=False)
            self.assertEqual((status, body), (404, b"not found"), path)
        # their data waits for the records, and says so — every one of them, whichever way it is asked for
        read = []
        bot.odds_payload = lambda *a, **kw: read.append("odds") or {"items": []}
        for name in ("data.json", "events", "control.json", "why.json", "journal.json", "journal.json?soft=1", "journal.csv", "summary.csv", "samples.csv"):
            status, heads, body = await ask(port, "/" + name)
            said = json.loads(body)
            self.assertEqual((status, heads["content-type"], said["ok"], said["starting"]), (503, "application/json; charset=utf-8", False, True), name)
            self.assertRegex(said["message"], r"^机器人 \d+ 秒前刚重启，正在读记录，几秒后自动显示$")
            status, heads, body = await ask(port, "/" + name, "HEAD")
            self.assertEqual((status, body), (503, b""), name)
        self.assertEqual((await ask(port, "/data.json", "POST", {"key": KEY}))[0], 405, "not a read: as ever")
        self.assertEqual(read, [], "nothing read for them meanwhile")
        self.assertEqual(bot.web.stream_by, {})
        # read: served, and what the start still waits for beside it
        ledger.set()
        await until(lambda: bot.start_read.is_set())
        await until(lambda: "登录" in bot.starting)
        status, _, body = await ask(port, "/data.json")
        self.assertEqual((status, read), (200, ["odds"]))
        self.assertRegex(json.loads(body)["starting"], r"^机器人 \d+ 秒前刚重启，正在登录 Predict、核对余额和订单$")
        status, _, body = await ask(port, "/control.json")
        self.assertEqual(status, 200)
        self.assertRegex(json.loads(body)["starting"], r"^机器人 \d+ 秒前刚重启，正在登录 Predict、核对余额和订单$")
        status, _, body = await ask(port, "/journal.json")
        self.assertEqual((status, "trades" in json.loads(body), "starting" in json.loads(body)), (200, True, False), "the review is whole: nothing beside it")
        # the loops running: nothing beside any of them
        account.set()
        await until(lambda: not bot.starting, 20)
        bot.web.cache.clear()
        for name in ("data.json", "control.json"):
            status, _, body = await ask(port, "/" + name)
            self.assertEqual((status, "starting" in json.loads(body)), (200, False), name)
        web = bot.web
        await self.end(bot, task)
        self.assertEqual((bot.web, web.server.is_serving(), (await ask(port, "/health", page=False))[0]), (None, False, 0))
        # what /diag says of it, kept in the store for the next start
        (row,) = bot.store.get(m.Bot.START_LOG)
        self.assertEqual([name for name, _ in row["steps"]], ["读记录", "登录 Predict、核对余额和订单", "连 Telegram 和行情"])
        self.assertTrue(row["web"] <= row["steps"][0][1] <= row["steps"][1][1] <= row["steps"][2][1] <= row["ready"], row)
        self.assertEqual((row["at"], row["version"], row["end"] >= row["at"], row["code"]), (m.PROCESS_BEGAN_MS, m.VERSION, True, 0))
        self.assertRegex(bot.start_line(), r"^最近一次 \d\d-\d\d \d\d:\d\d:\d\d，网页 [\d.]+ 秒打开，[\d.]+ 秒全部就绪（每一步做完的时间：读记录 [\d.]+ 秒 → 登录 Predict、核对余额和订单 [\d.]+ 秒 → 连 Telegram 和行情 [\d.]+ 秒）$")

    async def test_a_run_ended_by_a_part_that_stopped(self):
        """A core loop that ends — the watchdog's word that one stands still is that too: exit 1, for Railway to start it again; no ordinary stop to /diag."""
        bot, port, ledger, account, task = await self.start()

        async def ended():
            await asyncio.sleep(0.05)
        bot.watchdog = ended
        ledger.set()
        account.set()
        self.assertEqual(await asyncio.wait_for(task, 30), 1)
        (row,) = bot.store.get(m.Bot.START_LOG)
        self.assertEqual((row["code"], row["end"] >= row["at"]), (1, True))

    async def test_open_while_telegram_is_asked(self):
        """The pages do not wait for Telegram's word on the token (up to three seconds; it hangs here)."""
        class Slow(Chat):
            async def call(self, method, payload=None, timeout=15):
                await gate.wait()
                return await super().call(method, payload, timeout)
        gate, port = asyncio.Event(), free()
        bot = live_bot(port, chat=Slow())
        begun = []
        apply = bot.preopen_apply

        async def noted():
            begun.append(time.monotonic())
            await apply()
        bot.preopen_apply = noted
        task = asyncio.ensure_future(bot.run())
        self.addCleanup(task.cancel)
        await until(lambda: bot.web is not None, 1.0)
        self.assertEqual(((await ask(port, "/journal"))[0], begun), (200, []))
        gate.set()
        await until(lambda: not bot.starting and begun, 20)
        await self.end(bot, task)

    async def test_the_control_page_while_the_bot_starts(self):
        bot, port, ledger, account, task = await self.start()
        done = []

        async def action(data):
            done.append((data["action"], bot.start_read.is_set()))
            return {"ok": True, "message": "好"}
        bot.control_action = action
        post = lambda name: ask(port, "/control", "POST", {"key": KEY, "action": name})
        for name in ("set", "mode", "test", "redeem", "resume", "release"):
            status, _, body = await post(name)
            said = json.loads(body)
            self.assertEqual((status, said["ok"]), (503, False), name)
            self.assertRegex(said["message"], r"^机器人 \d+ 秒前刚重启，正在读记录：这次操作没有执行，等它启动完再点一次。紧急停止、暂停、撤单现在就能用$")
        self.assertEqual(done, [])
        status, _, body = await ask(port, "/control", "POST", {"key": "wrong-key-abcdef", "action": "stop"})
        self.assertEqual((status, done), (403, []), "the key first, as ever")
        # a stop pressed now is carried out as soon as the records are read...
        pressed = asyncio.ensure_future(post("stop"))
        await asyncio.sleep(0.1)
        self.assertEqual((pressed.done(), done), (False, []))
        ledger.set()
        status, _, body = await asyncio.wait_for(pressed, 5)
        self.assertEqual((status, json.loads(body)["ok"], done), (200, True, [("stop", True)]))
        # ...a pause and a withdrawal at once from there on, the account not read yet; the rest once the loops run
        for name in ("pause", "cancel"):
            self.assertEqual((await post(name))[0], 200, name)
        self.assertEqual((await post("resume"))[0], 503)
        self.assertEqual(done[1:], [("pause", True), ("cancel", True)])
        account.set()
        await until(lambda: not bot.starting, 20)
        self.assertEqual(((await post("resume"))[0], done[-1]), (200, ("resume", True)))
        await self.end(bot, task)

    async def test_a_stop_goes_ahead_without_records_that_do_not_come(self):
        bot, port, ledger, account, task = await self.start()
        done = []

        async def action(data):
            done.append((data["action"], bot.start_read.is_set()))
            return {"ok": True, "message": "好"}
        bot.control_action = action
        with mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.2):
            status, _, _ = await ask(port, "/control", "POST", {"key": KEY, "action": "stop"})
        self.assertEqual((status, done), (200, [("stop", False)]))
        self.assertEqual(m.WebServer.START_STOP_WAIT_S, 10.0)
        ledger.set(); account.set()
        await until(lambda: not bot.starting, 20)
        await self.end(bot, task)

    async def test_the_real_stop_during_the_account_step(self):
        """/live pause's own work, on the page, while the start still reads the account: new orders are off from there on."""
        bot, port, ledger, account, task = await self.start()
        ledger.set()
        await until(lambda: "登录" in bot.starting)
        status, _, body = await ask(port, "/control", "POST", {"key": KEY, "action": "pause"})
        self.assertEqual((status, json.loads(body)["ok"], bool(bot.live_paused())), (200, True, True), body)
        account.set()
        await until(lambda: not bot.starting, 20)
        self.assertTrue(bot.live_paused())
        await self.end(bot, task)

    async def test_closed_however_the_run_ends(self):
        # no account, a webhook on the token: the start refused, before any loop
        port = free()
        config = m.Config.from_env({**ENV, **QUIET, "PREDICT_PRIVATE_KEY": "", "PREDICT_ACCOUNT": "", "LIVE": "off", "WEB_PORT": str(port)})
        plain, opened = m.Bot(config, m.Store(":memory:"), Market(config), Chat(webhook="https://example.org/hook")), []
        hello = plain.telegram_hello

        async def noted():
            opened.append(plain.web is not None)
            return await hello()
        plain.telegram_hello = noted
        with self.assertRaisesRegex(ValueError, "webhook|Webhook"):
            await asyncio.wait_for(plain.run(), 20)
        self.assertEqual((opened, plain.web, (await ask(port, "/health", page=False))[0]), ([True], None, 0))
        # a part of the start failing in a way of its own: the page goes with the run
        bot = live_bot(port)

        async def broken(): raise RuntimeError("no")
        bot.preopen_apply = broken
        with self.assertRaisesRegex(RuntimeError, "^no$"):
            await asyncio.wait_for(bot.run(), 20)
        self.assertEqual((bot.web, bot.start_read.is_set(), (await ask(port, "/health", page=False))[0]), (None, True, 0))
        # ended from outside while the records are read
        bot, port, ledger, account, task = await self.start()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((bot.web, bot.start_read.is_set(), (await ask(port, "/health", page=False))[0]), (None, True, 0))

    async def test_a_token_refused_leaves_the_pages_up(self):
        """With an account the refusal is the safe mode (1.155.44): its page is the one that was open from the start."""
        port = free()
        bot = live_bot(port, chat=Chat(webhook="https://example.org/hook"))
        with mock.patch.object(L.LiveBot, "TELEGRAM_SHUT_WAIT_S", 0.01):
            task = asyncio.ensure_future(bot.run())
            self.addCleanup(task.cancel)
            await until(lambda: bot.web is not None or task.done())
            web = bot.web
            await until(lambda: bot.config.safe and not bot.starting or task.done(), 20)
            self.assertFalse(task.done(), task)
        self.assertIs(bot.web, web)
        self.assertEqual((await ask(port, "/control.json"))[0], 200)
        await self.end(bot, task)

    async def test_with_real_trading_off(self):
        """A key set, LIVE=off: no sign-in, no orders to read — the start does not say it."""
        bot, port, ledger, account, task = await self.start(LIVE="off")
        ledger.set()
        await until(lambda: bot.start_read.is_set() and "读记录" not in bot.starting)
        self.assertNotIn("登录", " ".join([bot.starting, *(name for name, _ in bot.start_steps)]))
        account.set()
        await until(lambda: not bot.starting, 20)
        self.assertEqual([name for name, _ in bot.start_steps], ["读记录", "连 Telegram 和行情"])
        await self.end(bot, task)

    async def test_without_a_key(self):
        """Bot.run alone (no account): the pages first there too; no records to wait for."""
        gate, port = asyncio.Event(), free()

        class Slow(Chat):
            async def call(self, method, payload=None, timeout=15):
                await gate.wait()
                return await super().call(method, payload, timeout)
        config = m.Config.from_env({**ENV, **QUIET, "PREDICT_PRIVATE_KEY": "", "PREDICT_ACCOUNT": "", "LIVE": "off", "WEB_PORT": str(port)})
        bot = m.Bot(config, m.Store(":memory:"), Market(config), Slow())
        bot.sim_markets = lambda now: []
        task = asyncio.ensure_future(bot.run())
        self.addCleanup(task.cancel)
        await until(lambda: bot.web is not None, 1.0)
        status, _, body = await ask(port, "/data.json")
        self.assertEqual(status, 200)
        self.assertRegex(json.loads(body)["starting"], r"^机器人 \d+ 秒前刚重启，正在连 Telegram 和行情$")
        gate.set()
        await until(lambda: not bot.starting, 20)
        closed, stop = [], bot.web.stop

        async def noted(seconds=None):
            closed.append(seconds)
            await stop(seconds)
        bot.web.stop = noted
        await self.end(bot, task)
        self.assertEqual((bot.web, len(closed), (await ask(port, "/health", page=False))[0]), (None, 1, 0), "closed by this run's own end")
        self.assertTrue(0.5 <= closed[0] <= m.SHUTDOWN_BUDGET_SECONDS, closed)  # (...in what is left of its time)


class WordsTests(unittest.TestCase):
    def test_a_server_outside_a_start(self):
        """A server of a bot that is not being started (the tests' own, a stand-in): nothing said of a start."""
        web = m.WebServer(types.SimpleNamespace(), 0, LINK)
        self.assertEqual((web.unread(), web.starting(), web.started_later(f"/p/{LINK}/data.json"), web.with_start({"a": 1})), (False, "", None, {"a": 1}))

    def test_a_body_made_during_the_start_is_kept_a_few_seconds(self):
        """The review's body says how the account stands: one made before the sign-in is made again soon after it, not minutes on."""
        doing = ["机器人 4 秒前刚重启，正在登录 Predict"]
        web = m.WebServer(types.SimpleNamespace(starting_text=lambda: doing[0]), 0, LINK)

        def kept(name, took=0.0):
            until, body = web.keep(name, b"x", took)
            self.assertEqual((body, web.cache[name]), (b"x", (until, b"x")))
            return round(until - time.monotonic())
        self.assertEqual([kept("journal.json", 100.0), kept("journal.json?days=7", 100.0), kept("journal.csv"), kept("data.json"), kept("whole.json")], [5, 5, 5, 1, 0])
        doing[0] = ""
        self.assertEqual([kept("journal.json", 100.0), kept("journal.json?days=7", 100.0), kept("journal.csv"), kept("data.json"), kept("whole.json")],
                         [round(web.HEAVY_KEEP_MAX_S)] * 2 + [30, 1, 0], "once it is over: as ever")

    def test_diag_says_how_the_last_starts_went(self):
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: NOW), None)
        self.assertEqual(bot.start_line(), "", "nothing kept: no line")
        at = lambda h, mi, s=0: S.m.dt.datetime(2026, 12, 24, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000
        first = {"at": at(11, 11), "version": "1.155.47", "web": 1.4, "ready": 41.6, "steps": [["读记录", 2.8], ["登录 Predict、核对余额和订单", 40.1], ["连 Telegram 和行情", 41.6]], "end": at(14, 2, 9)}
        bot.store.put(bot.START_LOG, [first, {"at": at(14, 2, 40), "version": "1.155.48", "web": 1.2}])
        self.assertEqual(bot.start_line(), "最近一次 12-24 14:02:40，网页 1.2 秒打开；上一次从 12-24 11:11:00（v1.155.47）运行到 12-24 14:02:09，正常停止；24 小时内启动 2 次")
        bot.store.put(bot.START_LOG, [{**first, "code": 0}, {"at": at(14, 2, 40), "version": "1.155.48"}])
        self.assertIn("运行到 12-24 14:02:09，正常停止；", bot.start_line())
        bot.store.put(bot.START_LOG, [{**first, "code": 1}, {"at": at(14, 2, 40), "version": "1.155.48"}])
        self.assertIn("运行到 12-24 14:02:09，有一部分停住了，自己退出重启；", bot.start_line())
        self.assertNotIn("正常停止", bot.start_line())
        bot.store.put(bot.START_LOG, [{**first, "end": None}, {**first, "at": at(14, 2, 40), "version": "1.155.48", "end": None}])
        self.assertEqual(bot.start_line(), "最近一次 12-24 14:02:40，网页 1.4 秒打开，41.6 秒全部就绪（每一步做完的时间：读记录 2.8 秒 → 登录 Predict、核对余额和订单 40.1 秒 → 连 Telegram 和行情 41.6 秒）"
                                           "；上一次从 12-24 11:11:00（v1.155.47）开始，没有正常停止（崩溃或被强制结束）；24 小时内启动 2 次")
        bot.store.put(bot.START_LOG, [{"at": at(1, 0) + i * 60_000, "version": "1", "end": 1} for i in range(bot.START_KEPT)])
        self.assertIn("；24 小时内启动 10 次以上", bot.start_line())
        bot.store.put(bot.START_LOG, [{**first, "at": first["at"] - 2 * m.DAY_MS}, first])
        self.assertNotIn("24 小时内", bot.start_line(), "one in the last day: not counted")
        # the last START_KEPT alone kept; a store that fails or holds something else stops no start
        bot.store.put(bot.START_LOG, [{"at": i} for i in range(30)])
        bot.start_kept(web=1.0)
        kept = bot.store.get(bot.START_LOG)
        self.assertEqual((len(kept), kept[-1], kept[-2]), (bot.START_KEPT, {"at": m.PROCESS_BEGAN_MS, "version": m.VERSION, "web": 1.0}, {"at": 29}))
        bot.start_kept(ready=2.0)
        self.assertEqual(bot.store.get(bot.START_LOG)[-1], {"at": m.PROCESS_BEGAN_MS, "version": m.VERSION, "web": 1.0, "ready": 2.0})
        for odd in ("x", {"a": 1}, [1, None, "x"], [{"at": "x"}]):
            bot.store.put(bot.START_LOG, odd)
            self.assertEqual(bot.start_line(), "")
            bot.start_kept(web=1.0)
            self.assertEqual([r for r in bot.store.get(bot.START_LOG) if r.get("at") == m.PROCESS_BEGAN_MS], [{"at": m.PROCESS_BEGAN_MS, "version": m.VERSION, "web": 1.0}], odd)
        line = next((x for x in bot.diag_state(NOW) if x.startswith("🚀")), "")
        self.assertEqual(line, "🚀 启动：" + bot.start_line())
        self.assertIn("网页 1 秒打开", line)
        bot.store = types.SimpleNamespace(get=lambda key: 1 / 0)
        bot.start_kept(web=1.0)

    def test_the_answer_past_the_most_connections(self):
        """The server's own 503 for one connection too many has its reason: without, the pages took it for the proxy's."""
        head, _, body = m.WebServer.CONN_BUSY.partition(b"\r\n\r\n")
        reply = http.client.HTTPResponse(types.SimpleNamespace(makefile=lambda *a, **kw: __import__("io").BytesIO(m.WebServer.CONN_BUSY)))
        reply.begin()
        self.assertEqual((reply.status, reply.getheader("Content-Type"), int(reply.getheader("Content-Length"))), (503, "application/json; charset=utf-8", len(body)))
        self.assertEqual(json.loads(body), TOO_MANY)


# --- the pages, in a browser: every answer that is not the bot's own ------------------------------------------------------------------
PROXY = {  # what stands in front of a bot that is not up answers: Railway's own JSON, an HTML page, nothing at all
    "502": (502, "application/json", '{"status":"error","code":502,"message":"Application failed to respond","request_id":"x"}'),
    "404 of the proxy": (404, "application/json", '{"status":"error","code":404,"message":"Application not found","request_id":"x"}'),
    "503 page": (503, "text/html", "<html><body>Service Unavailable</body></html>"),
    "504": (504, "text/plain", ""),
}
RESTART = "多半是刚部署、正在重启，一般一两分钟就好"
TOO_MANY = {"ok": False, "busy": True, "message": "同时打开的网页连接太多，这次没有处理"}
STARTING = {"ok": False, "starting": True, "message": "机器人 4 秒前刚重启，正在读记录，几秒后自动显示"}


async def the_pages() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((x for x in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if x and os.path.exists(x)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": KEY}), m.Store(":memory:"),
                types.SimpleNamespace(now_ms=lambda: int(time.time() * 1000), book={}, quotes={}), None)
    bot.sim_markets = lambda now: []
    payload = {"items": [], "server_ms": 0, "note": "", "version": m.VERSION}
    bot.odds_payload = lambda *a, **kw: {**payload, "server_ms": int(time.time() * 1000)}
    web = m.WebServer(bot, 0, LINK)
    web.CACHE_SECONDS = {}
    base = f"http://127.0.0.1:{await web.start()}/p/{LINK}"
    # page -> (its path, its data, a read asked for and waited out, its line, whether it took the link for dead)
    # (the review page draws in parts, 1.155.58: one asked for while the last is still being drawn is none — that one's end waited for)
    pages = {"复盘": ("/journal", "/journal.json", "(async()=>{const end=async()=>{while(load.busy)await new Promise(r=>setTimeout(r,5))};await end();await load();await end();"
                                                  "return document.getElementById('meta').textContent})()", "dead"),
             "概率": ("", "/data.json", "(async()=>{await load();drawStale();return document.getElementById('stale').hidden?'':document.getElementById('stalemsg').textContent})()", "dead"),
             "控制台": ("/control", "/control.json", "(async()=>{await load(true);return document.getElementById('stale').textContent})()", "gone")}

    async def holds(page, what: str) -> None:
        """Until ``what`` is so in the page (asked from here: its own policy lets no text be run as code, as wait_for_function does)."""
        end = time.monotonic() + 10
        while not await page.evaluate(what):
            assert time.monotonic() < end, what
            await asyncio.sleep(0.02)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
        for name, (path, data, read, dead) in pages.items():
            page = await browser.new_page(viewport={"width": 390, "height": 900})
            errors: list = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            plan: dict = {"answer": None, "cut": False}

            async def answer(route) -> None:
                if plan["cut"]:
                    await route.abort("connectionrefused")
                elif plan["answer"] is not None:
                    status, ctype, body = plan["answer"]
                    await route.fulfill(status=status, content_type=ctype, body=body)
                else:
                    await route.continue_()
            await page.route(lambda u, data=data: data in u and "cards=" not in u and "ev=" not in u and "levels=" not in u and "rows=" not in u, answer)
            await page.add_init_script(f"sessionStorage.setItem('ctlkey',{json.dumps(KEY)});window.EventSource=undefined")
            await page.goto(base + path)
            await holds(page, "!!okAt")
            good = await page.evaluate(read)
            assert "失败" not in good and "⏳" not in good, (name, good)
            # the proxy's answers: said in words, the link not taken for dead, asked again
            for kind, reply in PROXY.items():
                plan["answer"] = reply
                said = await page.evaluate(read)
                assert f"机器人没有应答（HTTP {reply[0]}）：{RESTART}" in said and not await page.evaluate(dead), (name, kind, said)
                assert "分钟没有应答" not in said, (name, kind, said)
                if name == "复盘":  # (how soon: the owner's morning, below)
                    assert "下面显示的是" in said and re.search(r"；(2|5|10) 秒后自动重试", said), said
            # nothing for five minutes: where to look
            await page.evaluate("downAt=Date.now()-7*60000")
            said = await page.evaluate(read)
            assert "已经 7 分钟没有应答，到 Railway 看看这次部署是不是失败了" in said, (name, said)
            # the connection refused; the device without a network
            plan.update(answer=None, cut=True)
            await page.evaluate("downAt=0")
            said = await page.evaluate(read)
            assert "连不上机器人：多半是正在重启，也可能是这台设备的网络不通" in said and not await page.evaluate(dead), (name, said)
            await page.evaluate("Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>false});downAt=Date.now()-7*60000")
            said = await page.evaluate(read)
            assert "这台设备现在没有网络" in said and "Railway" not in said and not await page.evaluate(dead), (name, said)
            await page.evaluate("Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>true})")
            # five minutes of it without an answer, whatever comes between ends them: an answer that is no good one, the device off the network
            # (asked every minute; at(m, e): m minutes on, its word for the last one)
            words = await page.evaluate("""(()=>{const real=Date.now,d={down:true},out=[];let t=1.8e12;Date.now=()=>t;downAt=0;
              const at=(m,e)=>{for(;m>0;m--){t+=60000;if(m>1)downFor(d)}out.push(downFor(e))};at(0,d);at(4,d);at(0,{});at(3,d);at(4,{down:true,off:true});at(1,d);at(4,d);at(1,d);
              t+=3*3600000;out.push(downFor(d));at(4,d);at(1,d);Date.now=real;downAt=0;return out})()""")
            assert words[:7] == [""] * 7 and words[7].startswith("；已经 5 分钟没有应答"), words
            # three hours in which nobody asked (the phone put away, a deploy meanwhile) are no three hours without an answer: counted from now
            assert words[8:10] == ["", ""] and words[10].startswith("；已经 5 分钟没有应答"), words
            if name == "复盘":
                # its other reads: a record the proxy answers for is not a missing one; an export, a part, the same words
                record = "loadDetail('zz',true).then(r=>[!!r.missing,r.error])"
                assert await page.evaluate(record) == [False, "连不上机器人：多半是正在重启，也可能是这台设备的网络不通"]
                plan.update(answer=PROXY["404 of the proxy"], cut=False)
                assert await page.evaluate(record) == [False, f"机器人没有应答（HTTP 404）：{RESTART}"]
                plan["answer"] = (404, "application/json", json.dumps({"ok": False, "message": "没有这笔记录"}, ensure_ascii=False))
                assert await page.evaluate(record) == [True, "没有这笔记录"], "the bot's own word: it is missing"
                # the bot too busy for it now (the rule taker goes first): its own words, asked again in ten seconds
                plan["answer"] = (503, "application/json", json.dumps({"ok": False, "busy": True, "message": "规则吃单优先，稍后自动重试"}, ensure_ascii=False))
                said = await page.evaluate(read)
                assert "规则吃单优先，稍后自动重试" in said and "10 秒后自动重试" in said and "没有应答" not in said, said
            # the bot's own word while it starts: no failure — and back to nothing once it is up
            plan.update(answer=(503, "application/json", json.dumps(STARTING, ensure_ascii=False)), cut=False)
            said = await page.evaluate(read)
            assert "⏳ " + STARTING["message"] in said and "失败" not in said and not await page.evaluate(dead), (name, said)
            if name == "复盘":
                assert "3 秒后自动重试" in said, said
                # an export asked for now: nothing follows by itself, so it does not say so
                await page.route(lambda u: "/journal.csv" in u, lambda route: route.fulfill(status=503, content_type="application/json", body=json.dumps(STARTING, ensure_ascii=False)))
                await page.evaluate("document.getElementById('csv').click()")
                await holds(page, "!!document.getElementById('jtoast')")
                assert "导出失败：机器人刚重启，还在读记录，过几秒再点一次" in await page.inner_text("#jtoast"), await page.inner_text("#jtoast")
                assert "自动显示" not in await page.inner_text("#jtoast")
            plan["answer"] = None
            bot.starting = "正在登录 Predict、核对余额和订单"
            said = await page.evaluate(read)
            if name == "概率":
                assert said.startswith("⏳ 机器人 ") and said.endswith("秒前刚重启，正在登录 Predict、核对余额和订单：行情和下单情况要等它启动完才齐"), said
                assert await page.is_visible("#stale")
            elif name == "控制台":
                assert said.startswith("⏳ 机器人 ") and said.endswith("正在登录 Predict、核对余额和订单：紧急停止、暂停、撤单现在就能用，别的操作等它启动完"), said
            bot.starting = ""
            said = await page.evaluate(read)
            assert "⏳" not in said and "失败" not in said, (name, said)
            assert name != "概率" or not await page.is_visible("#stale")
            await page.evaluate("downAt=1")  # (an answer ends what was counted; the hourglass of a start with it)
            assert name == "复盘" or await page.evaluate("(failSoft=true)")
            await page.evaluate(read)
            assert await page.evaluate("downAt") == 0 and (name == "复盘" or not await page.evaluate("failSoft")), name
            if name == "概率":  # 为什么挂 / 不挂单 asked for while the records are read
                await page.route(lambda u: u.endswith("/why.json"), lambda route: route.fulfill(status=503, content_type="application/json", body=json.dumps(STARTING, ensure_ascii=False)))
                assert await page.evaluate("loadWhy(true).then(()=>whyErr)") == "读取失败：" + STARTING["message"]
            # an action the proxy answers: nothing said to be done, the page goes on; the bot's own refusal in its words
            if name == "控制台":
                await page.evaluate("toast('',true)")
                posted, sent = {"answer": PROXY["404 of the proxy"]}, []

                async def action(route) -> None:
                    sent.append(route.request.post_data)
                    status, ctype, body = posted["answer"]
                    await route.fulfill(status=status, content_type=ctype, body=body)
                await page.route(lambda u: u.endswith("/control"), lambda route: action(route) if route.request.method == "POST" else route.continue_())
                await page.evaluate("act({action:'pause'},false,{label:'暂停'})")
                said = await page.inner_text("#toast")
                assert "链接已失效" not in said and not await page.evaluate("gone"), said
                posted["answer"] = (503, "application/json", json.dumps({"ok": False, "message": "机器人 4 秒前刚重启，正在读记录：这次操作没有执行"}, ensure_ascii=False))
                await page.evaluate("act({action:'resume'},false,{label:'恢复'})")
                assert "这次操作没有执行" in await page.inner_text("#toast") and not await page.evaluate("gone")
                # one connection too many: turned away at the door — said so, never as the bot's reply to it, and never sent again by itself
                posted["answer"] = (503, "application/json; charset=utf-8", json.dumps(TOO_MANY, ensure_ascii=False))
                for act, urgent, label in (("stop", "true", "⛔ 紧急停止"), ("cancel", "false", "撤单")):
                    before = len(sent)
                    assert await page.evaluate(f"act({{action:'{act}'}},{urgent},{{label:'{label}'}})") is False
                    assert await page.inner_text("#toast") == f"{TOO_MANY['message']}：“{label}”没有执行，请马上再点一次" + "\n×", await page.inner_text("#toast")
                    assert len(sent) == before + 1 and "bad" in await page.evaluate("document.getElementById('toast').className"), sent[before:]
                posted["answer"] = (404, "text/plain; charset=utf-8", "not found")
                await page.evaluate("act({action:'pause'},false,{label:'暂停'})")
                assert await page.evaluate("gone"), "the bot's own 404: the link is dead"
                await page.reload()
                await holds(page, "!!okAt")
            # the bot's own 404: a dead link, as ever
            plan["answer"] = (404, "text/plain; charset=utf-8", "not found")
            said = await page.evaluate(read)
            assert await page.evaluate(dead) and "失效" in said, (name, said)
            assert not errors, (name, errors)
            await page.close()
        # the owner's morning: the review left open over a deploy — the proxy's 502s, the bot's own word, its data — by itself, nothing pressed
        page = await browser.new_page(viewport={"width": 390, "height": 900})
        asked, plan = [], {"answer": None}

        async def over(route) -> None:
            asked.append(plan["answer"] and plan["answer"][0])
            if plan["answer"] is None:
                return await route.continue_()
            status, ctype, body = plan["answer"]
            await route.fulfill(status=status, content_type=ctype, body=body)
        await page.route(lambda u: "/journal.json" in u, over)
        await page.add_init_script(f"sessionStorage.setItem('ctlkey',{json.dumps(KEY)})")
        await page.clock.install()
        await page.goto(base + "/journal")
        await holds(page, "!!okAt&&!load.busy")
        meta = lambda: page.inner_text("#meta")

        async def after(ms: int, more: int) -> None:
            """``ms`` on: that many reads more, the last one answered."""
            had = len(asked)
            await page.clock.run_for(ms)
            await until(lambda: len(asked) >= had + more)
            await holds(page, "!load.busy")
            assert len(asked) == had + more, (ms, asked[had:])
        # (the first tries as soon as after any failure: a phone just unlocked loses its first request, the bot well)
        plan["answer"] = PROXY["502"]
        await page.evaluate("load()")
        for wait, says in ((1_500, "；2 秒后"), (5_000, "；5 秒后"), (10_000, "；10 秒后"), (10_000, "；10 秒后"), (10_000, "；10 秒后")):
            assert "机器人没有应答（HTTP 502）" in await meta() and says + "自动重试" in await meta(), (wait, await meta())
            await after(wait - 400, 0)
            await after(800, 1)
        plan["answer"] = (503, "application/json", json.dumps(STARTING, ensure_ascii=False))
        await after(10_500, 1)
        assert "⏳ " + STARTING["message"] in await meta() and "3 秒后自动重试" in await meta(), await meta()
        plan["answer"] = None
        await after(3_500, 1)
        assert "机器人" not in await meta() and "失败" not in await meta() and "⏳" not in await meta(), await meta()
        # a read that gets no answer at all for twenty seconds: said as before, not as a bot that is not there
        hang = asyncio.Event()
        await page.route(lambda u: "/journal.json" in u, lambda route: hang.wait())
        await page.evaluate("void load()")
        await page.clock.run_for(20_500)
        await holds(page, "!load.busy")
        assert "20 秒没有回应" in await meta() and "连不上" not in await meta(), await meta()
        hang.set()
        await page.close()
        await browser.close()
    await web.stop()
    print("pages ok (browser)")


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in (PortTests, StartTests, WordsTests)))
    if not result.wasSuccessful():
        raise SystemExit(1)
    asyncio.run(the_pages())
    print("START_PAGE_OK")
