"""1.155.47 — the read-only audit's P2-005: a sign-in that cannot be renewed yet goes on being used until it runs out.

Predict's token lasts a day; every client of the bot's keeps one. In the last five minutes of a token each request stood behind a
sign-in of its own and failed with it, the token in hand still good; the pre-open mode's clients — the one a window's cancel goes
out on at its cancel time among them — asked for their next one only then, inside the request; the bot's own client asked a
quarter of an hour ahead, but the step stood still for the answer; and with no token at all every request made its own try, one
after the other, each as long as Predict left it hanging.

Here: a token is used until it runs out, its successor asked for beside the requests, once a minute; the pre-open mode's clients
are kept signed in a quarter of an hour ahead, each for itself; after a sign-in that failed, what can wait is not sent to ask for
another for a few seconds, an order or a cancel is; /live says when the renewal fails. Entirely offline.

1.155.57 (the outside audit of 12-30, P2-08): beside a renewal that hangs another is asked for four seconds after there is no token left — run out,
or refused, while it hung — and not only beside one begun without a token; the first answered serves, one no more than slow among them.

Run: python tests/test_sign_in_kept.py
"""
import asyncio
import base64
import json
import pathlib
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401
import live as L
import main as m
import preopen as p
import test_preopen as TP  # (its controller and stand-ins: a suite of its own, run only as __main__)

WALLET = types.SimpleNamespace(maker="0x" + "1" * 40, predict_account="", sign_text=lambda message: "0xsig")
DOWN = "HTTP 503: sign-in down"


def token(name: str, exp: float) -> str:
    """A token as Predict's: its end in the payload."""
    part = base64.urlsafe_b64encode(json.dumps({"exp": int(exp), "n": name}).encode()).decode().rstrip("=")
    return f"h.{part}.s"


class Predict:
    """Predict as the clients' send() meets it. ``signing``: "ok", "down" (503), "hangs" (until ``let``), "empty" (no token)."""

    def __init__(self, clock):
        self.clock, self.signing, self.let = clock, "ok", asyncio.Event()
        self.sent: list[tuple[str, str, str]] = []  # (key, path, token) of every request but a sign-in's
        self.asked: list[str] = []                  # the key of every sign-in begun, in order
        self.made = 0
        self.dead: set[str] = set()                 # the tokens Predict takes no more (401)

    async def send(self, api, method, path, payload, timeout):
        key = api.headers().get("x-api-key", "")
        if path == "/auth/message":
            self.asked.append(key)
            await asyncio.sleep(0)
            if self.signing == "hangs":
                await self.let.wait()
            if self.signing == "down":
                raise m.RemoteError(DOWN)
            return b'{"data": {"message": "Sign in to Predict"}}'
        if path == "/auth":
            self.made += 1
            made = token(f"{key}{self.made}", self.clock.wall() + 86_400)
            return json.dumps({"data": {} if self.signing == "empty" else {"token": made}}).encode()
        self.sent.append((key, path, api.headers().get("Authorization", "").removeprefix("Bearer ")))
        await asyncio.sleep(0)
        if self.sent[-1][2] in self.dead:
            raise m.RemoteError("HTTP 401: Unauthorized")
        if path == "/orders/remove":
            return b'{"success": true, "removed": ["1"], "noop": []}'
        return b'{"success": true, "data": []}'


class Clock:
    """The clocks the clients read (time.time, time.monotonic of live and of preopen), moved by the test."""

    def __init__(self):
        self.ahead = 0.0
        self.parts = [(module, module.time) for module in (L, p)]
        for module, real in self.parts:
            module.time = types.SimpleNamespace(**{name: getattr(real, name) for name in dir(real) if not name.startswith("__")})
            module.time.time, module.time.monotonic = self.wall, self.monotonic

    def wall(self) -> float:
        return time.time() + self.ahead

    def monotonic(self) -> float:
        return time.monotonic() + self.ahead

    def restore(self) -> None:
        for module, real in self.parts:
            module.time = real


class SignInKept(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = Clock()
        self.addCleanup(self.clock.restore)
        self.predict = predict = Predict(self.clock)

        async def send(api, method, path, payload, timeout):
            return await predict.send(api, method, path, payload, timeout)
        self.addCleanup(setattr, L.PredictApi, "send", L.PredictApi.send)
        L.PredictApi.send = send

    async def asyncTearDown(self):
        self.predict.let.set()
        for task in list(L.PredictApi.RENEWALS):
            task.cancel()
        await asyncio.gather(*L.PredictApi.RENEWALS, return_exceptions=True)

    def client(self, left: float | None = None, key: str = "k") -> L.PredictApi:
        """A client with a token that has ``left`` seconds to go (None: no token)."""
        api = L.PredictApi("https://api.predict.fun/v1", key, WALLET)
        m.predict_pacer(key).tokens = 1e6  # (the key's own pace is not what is looked at here)
        if left is not None:
            self.give(api, left)
        return api

    def give(self, api, left: float) -> str:
        exp = self.clock.wall() + left
        api.jwt, api.jwt_exp, api.jwt_at = token("old", exp), int(exp) + 1, exp - 86_400
        return api.jwt

    async def reads(self, api, n: int = 1, **kwargs) -> list:
        """What ``n`` signed reads side by side came back with: "ok" or the error's words."""
        got = await asyncio.gather(*(api.authed("GET", "/orders?status=OPEN", **kwargs) for _ in range(n)), return_exceptions=True)
        return [str(r) if isinstance(r, BaseException) else "ok" for r in got]

    async def cancel(self, api) -> str:
        try:
            await api.authed("POST", "/orders/remove", {"data": {"ids": ["1"]}}, priority=True)
            return "ok"
        except m.RemoteError as error:
            return str(error)

    async def settled(self, api) -> None:
        """The renewal beside the requests over."""
        if api.renewing is not None:
            await asyncio.wait({api.renewing}, timeout=5)

    # --- a token about to run out ------------------------------------------------------------------------------------------------
    async def test_the_old_token_is_used_until_it_runs_out(self):
        """Predict's sign-in down through a token's last five minutes: every request goes out with the token in hand, none fails."""
        api = self.client(left=290)
        old, self.predict.signing = api.jwt, "down"
        for minute in range(4):
            self.assertEqual(await self.reads(api, 5) + [await self.cancel(api)], ["ok"] * 6, minute)
            await self.settled(api)
            self.assertEqual(await self.reads(api, 5) + [await self.cancel(api)], ["ok"] * 6, minute)
            self.assertEqual(len(self.predict.asked), minute + 1, "asked for once a minute, whatever goes out meanwhile")
            self.clock.ahead += 61
        self.assertEqual({used for _, _, used in self.predict.sent}, {old})
        self.assertEqual(api.auth_error, DOWN)
        # ...and is not used any more once it has run out: the sign-in is what a request needs then, and says why it fails
        self.clock.ahead += 60
        self.assertFalse(api.usable())
        sent = len(self.predict.sent)
        self.assertEqual([await self.cancel(api), len(self.predict.sent) - sent], [DOWN, 0])
        self.predict.signing = "ok"
        self.assertEqual(await self.cancel(api), "ok")
        self.assertNotEqual(self.predict.sent[-1][2], old)
        self.assertEqual((api.auth_error, api.auth_fails), ("", 0))

    async def test_no_request_waits_for_the_renewal(self):
        api = self.client(left=200)
        old, self.predict.signing = api.jwt, "hangs"
        got = await asyncio.wait_for(asyncio.gather(self.cancel(api), self.reads(api, 3)), 2)
        self.assertEqual(got, ["ok", ["ok"] * 3])
        self.assertFalse(api.renewing.done())
        self.assertEqual({used for _, _, used in self.predict.sent}, {old})
        # answered: the next request goes out with the new token
        self.predict.signing = "ok"
        self.predict.let.set()
        await self.settled(api)
        self.assertEqual(await self.reads(api), ["ok"])
        self.assertTrue(api.fresh() and api.jwt != old and self.predict.sent[-1][2] == api.jwt)
        self.assertEqual(len(self.predict.asked), 1)
        self.assertEqual(L.PredictApi.RENEWALS, set())

    async def test_one_renewal_at_a_time(self):
        """However long Predict leaves it hanging, and whoever else has the client signed in ahead meanwhile."""
        api = self.client(left=290)
        self.predict.signing = "hangs"
        await self.reads(api)
        renewing = api.renewing
        for _ in range(3):
            self.clock.ahead += 61
            await self.reads(api, 2)
            self.assertIs(api.renewing, renewing)
        self.assertEqual(L.PredictApi.RENEWALS, {renewing})
        keepers = [asyncio.create_task(api.sign_ahead(900)) for _ in range(2)]
        await asyncio.sleep(0.01)
        self.predict.signing = "ok"
        self.predict.let.set()
        await asyncio.wait_for(asyncio.gather(renewing, *keepers), 5)
        self.assertEqual((len(self.predict.asked), api.lasts(80_000)), (1, True), "one sign-in serves all three")
        # nothing to renew with no token at all: the request that needs one signs in
        api = self.client()
        api.renew_beside(900)
        self.assertIsNone(api.renewing)

    async def test_a_renewal_that_fails_ends_quietly(self):
        api = self.client(left=290)
        for signing in ("down", "empty"):
            self.predict.signing = signing
            with self.assertLogs(m.LOG, "WARNING") as logs:
                await self.reads(api)
                await self.settled(api)
            self.assertIsNone(api.renewing.exception())
            self.assertIn("Predict 登录续期没成功（旧登录用到 ", logs.records[0].getMessage())
            self.clock.ahead += 61

    async def test_a_token_with_time_to_go_is_left_alone(self):
        for left, asked in ((301, 0), (299, 1), (6, 1)):
            api = self.client(left=left)
            self.predict.asked.clear()
            self.assertEqual((await self.reads(api), api.usable()), (["ok"], True))
            await asyncio.sleep(0)
            await self.settled(api)
            self.assertEqual(len(self.predict.asked), asked, left)
        # (one that does not say when it ends is used until Predict refuses it)
        api = self.client()
        api.jwt = "opaque"
        self.predict.asked.clear()
        self.assertEqual((await self.reads(api), api.fresh(), api.renewing, self.predict.asked), (["ok"], True, None, []))

    async def test_in_its_last_seconds_the_request_signs_in_first(self):
        api = self.client(left=4)
        old = api.jwt
        self.assertEqual((api.usable(), await self.cancel(api)), (False, "ok"))
        self.assertNotEqual(self.predict.sent[-1][2], old)
        self.assertEqual(len(self.predict.asked), 1)

    async def test_a_token_predict_refuses_is_not_used_again(self):
        """A 401 on a token with hours to go: dropped, signed in anew, the request sent once more — as ever."""
        api = self.client(left=40_000)
        old, plain = api.jwt, self.predict.send

        async def refusing(client, method, path, payload, timeout):
            if client.jwt == old and not path.startswith("/auth"):
                raise m.RemoteError("HTTP 401: revoked")
            return await plain(client, method, path, payload, timeout)
        self.predict.send = refusing
        self.assertEqual(await self.reads(api, 4), ["ok"] * 4)
        self.assertEqual((len(self.predict.asked), old in {used for _, _, used in self.predict.sent}), (1, False))
        # ...and none to be had: the request says why, the refused one stays dropped
        old, self.predict.signing = self.give(api, 40_000), "down"
        self.assertEqual((await self.cancel(api), api.jwt), (DOWN, ""))

    # --- no token to use, and none to be had -------------------------------------------------------------------------------------
    async def test_what_can_wait_does_not_ask_after_a_failure(self):
        api = self.client()
        self.predict.signing = "down"
        self.assertEqual(await self.reads(api, 20), [DOWN] * 20)
        self.assertEqual(len(self.predict.asked), 1, "one try, its words for all of them")
        self.assertEqual(L.http_status(m.RemoteError(api.auth_error)), 503, "the status still in them")
        # a cancel asks for itself meanwhile, each of them (the next try may be the one that goes through)
        self.assertEqual([await self.cancel(api), await self.cancel(api)], [DOWN] * 2)
        self.assertEqual(len(self.predict.asked), 3)
        # so does a read an order waits on
        urgent = L.READ_URGENT.set(True)
        try:
            self.assertEqual((await self.reads(api), len(self.predict.asked)), ([DOWN], 4))
        finally:
            L.READ_URGENT.reset(urgent)
        # back up: the first cancel's sign-in serves everything
        self.predict.signing = "ok"
        self.assertEqual(await self.reads(api), [DOWN], "held yet")
        self.assertEqual((await self.cancel(api), await self.reads(api, 3), len(self.predict.asked)), ("ok", ["ok"] * 3, 5))

    async def test_the_wait_doubles_up_to_half_a_minute(self):
        api = self.client()
        self.predict.signing, waits = "down", []
        for _ in range(7):
            self.assertEqual(await self.reads(api), [DOWN])
            asked, began = len(self.predict.asked), self.clock.ahead
            while len(self.predict.asked) == asked:  # (a read every half second until one asks again)
                self.clock.ahead += 0.5
                self.assertEqual(await self.reads(api), [DOWN])
            waits.append(round(self.clock.ahead - began))
        self.assertEqual(waits[:6], [2, 4, 8, 16, 30, 30])
        self.predict.signing = "ok"
        self.clock.ahead += 31
        self.assertEqual((await self.reads(api), api.auth_fails), (["ok"], 0))
        # (from the start again the next time)
        api.jwt, self.predict.signing = "", "empty"
        self.assertIn("登录未返回 token", (await self.reads(api))[0])
        self.clock.ahead += 2.1
        self.predict.signing = "ok"
        self.assertEqual(await self.reads(api), ["ok"])

    async def test_a_placement_made_hours_ahead_can_wait_too(self):
        """The pre-open mode's clients that place (patient) are held as the reads are, its cancels' client is not."""
        for patient, asked in ((True, 1), (False, 3)):
            api = self.client()
            api.patient, self.predict.signing = patient, "down"
            self.predict.asked.clear()
            got = await asyncio.gather(*(api.authed("POST", "/orders", {}, priority=True) for _ in range(3)), return_exceptions=True)
            self.assertEqual(([str(e) for e in got], len(self.predict.asked)), ([DOWN] * 3, asked))

    async def test_a_check_somebody_asked_for_asks(self):
        """LiveTrader.sign_in (the start, a retry, /live check) makes its own try, whatever failed a second ago."""
        bot = self.bot()
        self.predict.signing = "down"
        await self.reads(bot.live.api, 3)
        with self.assertRaises(m.RemoteError):
            await bot.live.sign_in()
        self.assertEqual(len(self.predict.asked), 2)
        self.assertIn(DOWN, bot.live.ready_error)
        self.predict.signing = "ok"
        await bot.live.sign_in()
        self.assertEqual((bot.live.ready_error, bot.live.api.usable()), ("", True))

    # --- the bot's own client ----------------------------------------------------------------------------------------------------
    def bot(self, **env) -> L.LiveBot:
        cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "LIVE": "on", "PREDICT_PRIVATE_KEY": "0x" + "a" * 64, "PREDICT_API_KEY": "main-key", **env})
        bot = L.LiveBot(cfg, m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: TP.NOW, config=None), None)
        m.predict_pacer("main-key").tokens = 1e6
        return bot

    async def test_the_step_does_not_wait_for_the_renewal(self):
        bot = self.bot()
        api, trader = bot.live.api, bot.live
        trader.ready_error, trader.account_checked = "", True
        self.predict.signing = "hangs"
        self.give(api, 901)
        await asyncio.wait_for(bot.live_sync(TP.NOW), 2)
        self.assertIsNone(api.renewing, "a quarter of an hour ahead, not before")
        self.give(api, 899)
        await asyncio.wait_for(bot.live_sync(TP.NOW), 2)  # (it stood for the sign-in: as long as Predict left it hanging)
        self.assertFalse(api.renewing.done())
        for _ in range(3):
            await asyncio.wait_for(bot.live_sync(TP.NOW), 2)
            await asyncio.sleep(0.01)
        self.assertEqual((len(self.predict.asked), api.renewing.done()), (1, False))
        # ended with the process's other loose tasks — before its pools go
        self.assertIn(api.renewing, bot.loose_tasks())
        for task in bot.loose_tasks():
            task.cancel()
        await asyncio.gather(*bot.loose_tasks(), return_exceptions=True)
        self.assertNotIn(api.renewing, bot.loose_tasks())

    async def test_the_status_says_the_renewal_fails(self):
        bot = self.bot()
        api, trader = bot.live.api, bot.live
        trader.ready_error, trader.account_checked = "", True
        self.give(api, 400)
        line = lambda: next(text for text in trader.summary_lines() if text.startswith("API："))
        row = lambda: next(r for r in trader.summary_info() if r["k"] == "API")
        self.assertEqual((line().count("续期"), row()["v"].count("续期"), row()["tone"]), (0, 0, "ok"))
        self.predict.signing = "down"
        bot.live_renew_auth()
        await self.settled(api)
        said = f"（续期没成功，先用这个旧登录，到期前每分钟再试：{DOWN}）"
        self.assertTrue(line().startswith("API：已登录（token 至 ") and said in line(), line())
        self.assertTrue(said in row()["v"] and row()["tone"] == "warn", row())
        self.assertTrue(trader.ready and trader.signed_in)
        self.clock.ahead += 400  # (run out: nothing "先用这个旧登录" about it any more)
        self.assertEqual((api.usable(), trader.auth_note(), line().count("续期")), (False, "", 0))
        self.give(api, 400)
        self.predict.signing = "ok"
        bot.live_renew_auth()
        await self.settled(api)
        self.assertEqual((api.lasts(80_000), line().count("续期"), row()["tone"]), (True, 0, "ok"))
        # (a stand-in without a word for it: none)
        trader.api = types.SimpleNamespace(jwt_exp=0)
        self.assertEqual(trader.auth_note(), "")

    async def test_a_read_that_may_go_to_the_lent_key_is_held_too(self):
        bot = self.bot(RULE_API_KEY="rule-key")
        api = bot.live.api
        relief, bot.live_relief.WAIT_S = bot.live_relief, 0.02
        bot.rules = types.SimpleNamespace(alive=True, api=types.SimpleNamespace(blocked_until=0.0), now=lambda: 0, busy_in=lambda now: None)
        pacing = mock.patch.object(m, "PREDICT_PACING", True)  # (off in the tests: a key would always have a token)
        pacing.start()
        self.addCleanup(pacing.stop)
        self.predict.signing = "down"
        for key, tokens in (("main-key", -5.0), ("rule-key", 1e6)):  # (no token on the bot's key: the reads may go out on the lent one)
            m.predict_pacer(key).tokens, m.predict_pacer(key).at = tokens, time.monotonic()
        lent = bot.live_relief.made()
        self.give(lent, 5_000)
        self.assertIs(bot.live_relief.lane(), lent)
        m.predict_pacer("main-key").tokens = 1e6
        await self.reads(api)
        m.predict_pacer("main-key").tokens = -5.0
        asked = len(self.predict.asked)
        self.assertEqual((asked, relief.home_token(), relief.lane()), (1, False, lent))
        for _ in range(3):
            with self.assertRaises(m.RemoteError) as caught:
                await L.relieved(api, "/orders?status=OPEN")
            self.assertEqual(str(caught.exception), DOWN)
        self.assertEqual(len(self.predict.asked), asked)
        # the lent key's own token about to run out: nothing goes there, its renewal is asked for and waited for in a task of its own —
        # and what became of it said (/diag)
        self.give(lent, 200)
        self.assertIsNone(relief.lane())
        await relief.warm_task
        self.assertEqual((self.predict.asked[asked:], relief.warm_error, lent.renewing, lent.usable()), (["rule-key"], DOWN, None, True))
        self.predict.signing, relief.warmed = "ok", -1e9
        self.assertIsNone(relief.lane())
        await relief.warm_task
        self.assertEqual((relief.warm_error, relief.lane(), lent.lasts(80_000)), ("", lent, True))

        # ...but not a read an order waits on: it asks for itself (its tokens at home, or on its way to the lent key)
        self.predict.signing = "down"
        api.auth_hold, asked = time.monotonic() + 60, len(self.predict.asked)
        with L.read_urgent(), self.assertRaises(m.RemoteError):
            await L.relieved(api, "/orders?status=OPEN")
        self.assertEqual((self.predict.asked[asked:], L.READ_URGENT.get()), (["main-key"], False))
        with self.assertRaises(m.RemoteError):
            await L.relieved(api, "/orders?status=OPEN")
        self.assertEqual(len(self.predict.asked), asked + 1)

    # --- whoever keeps a client's sign-in ----------------------------------------------------------------------------------------
    async def test_nobody_stands_behind_a_keepers_that_hangs(self):
        """No token in hand: a withdrawal that comes while a keeper asks for one waits for it (one sign-in at a time) — AUTH_KEEP_S, and
        another asked for beside it serves both. Three at the most, all given up as long after the last: the withdrawal then asks for
        itself. What can wait takes it for the failure it is."""
        api = self.client()
        api.AUTH_KEEP_S, self.predict.signing = 0.1, "hangs"
        keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
        await asyncio.sleep(0.02)
        self.predict.signing, began = "ok", time.monotonic()  # (the keeper's hangs on)
        self.assertEqual(await asyncio.wait_for(self.cancel(api), 1.0), "ok")
        self.assertGreater(time.monotonic() - began, 0.05)
        await keeper
        self.assertEqual((len(self.predict.asked), api.usable(), api.auth_error), (2, True, ""))
        for urgent in (True, False):
            api, asked, began = self.client(key=f"k{urgent}"), len(self.predict.asked), time.monotonic()
            api.AUTH_KEEP_S, self.predict.signing = 0.05, "hangs"
            keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
            await asyncio.sleep(0.01)
            waiting = asyncio.create_task(self.cancel(api) if urgent else self.reads(api))
            while len(self.predict.asked) - asked < 3:
                await asyncio.sleep(0.002)
            self.assertFalse(keeper.done() or waiting.done())
            self.predict.signing = "ok"  # (the three hang on)
            with self.assertRaises(m.RemoteError) as caught:
                await keeper
            self.assertEqual((str(caught.exception), time.monotonic() - began > 0.14), ("登录 0.15 秒没有应答", True))
            self.assertEqual(await asyncio.wait_for(waiting, 1.0), "ok" if urgent else ["登录 0.15 秒没有应答"])
            self.assertEqual((api.auth_error, api.auth_fails, len(self.predict.asked) - asked), ("", 0, 4) if urgent else ("登录 0.15 秒没有应答", 1, 3))

    async def test_a_keepers_that_is_only_slow_is_not_begun_again(self):
        """The first asked answers six seconds on, as every one does just then: it is waited for — given up for a new one, six were ten —
        whatever became of those asked for beside it meanwhile."""
        for others in ("as slow", "down"):
            api, asked, slow = self.client(key=others), len(self.predict.asked), asyncio.Event()
            api.AUTH_KEEP_S, self.predict.signing, self.predict.let = 0.4, "hangs", slow  # (0.4 s: a build machine busy with every suite at once)
            keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
            await asyncio.sleep(0.01)
            self.predict.signing, self.predict.let = "down" if others == "down" else "hangs", asyncio.Event() if others == "down" else slow
            waiting, began = asyncio.create_task(self.cancel(api)), time.monotonic()
            await asyncio.sleep(0.5)
            self.assertEqual((len(self.predict.asked) - asked, waiting.done()), (2, False), others)
            self.predict.signing = "ok"
            slow.set()
            self.assertEqual(await asyncio.wait_for(waiting, 1.0), "ok", others)
            self.assertLess(time.monotonic() - began, 0.75, others)  # (before a third would be asked for)
            await keeper
            self.assertEqual((len(self.predict.asked) - asked, api.auth_error, api.usable()), (2, "", True), others)
            self.assertNotIn("predict-sign-in", {t.get_name() for t in asyncio.all_tasks()}, "the others are ended")

    async def test_a_keepers_that_fails_is_told_at_once(self):
        """No other is asked for after one that was answered with an error; with one still out beside it, that one is waited for."""
        api = self.client()
        api.AUTH_KEEP_S, self.predict.signing = 1.0, "down"
        began = time.monotonic()
        with self.assertRaises(m.RemoteError) as caught:
            await L.signed_ahead(api, api.AUTH_AHEAD_S)
        self.assertEqual((str(caught.exception), len(self.predict.asked), time.monotonic() - began < 0.9), (DOWN, 1, True))

    async def test_a_keepers_that_hangs_until_there_is_no_token_left(self):
        """Begun with one in hand, that one gone meanwhile: from there on nobody stands behind it for longer than behind any other."""
        for how in ("run out", "refused"):
            self.predict.let, self.predict.signing, self.predict.dead = asyncio.Event(), "hangs", set()
            api, asked = self.client(600, key=how), len(self.predict.asked)
            api.AUTH_KEEP_S, api.AUTH_LOOK_S = 0.15, 0.02
            keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
            await asyncio.sleep(0.25)
            self.assertFalse(keeper.done(), "as long as the client gives it, while there is one")
            if how == "run out":
                self.clock.ahead += 601
            else:
                self.predict.dead.add(api.jwt)
            self.predict.signing, began = "ok", time.monotonic()  # (the keeper's hangs on)
            self.assertEqual(await asyncio.wait_for(self.cancel(api), 2.0), "ok", how)
            took = time.monotonic() - began
            self.assertTrue(0.1 < took < 1.0, (how, took))
            await keeper
            self.assertEqual((len(self.predict.asked) - asked, api.usable(), api.auth_error), (2, True, ""), how)

    async def test_a_keeper_that_is_ended_leaves_no_sign_in_behind(self):
        api = self.client(600)
        self.predict.signing = "hangs"
        keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
        await asyncio.sleep(0.05)
        self.assertIn("predict-sign-in", {t.get_name() for t in asyncio.all_tasks()})
        keeper.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await keeper
        self.assertNotIn("predict-sign-in", {t.get_name() for t in asyncio.all_tasks()})
        self.assertEqual((api.auth_lock.locked(), await self.cancel(api), api.auth_error), (False, "ok", ""), "and says nothing of a failure")

    async def test_a_keepers_has_its_time_while_the_token_lasts(self):
        """One in hand: nobody waits for the next one, which has as long as the client gives it."""
        api = self.client(600)
        api.AUTH_KEEP_S, self.predict.signing = 0.05, "hangs"
        keeper = asyncio.create_task(L.signed_ahead(api, api.AUTH_AHEAD_S))
        await asyncio.sleep(0.15)
        self.assertEqual((keeper.done(), await asyncio.wait_for(self.cancel(api), 1.0)), (False, "ok"))
        self.predict.let.set()
        await keeper
        self.assertEqual((api.lasts(80_000), len(self.predict.asked)), (True, 1))

    # --- the pre-open mode's clients ---------------------------------------------------------------------------------------------
    async def controller(self, **env):
        """A controller with the clients it makes (the suite's own api put aside)."""
        ctl, api, clock = TP.controller(PREDICT_API_KEY="main-key", PREOPEN_API_KEY="pre-key", **env)
        for client in (ctl.api_made, ctl.cancel_made, ctl.bulk_api, ctl.snap_api, ctl.first_api):
            client.wallet = WALLET
        m.predict_pacer("pre-key").tokens = 1e6
        ctl.api, ctl.cancel_api = ctl.api_made, ctl.cancel_made
        ctl.own_warmed = -1e9  # (the first look a minute after a start is behind it: test_the_first_look_a_minute_after_a_start)
        return ctl

    def own(self, ctl) -> list:
        return [ctl.cancel_api, ctl.bulk_api, ctl.api, ctl.snap_api]

    async def test_the_modes_clients_are_renewed_ahead(self):
        ctl = await self.controller()
        try:
            ctl.own_keep_warm()
            await ctl.own_warm
            self.assertEqual((len(self.predict.asked), [c.fresh() for c in self.own(ctl)]), (4, [True] * 4))
            warm = ctl.own_warm
            ctl.own_keep_warm()
            self.assertIs(ctl.own_warm, warm, "once a minute")
            # nothing to do while they have more than a quarter of an hour
            self.clock.ahead += 61
            ctl.own_keep_warm()
            await ctl.own_warm
            self.assertEqual(len(self.predict.asked), 4)
            # less: renewed, winding down as well — whoever needs it finds it done
            ctl.winding = "已关闭"
            for client in self.own(ctl)[:3]:
                self.give(client, 899)
            self.clock.ahead += 61
            ctl.own_keep_warm()
            await ctl.own_warm
            self.assertEqual((len(self.predict.asked), [c.lasts(80_000) for c in self.own(ctl)]), (7, [True] * 4))
            self.assertFalse(ctl.errors)
        finally:
            await TP.PreopenTests.finish(self, ctl)

    async def test_the_first_look_a_minute_after_a_start(self):
        """A start's requests — the listings, the account — go ahead of eight more on the key."""
        ctl = await self.controller()
        ctl.own_warmed = None
        try:
            ctl.own_keep_warm()
            self.clock.ahead += p.FIRST_WARM_S - 1
            ctl.own_keep_warm()
            self.assertEqual((ctl.own_warm, self.predict.asked), (None, []))
            self.clock.ahead += 1.5
            ctl.own_keep_warm()
            await ctl.own_warm
            self.assertEqual(len(self.predict.asked), 4)
        finally:
            await TP.PreopenTests.finish(self, ctl)

    async def test_one_that_fails_is_said_and_keeps_its_token(self):
        ctl = await self.controller()
        try:
            for client in self.own(ctl):
                self.give(client, 600)
            ctl.cancel_api.jwt = ""  # (one that never had one)
            self.predict.signing = "down"
            ctl.own_keep_warm()
            await ctl.own_warm
            self.assertEqual(len(self.predict.asked), 4, "each asked for itself, whatever the one before it met")
            self.assertEqual([text for _, text in ctl.errors], [f"撤单用的登录没成功（每分钟再试）：{DOWN}",
                                                                f"批量撤单、挂单、账户快照用的登录续期没成功（旧登录还能用，每分钟再试）：{DOWN}"])
            self.assertEqual([c.usable() for c in self.own(ctl)], [False, True, True, True])
            self.assertEqual(await self.cancel(ctl.bulk_api), "ok")
        finally:
            await TP.PreopenTests.finish(self, ctl)

    async def test_one_that_hangs_is_not_asked_for_twice(self):
        ctl = await self.controller()
        self.predict.signing = "hangs"
        try:
            ctl.own_keep_warm()
            warm = ctl.own_warm
            await asyncio.sleep(0.01)
            for _ in range(3):
                self.clock.ahead += 61
                ctl.own_keep_warm()
                self.assertIs(ctl.own_warm, warm)
            self.assertEqual(len(self.predict.asked), 1)
        finally:
            await TP.PreopenTests.finish(self, ctl)

    async def test_only_the_clients_made_here(self):
        ctl, api, clock = TP.controller()
        ctl.own_warmed = -1e9  # (a look is due: the minute after a start is over)
        try:
            ctl.own_keep_warm()
            self.assertIsNone(ctl.own_warm)
            ctl.api = ctl.api_made  # (the cancels' client still the suite's)
            ctl.own_keep_warm()
            self.assertIsNone(ctl.own_warm)
            ctl.cancel_api = ctl.cancel_made
            ctl.own_keep_warm()
            self.assertIsNotNone(ctl.own_warm)
        finally:
            await TP.PreopenTests.finish(self, ctl)

    async def test_the_loop_keeps_them_and_ends_with_them(self):
        """The cancellation loop asks for it; the controller's end cancels one that hangs."""
        ctl = await self.controller()
        self.predict.signing = "hangs"
        run = asyncio.create_task(ctl.run())
        try:
            for _ in range(400):
                if ctl.own_warm is not None:
                    break
                await asyncio.sleep(0.01)
            self.assertFalse(ctl.own_warm.done())
            ctl.stop.set()
            await asyncio.wait_for(run, 10)
            self.assertTrue(ctl.own_warm.cancelled())
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)

    async def test_the_other_keepers_renew_ahead_as_well(self):
        """The fresh listings' client, a further key's two and the lent key's: a quarter of an hour ahead (they waited for the last five minutes)."""
        ctl = await self.controller(PREOPEN_API_KEYS="more-key", RULE_API_KEY="rule-key")
        try:
            (more,), lent = ctl.more, ctl.lent_api
            groups = {"first": (ctl.first_keep_warm, [ctl.first_api]), "more": (ctl.more_keep_warm, [more, ctl.more_cancel[id(more)]]),
                      "lent": (ctl.lent_keep_warm, [lent, ctl.lent_snap_api])}
            ctl.borrow_why = lambda spare_ms=0: ""
            for name, (keep, clients) in groups.items():
                for client in clients:
                    client.wallet = WALLET
                    m.predict_pacer(client.api_key).tokens = 1e6
                    self.give(client, 899)
                self.predict.asked.clear()
                keep()
                await getattr(ctl, f"{name}_warm")
                self.assertEqual((len(self.predict.asked), [c.lasts(80_000) for c in clients]), (len(clients), [True] * len(clients)), name)
        finally:
            await TP.PreopenTests.finish(self, ctl)


if __name__ == "__main__":
    unittest.main(exit=False, verbosity=1, argv=[sys.argv[0]]).result.wasSuccessful() or sys.exit(1)
    print("SIGN_IN_KEPT_OK")
