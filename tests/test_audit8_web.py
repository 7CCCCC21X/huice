"""1.155.18 — the sixth outside audit (12-09), the web server, Telegram and the pages (main.py):
P1-05 summary.csv / journal.csv kept once per CACHE_SECONDS a filter (never served stale), a ready tally answer kept, the tally's
pre-open fill rows over the records with a fill alone, and the heavy builds waiting for the pre-open mode's cancels too.
Offline: a Bot over an in-memory store, its web server's route() called directly.

Run: python tests/test_audit8_web.py
"""
import json
import pathlib
import sys
import time
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P

TOKEN = "t" * 20
KEY = "k" * 16
NOW = int(time.time() * 1000)


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def make_bot():
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}
    bot = m.Bot(m.Config.from_env(env), m.Store(":memory:"), FM(NOW), None)
    bot.sim_has_real = lambda: False
    state = {"clear": True, "quiet": 0.0, "soon": False}
    bot.rules_clear = lambda seconds: state["clear"]
    bot.rules_quiet = lambda: state["quiet"]
    bot.preopen = types.SimpleNamespace(cancel_soon=lambda within: state["soon"])
    built: list = []
    bot.journal_csv = lambda flt=None: built.append(("csv", tuple(sorted((flt or {}).items())))) or "id\n"
    bot.journal_summary_csv = lambda flt=None: built.append(("scsv", tuple(sorted((flt or {}).items())))) or "t\n"
    return bot, state, built


class Exports(unittest.TestCase):
    def setUp(self):
        self.bot, self.state, self.built = make_bot()
        self.web = m.WebServer(self.bot, 0, TOKEN)
        self.get = lambda name, query="": self.web.route("GET", f"/p/{TOKEN}/{name}", query)

    def test_the_csv_exports_are_kept_a_while(self):
        for name, made in (("summary.csv", "scsv"), ("journal.csv", "csv")):
            self.built.clear()
            first = self.get(name)
            self.assertEqual(first[0], 200)
            self.assertEqual(self.get(name)[2], first[2])
            self.assertEqual(self.built, [(made, ())], "built once, served from the cache the second time")
            self.get(name, "way=taker")
            self.assertEqual(len(self.built), 2, "another filter: a body of its own")
            # past its time: built again
            key = name
            self.web.cache[key] = (0.0, self.web.cache[key][1])
            self.get(name)
            self.assertEqual(len(self.built), 3)

    def test_an_export_is_never_served_stale(self):
        self.get("summary.csv")
        self.state["clear"] = False  # the rule taker goes first
        self.assertEqual(self.get("summary.csv")[0], 200, "within its time: served")
        self.web.cache["summary.csv"] = (0.0, self.web.cache["summary.csv"][1])
        status, _, body = self.get("summary.csv")
        self.assertEqual(status, 503, "past it, in the priority: come back — not the old file")
        self.assertTrue(json.loads(body)["busy"])

    def test_the_tally_is_kept_when_ready(self):
        answers = [{"ready": False, "message": "正在读币安 1 分钟 K 线"}, {"ready": True, "windows": []}, {"ready": True, "windows": [1]}]
        calls = []
        self.bot.tally_payload = lambda *a: calls.append(a) or answers[len(calls) - 1]
        first = json.loads(self.get("journal.json", "tally=BTC15")[2])
        self.assertFalse(first["ready"])
        second = json.loads(self.get("journal.json", "tally=BTC15")[2])
        self.assertTrue(second["ready"], "not ready: not kept, asked again")
        third = json.loads(self.get("journal.json", "tally=BTC15")[2])
        self.assertEqual((third, len(calls)), (second, 2), "ready: kept")
        self.get("journal.json", "tally=BTC15&range=7d")
        self.assertEqual(len(calls), 3, "another range: its own")

    def test_the_pre_open_cancels_go_first(self):
        self.state["soon"] = True
        status, _, body = self.get("summary.csv")
        told = json.loads(body)
        self.assertEqual((status, told["busy"]), (503, True))
        self.assertIn("开盘前预挂马上到撤单时间", told["message"])
        self.assertEqual(self.built, [])
        self.assertTrue(self.web.busy())
        token = m.WEB_FORCE.set(True)
        try:
            self.assertTrue(self.web.busy(), "forced: not in those seconds either")
            self.assertEqual(self.web.busy_text(), m.WebServer.PREOPEN_BUSY_TEXT)
        finally:
            m.WEB_FORCE.reset(token)
        self.state["soon"] = False
        self.assertEqual(self.get("summary.csv")[0], 200)
        # the rule taker's priority keeps its own words
        self.state["clear"], self.state["soon"] = False, True
        self.assertEqual(self.web.busy_text(), m.WebServer.BUSY_TEXT)


class TallyFills(unittest.TestCase):
    def test_a_record_without_a_fill_is_passed_by(self):
        bot, _, _ = make_bot()
        made = []
        real = P.quote_of

        def counted(pair):
            made.append(pair["slug"])
            return real(pair)
        filled = {"slug": "a", "key": "BTC15", "start_ms": 0, "orders": {"up": {"state": "final", "filled": 10.0}, "down": {"state": "final", "filled": 0.0}}}
        empty = {"slug": "b", "key": "BTC15", "start_ms": 0, "orders": {"up": {"state": "final", "filled": 0.0}, "down": {"state": "final", "filled": 0.0}}}
        card = types.SimpleNamespace(start_of=lambda window: 0)
        P.quote_of = counted
        try:
            rows = bot.tally_fill_rows(card, {0}, [empty, filled, empty])
        finally:
            P.quote_of = real
        self.assertEqual(made, ["a"], "the quote made for the record with a fill alone")
        self.assertEqual(len(rows), 1)


class CancelSoon(unittest.TestCase):
    def test_the_controllers_answer(self):
        now = 1_800_000_000_000
        pending = []
        ctl = types.SimpleNamespace(now=lambda: now, ledger=types.SimpleNamespace(pending=lambda: pending))
        ctl.in_sprint = lambda pair: P.Controller.in_sprint(ctl, pair)
        soon = lambda within: P.Controller.cancel_soon(ctl, within)
        self.assertFalse(soon(15_000))
        far = {"phase": "active", "cancel_ms": now + 60_000, "expires": (now + 120_000) // 1000, "orders": {"up": {"state": "open"}}}
        pending.append(far)
        self.assertFalse(soon(15_000))
        self.assertTrue(soon(61_000))
        near = {"phase": "active", "cancel_ms": now + 10_000, "expires": (now + 60_000) // 1000, "orders": {"up": {"state": "open"}}}
        pending.append(near)
        self.assertTrue(soon(15_000))
        pending.remove(near)
        last = {"phase": "closing", "cancel_ms": now - 1_000, "expires": (now + 30_000) // 1000, "orders": {"up": {"state": "open"}}}
        pending.append(last)
        self.assertTrue(soon(15_000), "in its last stretch with an order out")
        last["orders"]["up"]["state"] = "removed"
        self.assertFalse(soon(15_000))
        near["accounted"] = True
        pending.append(near)
        self.assertFalse(soon(15_000), "an accounted record: nothing out")


class KeptKeys(unittest.IsolatedAsyncioTestCase):
    """P2-15: a WebSocket redirect to another host is not followed (the key the connection carries stays with the address it was
    meant for); the console's lock for all lets by a request carrying this server's trust mark, which a right key's answer gives."""

    async def test_a_redirect_elsewhere_is_not_followed(self):
        import asyncio
        got = []

        async def thief(reader, writer):
            got.append(await reader.readuntil(b"\r\n\r\n"))
            writer.close()
        other = await asyncio.start_server(thief, "127.0.0.1", 0)
        port2 = other.sockets[0].getsockname()[1]

        async def redirector(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(f"HTTP/1.1 302 Found\r\nLocation: ws://127.0.0.1:{port2}/steal\r\nContent-Length: 0\r\n\r\n".encode())
            await writer.drain()
            writer.close()
        first = await asyncio.start_server(redirector, "127.0.0.1", 0)
        port1 = first.sockets[0].getsockname()[1]
        # the library's own connect, for this test alone (offline.py puts a stand-in that connects nowhere in its place)
        import importlib.util
        import websockets.asyncio.client as client
        spec = importlib.util.find_spec("websockets.asyncio.client")
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        stand_in, client.connect = client.connect, fresh.connect
        try:
            with self.assertRaises(m.RemoteError) as caught:
                await m.ws_connect(f"ws://127.0.0.1:{port1}/ws", {"x-api-key": "SECRET-KEY"})
            self.assertIn("不跟随", str(caught.exception))
            await asyncio.sleep(0.05)
            self.assertEqual(got, [], "nothing reached the address the redirect pointed to — the key least of all")
        finally:
            client.connect = stand_in
            for server in (first, other):
                server.close()
                await server.wait_closed()

    def web(self):
        bot, _, _ = make_bot()
        bot.config = m.dataclasses.replace(bot.config, web_control_key=KEY)
        return m.WebServer(bot, 0, TOKEN)

    def test_the_trust_mark_passes_the_lock_for_all(self):
        web = self.web()
        now = time.monotonic()
        for i in range(web.CONTROL_GLOBAL_TRIES):  # fifty wrong keys from ten addresses: the lock for all
            web.control_key_failed(f"198.51.100.{i % 10}", now)
        self.assertGreater(web.control_global_lock_until, now)
        head = lambda mark="": f"Host: x\r\nX-Control-Key: {KEY}\r\n" + (f"X-Control-Trust: {mark}\r\n" if mark else "")
        owner = "203.0.113.9"  # the owner, on a network not seen before (or after a restart): the right key all the same
        self.assertEqual(web.key_check(head(), owner)[0], 429)
        mark = web.control_trust_mark()
        self.assertEqual(len(mark), 64)
        self.assertEqual(web.key_check(head("0" * 64), owner)[0], 429, "a mark not the server's: the lock")
        self.assertIsNone(web.key_check(head(mark), owner), "the server's own mark: let by, the key checked as ever")
        wrong = f"Host: x\r\nX-Control-Key: {'x' * 16}\r\nX-Control-Trust: {mark}\r\n"
        self.assertEqual(web.key_check(wrong, "203.0.113.10")[0], 403, "the mark is no key")
        # bound to the key: a new WEB_CONTROL_KEY makes the old mark worthless; the secret kept in the store (a restart keeps it)
        self.assertEqual(web.control_trust_mark(), mark)
        web.bot.config = m.dataclasses.replace(web.bot.config, web_control_key=KEY + "-new")
        self.assertNotEqual(web.control_trust_mark(), mark)

    async def test_a_right_keys_answer_gives_the_mark(self):
        import asyncio
        web = self.web()
        web.bot.control_payload = lambda: {"ok": True}

        async def ask(key: str) -> bytes:
            reader = asyncio.StreamReader()
            reader.feed_data(f"GET /p/{TOKEN}/control.json HTTP/1.1\r\nHost: x\r\nX-Control-Key: {key}\r\n\r\n".encode())
            reader.feed_eof()
            out = bytearray()
            writer = types.SimpleNamespace(write=out.extend, drain=lambda: asyncio.sleep(0), close=lambda: None,
                                           wait_closed=lambda: asyncio.sleep(0), get_extra_info=lambda name: ("127.0.0.1", 1))
            await web.handle(reader, writer)
            return bytes(out)
        right = await ask(KEY)
        self.assertIn(f"X-Control-Trust: {web.control_trust_mark()}\r\n".encode(), right)
        self.assertNotIn(b"X-Control-Trust", await ask("x" * 16), "a wrong key's answer: none")
        # the pages keep it and send it with the key (each page's fetches with the key, the console's POST too)
        for page in (m.WEB_PAGE, m.JOURNAL_PAGE, m.CONTROL_PAGE):
            self.assertRegex(page, r'function keyHeads\(k\)\{[^\n]*return k\?\{"X-Control-Key":k,[^\n]*\.\.\.trustHead\(\)\}:\{\}\}')  # (1.155.58: a header more, tests/test_device.py)
            self.assertNotIn('"X-Control-Key":k}:{}', page)
            self.assertNotIn('"X-Control-Key":key}:{}', page)
        self.assertEqual(m.CONTROL_PAGE.count(";keepTrust(r);"), 2)  # (1.155.48: the read's fetch has its words for no network before it)


if __name__ == "__main__":
    suite = unittest.TestSuite()
    for case in (Exports, TallyFills, CancelSoon, KeptKeys):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful(): raise SystemExit(1)
    print("AUDIT8_WEB_OK")
