"""1.155.44, what an independent review of the safe mode and of the confirm boxes still found — each held to here:

- Telegram refuses the token at the start: ten seconds and more pass before it is the safe mode, and the pre-open mode had filled the
  book by then, the redeem round signed its transactions. From the first refusal to the last word on it nothing leaves the process;
- ...while what is due is withdrawn at its time: the pre-open mode begins with the first refusal, not with the last word;
- the emergency stop, and /live cancel all, over orders the bot cannot tell for its own — the pre-open ledger does not read, a new file
  replaced it, or STATE_DB is the variable that is wrong: no success; and none said to be left once there are none;
- the pre-open ledger damaged, or a new file in its place: that mode's fills are not booked onto the original strategy's orders,
  whatever a failed read of the new file does in the days that matters;
- /live redeem, /live approve, /live resume, /preopen resume and /live mode in the safe mode: refused with the reason, at once;
- a key pasted into another variable's row is quoted nowhere, nor a wallet's phrase, with spaces or commas;
- the account's data stays locked while the variable that locked it is the one that does not read;
- the mode buttons that cannot do anything are off, and ask nothing;
- PORT beside a WEB_PORT that is filled in is not read.

1.155.57 (the outside audit of 12-30, P2-05): STATE_DB where no database can be kept — empty, a folder, a place under a file, some other file —
starts the safe mode, which says so. It ended every start with "unable to open database file", nobody told and nothing withdrawn.

Run: python tests/test_safe_edges.py
"""
import asyncio
import errno
import json
import logging
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import rules as R
import test_preopen as TP
import test_safe_mode as S

ENV, TRADER, ADMIN, NOW, T, Chat, bot_of, safe_bot, safe_of = S.ENV, S.TRADER, S.ADMIN, S.NOW, S.T, S.Chat, S.bot_of, S.safe_bot, S.safe_of
WEI, KEY = 10 ** 18, "0x" + "9c4f1e7a" * 8  # (a made-up private key)
QUIET = {"PREOPEN_15M": "off", "RULE_TAKER": "off"}
REFUSED = "HTTP 401: Unauthorized"
DOUBT = "Telegram 不接受 TELEGRAM_BOT_TOKEN，正在再问，问清楚之前不下单"
asked = lambda *words: m.Request("/live", list(words), ADMIN, 0, ADMIN)
logging.disable(logging.CRITICAL)


class TokenTests(unittest.IsolatedAsyncioTestCase):
    """From Telegram's first refusal to the last word on the token nothing leaves the process."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    async def test_nothing_goes_out_from_the_first_refusal_on(self):
        bot, seen = bot_of(m.Config.from_env({**ENV, **QUIET}), chat=Chat(refused=m.RemoteError(REFUSED))), []

        async def wait(seconds):
            seen.append((bot.config.safe, bot.live_send_hold(NOW), L.ORDERS_SHUT))
            bot.apply_config(bot.config)  # (a setting saved meanwhile lifts nothing)
            seen.append(L.ORDERS_SHUT)
        bot.wait = wait
        await bot.telegram_first()
        self.assertEqual(seen, [("", DOUBT, DOUBT), DOUBT] * (bot.TELEGRAM_SHUT_TRIES - 1))
        self.assertEqual((bot.config.safe_names, L.ORDERS_SHUT), (("TELEGRAM_BOT_TOKEN",), bot.config.safe_head), "its last word: the safe mode")
        self.assertEqual(bot.telegram_doubted, "", "nobody is asked any more: 正在再问 stood on the page for as long as the safe mode did")

    async def test_a_word_for_it_opens_again(self):
        for after in (None, m._net_error(ConnectionResetError(104, "reset"))):  # taken — or out of reach, which says nothing against it
            chat = Chat(refused=m.RemoteError(REFUSED))
            bot = bot_of(m.Config.from_env({**ENV, **QUIET}), chat=chat)

            async def wait(seconds):
                self.assertEqual(L.ORDERS_SHUT, DOUBT)
                chat.refused, chat.down = None, after
            bot.wait = wait
            self.assertEqual(await bot.telegram_first(), after)
            self.assertEqual((bot.telegram_doubted, L.ORDERS_SHUT, bot.config.safe), ("", "", ""))

    async def run_of(self, chat, first_s: float = 3.0, again_s: float = 0.02):
        """LiveBot.run with ``chat``, the loops themselves left out: (what was in force as each of the trading parts began, the bot)."""
        bot, began, t0 = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "on"}), chat=chat), [], time.monotonic()

        def note(what):
            began.append((what, round(time.monotonic() - t0, 2), bot.telegram_doubted, bool(bot.config.safe)))

        async def apply(): note("preopen")

        async def loops():
            await bot.telegram_check()  # (as Bot.run takes it: the answer already there)
            return 0
        bot.preopen_apply, bot.rules_start, bot.preopen_share_start, bot._run_live = apply, lambda: note("rules"), lambda delay: None, loops
        with mock.patch.object(L.LiveBot, "TELEGRAM_FIRST_S", first_s), mock.patch.object(m.Bot, "TELEGRAM_SHUT_WAIT_S", again_s):
            self.assertEqual(await asyncio.wait_for(bot.run(), 10), 0)
        self.assertEqual({what for what, *_ in began}, {"preopen", "rules"})
        return began, bot

    async def test_what_trades_begins_after_the_word_on_the_token(self):
        # taken at once: no wait to speak of, and one question for the whole start
        began, bot = await self.run_of(Chat())
        self.assertEqual({(doubt, safe) for _, _, doubt, safe in began}, {("", False)})
        self.assertLess(began[0][1], 0.5)
        self.assertEqual(bot.telegram.calls.count("getWebhookInfo"), 1)
        # refused for good: begun with the doubt in force — nothing placed, what is due withdrawn — not ten seconds later at the last word on it
        began, bot = await self.run_of(Chat(refused=m.RemoteError(REFUSED)), first_s=0.01, again_s=0.4)
        first_ones = {name: (at, doubt, safe) for name, at, doubt, safe in reversed(began)}
        self.assertEqual({(doubt, safe) for _, doubt, safe in first_ones.values()}, {(DOUBT, False)}, began)
        self.assertLess(max(at for at, *_ in first_ones.values()), 0.4)
        self.assertEqual((bot.config.safe_names, bot.telegram_doubted), (("TELEGRAM_BOT_TOKEN",), ""))
        # refused once, then taken: as configured from there
        chat = Chat(refused=m.RemoteError(REFUSED))
        asked_first = chat.call

        async def call(method, payload=None, timeout=15):
            try:
                return await asked_first(method, payload, timeout)
            finally:
                chat.refused = None
        chat.call = call
        began, bot = await self.run_of(chat, first_s=0.01)
        self.assertEqual((bot.telegram_doubted, L.ORDERS_SHUT, bot.config.safe), ("", "", ""), began)

    async def test_a_window_due_meanwhile_is_withdrawn_at_its_time(self):
        """The real controller on two windows an earlier run left resting, one of them at its cancel time while the refused token is asked
        about again: off the book before the last word on the token, the other left alone and nothing placed. (That waited for
        the last word: ten seconds, a window due in them left to its signed expiry.) The last word is the safe mode: the other too."""
        env = {"PREOPEN_MARKETS": "btc,skhynix,unitree", "PREOPEN_SHARES": "50", "PREOPEN_AHEAD_MINUTES": "60", "PREOPEN_OPEN_QUIET_MINUTES": "0", "LIVE_MAX_OPEN_USD": "7000"}
        with tempfile.TemporaryDirectory() as folder:
            windows = [TP.market(at=TP.NOW + minutes * 60_000, mid=mid) for minutes, mid in ((30, 123), (45, 124))]
            first, api, _ = TP.controller(windows, PREOPEN_DB=folder + "/p.sqlite3")
            for window in windows:
                await first.place_pair(P.candidate(window, TP.NOW, first.owner.config, first.settings))
            pairs = sorted(first.ledger.rows.values(), key=lambda pair: pair["start_ms"])
            due, starts = {str(o["id"]) for o in pairs[0]["orders"].values()}, pairs[0]["cancel_ms"] - 250
            self.assertEqual((len(due), len(api.sent), len({o["id"] for p in pairs for o in p["orders"].values()})), (2, 4, 4))
            await TP.PreopenTests.finish(self, first)
            api.sent.clear()
            bot = bot_of(m.Config.from_env({**ENV, "RULE_TAKER": "off", "PREOPEN_DB": folder + "/p.sqlite3", **env}), chat=Chat(refused=m.RemoteError(REFUSED)))
            t0, plain, gone, made = time.monotonic(), api.remove_orders, [], []
            bot.market.now_ms = lambda: starts + int((time.monotonic() - t0) * 1000)

            async def remove_orders(ids):
                gone.append((set(ids), bot.telegram_doubted, bool(bot.config.safe)))
                return await plain(ids)

            def factory(owner):
                ctl = api.ctl = P.Controller(owner)
                ctl.api = ctl.cancel_api = api
                made.append(ctl)
                return ctl

            async def loops():
                await bot.telegram_check()
                for _ in range(300):
                    if not [r for r in api.rows.values() if r["status"] == "OPEN"]:
                        break
                    await asyncio.sleep(0.01)
                return 0
            api.remove_orders, bot.preopen_factory, bot.preopen_share_start, bot._run_live = remove_orders, factory, lambda delay: None, loops
            with mock.patch.object(L.LiveBot, "TELEGRAM_FIRST_S", 0.05), mock.patch.object(m.Bot, "TELEGRAM_SHUT_WAIT_S", 0.7):
                self.assertEqual(await asyncio.wait_for(bot.run(), 15), 0)
            self.assertEqual((len(made), len(made[0].ledger.rows), api.sent), (1, 2, []))
            self.assertEqual(gone[0], (due, DOUBT, False), "at its time, the token still in doubt")
            self.assertTrue(all(ids.isdisjoint(due) and safe for ids, _, safe in gone[1:]) and len(gone) > 1, gone)
            self.assertFalse([r for r in api.rows.values() if r["status"] == "OPEN"])

    async def test_neither_strategy_places_while_it_is_in_doubt(self):
        ctl, api, _ = TP.controller()
        ctl.owner.telegram_doubted = DOUBT
        self.assertEqual((ctl.blocked(), ctl.hold(), ctl.withdrawing()), (DOUBT, DOUBT, ""), "nothing new; what rests is left to its time")
        self.assertIn(f"暂停，{DOUBT}", ctl.status())
        c = P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        self.assertEqual((api.sent, dict(ctl.ledger.rows)), ([], {}))
        taker = R.RuleTaker.__new__(R.RuleTaker)
        taker.owner, taker.settings = ctl.owner, types.SimpleNamespace(mode="on")
        self.assertEqual(taker.block(1.0), DOUBT)
        ctl.owner.telegram_doubted = ""
        await ctl.place_pair(P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings))
        self.assertEqual(len(api.sent), 2)
        await TP.PreopenTests.finish(self, ctl)

    async def test_a_telegram_that_says_nothing_holds_the_start_three_seconds_at_most(self):
        chat, plain = Chat(), Chat.call

        async def call(method, payload=None, timeout=15):
            await asyncio.sleep(0.6)
            return await plain(chat, method, payload, timeout)
        chat.call = call
        began, _ = await self.run_of(chat, first_s=0.1)
        self.assertTrue(0.05 <= began[0][1] < 0.5, began)
        self.assertEqual(L.LiveBot.TELEGRAM_FIRST_S, 3.0)

    async def test_a_run_that_ends_first_leaves_no_question_behind(self):
        chat = Chat()

        async def call(method, payload=None, timeout=15): await asyncio.sleep(30)
        chat.call = call
        bot = bot_of(m.Config.from_env({**ENV, **QUIET}), chat=chat)

        async def fails(): raise RuntimeError("x")
        bot.preopen_apply = fails
        with mock.patch.object(L.LiveBot, "TELEGRAM_FIRST_S", 0.01), self.assertRaisesRegex(RuntimeError, "^x$"):
            await bot.run()
        await asyncio.sleep(0)
        self.assertTrue(bot.telegram_checking.cancelled())

    async def test_without_real_trading_the_run_asks_as_before(self):
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": S.TOKEN, "STATE_DB": ":memory:"}), m.Store(":memory:"), S.FM(NOW), Chat(refused=m.RemoteError(REFUSED)))
        for _ in range(2):  # (the task's error is the run's own; the next run asks afresh)
            with self.assertRaisesRegex(m.RemoteError, "401"):
                await bot.run()
            self.assertNotIn("telegram_checking", bot.__dict__)
        self.assertEqual(bot.telegram.calls, ["getWebhookInfo"] * 2)


class ShutTests(unittest.IsolatedAsyncioTestCase):
    """What ORDERS_SHUT stops besides the main client's orders: the pre-open mode's and the rule taker's, and every transaction."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    async def test_no_transaction_is_signed(self):
        class Chain(L.Chain):
            async def rpc(self, method, params):
                calls.append(method)
                return {"eth_getTransactionCount": "0x5", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_sendRawTransaction": "0xt"}[method]
        calls, signed = [], []
        wallet = L.Wallet(T["KEY"], 56)
        wallet.sign_transaction = lambda tx: signed.append(tx) or b"\x01\x02"
        chain = Chain("https://rpc.example", wallet)
        L.orders_shut("安全模式：不下单（POLL_SECONDS 有问题）")
        with self.assertRaisesRegex(L.TxNotSent, "安全模式：不下单（POLL_SECONDS 有问题），交易没发出"):
            await chain.send(L.ADDRESSES[56]["USDT"], b"\xaa")
        self.assertEqual((signed, "eth_sendRawTransaction" in calls), ([], False))
        L.orders_shut("")
        await chain.send(L.ADDRESSES[56]["USDT"], b"\xaa")
        self.assertEqual((len(signed), calls[-1]), (1, "eth_sendRawTransaction"))
        # shut while its hash is noted on disk: signed, noted — and not sent
        calls.clear()

        async def noted(tx_hash): L.orders_shut(DOUBT)
        with self.assertRaisesRegex(L.TxNotSent, f"^{DOUBT}，交易没发出$"):
            await chain.send(L.ADDRESSES[56]["USDT"], b"\xaa", sent=noted)
        self.assertNotIn("eth_sendRawTransaction", calls)

    def winners(self, bot, n: int) -> None:
        """``n`` won positions on the account, their markets settled."""
        for i in range(n):
            mid = 201 + i
            bot.live.api.markets[str(mid)] = {**T["market_json"](str(mid)), "id": mid, "status": "RESOLVED", "conditionId": "0x" + f"{mid:064x}",
                                              "outcomes": [{"name": "Up", "indexSet": 1, "onChainId": f"{mid}1", "status": "WON"}, {"name": "Down", "indexSet": 2, "onChainId": f"{mid}2", "status": "LOST"}]}
        bot.live.api.positions_rows = [{"id": f"p{i}", "market": {"id": 201 + i, "title": f"t{i}"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": f"{201 + i}1"}, "amount": str(50 * WEI)}
                                       for i in range(n)]

    async def test_a_redeem_round_stops_where_it_stands(self):
        """Twelve winners, the shutter down after the third claim: nothing more is sent, and what is left is not held as a failed claim."""
        bot = bot_of(m.Config.from_env({**ENV, **QUIET}))
        await bot.live_prepare()
        self.winners(bot, 12)
        chain, plain, tried = bot.live.chain, bot.live.chain.redeem, []

        async def redeem(*args, **kw):
            tried.append(args)
            if L.ORDERS_SHUT:
                raise L.TxNotSent(f"{L.ORDERS_SHUT}，交易没发出")  # (as Chain.send says it)
            await plain(*args)
            if len(chain.redeemed) == 3:
                L.orders_shut("安全模式")
            return "0xredeem"
        chain.redeem = redeem
        _, seen = await bot.live_redeem_pass(NOW)
        kinds = [s["kind"] for s in seen]
        self.assertEqual((len(chain.redeemed), kinds.count("redeemed"), kinds.count("claimable"), kinds.count("failed") + kinds.count("waiting")), (3, 3, 9, 0), kinds)
        self.assertEqual(len(tried), 3, "the ones after it are not begun")
        # shut already: claimable, none of them tried
        _, seen = await bot.live_redeem_pass(NOW + 60_000)
        self.assertEqual((len(tried), {s["kind"] for s in seen if s["kind"] not in {"redeemed", "kept"}}), (3, {"claimable"}))
        # shut between a claim's begin and its send: no failure of that position either
        async def shut(*args, **kw):
            L.orders_shut("安全模式")
            return await redeem(*args, **kw)
        L.orders_shut("")
        chain.redeem = shut
        _, seen = await bot.live_redeem_pass(NOW + 90_000)
        self.assertEqual((len(chain.redeemed), {s["kind"] for s in seen if s["kind"] not in {"redeemed", "kept"}}), (3, {"claimable"}))
        # open again: the nine are claimed at once, no back-off to wait out
        L.orders_shut("")
        chain.redeem = plain
        await bot.live_redeem_pass(NOW + 120_000)
        self.assertEqual(len(chain.redeemed), 12)

    async def test_a_claim_already_sent_is_followed_up_all_the_same(self):
        """The shutter down while a claim's receipt is awaited: that transaction is out. Its outcome is kept as ever — an hour before that
        position is tried again — not taken for one that never left."""
        for error in (L.TxPending("交易已发出，还没等到回执：0xab", "0xab"), L.TxReverted("交易失败（已回滚）：0xab", "0xab"), m.RemoteError("网络错误 (TimeoutError)")):
            with self.subTest(type(error).__name__):
                L.orders_shut("")
                bot = bot_of(m.Config.from_env({**ENV, **QUIET}))
                await bot.live_prepare()
                self.winners(bot, 3)
                chain, plain = bot.live.chain, bot.live.chain.redeem

                async def redeem(*args, **kw):
                    L.orders_shut("安全模式")
                    raise error
                chain.redeem = redeem
                _, seen = await bot.live_redeem_pass(NOW)
                self.assertEqual([s["kind"] for s in seen], ["failed", "claimable", "claimable"])
                self.assertIn(m.clean_error(error), seen[0]["error"])
                L.orders_shut("")
                chain.redeem = plain
                _, seen = await bot.live_redeem_pass(NOW + 60_000)
                self.assertEqual((len(chain.redeemed), sorted(s["kind"] for s in seen)), (2, ["redeemed", "redeemed", "waiting"]))

    async def test_an_order_of_the_other_strategies_is_not_sent(self):
        """The pre-open mode's client and the rule taker's (preopen.safe_api): NotSent — an answer gone missing would hold the window and its money."""
        sent = []

        async def through(fn, *args, **kw):
            sent.append(args[0])
            return b'{"success":true,"data":{}}'
        with mock.patch.object(m, "predict_blocking", through):
            for before_send in (None, lambda body: ""):
                api = P.safe_api("https://offline.invalid/v1", "k", None, before_send)
                api.jwt = "offline"
                L.orders_shut("安全模式")
                for path in ("/orders", "/v2/orders"):
                    with self.assertRaisesRegex(P.NotSent, "安全模式"):
                        await api.send("POST", path, {}, 5)
                self.assertEqual(sent, [])
                await api.send("POST", "/orders/remove", {}, 5)  # (a removal passes)
                L.orders_shut("")
                await api.send("POST", "/orders", {}, 5)
                self.assertEqual(len(sent), 2)
                sent.clear()

    async def test_the_window_it_was_for_is_free_again(self):
        ctl, api, clock = TP.controller()
        real = P.safe_api("https://offline.invalid/v1", "k", None, None)
        api.create_order = lambda body: real.send("POST", "/orders", body, 5)
        L.orders_shut("安全模式")
        c = P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        self.assertEqual((c["slug"] in ctl.ledger.rows, ctl.error, ctl.unknown_orders(clock.ms)), (False, "安全模式", 0), "nothing of it is held")
        # the shutter up: the same window is quoted
        L.orders_shut("")
        api.create_order = type(api).create_order.__get__(api)
        await ctl.place_pair(P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings))
        self.assertEqual({o["state"] for o in ctl.ledger.rows[c["slug"]]["orders"].values()}, {"open"})
        for task in ctl.settling.values(): task.cancel()
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        ctl.ledger.close()


def still(owner):
    """The real pre-open controller, its loops not run."""
    ctl = P.Controller(owner)
    ctl.run = lambda: asyncio.sleep(3600)
    return ctl


def damage(path: str) -> str:
    pathlib.Path(path).write_bytes(b"this is no database " * 400)
    return path


class UnseenTests(unittest.IsolatedAsyncioTestCase):
    """Orders on the book the bot cannot tell for its own: a stop over them is no success."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    BASE = {**ENV, **TRADER, "RULE_TAKER": "off", "PREOPEN_EXCLUSIVE": "off", "LIVE_MAX_DAILY_LOSS_USD": "0"}

    async def bot(self, path: str, store=None, api=None, **env) -> L.LiveBot:
        bot = bot_of(m.Config.from_env({**self.BASE, "PREOPEN_DB": path, **env}), store=store, api=api)
        bot.preopen_factory, bot.preopen_retry = still, lambda seconds, why: None
        await bot.live_prepare()
        await bot.preopen_apply()
        self.addCleanup(lambda: bot.preopen is not None and bot.preopen.ledger.close())
        return bot

    async def test_the_orders_of_a_ledger_a_new_file_replaced(self):
        """PREOPEN_DB on a new file, as the notice advises, and the stop pressed before the mode has quoted the old one's windows again (or with
        the mode off): its orders rest on, on no record — the stop said 没有真实挂单可撤, green."""
        row = lambda k: {"id": f"9{k}", "status": "OPEN", "marketId": "101", "amount": str(10 * WEI), "amountFilled": "0", "order": {"hash": f"0x{k:064x}", "side": 0}}
        stops = ({"action": "stop"}, {"action": "cancel", "id": "all"})
        for mode in ("on", "off"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                store, api = m.Store(":memory:"), S.FakeApi()
                api.open = {r["id"]: r for r in map(row, range(3))}
                await self.bot(damage(folder + "/p.sqlite3"), store=store, api=api, PREOPEN_15M=mode)
                api.fail_open = "HTTP 500"  # (the account's list not read yet)
                bot = await self.bot(folder + "/new.sqlite3", store=store, api=api, PREOPEN_15M=mode)
                self.assertEqual((bot.preopen is None, bot.live_synced_at), (mode == "off", 0))
                self.assertIn("预挂的账本换过新文件，旧账本里还挂着的单机器人认不出来，没法单独撤：账户的挂单列表还没读到，不知道有没有。", bot.preopen_unseen())
                self.assertFalse((await bot.control_action({"action": "stop"}))["ok"])
                await bot.live_action("resume", [], NOW)
                api.fail_open = None
                bot = await self.bot(folder + "/new.sqlite3", store=store, api=api, PREOPEN_15M=mode)
                why = bot.preopen_unseen()
                self.assertIn("没法单独撤：账户上有 3 张没有记录的挂单，可能就是它们。要现在就撤，发 /live cancel account（账户上的挂单全部撤掉，手动挂的也在内）；", why)
                for data in stops:
                    answer = await bot.control_action(data)
                    self.assertEqual((answer["ok"], len(api.open)), (False, 3), answer)
                    self.assertIn("❌ " + why, answer["message"])
                # the safe mode's notice promises no more than it does
                safe = bot_of(safe_of({**self.BASE, "PREOPEN_DB": folder + "/new.sqlite3", "PREOPEN_15M": mode, "POLL_SECONDS": "abc"}), store=store, api=api)
                await safe.live_prepare()
                self.assertIn("\n有记录的挂单会全部撤掉。\n预挂的账本换过新文件", safe.safe_told())
                # the days that mode quotes ahead over: none of them rests, whatever else is open there (a manual order)
                bot.market.now = NOW + 2 * m.DAY_MS
                self.assertEqual(bot.preopen_unseen(), "")
                bot.market.now = NOW + 2 * m.DAY_MS - 60_000
                self.assertTrue(bot.preopen_unseen())
                bot.market.now = NOW
                # as it says: withdrawn with everything on the account — and a stop after it is one
                await bot.control_action({"action": "cancel", "id": "account"})
                self.assertEqual((api.open, bot.preopen_unseen()), ({}, ""))
                for data in stops:
                    self.assertTrue((await bot.control_action(data))["ok"])
                with mock.patch.object(bot.store, "get", side_effect=sqlite3.OperationalError("database is locked")):
                    self.assertEqual(bot.preopen_lost(), "", "a stop's answer is not lost over the note")

    async def test_a_failed_start_is_over_once_the_mode_is_off_and_its_file_reads(self):
        """One start fails in passing, the mode is switched off before the next try: every stop said 预挂的账本打不开 until the next restart."""
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/p.sqlite3"
            first, api, _ = TP.controller(PREOPEN_DB=path)
            await TP.PreopenTests.finish(self, first)
            fails = lambda owner: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked"))
            bot = bot_of(m.Config.from_env({**self.BASE, "PREOPEN_DB": path, "PREOPEN_15M": "on"}))
            bot.preopen_factory, bot.preopen_retry = fails, lambda seconds, why: None
            await bot.live_prepare()
            await bot.preopen_apply(); await bot.preopen_apply()
            self.assertEqual((bot.preopen_start_tries, bot.preopen_unseen().split("：")[0]), (2, "预挂的账本打不开（database is locked）"))
            off = m.Config.from_env({**self.BASE, "PREOPEN_DB": path, "PREOPEN_15M": "off"})
            bot.apply_config(off)
            with mock.patch.object(P, "read_rows", side_effect=sqlite3.OperationalError("disk I/O error")):  # (it does not read yet: said still)
                await bot.preopen_apply()
            self.assertTrue(bot.preopen_start_why and bot.preopen_unseen())
            with mock.patch.object(P, "resting_orders", lambda pair, now: 1), mock.patch.object(P, "read_rows", lambda path: [{"orders": {}}]):
                await bot.preopen_apply()  # (orders of it may rest, and the start that would withdraw them fails: said still, no try forgotten)
            self.assertEqual((bot.preopen_start_tries, bool(bot.preopen_unseen())), (3, True))
            await bot.preopen_apply()  # it reads, nothing of it rests
            self.assertEqual((bot.preopen_start_why, bot.preopen_start_tries, bot.preopen_unseen()), ("", 0, ""))
            self.assertTrue((await bot.control_action({"action": "stop"}))["ok"])

    async def test_a_ledger_that_does_not_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = damage(folder + "/p.sqlite3")
            for mode in ("on", "off"):  # (off: what the mode left on the book is looked for in that file)
                bot = await self.bot(path, PREOPEN_15M=mode)
                why = bot.preopen_unseen()
                self.assertIn("预挂的账本打不开（", why, mode)
                self.assertIn("not a database", why)
                self.assertIn("/live cancel account（账户上的挂单全部撤掉，手动挂的也在内）", why)
                for data in ({"action": "stop"}, {"action": "cancel", "id": "all"}):
                    answer = await bot.control_action(data)
                    self.assertFalse(answer["ok"], (mode, data, answer))
                    self.assertIn("❌ " + why, answer["message"])
                    self.assertIn("原策略没有真实挂单可撤。", answer["message"], "said of the original strategy alone")
                answer = await bot.control_action({"action": "cancel", "id": "account"})
                self.assertNotIn("打不开", answer["message"], "everything on the account is asked for: nothing left out")

    async def test_a_stop_over_a_ledger_that_reads_is_as_ever(self):
        with tempfile.TemporaryDirectory() as folder:
            bot = await self.bot(folder + "/none.sqlite3", PREOPEN_15M="off")
            self.assertEqual(bot.preopen_unseen(), "")
            answer = await bot.control_action({"action": "stop"})
            self.assertTrue(answer["ok"], answer)
            self.assertTrue(answer["message"].endswith("没有真实挂单可撤。"), answer)

    async def test_a_hand_over_that_failed_says_what_is_left(self):
        bot = bot_of(m.Config.from_env({**ENV, "RULE_TAKER": "off"}))
        bot.preopen_start_why = "disk I/O error"
        bot.preopen_handed, said = types.SimpleNamespace(), ["本模式的挂单已撤"]
        bot.preopen_left_said = lambda handed: said[0]
        self.assertEqual(bot.preopen_unseen(), "")
        said[0] = "本模式还有 3 张没撤成"
        self.assertEqual(bot.preopen_unseen(), "预挂没启动成功，本模式还有 3 张没撤成。要现在就撤，发 /live cancel account（账户上的挂单全部撤掉，手动挂的也在内）")
        bot.preopen = types.SimpleNamespace()  # (made after all: its own records count)
        self.assertEqual(bot.preopen_unseen(), "")
        bot.preopen = None

    async def test_state_db_is_the_variable_that_is_wrong(self):
        """This run stands on a new, empty database: every order on the book is one it does not know."""
        wrong = {k: v for k, v in {**ENV, **TRADER, **QUIET, "STATE_DB": "."}.items() if k != "PREOPEN_DB"}
        bot = bot_of(safe_of(wrong))
        self.assertEqual(bot.config.safe_names, ("STATE_DB",))
        await bot.live_prepare()
        text = bot.control_payload()["safe"]
        self.assertEqual(text, m.safe_text(bot.config, bot.preopen_unseen()))
        for want in ("STATE_DB 填错，读不到原来的记录：机器人认不出账户上哪些挂单是自己的，不会自动撤。", "/live cancel account",
                     "控制台保存过的设置和交易记录都在原来的数据库里，现在读不到，改对后照旧。"):
            self.assertIn(want, text)
        self.assertNotIn("会全部撤掉。", text, "it cannot: not promised")
        for data in ({"action": "stop"}, {"action": "cancel", "id": "all"}):
            answer = await bot.control_action(data)
            self.assertFalse(answer["ok"], answer)
            self.assertIn("❌ STATE_DB 填错", answer["message"])
        # a pause is kept on that database: said that it will not hold
        self.assertIn("改对以后不作数", await bot.live_action("pause", [], NOW))
        self.assertNotIn("/live pause", await bot.live_set_mode("pause"))
        self.assertNotIn("不作数", await (await self.plain_safe()).live_action("pause", [], NOW))

    async def plain_safe(self) -> L.LiveBot:
        bot = safe_bot()
        await bot.live_prepare()
        return bot

    async def test_the_notice_names_the_orders_it_cannot_tell(self):
        with tempfile.TemporaryDirectory() as folder:
            bot = bot_of(safe_of({**ENV, **TRADER, "RULE_TAKER": "off", "POLL_SECONDS": "abc", "PREOPEN_DB": damage(folder + "/p.sqlite3")}))
            bot.preopen_retry = lambda seconds, why: None
            await bot.preopen_apply()
            await bot.safe_notice()
            (text,) = [t for _, t in bot.telegram.sent if t.startswith("❗ 有变量填错")]
            self.assertIn("\n有记录的挂单会全部撤掉。\n预挂的账本打不开（", text)
            self.assertNotIn("原来挂着的单", text)


class LateFillTests(unittest.IsolatedAsyncioTestCase):
    """The pre-open mode bought 10 shares on a market where the original strategy's own order was withdrawn with nothing filled. With that
    mode's ledger damaged — and, after it, a new file in its place — the ten were booked onto that order as a late fill."""

    TID = f"{T['HSI_SLUG']}|up|吃"

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    def ledger(self, path: str) -> None:
        led = P.Ledger(path)
        led.conn.execute("INSERT INTO pairs VALUES (?, ?)", ("w1", json.dumps({
            "slug": "w1", "key": "HSI", "market_id": "101", "start_ms": NOW - 600_000, "expires": NOW // 1000 - 500, "price": 0.49, "shares": 10, "accounted": True,
            "orders": {"up": {"index_set": 1, "filled": 10.0, "state": "removed", "id": "9", "hash": "0x9", "finalized": True}}})))
        led.conn.commit(); led.conn.close()

    async def start(self, path: str, store=None, mode: str = "on") -> L.LiveBot:
        """A start of the bot on that ledger file (the real controller, its loops not run)."""
        store = store or m.Store(":memory:")
        with mock.patch.object(m, "Store", lambda path: store):
            bot = T["make_bot"](SIM_WAYS="taker", PREOPEN_15M=mode, PREOPEN_DB=path, LIVE_MAX_DAILY_LOSS_USD="0", PREOPEN_EXCLUSIVE="off")

        bot.preopen_factory, bot.preopen_retry = still, lambda seconds, why: None
        await bot.live_prepare()
        await bot.preopen_apply()
        self.addCleanup(lambda: bot.preopen is not None and bot.preopen.ledger.close())
        return bot

    async def order(self, bot) -> str:
        """The original strategy's own order on that market: taken, withdrawn with nothing filled."""
        step, hsi = T["step"], T["hsi"]
        card = lambda at: hsi(0.70, [("0.45", "300")], [("0.50", "400")], at)
        T["world"]["markets"] = [card(NOW)]
        await bot.live_prefetch(NOW)
        await step(bot, NOW, card(NOW))
        oid = bot.sim_trades()[self.TID]["live"]["order_id"]
        await bot.live.api.remove_orders([oid])
        for at in (NOW + 65_000, NOW + 70_000):
            await step(bot, at, card(at))
        bot.live.api.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "1011"},
                                        "amount": str(10 * WEI), "averagePrice": "0.49"}]
        return oid

    def record(self, bot, oid: str) -> dict:
        (trade,) = [t for t in bot.sim_trades().values() if (t.get("live") or {}).get("order_id") == oid]
        return trade

    async def look(self, bot, oid: str, minutes: int = 14, since: int = NOW + 200_000) -> float:
        for k in range(minutes):
            bot.live_late_checked, bot.market.now = 0, since + k * 61_000
            await bot.live_late_fills(bot.market.now)
        return float(self.record(bot, oid).get("shares") or 0)

    async def test_booked_nowhere_while_the_ledger_does_not_read(self):
        for mode in ("on", "off"):
            with tempfile.TemporaryDirectory() as folder:
                self.ledger(folder + "/good.sqlite3")
                bot = await self.start(folder + "/good.sqlite3", mode=mode)
                self.assertEqual((await self.look(bot, await self.order(bot)), bot.preopen_fills_unknown()), (0.0, ""), "that mode's own records explain them")
                bot = await self.start(damage(folder + "/bad.sqlite3"), mode=mode)
                self.assertEqual(await self.look(bot, await self.order(bot)), 0.0, mode)
                self.assertIn("预挂的账本", bot.preopen_fills_unknown())
                report = await bot.live_fills_report(bot.market.now)
                self.assertIn("预挂成交的份数没有全算进来，会显示成“差”", report)
                # an order of unknown state on that outcome: the ten are not taken for its fill
                trade = {"key": "HSI", "market": T["HSI_SLUG"], "live": {"want": {"market_id": "101", "index_set": 1}}}
                self.assertIsNone(await bot.live_unexplained(trade))
                self.assertIn("预挂", bot.live_positions_busy)

    async def test_nor_with_a_new_file_in_its_place(self):
        """As the notice advises: PREOPEN_DB on a new name. The old file's fills are on no record any more."""
        with tempfile.TemporaryDirectory() as folder:
            store = m.Store(":memory:")
            bot = await self.start(damage(folder + "/bad.sqlite3"), store=store)
            self.assertIsNone(bot.preopen)
            self.assertEqual(store.get(bot.PREOPEN_BLIND), {"down": NOW})
            bot.market.now += 45_000
            await bot.preopen_apply()  # (each new try: the first one's time stands)
            self.assertEqual(store.get(bot.PREOPEN_BLIND), {"down": NOW})
            bot = await self.start(folder + "/new.sqlite3", store=store)
            self.assertIsNotNone(bot.preopen)
            until = bot.market.now_ms() + bot.PREOPEN_BLIND_MS
            self.assertEqual(store.get(bot.PREOPEN_BLIND), {"until": until})
            self.assertEqual(await self.look(bot, await self.order(bot)), 0.0)
            self.assertEqual(bot.preopen_fills_unknown(), "预挂的账本换过新文件，旧账本里的成交不在记录里")
            self.assertGreaterEqual(bot.PREOPEN_BLIND_MS, bot.LIVE_LATE_FILLS_WINDOW_MS + 2 * m.DAY_MS)
            # started again meanwhile: the same time, not pushed on
            bot.market.now = NOW + 3_600_000
            bot.preopen_blind_note(False)
            self.assertEqual(store.get(bot.PREOPEN_BLIND)["until"], until)
            bot.preopen_blind_note(True)  # (the new file has records of its own by then: they are not the old one's)
            self.assertEqual(store.get(bot.PREOPEN_BLIND)["until"], until)
            # past it nothing of the old file can be taken for a late fill: as ever, and the note goes with the next start
            bot.market.now = until
            self.assertEqual(bot.preopen_fills_unknown(), "")
            bot.preopen_blind_note(True)
            self.assertIsNone(store.get(bot.PREOPEN_BLIND))

    async def test_the_note_with_the_mode_switched_off(self):
        """Off, the file is still read: for what the mode left on the book (preopen_left), for its fills (side_filled)."""
        with tempfile.TemporaryDirectory() as folder:
            store = m.Store(":memory:")
            bot = await self.start(damage(folder + "/bad.sqlite3"), store=store, mode="off")
            self.assertEqual(set(store.get(bot.PREOPEN_BLIND)), {"down"})
            bot = await self.start(folder + "/new.sqlite3", store=store, mode="off")
            P.Ledger(folder + "/new.sqlite3").close()  # (an empty one; no file at all is no ledger either)
            self.assertEqual(bot.preopen_left(), (0, 0))
            self.assertEqual(set(store.get(bot.PREOPEN_BLIND)), {"until"})
            # its records read again by the same process: nothing is unknown any more
            path = folder + "/later.sqlite3"
            bot = await self.start(damage(path), store=m.Store(":memory:"), mode="off")
            self.assertIn("not a database", bot.preopen_unseen())
            bot.preopen_filled()
            self.assertEqual(bot.preopen_fills_unknown(), "预挂的账本读不出来（file is not a database）")
            pathlib.Path(path).unlink()
            self.ledger(path)
            bot.preopen_left(); bot.preopen_filled()
            self.assertEqual((bot.preopen_unseen(), bot.preopen_fills_unknown(), bot.store.get(bot.PREOPEN_BLIND)), ("", "", None))
            # and damaged under a running process: the fills' own read says so, whatever the last look said
            oid = await self.order(bot)
            damage(path)
            self.assertEqual(await self.look(bot, oid), 0.0)
            self.assertIn("预挂的账本读不出来（", bot.preopen_fills_unknown())

    async def test_one_failed_read_of_the_new_file_ends_nothing(self):
        """A database locked for a moment, days after the change: the new file's own records read again are not the old one's — the note was gone
        with them, and that mode's ten shares were booked onto the original strategy's order."""
        for mode in ("on", "off"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                store = m.Store(":memory:")
                await self.start(damage(folder + "/bad.sqlite3"), store=store, mode=mode)
                bot = await self.start(folder + "/new.sqlite3", store=store, mode=mode)
                until = NOW + bot.PREOPEN_BLIND_MS
                self.assertEqual(store.get(bot.PREOPEN_BLIND), {"until": until})
                P.Ledger(folder + "/new.sqlite3").close()
                self.ledger_other(folder + "/new.sqlite3")
                with mock.patch.object(P, "Ledger", side_effect=sqlite3.OperationalError("database is locked")), \
                        mock.patch.object(P, "read_rows", side_effect=sqlite3.OperationalError("database is locked")):
                    bot = await self.start(folder + "/new.sqlite3", store=store, mode=mode)
                    self.assertEqual((store.get(bot.PREOPEN_BLIND), bot.preopen_fills_unknown()[:8]), ({"until": until, "down": NOW}, "预挂的账本打不开"))
                bot = await self.start(folder + "/new.sqlite3", store=store, mode=mode)
                self.assertEqual((store.get(bot.PREOPEN_BLIND), bot.preopen_fills_unknown()), ({"until": until}, "预挂的账本换过新文件，旧账本里的成交不在记录里"))
                self.assertEqual(await self.look(bot, await self.order(bot)), 0.0)
                # damaged as well, and replaced: counted from the second change
                bot.market.now = NOW + 3_600_000
                bot.preopen_blind_note(None); bot.preopen_blind_note(False)
                self.assertEqual(store.get(bot.PREOPEN_BLIND), {"until": until + 3_600_000})
                # its time over while the file does not read: that alone is left
                bot.market.now = until + 3_600_000
                bot.preopen_blind_note(None)
                self.assertEqual(store.get(bot.PREOPEN_BLIND), {"down": bot.market.now})

    def ledger_other(self, path: str) -> None:
        """A record of the new file's own, on another market: nothing to do with the ten shares."""
        led = P.Ledger(path)
        led.conn.execute("INSERT INTO pairs VALUES (?, ?)", ("w2", json.dumps({
            "slug": "w2", "key": "BTC-15M", "market_id": "777", "start_ms": NOW - 600_000, "expires": NOW // 1000 - 500, "price": 0.49, "shares": 10, "accounted": True,
            "orders": {"up": {"index_set": 1, "filled": 0.0, "state": "removed", "id": "19", "hash": "0x19", "finalized": True}}})))
        led.conn.commit(); led.conn.close()

    async def test_a_ledger_whose_records_are_all_archived_is_the_old_one(self):
        with tempfile.TemporaryDirectory() as folder:  # (the mode off: only the file is read)
            store, path = m.Store(":memory:"), folder + "/archived.sqlite3"
            led = P.Ledger(path)
            led.conn.execute("CREATE TABLE IF NOT EXISTS archive (slug TEXT PRIMARY KEY, body TEXT)")
            led.conn.execute("INSERT INTO archive (slug, body) VALUES (?, ?)", ("w0", json.dumps({"slug": "w0"})))
            led.conn.commit(); led.conn.close()
            with mock.patch.object(P, "read_rows", side_effect=sqlite3.OperationalError("database is locked")):
                bot = await self.start(path, store=store, mode="off")
            self.assertEqual(set(store.get(bot.PREOPEN_BLIND)), {"down"})
            self.assertEqual((bot.preopen_left(), store.get(bot.PREOPEN_BLIND)), ((0, 0), None))
        with tempfile.TemporaryDirectory() as folder:
            store = m.Store(":memory:")
            await self.start(damage(folder + "/bad.sqlite3"), store=store)
            with mock.patch.object(P.Ledger, "archive_count", lambda ledger: 812):
                bot = await self.start(folder + "/archived.sqlite3", store=store)
            self.assertEqual((len(bot.preopen.ledger.rows), bot.preopen.ledger.archived_count, store.get(bot.PREOPEN_BLIND)), (0, 812, None))

    async def test_a_holdings_average_price_is_not_taken_while_blind(self):
        """An adopted fill's cost is put right by the position's average price — the average of that mode's shares too, unknown now."""
        with tempfile.TemporaryDirectory() as folder:
            bot = await self.start(folder + "/empty.sqlite3")
            oid = await self.order(bot)
            await self.look(bot, oid)
            trade = self.record(bot, oid)
            self.assertTrue(trade["live"].pop("adopted_price_fixed", True))
            trade["price"] = 0.10
            bot.store.put(bot.PREOPEN_BLIND, {"down": NOW})
            await self.look(bot, oid, minutes=3, since=NOW + 1_200_000)
            self.assertAlmostEqual(self.record(bot, oid)["price"], 0.10)
            bot.store.delete_keys([bot.PREOPEN_BLIND])
            await self.look(bot, oid, minutes=3, since=NOW + 1_500_000)
            self.assertGreaterEqual(self.record(bot, oid)["price"], 0.49)

    async def test_the_old_file_back_is_as_ever(self):
        with tempfile.TemporaryDirectory() as folder:
            store = m.Store(":memory:")
            await self.start(damage(folder + "/bad.sqlite3"), store=store)
            self.ledger(folder + "/good.sqlite3")
            bot = await self.start(folder + "/good.sqlite3", store=store)
            self.assertEqual((store.get(bot.PREOPEN_BLIND), bot.preopen_fills_unknown()), (None, ""))
            self.assertEqual(await self.look(bot, await self.order(bot)), 0.0, "its records explain them")
            # damaged again after the new file: noted anew
            bot.preopen_blind_note(None); bot.preopen_blind_note(False)
            bot.preopen_blind_note(None)
            self.assertEqual(set(store.get(bot.PREOPEN_BLIND)), {"until", "down"})

    async def test_a_late_fill_that_is_one_is_booked_as_ever(self):
        with tempfile.TemporaryDirectory() as folder:
            bot = await self.start(folder + "/empty.sqlite3")
            self.assertIsNone(bot.store.get(bot.PREOPEN_BLIND), "a first start's empty ledger is no damaged one")
            with mock.patch.object(bot.store, "get", side_effect=m.sqlite3.OperationalError("database is locked")):
                bot.preopen_blind_note(None); bot.preopen_blind_note(False)  # (a note that cannot be kept stops no start)
            self.assertAlmostEqual(await self.look(bot, await self.order(bot)), 10.0)

    async def test_the_orders_own_record_still_counts(self):
        """Blind to the other mode's fills, what the order's own record shows is no guess: booked."""
        with tempfile.TemporaryDirectory() as folder:
            bot = await self.start(damage(folder + "/bad.sqlite3"))
            oid = await self.order(bot)
            api = bot.live.api
            plain = api.order

            async def order(order_id, *args, **kw):
                row = await plain(order_id, *args, **kw)
                return {**row, "amountFilled": str(10 * WEI)} if row and str(row.get("id")) == oid else row
            api.order = order
            self.assertAlmostEqual(await self.look(bot, oid), 10.0)


class CommandTests(unittest.IsolatedAsyncioTestCase):
    """What the safe mode cannot do is refused with the reason, at once; nothing is lifted by it."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")

    async def test_a_claim_and_an_approval_are_refused_at_once(self):
        bot = safe_bot()
        await bot.live_prepare()
        bot.reference_tasks = {"running": None}  # (the loops are up: a long command is answered later, "领取中" first)
        sent = []
        bot.live.chain.set_approvals = lambda *a, **k: sent.append(a)
        for words in (("redeem",), ("approve",)):
            text = str(await bot.cmd_live(asked(*words)))
            self.assertTrue(text.startswith("❌ "), text)
            self.assertIn("安全模式", text)
        for words, reply in ((("redeem", "check"), "领取自检中，结果随后发来"), (("redeem", "forget", "1"), "清除记录中，结果随后发来")):
            self.assertEqual(await bot.cmd_live(asked(*words)), reply, "reads take their time as ever")
        await asyncio.gather(*(t for t in asyncio.all_tasks() if t.get_name().startswith("live-redeem")))
        self.assertIn("/live redeem check 只读，可以用", await bot.live_action("redeem", [], NOW))
        self.assertFalse((await bot.control_action({"action": "redeem"}))["ok"])
        self.assertEqual((bot.live.chain.redeemed, sent), ([], []))
        report = await bot.live_action("redeem", ["check"], NOW)
        self.assertIn("自动领取：安全模式里先不领，恢复后照常\n⚠️ 现在是安全模式：自动领取和 /live redeem 都先停，下面只供查看", report)
        self.assertIn("结论：", report, "it looks all the same")
        self.assertFalse(bot.config.live_auto_redeem)

    async def test_a_resume_lifts_nothing(self):
        bot = safe_bot()
        await bot.live_prepare()
        await bot.live_action("pause", ["午休"], NOW)
        kept = {k: bot.store.get(k) for k in ("live:paused", "preopen:paused", "live:killed")}
        self.assertTrue(kept["live:paused"])
        self.assertIn("恢复不了下单，之前的暂停或停机也没有解除", await bot.live_action("resume", [], NOW))
        self.assertFalse((await bot.control_action({"action": "resume", "paused": kept["live:paused"], "killed": ""}))["ok"])
        self.assertIn("预挂恢复不了，之前的暂停也没有解除", str(await bot.cmd_preopen(m.Request("/preopen", ["resume"], ADMIN, 0, ADMIN))))
        self.assertEqual({k: bot.store.get(k) for k in kept}, kept)
        # as configured both lift it
        plain = bot_of(m.Config.from_env({**ENV, **TRADER, **QUIET}), store=bot.store)
        await plain.live_prepare()
        self.assertIn("/live", await plain.live_action("resume", [], NOW) + "/live")
        self.assertFalse(plain.store.get("live:paused"))

    async def test_the_mode_is_never_said_to_be_the_one_asked_for(self):
        """LIVE=on saved, the safe mode's own pause in force: "/live mode pause" was answered 已经是 pause — and once the variable was put
        right the bot traded again."""
        bot = safe_bot()
        await bot.live_prepare()
        self.assertEqual(bot.config.live_mode, "pause")
        for word in ("pause", "off", "on"):
            self.assertEqual(await bot.live_set_mode(word), "❌ " + m.SAFE_NO_SAVE + "。想在改对以后也先不下单，发 /live pause")
        self.assertTrue(await bot.live_action("pause", [], NOW))
        after = bot_of(m.Config.from_env({**ENV, **TRADER, **QUIET}), store=bot.store)
        self.assertTrue(after.live_paused(), "that one holds")
        self.assertIn("已经是 on", await after.live_set_mode("on"))


class StateFileTests(unittest.TestCase):
    """STATE_DB, as it is typed in Railway."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.env = {k: v for k, v in {**ENV, **QUIET}.items() if k not in ("STATE_DB", "PREOPEN_DB")}

    def start(self, path: str, **env) -> m.Config:
        return m.start_config({**self.env, "STATE_DB": path, **env})

    def test_where_no_file_can_be_kept(self):
        (self.folder / "bot.sqlite3").write_text("x")
        example = "要写到文件，例如 /data/bot.sqlite3"
        for path, why in (("", f"是空的：{example}"), ("  ", f"是空的：{example}"), (str(self.folder), f"填的是一个文件夹：{example}"), (f"{self.folder}/", f"填的是一个文件夹：{example}"),
                          (f" {self.folder} ", f"填的是一个文件夹：{example}"), (f"{self.folder}/new/", f"填的是一个文件夹：{example}"),
                          (f"{self.folder}/bot.sqlite3/x.sqlite3", f"前半段（bot.sqlite3）是一个文件，不是文件夹：{example}"),
                          (f"{self.folder}/bot.sqlite3/a/x.sqlite3", f"前半段（bot.sqlite3）是一个文件，不是文件夹：{example}")):
            config = self.start(path)
            self.assertEqual((config.safe, config.safe_names, config.db_path), (f"STATE_DB：{why}", ("STATE_DB",), "./data/bot.sqlite3"), path)
            said = m.safe_text(config, "机器人认不出账户上哪些挂单是自己的")
            self.assertIn(f"• STATE_DB：{why}\n", said)
            self.assertIn("控制台保存过的设置和交易记录都在原来的数据库里，现在读不到，改对后照旧。", said)
            self.assertNotIn("会全部撤掉", said)
            with self.assertRaises(ValueError) as caught:  # (a one-off run: --check, --live-check …)
                m.Config.from_env({**self.env, "STATE_DB": path})
            self.assertEqual(str(caught.exception), f"STATE_DB {why}")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["bot.sqlite3"], "nothing made")

    def test_what_is_a_place_for_one(self):
        (self.folder / "empty.sqlite3").touch()
        for path in (f"{self.folder}/bot.sqlite3", f"{self.folder}/not/there/yet/bot.sqlite3", f"{self.folder}/empty.sqlite3", ":memory:", "./data/bot.sqlite3", "bot.sqlite3"):
            for typed in (path, f" {path}\n"):  # (blanks round a pasted value are none of it: one alone was a file of that name)
                config = self.start(typed)
                beside = ":memory:" if path == ":memory:" else str(pathlib.Path(path).with_suffix(".preopen.sqlite3"))
                self.assertEqual((config.safe, config.db_path, config.preopen.db), ("", path, beside), typed)
        self.assertEqual(m.Config.from_env(self.env).db_path, "./data/bot.sqlite3", "not set")

    def test_records_kept_under_a_name_with_blanks(self):
        """A value with a line's end pasted along: the versions before opened a file of that very name, and it is the one with the records.
        It is read on — the plain name beside it was a new, empty one, every setting saved and every order's record gone from view."""
        plain, typed = f"{self.folder}/bot.sqlite3", f"{self.folder}/bot.sqlite3\n"
        self.assertEqual(self.start(typed).db_path, plain, "none of either: the name that was meant")
        store = m.Store(typed)
        store.put("control:env", {"LIVE": "pause"})
        store.close()
        for beside in (False, True):
            if beside:
                m.Store(plain).close()
            config = self.start(typed)
            self.assertEqual((config.safe, config.db_path, config.preopen.db), ("", typed, f"{self.folder}/bot.preopen.sqlite3"), beside)
            self.assertEqual(m.Config.from_env({**self.env, "STATE_DB": typed}).db_path, typed, "read again with every setting saved: the same")
            store = m.Store(config.db_path)
            self.assertEqual(store.get("control:env"), {"LIVE": "pause"})
            store.close()
        self.assertEqual((self.start(plain).db_path, self.start(f" {plain}").db_path), (plain, plain))
        (self.folder / "bot.sqlite3 ").mkdir()
        self.assertEqual(self.start(f"{plain} ").db_path, plain, "a folder of that name holds no records")

    def test_a_disk_that_does_not_answer(self):
        """...is no wrong variable: no safe mode till somebody deploys again. That start fails where the file is opened, and the next is tried."""
        path, real = f"{self.folder}/vol/bot.sqlite3", os.stat
        for code in (errno.EIO, errno.EACCES, errno.ESTALE):
            def stat(at, *a, **k):
                if str(at).startswith(f"{self.folder}/vol"):
                    raise OSError(code, os.strerror(code), str(at))
                return real(at, *a, **k)
            with mock.patch.object(os, "stat", stat):
                for typed in (path, f"{path}\n"):
                    config = self.start(typed)
                    self.assertEqual((config.safe, config.db_path), ("", path), (errno.errorcode[code], typed))
                    self.assertEqual(m.Config.from_env({**self.env, "STATE_DB": typed}).db_path, path)

    def test_a_file_that_is_no_database(self):
        good, other = str(self.folder / "bot.sqlite3"), str(self.folder / "notes.txt")
        m.Store(good).close()
        pathlib.Path(other).write_text("a note of some kind, longer than a header")
        self.assertEqual((self.start(good).safe, m.state_other(good), m.state_other(f"{self.folder}/none"), m.state_other(str(self.folder))), ("", "", "", ""))
        why = "填的文件（notes.txt）不是数据库：填错了文件，或者文件坏了"
        config = self.start(other)
        self.assertEqual((config.safe, config.safe_names, config.db_path), (f"STATE_DB：{why}", ("STATE_DB",), "./data/bot.sqlite3"))
        # beside another variable that is wrong: each named; what reads is kept
        config = self.start(other, POLL_SECONDS="abc", LIVE_MAX_ORDER_USD="77", PREOPEN_DB=f"{self.folder}/p.sqlite3")
        self.assertEqual((config.safe_names, config.safe.split("\n")[-1], config.live_max_order_usd, config.preopen.db),
                         (("POLL_SECONDS", "STATE_DB"), f"STATE_DB：{why}", 77.0, f"{self.folder}/p.sqlite3"))
        self.assertEqual(sorted(self.start(str(self.folder), POLL_SECONDS="abc").safe_names), ["POLL_SECONDS", "STATE_DB"])
        self.assertEqual(pathlib.Path(other).read_text(), "a note of some kind, longer than a header", "left as it is")

    def test_the_program(self):
        """main() with a folder for a file: a bot in its safe mode, its records in the default place; the exit its own."""
        made, here = [], os.getcwd()

        async def run_out(bot, over):
            made.append((type(bot).__name__, bot.config.safe_names, bot.store.path))
            return 0
        port = {"WEB_PORT": "0"}
        with mock.patch.dict(os.environ, {**self.env, **port, "STATE_DB": str(self.folder)}, clear=True), mock.patch.object(m, "run_out", run_out), \
                mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"):
            os.chdir(self.folder)
            try:
                self.assertEqual(m.main(), 0)
            finally:
                os.chdir(here)
        self.assertEqual(made, [("LiveBot", ("STATE_DB",), "./data/bot.sqlite3")])


class SettingTests(unittest.TestCase):
    def test_a_pasted_key_is_quoted_nowhere(self):
        """Every setting given a private key, an API key or a wallet's recovery phrase, meant for the row beside it — or for none: at most
        six characters of it are said."""
        api_key, refused = "b54c8a1e-9d1f-4f7e-8a11-0c0f0e0d0c0b", 0
        phrase = "legal winner thank year wave sausage worth useful legal winner thank yellow"  # (BIP-39's own published example)
        words = set(phrase.split())
        for value in (KEY, KEY[2:], api_key, f"HSI={KEY}", f"{KEY} ", phrase, phrase.replace(" ", ",")):
            pieces = {p[i:i + 8].lower() for p in (KEY[2:], api_key, phrase) for i in range(len(p) - 7)}
            for name in S.every_key():
                env = {**ENV, name: value}
                try:
                    m.Config.from_env(env)
                    continue
                except Exception as error:
                    config = m.safe_config(env, error)
                refused += 1
                with self.subTest(name=name, value=value):
                    said = (config.safe + m.safe_text(config) + config.safe_head).lower()
                    self.assertFalse([p for p in pieces if p in said], said[:300])
                    self.assertLessEqual(len([w for w in words if w in said]), 3, said[:300])
                    self.assertIn(name, config.safe_names)
        self.assertGreater(refused, 700)

    def test_a_slip_in_a_list_is_named_a_dozen_are_not(self):
        why = lambda value: safe_of({**ENV, "SOURCES_OFF": value}).safe
        self.assertTrue(why("eastmony").endswith("（不认识：eastmony）"), why("eastmony"))
        self.assertTrue(why("a,b,c").endswith("（不认识：a、b、c）"))
        self.assertTrue(why("a,b,c,d").endswith("（有 4 个不认识）"))

    def test_what_is_cut_and_what_stays(self):
        veil = m.safe_veil
        self.assertEqual(veil(f"格式错误：{KEY}（应为 HSI=x）", KEY), "格式错误：0x9c4f…（应为 HSI=x）")
        self.assertEqual(veil(f"不支持：{KEY.upper()}", KEY), "不支持：0X9C4F…", "said in capitals: the same piece")
        for said, value in (("one two three four five", "a One Two Three Four Five b"), ("One Two Three Four Five", "a one two three four five b")):
            self.assertEqual(veil(f"不支持：{said}", value), f"不支持：{said[:6]}…", "words with their spaces, however either is written")
        self.assertEqual(veil(f"错误：{KEY[2:]}"), "错误：9c4f1e…", "nobody's value: any long run")
        for text in ("PREOPEN_CARD_MAX_DAILY_LOSS_USD 必须是数字", "现在撤单 3、到期 20", "日期格式应为 YYYY-MM-DD：2027-02-30", ""):
            self.assertEqual(veil(text, "2027-02-30", "3"), text)
        self.assertEqual(m.safe_why("X", ValueError(f"X 不支持：{KEY}"), KEY), "不支持：0x9c4f…")

    def test_nor_in_the_last_line_of_a_run_that_refuses(self):
        said = []
        env = {k: v for k, v in ENV.items() if k != "PREDICT_PRIVATE_KEY"} | {"HOLIDAYS_HK": KEY, "LIVE": "off"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", ["main.py", "--check"]), mock.patch.object(m.logging, "basicConfig"), \
                mock.patch.object(m.LOG, "error", lambda text, *args: said.append(text % args)):
            self.assertEqual(m.main(), 1)
        self.assertEqual(len(said), 1)
        self.assertIn("HOLIDAYS_HK", said[0])
        self.assertNotIn(KEY[2:12], said[0])

    def test_a_port_beside_a_web_port_is_not_read(self):
        read = lambda **env: m.Config.from_env({**ENV, **env}).web_port
        self.assertEqual((read(PORT="70000", WEB_PORT="8080"), read(PORT="tcp://10.0.0.1:80", WEB_PORT="8080"), read(PORT="8080"), read(PORT="8080", WEB_PORT="0"), read()), (8080, 8080, 8080, 0, 0))
        self.assertEqual(safe_of({**ENV, "PORT": "70000"}).safe_names, ("PORT",))
        self.assertEqual(safe_of({**ENV, "WEB_PORT": "x", "PORT": "8080"}).safe_names, ("WEB_PORT",))
        self.assertEqual(safe_of({**ENV, "WEB_PORT": "x", "PORT": "8080"}).web_port, 8080, "the page stays reachable: without it, PORT is what counts")

    def test_the_accounts_data_stays_locked(self):
        """The key, the account or the control key does not read: none of them is in force, and the page's link alone opened the settings and records."""
        locked = lambda config: m.WebServer(m.Bot(config, m.Store(":memory:"), S.FM(NOW), Chat()), 0, "t" * 20).account_private()
        for name, value in (("PREDICT_PRIVATE_KEY", "0x12"), ("PREDICT_ACCOUNT", "0x12"), ("PREDICT_CHAIN_ID", "bsc")):
            config = safe_of({**ENV, name: value})
            self.assertEqual(config.live_key, "")
            self.assertTrue(locked(config), name)
        plain = {k: v for k, v in ENV.items() if k not in {"PREDICT_PRIVATE_KEY", "PREDICT_ACCOUNT", "LIVE"}} | QUIET
        self.assertTrue(locked(safe_of({**plain, "WEB_CONTROL_KEY": "short"})), "its owner had locked it")
        self.assertFalse(locked(safe_of({**plain, "POLL_SECONDS": "abc"})), "no account, no lock: open as configured")
        self.assertFalse(locked(m.Config.from_env(plain)))


# --- the page, in a browser: the mode buttons that can do nothing are off, and ask nothing --------------------------------------------------
BUTTONS_JS = """
async (state) => {
  data = state; key = "abcdefghijkl"; liveOn = false; render();
  const all = [...document.querySelectorAll("#modebtns button")], out = {};
  for (const b of all) out[b.dataset.mode] = {off: b.disabled, why: b.title};
  const toast = () => document.getElementById("toast").textContent;
  for (const v of ["off", "pause", "on"]) {
    switchMode(v);
    await new Promise(r => setTimeout(r, 30));
    const box = document.querySelector(".dlg");
    out[v].asks = !!box; out[v].said = box ? "" : toast();
    if (box) { [...box.querySelectorAll("button")].find(b => b.textContent === "取消").click(); await new Promise(r => setTimeout(r, 300)); }
  }
  return out;
}
"""


def in_the_browser() -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        if os.environ.get("REQUIRE_BROWSER"):
            raise
        print("SAFE_EDGES_PAGE skipped (no playwright)")
        return
    env = {**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}
    payload = lambda config: json.loads(json.dumps(bot_of(config).control_payload(), default=str))
    states = {"safe": payload(safe_of({**env, "POLL_SECONDS": "abc"})), "shut": payload(m.Config.from_env({**env, "LIVE": "pause", "LIVE_TRADING_ALLOWED": "off"})),
              "plain": payload(m.Config.from_env({**env, "LIVE": "pause"}))}
    L.orders_shut("")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            tab = browser.new_page(viewport={"width": 390, "height": 900})
            errors = []
            tab.on("pageerror", lambda e: errors.append(str(e)))
            tab.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=m.CONTROL_PAGE) if route.request.resource_type == "document" else route.abort())
            tab.goto("http://127.0.0.1:9/w/x/control")
            seen = {name: tab.evaluate(BUTTONS_JS, state) for name, state in states.items()}
            assert not errors, errors
            safe, shut, plain = seen["safe"], seen["shut"], seen["plain"]
            word = "安全模式里不能切换：先在 Railway 把填错的变量改对"
            assert all(safe[v]["off"] and safe[v]["why"] == word and not safe[v]["asks"] for v in safe), safe
            assert word in safe["on"]["said"] and word in safe["off"]["said"], safe
            word = "部署变量 LIVE_TRADING_ALLOWED=off：在 Railway 改成 on 并重新部署后才能切到 on"
            assert shut["on"]["off"] and shut["on"]["why"] == word and not shut["on"]["asks"] and word in shut["on"]["said"], shut
            assert not shut["off"]["off"] and shut["off"]["why"] == "" and shut["off"]["asks"], shut
            assert not any(plain[v]["off"] or plain[v]["why"] for v in plain) and plain["on"]["asks"] and plain["off"]["asks"] and not plain["pause"]["asks"], plain
        finally:
            browser.close()
    print("SAFE_EDGES_PAGE_OK")


if __name__ == "__main__":
    result = unittest.main(exit=False, argv=[sys.argv[0]], warnings="ignore").result
    if not result.wasSuccessful():
        raise SystemExit(1)
    in_the_browser()
    print("SAFE_EDGES_OK")
