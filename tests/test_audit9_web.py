"""1.155.27 — the seventh outside audit (12-16): the web server's part.

- The review's warm-ups take turns (WebServer.warm_gate; 1.155.58: the list one turn, the bodies of a span another): the page's first read asks for its list, 按市场, 价格档位 and 模型 EV at once,
  and each body's warm-up made its own copy of every record's figures — four at once were 460 MB more where measured. One job alive at a
  time now, each one's slices together, every body kept after; a body made meanwhile (its turn come, not due) is not made again.
- live.json's streams compare the cards' figures as a card shows them (WebServer.live_shown, LIVE_SHOWN): the time left moves every
  probability a little each second of a session, far below what is shown — the whole body went to every open page each second for it.
  The body sent is the exact one, clock and all.
- The control page reads the pre-open mode's state in a few cheap words (Controller.health) — whether it runs, what holds it, its last
  error, the reconciliation's line and its mismatches — not status() (every record read, 0.1–0.25 s on the event loop every 15 s).

Offline.

Run: python tests/test_audit9_web.py
"""
import asyncio
import contextlib
import copy
import json
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402
import test_audit6_pages as A6  # noqa: E402  (its fakes and clock: nothing runs on import)


class Job:
    """A warm-up's work (ReviewWarm's shape): three slices, then made; how many are alive at once, and the slices' order."""
    alive = peak = made = 0

    def __init__(self, log: list, name: str) -> None:
        Job.alive += 1
        Job.made += 1
        Job.peak = max(Job.peak, Job.alive)
        self.log, self.name, self.n, self.closed, self.longest, self.spent = log, name, 0, False, 0.001, 0.003

    def step(self, seconds: float) -> bool:
        self.n += 1
        self.log.append(self.name)
        return self.n >= 3

    def fits(self, last: bool = False) -> bool:
        return True

    def drop(self, some: bool = False) -> bool:
        return False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            Job.alive -= 1


def server(bot) -> m.WebServer:
    web = object.__new__(m.WebServer)
    web.bot, web.cache, web.built, web.warms, web.warming, web.zips = bot, {}, {}, [0, 0, 0.0, 0.0], {}, {}
    web.busy_seen = lambda: False
    return web


async def the_gate() -> None:
    log: list = []

    class Bot:
        def review_warm(self, parts):
            return Job(log, parts[0][0])

        def log_limited(self, key, text):
            log.append(("log", text))

    web, made = server(Bot()), []

    def cached(name, build, ready=None):
        assert ready is not None and Job.alive <= 2, (name, Job.alive)  # (the list's own job and one span's at the most)
        web.cache[name] = (time.monotonic() + 60, build())
        web.built[name] = time.monotonic()
        made.append(name)
        return web.cache[name][1]
    web.cached = cached
    names = ["journal.json", "journal.json?cards&range=today", "journal.json?levels&range=today", "journal.json?ev&range=today"]
    await asyncio.gather(*(web.warm(n, [(k,)], lambda n=n: n.encode()) for n, k in zip(names, "abcd")))
    assert Job.peak == 2 and Job.alive == 0 and Job.made == 4, (Job.peak, Job.alive, Job.made)
    assert [x for x in log if x != "a"] == list("bbbcccddd"), log  # (each span's slices together: in turn, not interleaved)
    assert log[:4] in (list("abab"), list("baba")), log  # (1.155.58: the list beside the first of them — a day tapped does not wait for it)
    assert sorted(made[:2]) == sorted(names[:2]) and made[2:] == names[2:] and web.warms[0] == 4 and web.warms[1] == 0, (made, web.warms)
    assert all(web.cache[n][1] == n.encode() for n in names)
    # its turn come, a body made meanwhile is not made again (warm_turn: due)
    await web.warm(names[0], [("e",)], lambda: b"again")
    assert Job.made == 4 and web.cache[names[0]][1] == names[0].encode(), Job.made
    # two gates for the server, each made once: the list's (whole, all, full) and the spans'
    assert web.warm_gate(names[0]) is web.warm_gate("journal.json?all") is web.warm_gate("journal.json?full")
    assert web.warm_gate(names[1]) is web.warm_gate(names[2]) is web.warm_gate("journal.json?weekend&span=4w") is not web.warm_gate(names[0])
    print("gate ok")


def the_shown() -> None:
    p = {"server_ms": 1, "generated_at": "x", "items": [
        {"name": "上证指数", "symbol": "", "market_id": "101", "up": 0.512341, "flat": 0.0, "down": 0.487659, "z": 0.1231, "remaining": 0.51234,
         "fair_up": 0.512341, "fair_down": 0.487659, "sigma": 0.0123412, "widen": 1.0, "move": 0.1234, "quote_ms": 5, "effective": "3,830.10"},
        {"name": "KOSPI", "symbol": "", "missing": "休市"}]}
    q = copy.deepcopy(p)
    q["server_ms"], q["generated_at"] = 2, "y"
    q["items"][0].update(up=0.512344, down=0.487656, z=0.1234, remaining=0.51236, fair_up=0.5123449, fair_down=0.4876551, sigma=0.01234121, move=0.1236)
    S = m.WebServer.live_shown
    assert S(p) == S(q), (S(p), S(q))  # (drift far below what a card shows; the clock aside)
    assert "server_ms" not in S(p) and "generated_at" not in S(p) and S(p)["items"][1] == p["items"][1]
    for k, v in (("up", 0.51245), ("z", 0.1246), ("remaining", 0.5136), ("fair_up", 0.51245), ("move", 0.1351), ("quote_ms", 6), ("effective", "3,830.11")):
        r = copy.deepcopy(q)
        r["items"][0][k] = v
        assert S(r) != S(p), k  # (a change a card shows: sent)
    assert m.WebServer.LIVE_SHOWN == {"up": 4, "flat": 4, "down": 4, "fair_up": 4, "fair_down": 4, "sigma": 4, "remaining": 3, "z": 3, "widen": 2, "move": 2}

    # live_body: the body sent exact, clock and all; what the streams compare, the shown figures — the same for the drift above
    class Bot:
        payload = p

        def live_payload(self):
            return self.payload
    bot = Bot()
    web = server(bot)
    web.live_sig = (b"", b"")
    web.cached = lambda name, build, ready=None: build()
    body1, sig1 = web.live_body()
    bot.payload = q
    body2, sig2 = web.live_body()
    assert body1 != body2 and sig1 == sig2, (sig1, sig2)
    assert json.loads(body2)["items"][0]["up"] == 0.512344 and json.loads(body2)["server_ms"] == 2  # (exact as it was)
    r = copy.deepcopy(q)
    r["items"][0]["up"] = 0.5126
    bot.payload = r
    assert web.live_body()[1] != sig1
    print("shown ok")


async def the_health() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        env = {"TELEGRAM_BOT_TOKEN": "1:x", "WEB_CONTROL_KEY": A6.KEY, "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k",
               "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREOPEN_15M": "on", "PREOPEN_DB": str(pathlib.Path(tmp, "preopen.db")),
               "PREOPEN_MARKETS": "btc,eth"}
        bot = L.LiveBot(m.Config.from_env(env), m.Store(":memory:"), A6.Clock(int(time.time() * 1000)), None)
        bot.live.api, bot.live.chain = A6.FakeApi(), A6.FakeChain()
        with contextlib.suppress(Exception):
            await bot.live_prepare()
        ctl = P.Controller(bot)
        bot.preopen = ctl
        try:
            h = ctl.health()
            assert set(h) <= {"alive", "winding", "hold", "error", "reconcile"} and isinstance(h["alive"], bool), h
            assert isinstance(h["reconcile"]["found"], int) and isinstance(h["reconcile"]["line"], str), h
            ctl.error, ctl.winding = "测试：读不到盘口" * 40, "开关关了，正在撤单"
            ctl.recon.found.append({"at": int(time.time() * 1000), "market": "m1"})
            h = ctl.health()
            assert h["error"] == ("测试：读不到盘口" * 40)[:300] and h["winding"] == "开关关了，正在撤单" and h["reconcile"]["found"] == 1, h
            json.dumps(h)
            # the page's block: the health, never status() — every record read
            ctl.status = lambda *a, **k: (_ for _ in ()).throw(AssertionError("status() read for the control page"))
            bot.__dict__.pop("preopen_page_held", None)
            block = bot.preopen_page()
            assert block["health"] == ctl.health() and "status" not in block, block
            assert bot.control_payload()["preopen"]["health"]["reconcile"]["found"] == 1
        finally:
            ctl.ledger.close()
            bot.store.close()
    print("health ok")


def main() -> None:
    asyncio.run(the_gate())
    the_shown()
    asyncio.run(the_health())
    print("AUDIT9_WEB_OK")


if __name__ == "__main__":
    main()
