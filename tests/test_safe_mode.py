"""1.155.44 (the full review of 1.155.42, P1-003): what is wrong at the start stops that part alone.

A variable typed wrong in Railway, or a pre-open ledger file that does not open, ended the whole bot at the start — "启动失败" in Railway's
log alone, the process started again into the same failure for as long as nobody looked, and the orders it had on Predict's book resting
on with nobody to withdraw them. Now:
- a variable that does not read (or a token Telegram refuses) starts the bot in its safe mode: that variable is left out and named, by
  Telegram and on top of the control page; no order leaves the process whatever LIVE, the page or a command says; what rests is
  withdrawn; nothing can be saved meanwhile, and nothing saved is lost;
- the key, the account or the chain wrong: no account is opened at all;
- a pre-open ledger file that does not open stops that mode alone: the rest runs, the reason and the way out are told, the start is
  tried again by itself;
- a one-off run (--check, --live-check, --approve …) refuses as it did.

Run: python tests/test_safe_mode.py
"""
import asyncio
import contextlib
import logging
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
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
import test_preopen as tp  # (its fakes: the controller, the API, a market)

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, world, FakeApi, FakeChain, FM, market_json = (T[k] for k in ("make_bot", "step", "hsi", "NOW", "world", "FakeApi", "FakeChain", "FM", "market_json"))
ADMIN = 4242
TOKEN = "123456789:" + "A" * 35
ENV = {"TELEGRAM_BOT_TOKEN": TOKEN, "ADMIN_USER_ID": str(ADMIN), "PREDICT_PRIVATE_KEY": "0x" + "1" * 64, "PREDICT_ACCOUNT": "0x" + "2" * 40, "PREDICT_API_KEY": "k",
       "LIVE": "on", "PREOPEN_15M": "on", "RULE_TAKER": "on", "SIM": "on", "PREDICT": "on", "STATE_DB": ":memory:", "PREOPEN_DB": ":memory:",
       "WEB_CONTROL_KEY": "abcdefghijkl", "PATH": "/usr/bin", "HOME": "/root"}
# test_trading's own trader (make_bot): a card at fair 70¢ over a 55 / 58 book places an order at the first step
TRADER = {"PREDICT_PRIVATE_KEY": T["KEY"], "PREDICT_ACCOUNT": "", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_PORT": "8080", "SIM_WAYS": "maker", "SIM_MARKETS": "all", "SIM_MAKER_MIN_BID": "0",
          "SIM_MAKER_EXIT_CENTS": "0", "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off", "SIM_MAKER_SPREAD_CENTS": "10", "SIM_TAKER_MAX_SHARES": "0",
          "LIVE_MAX_ORDER_USD": "100", "LIVE_MAX_OPEN_USD": "250", "LIVE_MAX_DAILY_LOSS_USD": "50"}
WRONG = ("abc", "-1", "99999999999999999999", "关", "x=y=z", "nan", "1e400", "£ 5")
logging.getLogger("tg-bot").setLevel(logging.CRITICAL)


class Chat:
    """Telegram: (chat, text) of each message that arrived; ``refused``: its answer to anything asked with this token; ``down``: out of reach."""
    def __init__(self, refused=None, down=None, webhook=""):
        self.sent, self.calls, self.refused, self.down, self.webhook, self.shut, self.tried = [], [], refused, down, webhook, False, 0

    async def call(self, method, payload=None, timeout=15):
        self.calls.append(method)
        if fault := self.down or self.refused:
            raise fault
        if method == "getWebhookInfo": return {"url": self.webhook}
        if method == "getMe": return {"username": "SafeBot"}
        if method == "getUpdates":
            await asyncio.sleep(0.02)
            return []
        return True

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.tried += 1
        if fault := self.down or self.refused:
            raise fault
        self.sent.append((chat, text))


class Market(m.Binance):
    """Binance for a whole run: nothing asked of the network."""
    def now_ms(self): return NOW
    async def sync_clock(self): pass
    async def prices(self): return {}
    async def get(self, path, **p): return []


def every_key() -> list[str]:
    """Every setting the bot reads, out of the code itself: the control page's, those asked of the environment by name, and every quoted
    name with an underscore (a few more than there are — what nothing reads, nothing refuses). Not out of .env.example: the Docker
    image, which runs this before every deploy, holds the code and tests/ alone. Where the template is, its names are all among them."""
    code = "\n".join((ROOT / f"{name}.py").read_text(encoding="utf-8") for name in ("main", "live", "preopen", "rules"))
    keys = {*m.CONTROL_KEY_SET, *re.findall(r'"([A-Z][A-Z0-9]*_[A-Z0-9_]+)"', code), *re.findall(r'\b(?:e|env)\.get\(\s*"([A-Z][A-Z0-9_]+)"', code),
            *re.findall(r'(?:bounded_int|parse_bounded|parse_float|parse_choice)\((?:e|env),\s*"([A-Z][A-Z0-9_]+)"', code)} - {m.SAFE_ENV}
    if (template := ROOT / ".env.example").exists():
        missed = set(re.findall(r"(?m)^#?\s*([A-Z][A-Z0-9_]{2,})=", template.read_text(encoding="utf-8"))) - keys
        assert not missed, f"in .env.example, but not found in the code: {sorted(missed)}"
    return sorted(keys)


def safe_of(env: dict) -> m.Config:
    """The safe mode's settings for ``env``, which must not read."""
    try:
        m.Config.from_env(env)
    except Exception as error:
        return m.safe_config(env, error)
    raise AssertionError(f"this environment reads: {env}")


def bot_of(config: m.Config, store=None, api=None, chat=None) -> L.LiveBot:
    bot = L.LiveBot(config, store or m.Store(":memory:"), FM(NOW), chat or Chat())
    bot.live.api, bot.live.chain = api or FakeApi(), FakeChain()
    bot.live.api.markets.setdefault("101", market_json("101"))
    bot.live_market_filter = False
    bot.sim_markets = lambda now: world["markets"]
    return bot


def safe_bot(wrong: dict | None = None, **kw) -> L.LiveBot:
    return bot_of(safe_of({**ENV, **TRADER, "PREOPEN_15M": "off", "RULE_TAKER": "off", **(wrong or {"POLL_SECONDS": "abc"})}), **kw)


class SettingsTests(unittest.TestCase):
    """Which variable is said to be wrong, and what the safe mode's settings are."""

    def test_each_wrong_variable_is_the_one_named(self):
        m.Config.from_env(ENV)  # (the environment without a fault reads)
        refused = 0
        for key in every_key():
            for value in WRONG:
                env = {**ENV, key: value}
                try:
                    m.Config.from_env(env)
                    continue
                except Exception as error:
                    config = m.safe_config(env, error)
                refused += 1
                with self.subTest(key=key, value=value):
                    self.assertEqual(config.safe_names, (key,), config.safe)
                    self.assertFalse(config.live_allowed or config.live_mode == "on" or config.live_auto_redeem)
                    self.assertNotIn("invalid literal", config.safe)
                    self.assertNotIn("could not convert", config.safe)
        self.assertGreater(refused, 1000, "(the sweep still finds the settings)")

    def test_several_wrong_at_once_are_all_named(self):
        for wrong, named in (({"POLL_SECONDS": "abc", "FX_RATES": "abc"}, {"POLL_SECONDS", "FX_RATES"}),
                             ({"PREOPEN_POLL_SECONDS": "£5", "BSC_RPC_URL": "ftp://x", "ADMIN_USER_ID": "@me"}, {"PREOPEN_POLL_SECONDS", "BSC_RPC_URL", "ADMIN_USER_ID"}),
                             ({"RULE_LEAD_MINUTES": "关", "PREDICT_TRADE_USD": "£ 5"}, {"RULE_LEAD_MINUTES", "PREDICT_TRADE_USD"}),
                             ({"PREOPEN_BTC5_DEEP_LEVELS": "nan", "PREOPEN_WEEKEND_MARKETS": "£ 5"}, {"PREOPEN_BTC5_DEEP_LEVELS", "PREOPEN_WEEKEND_MARKETS"}),
                             ({"PREDICT_PRIVATE_KEY": "x", "PORT": "http"}, {"PREDICT_PRIVATE_KEY", "PORT"})):
            with self.subTest(wrong=wrong):
                config = safe_of({**ENV, **wrong})
                self.assertEqual(set(config.safe_names), named, config.safe)
                self.assertEqual(len(config.safe.split("\n")), len(named))

    def test_one_that_needs_anothers_value_waits_for_it(self):
        """Two hundred seconds before the start reads only beside an entry limit of four hundred — which comes after it: neither is wrong."""
        pair = {"PREOPEN_CANCEL_SECONDS": "200", "PREOPEN_ENTRY_SECONDS": "400"}
        with self.assertRaises(ValueError):
            m.Config.from_env({**ENV, "PREOPEN_CANCEL_SECONDS": "200"})
        for wrong in ({"POLL_SECONDS": "abc"}, {"POLL_SECONDS": "abc", "FX_RATES": "abc"}):
            config = safe_of({**ENV, **pair, **wrong})
            self.assertEqual(set(config.safe_names), set(wrong), config.safe)
            self.assertEqual((config.preopen.cancel_seconds, config.preopen.entry_seconds), (200, 400))

    def test_a_number_that_is_none_is_said_in_plain_words(self):
        for key, value, why in (("PREOPEN_POLL_SECONDS", "abc", "必须是数字"), ("PREOPEN_POLL_SECONDS", "nan", "必须是数字"), ("PREOPEN_MAX_OPEN_USD", "£ 5", "必须是数字"),
                                ("PREOPEN_MAX_OPEN_USD", "nan", "必须是数字"), ("PORT", "http", "必须是整数"), ("PORT", "99999", "必须在 0～65535 之间")):
            with self.subTest(key=key, value=value):
                self.assertEqual(safe_of({**ENV, key: value}).safe, f"{key}：{why}")
                with self.assertRaisesRegex(ValueError, f"^{key} {why}$"):  # (a one-off run's message names it too)
                    m.Config.from_env({**ENV, key: value})

    def test_what_is_right_stays_as_configured(self):
        config = safe_of({**ENV, "POLL_SECONDS": "abc", "LIVE_MAX_ORDER_USD": "77", "PREOPEN_MARKETS": "btc,eth", "STATE_DB": "/data/a.sqlite3", "PREOPEN_DB": "/data/b.sqlite3"})
        self.assertEqual((config.live_max_order_usd, config.preopen.markets, config.db_path, config.preopen.db, config.admin_id),
                         (77.0, m.Config.from_env({**ENV, "PREOPEN_MARKETS": "btc,eth"}).preopen.markets, "/data/a.sqlite3", "/data/b.sqlite3", ADMIN))
        self.assertEqual(config.poll, m.Config.from_env(ENV).poll, "the wrong one: its default")

    def test_a_pair_that_goes_against_each_other_is_one_line_with_its_own_figures(self):
        config = safe_of({**ENV, "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "20", "FX_RATES": "abc"})
        self.assertEqual(set(config.safe_names), {"PREOPEN_CANCEL_SECONDS", "PREOPEN_EXPIRY_SECONDS", "FX_RATES"})
        (line,) = [x for x in config.safe.split("\n") if "PREOPEN_CANCEL_SECONDS" in x.partition("：")[0]]
        self.assertIn("现在撤单 3、到期 20", line)

    def test_one_that_goes_with_a_switch_is_named_not_the_switch(self):
        self.assertEqual(safe_of({**ENV, "SIM": "off"}).safe_names, ("SIM",))  # (LIVE=on asks for it)
        self.assertEqual(safe_of({**ENV, "PREDICT": "off"}).safe_names, ("PREDICT",))
        self.assertEqual(safe_of({**ENV, "PREDICT_PRIVATE_KEY": ""}).safe_names, ("LIVE",), "a key that is missing: what asks for it")

    def test_the_identity_wrong_opens_no_account(self):
        for key, value in (("PREDICT_PRIVATE_KEY", "0x12"), ("PREDICT_PRIVATE_KEY", "0" * 64), ("PREDICT_PRIVATE_KEY", "f" * 64), ("PREDICT_ACCOUNT", "0x12"),
                           ("PREDICT_CHAIN_ID", "1"), ("PREDICT_CHAIN_ID", "bsc")):
            with self.subTest(key=key, value=value):
                config = safe_of({**ENV, key: value})
                self.assertEqual(config.safe_names, (key,))
                self.assertEqual((config.live_key, config.live_account, config.live_mode, config.sim, config.preopen.enabled and config.live), ("", "", "off", False, False))
                self.assertIn("撤不了单", m.safe_text(config))
                self.assertNotIn(value, config.safe + m.safe_text(config) if len(value) > 6 else "")
        # (the last one a wallet can have, and the first, are keys)
        for key in (hex(m.SECP256K1_ORDER - 1)[2:], "0x" + "0" * 63 + "1"):
            self.assertEqual(m.Config.from_env({**ENV, "PREDICT_PRIVATE_KEY": key}).safe, "")
        with self.assertRaisesRegex(ValueError, "PREDICT_PRIVATE_KEY 不是有效的私钥"):
            m.Config.from_env({**ENV, "PREDICT_PRIVATE_KEY": hex(m.SECP256K1_ORDER)[2:]})

    def test_the_settings_of_the_safe_mode(self):
        config = safe_of({**ENV, "POLL_SECONDS": "abc"})
        self.assertEqual((config.live_mode, config.live_allowed, config.live_auto_redeem, config.live, config.sim), ("pause", False, False, True, True))
        self.assertEqual(config.live_key, "0x" + "1" * 64, "the account stays: its orders are withdrawn with it")
        self.assertEqual(config.safe_head, "安全模式：不下单（POLL_SECONDS 有问题，在 Railway 改对后自动恢复）")
        self.assertEqual(safe_of({**ENV, "POLL_SECONDS": "abc", "LIVE": "off"}).live_mode, "off", "LIVE=off stays off")
        text = m.safe_text(config)
        for want in ("❗ 有变量填错", "不下单，只开 Telegram、控制台和撤单", "• POLL_SECONDS：必须是整数", "原来挂着的单会全部撤掉。", "已结算的持仓先不领，恢复后照常领。", "Railway", "控制台保存过的设置都还在，安全模式里不能改。"):
            self.assertIn(want, text)
        self.assertNotIn("全部撤掉", m.safe_text(safe_of({**ENV, "POLL_SECONDS": "abc", "LIVE": "off"})), "switched off by the owner: no withdrawal promised")
        # without an account there is none to withdraw from: neither word
        alone = m.safe_text(safe_of({**{k: v for k, v in ENV.items() if not k.startswith("PREDICT_") and k != "LIVE"}, "POLL_SECONDS": "abc"}))
        for word in ("撤不了单", "全部撤掉", "已结算的持仓"):
            self.assertNotIn(word, alone)
        # as configured, nothing of it
        plain = m.Config.from_env(ENV)
        self.assertEqual((plain.safe, plain.safe_names, plain.safe_head, m.safe_text(plain), plain.live_mode, plain.live_allowed), ("", (), "", "", "on", True))

    def test_what_cannot_be_reached_is_said(self):
        """The administrator's own id wrong: no command is obeyed. The console's password wrong: nobody gets in there. Both: neither is offered."""
        said = lambda **wrong: [line for line in m.safe_text(safe_of({**ENV, **wrong})).split("\n") if "谁发都不听" in line or "进不去" in line]
        self.assertEqual(said(POLL_SECONDS="abc"), [])
        self.assertEqual(said(ADMIN_USER_ID="@me"), ["Telegram 命令现在谁发都不听（不知道管理员是谁），控制台照常。"])
        self.assertEqual(said(WEB_CONTROL_KEY="short"), ["控制台现在进不去（口令没生效），用 Telegram 命令。"])
        self.assertEqual(said(ADMIN_USER_ID="@me", WEB_CONTROL_KEY="short"),
                         ["Telegram 命令现在谁发都不听（不知道管理员是谁）。", "控制台现在进不去（口令没生效）。"])

    def test_nobody_but_the_start_makes_it(self):
        with mock.patch.dict(os.environ, {**ENV, m.SAFE_ENV: "POLL_SECONDS：x"}, clear=True):
            self.assertEqual(m.Config.from_env().safe, "", "a variable of that name in Railway does nothing")
            self.assertEqual(m.start_config().safe, "")
        self.assertNotIn(m.SAFE_ENV, m.CONTROL_KEY_SET)

    def test_a_token_that_is_none(self):
        for token in ("", "abc", "1:x"):
            config = m.start_config({**ENV, "TELEGRAM_BOT_TOKEN": token})
            self.assertEqual(config.safe_names, ("TELEGRAM_BOT_TOKEN",))
            with self.assertRaisesRegex(ValueError, "TELEGRAM_BOT_TOKEN"):  # nothing at stake, nobody to tell: as before
                m.start_config({k: v for k, v in ENV.items() if k not in {"PREDICT_PRIVATE_KEY", "LIVE"}} | {"TELEGRAM_BOT_TOKEN": token})
        self.assertEqual(set(m.start_config({**ENV, "TELEGRAM_BOT_TOKEN": "", "POLL_SECONDS": "abc"}).safe_names), {"POLL_SECONDS", "TELEGRAM_BOT_TOKEN"})
        self.assertEqual(m.start_config(ENV).safe, "")

    def test_an_error_no_variable_explains_is_raised(self):
        with mock.patch.object(m.Config, "from_env", side_effect=ValueError("boom")):
            with self.assertRaisesRegex(ValueError, "boom"):
                m.start_config(ENV)

    def test_saved_settings_stay_saved_and_cannot_open_it(self):
        store = m.Store(":memory:")
        # LIVE=on saved over an environment that says off; one saved value that only reads with the variable at fault
        kept = {"LIVE": "on", "PREOPEN_CANCEL_SECONDS": "9", "SIM_SHARES": "33"}
        store.put("control:env", kept)
        config, notes = m.Bot.control_config(safe_of({**ENV, "LIVE": "off", "PREOPEN_EXPIRY_SECONDS": "abc"}), store)
        self.assertEqual((config.live_mode, config.live_allowed, config.sim_shares, bool(config.safe)), ("pause", False, 33.0, True))
        self.assertEqual(notes, [], "not said to be ignored: it is waiting for the variable")
        self.assertEqual(store.get("control:env"), kept, "nothing of it forgotten")
        # the variable put right: as it was
        config, notes = m.Bot.control_config(m.Config.from_env({**ENV, "LIVE": "off", "PREOPEN_EXPIRY_SECONDS": "5"}), store)
        self.assertEqual((config.live_mode, config.live_allowed, config.preopen.cancel_seconds, notes), ("on", True, 9, []))

    def test_python_s_own_words_never_show(self):
        self.assertEqual(m.safe_why("X", ValueError("invalid literal for int() with base 10: 's3cret'")), "填的内容读不懂（格式不对）")
        self.assertEqual(m.safe_why("X", ValueError("X 必须是整数")), "必须是整数")
        self.assertEqual(m.safe_why("X", m.RemoteError("Telegram: Unauthorized")), "Telegram: Unauthorized")

    def test_a_one_off_run_refuses_as_before(self):
        ran = []
        with mock.patch.dict(os.environ, {**ENV, "POLL_SECONDS": "abc"}, clear=True), mock.patch.object(m, "check_market", lambda config: ran.append(config)):
            for option in ("--check", "--diag", "--calib", "--live-check", "--approve"):
                with mock.patch.object(sys, "argv", ["main.py", option]), mock.patch.object(m.logging, "basicConfig"):
                    self.assertEqual(m.main(), 1, option)
        self.assertEqual(ran, [])

    def test_main_starts_the_bot_in_its_safe_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            for wrong, cls in (({"POLL_SECONDS": "abc"}, L.LiveBot), ({"PREDICT_ACCOUNT": "0x12"}, m.Bot), ({"TELEGRAM_BOT_TOKEN": ""}, L.LiveBot)):
                seen = []

                async def run(self):
                    seen.append(self)
                    return 0
                env = {**ENV, "STATE_DB": str(pathlib.Path(folder) / "s.sqlite3"), "PREOPEN_DB": str(pathlib.Path(folder) / "p.sqlite3"), **wrong}
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(m.Bot, "run", run), mock.patch.object(L.LiveBot, "run", run), \
                        mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(m.logging, "basicConfig"):
                    self.assertEqual(m.main(), 0, wrong)
                (bot,) = seen
                self.assertIs(type(bot), cls)
                self.assertEqual(bot.config.safe_names, tuple(wrong))
                self.assertEqual(bot.telegram_shut, "TELEGRAM_BOT_TOKEN" in wrong)
                self.assertEqual(bot.telegram.shut, "TELEGRAM_BOT_TOKEN" in wrong)


class OrderTests(unittest.IsolatedAsyncioTestCase):
    """No order leaves the process; what rests is withdrawn; nothing is saved."""

    def tearDown(self):
        L.orders_shut("")

    async def test_the_one_place_every_order_passes_is_shut(self):
        asked = []

        async def through(fn, *a, **k):
            asked.append(a[0])
            return {"success": True, "data": {}}
        with mock.patch.object(m, "predict_blocking", through):
            bot_of(m.Config.from_env(ENV))
            self.assertEqual(L.ORDERS_SHUT, "")
            api = L.LiveTrader(m.Config.from_env(ENV)).api
            await api.send("POST", "/orders", {}, 5)
            await api.send("POST", "/v2/orders", {}, 5)
            self.assertEqual(len(asked), 2, "as configured both go out")
            bot = safe_bot()
            self.assertIn("安全模式", L.ORDERS_SHUT)
            for path in ("/orders", "/v2/orders", "/v1/orders"):
                with self.assertRaises(L.SendRefused) as refused:
                    await api.send("POST", path, {}, 5)
                self.assertIn("安全模式", str(refused.exception))
            self.assertEqual(len(asked), 2, "nothing handed to the transport")
            for method, path in (("POST", "/orders/remove"), ("POST", "/v2/orders/remove"), ("GET", "/orders?status=OPEN"), ("GET", "/orders/0x1"), ("POST", "/auth")):
                await api.send(method, path, {}, 5)
            self.assertEqual(len(asked), 7, "removals, reads and the sign-in pass")
            bot.apply_config(m.Config.from_env(ENV))  # (never in one process: shows what sets it)
            await api.send("POST", "/orders", {}, 5)
            self.assertEqual(len(asked), 8)

    async def test_what_rests_is_withdrawn_and_nothing_new_is_opened(self):
        store, api = m.Store(":memory:"), FakeApi()
        good = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)  # 15¢ of edge resting, 11¢ taken
        before = bot_of(m.Config.from_env({**ENV, **TRADER, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), store=store, api=api)
        await before.live_prepare()
        await step(before, NOW, good(NOW))
        (oid,) = api.open  # (as configured the same card is traded)
        # Railway starts it again with a variable typed wrong: the same database, the same account
        bot = safe_bot(store=store, api=api)
        await bot.live_prepare()
        self.assertTrue(bot.live.signed_in)
        made = [c for c in api.calls if c[0] == "create"]
        # Predict does not answer the first removal: asked again
        real, bot.live.api.remove_orders = api.remove_orders, None

        async def no_answer(ids):
            api.calls.append(("remove", list(ids)))
            raise m.RemoteError("timeout")
        api.remove_orders = no_answer
        at = NOW + 5_000
        await step(bot, at, good(at))
        self.assertIn(("remove", [oid]), api.calls)
        self.assertIn(oid, api.open)
        api.remove_orders = real
        for _ in range(12):
            at += 5_000
            await step(bot, at, good(at))
        self.assertEqual(api.open, {}, "off the book")
        self.assertEqual([c for c in api.calls if c[0] == "create"], made, "a card with 15¢ of edge at every step: nothing opened")
        (trade,) = [t for t in bot.sim_trades().values() if isinstance(t.get("live"), dict)]
        self.assertEqual(trade["withdrawn"]["why"], bot.SAFE_WITHDRAW)
        paper = {k: v for k, v in trade.items() if k != "live"} | {"status": "resting"}
        self.assertNotEqual(bot.sim_withdraw_reason(paper, None, at), bot.SAFE_WITHDRAW, "a paper order rests nowhere: as ever")

    async def test_the_gates_name_the_safe_mode(self):
        bot = safe_bot()
        await bot.live_prepare()
        head = bot.config.safe_head
        self.assertEqual(bot.live_room({}, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW), "up", 0.55, 100), head)
        self.assertEqual(bot.live_send_block({"live": {}}, {}, NOW), head)
        self.assertIn(head, bot.live.summary_lines())
        self.assertNotIn("LIVE_TRADING_ALLOWED", " ".join(bot.live.summary_lines()) + str(bot.live.summary_info()))
        # the pre-open mode withdraws, the rule taker halts — each for this reason
        ctl, _, _ = tp.controller()
        ctl.owner.config = safe_of({**ENV, "POLL_SECONDS": "abc"})
        self.assertEqual(ctl.withdrawing(), ctl.owner.config.safe_head)
        taker = R.RuleTaker.__new__(R.RuleTaker)
        taker.owner = types.SimpleNamespace(config=ctl.owner.config, stopping=asyncio.Event())
        taker.settings = types.SimpleNamespace(mode="on")
        self.assertTrue(taker.halted())
        self.assertEqual(taker.block(1.0), ctl.owner.config.safe_head)

    async def test_no_command_and_no_button_opens_it(self):
        bot = safe_bot()
        await bot.live_prepare()
        kept = {"SIM_SHARES": "33"}
        bot.store.put("control:env", dict(kept))
        self.assertIn("安全模式", await bot.live_set_mode("on"))
        self.assertIn("安全模式", await bot.live_set_mode("off"))
        self.assertIn("安全模式", await bot.live_test([], NOW))
        self.assertIn("安全模式", await bot.live_approve_command([]))
        for data in ({"action": "set", "values": {"LIVE": "on"}}, {"action": "set", "values": {"SIM_SHARES": "50"}}, {"action": "reset"}, {"action": "preset", "name": "x"}):
            answer = await bot.control_action(data)
            self.assertEqual((answer["ok"], answer["message"]), (False, m.SAFE_NO_SAVE), data)
        self.assertEqual(bot.control_set({"SIM_SHARES": "50"}), {"ok": False, "message": m.SAFE_NO_SAVE})
        for word in ("on", "off", "btc"):  # (commands that save a setting: past control_action)
            self.assertIn(m.SAFE_NO_SAVE, str(await bot.cmd_preopen(m.Request("/preopen", ["weekend", word], ADMIN, 0, ADMIN))) + str(bot.telegram.sent))
        self.assertEqual(bot.store.get("control:env"), kept)
        self.assertEqual((bot.config.live_mode, bot.live.api.calls), ("pause", []))
        # …while the pause, the withdrawals and the redeeming stay at hand
        self.assertTrue((await bot.control_action({"action": "pause", "why": "x"}))["ok"])
        self.assertNotIn("安全模式，不能", str(await bot.cmd_live(m.Request("/live", ["cancel", "all"], ADMIN, 0, ADMIN))))

    async def test_the_page_and_every_answer_say_it(self):
        bot = safe_bot()
        payload = bot.control_payload()
        self.assertEqual(payload["safe"], m.safe_text(bot.config))
        self.assertEqual(bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"})).control_payload()["safe"], "")
        await bot.reply(m.Request("/status", [], ADMIN, 0, ADMIN), "状态")
        self.assertEqual(bot.telegram.sent, [(ADMIN, f"⚠️ {bot.config.safe_head}\n状态")])
        plain = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}))
        await plain.reply(m.Request("/status", [], ADMIN, 0, ADMIN), "状态")
        self.assertEqual(plain.telegram.sent, [(ADMIN, "状态")])


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    """A token Telegram refuses, and who is told of the safe mode."""

    def setUp(self):
        self.addCleanup(L.orders_shut, "")
        for name, value in (("TELEGRAM_SHUT_WAIT_S", 0.0), ("TELEGRAM_SHUT_AGAIN_S", 0.02)):
            patch = mock.patch.object(m.Bot, name, value)
            patch.start(); self.addCleanup(patch.stop)

    async def test_a_refused_token_with_an_account_is_the_safe_mode(self):
        for chat, word in ((Chat(refused=m.RemoteError("HTTP 401: Unauthorized")), "HTTP 401"), (Chat(webhook="https://other.example/x"), "Webhook")):
            bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=chat)
            self.assertEqual(bot.config.live_mode, "on")
            self.assertIsNotNone(await bot.telegram_first())
            self.assertEqual(chat.calls.count("getWebhookInfo"), bot.TELEGRAM_SHUT_TRIES, "asked more than once before it is believed")
            self.assertEqual((bot.config.safe_names, bot.config.live_mode, bot.telegram_shut, chat.shut), (("TELEGRAM_BOT_TOKEN",), "pause", True, True))
            self.assertIn(word, bot.config.safe)
            self.assertIn("安全模式", L.ORDERS_SHUT)
            tried = chat.tried
            await asyncio.wait_for(bot.safe_notice(), 1)
            self.assertEqual(chat.tried, tried, "nothing sent with it")
            # still refused: asked again now and then, the bot running on
            loop = asyncio.create_task(bot.commands_loop())
            seen = len(chat.calls)
            await asyncio.sleep(0.15)
            self.assertFalse(loop.done())
            self.assertGreater(len(chat.calls), seen + 1)
            self.assertNotIn("getUpdates", chat.calls)
            # taken after all: the process ends, and starts as configured
            chat.refused, chat.webhook = None, ""
            with self.assertRaisesRegex(RuntimeError, "重启"):
                await asyncio.wait_for(loop, 2)

    async def test_a_refused_token_leaves_the_saved_settings_in_force(self):
        store = m.Store(":memory:")
        store.put("control:env", {"SIM_SHARES": "33"})
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), store=store, chat=Chat(refused=m.RemoteError("HTTP 401: Unauthorized")))
        self.assertEqual(bot.config.sim_shares, 33)
        await bot.telegram_first()
        self.assertEqual((bot.config.safe_names, bot.config.sim_shares, store.get("control:env")), (("TELEGRAM_BOT_TOKEN",), 33, {"SIM_SHARES": "33"}))

    async def test_it_is_asked_again_only_now_and_then(self):
        with mock.patch.object(m.Bot, "TELEGRAM_SHUT_AGAIN_S", 30.0):
            bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=Chat(refused=m.RemoteError("HTTP 401: Unauthorized")))
            await bot.telegram_first()
            asked, slept = len(bot.telegram.calls), []

            async def wait(seconds):
                slept.append(seconds)
                if len(slept) > 3:
                    bot.stopping.set()
                await asyncio.sleep(0)
                bot.hello_next = 0.0  # (its time come)
            bot.wait = wait
            await asyncio.wait_for(bot.commands_loop(), 2)
            self.assertEqual(len(slept), 4)
            self.assertTrue(all(29.0 < x <= 30.0 for x in slept[:1]), f"half a minute after the start's own tries: {slept}")
            self.assertEqual(len(bot.telegram.calls), asked + 3, "one question a time")
            bot.stopping.clear()
            slept.clear()
            bot.hello_next = 0.0

            async def still(seconds):
                slept.append(seconds)
                if len(slept) > 1:
                    bot.stopping.set()
            bot.wait = still
            await asyncio.wait_for(bot.commands_loop(), 2)
            self.assertTrue(slept[0] == 0.0 and 29.0 < slept[1] <= 30.0, f"refused once more: half a minute again: {slept}")

    async def test_a_stop_between_the_tries_is_no_safe_mode(self):
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=Chat(refused=m.RemoteError("HTTP 401: Unauthorized")))

        async def wait(seconds):
            bot.stopping.set()
        bot.wait = wait
        await bot.telegram_first()
        self.assertEqual((bot.config.safe, bot.telegram_shut, bot.telegram.shut, bot.config.live_mode), ("", False, False, "on"))

    async def test_refused_only_after_an_outage_ends_the_process_as_before(self):
        """Out of reach at the start, refused later: not the safe mode's own refusal — the process ends, and the next start finds it."""
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=Chat(down=m._net_error(ConnectionResetError(104, "reset"))))
        await bot.telegram_first()
        bot.telegram.down, bot.telegram.refused, bot.hello_next = None, m.RemoteError("HTTP 401: Unauthorized"), 0.0
        with self.assertRaisesRegex(m.RemoteError, "401"):
            await asyncio.wait_for(bot.commands_loop(), 2)

    async def test_without_an_account_the_refusal_ends_the_start(self):
        config = m.Config.from_env({"TELEGRAM_BOT_TOKEN": TOKEN, "STATE_DB": ":memory:"})
        bot = m.Bot(config, m.Store(":memory:"), FM(NOW), Chat(refused=m.RemoteError("HTTP 401: Unauthorized")))
        with self.assertRaises(m.RemoteError):
            await bot.telegram_first()
        self.assertEqual((bot.telegram.calls, bot.config.safe, bot.telegram_shut), (["getWebhookInfo"], "", False))

    async def test_telegram_out_of_reach_is_no_refusal(self):
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=Chat(down=m._net_error(ConnectionResetError(104, "reset"))))
        self.assertIsNotNone(await bot.telegram_first())
        self.assertEqual((bot.config.safe, bot.config.live_mode, bot.telegram_shut, bot.telegram.shut, L.ORDERS_SHUT), ("", "on", False, False, ""))

    async def test_a_refusal_that_passes_is_none(self):
        chat = Chat(refused=m.RemoteError("HTTP 401: Unauthorized"))
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}), chat=chat)

        async def wait(seconds):
            chat.refused = None
        bot.wait = wait
        self.assertIsNone(await bot.telegram_first())
        self.assertEqual((bot.config.safe, bot.telegram_ok, bot.telegram_shut), ("", True, False))

    async def test_no_token_at_all_asks_nobody(self):
        bot = bot_of(m.start_config({**ENV, "TELEGRAM_BOT_TOKEN": "", "PREOPEN_15M": "off", "RULE_TAKER": "off"}))
        self.assertIsInstance(await bot.telegram_first(), ValueError)
        loop = asyncio.create_task(bot.commands_loop())
        await asyncio.sleep(0.1)
        self.assertEqual((bot.telegram.calls, bot.telegram.shut, loop.done()), ([], True, False))
        bot.stopping.set()
        await asyncio.wait_for(loop, 2)

    async def test_nothing_goes_out_with_a_shut_token(self):
        telegram, asked = m.Telegram("0:x"), []

        async def http(url, payload, timeout=15):
            asked.append(url)
            return {"ok": True, "result": True}
        with mock.patch.object(m, "http_json", http), mock.patch.object(m, "http_multipart", lambda *a: http(*a[:2])):
            await telegram.send(1, 0, "a")
            telegram.shut = True
            for send in (lambda: telegram.send(1, 0, "a"), lambda: telegram.edit(1, 2, "a"), lambda: telegram.send_document(1, 0, m.Document("a.csv", b"x", "a"))):
                with self.assertRaises(m.RemoteError):
                    await send()
            await telegram.call("getMe")  # (the question whether it is taken again)
        self.assertEqual([url.rsplit("/", 1)[-1] for url in asked], ["sendMessage", "getMe"])

    async def test_who_is_told(self):
        bot = safe_bot()
        await bot.safe_notice()
        self.assertEqual(bot.telegram.sent, [(ADMIN, m.safe_text(bot.config))])
        # the administrator's own id is what is wrong: the private chats subscribed, never a group, never one switched off
        bot = safe_bot({"ADMIN_USER_ID": "@me"})
        subs = {}
        for chat, active in ((77, True), (-100200, True), (88, False), (99, True)):
            subs[m.subscription_key(chat, 0)] = {"chat": chat, "thread": 0, "active": active}
        bot.subscriptions = lambda: subs
        await bot.safe_notice()
        self.assertEqual(bot.telegram.sent, [(77, m.safe_text(bot.config)), (99, m.safe_text(bot.config))])
        self.assertIn("谁发都不听", m.safe_text(bot.config))

    async def test_told_until_telegram_takes_it(self):
        bot = safe_bot(chat=Chat(down=m.RemoteError("Telegram: Bad Gateway")))
        waits = []

        async def wait(seconds):
            waits.append(seconds)
            if len(waits) == 6:
                bot.telegram.down = None
        bot.wait = wait
        await bot.safe_notice()
        self.assertEqual(waits, [60.0, 120.0, 240.0, 480.0, 600.0, 600.0])
        self.assertEqual(bot.telegram.sent, [(ADMIN, m.safe_text(bot.config))])

    async def test_a_stop_ends_the_telling(self):
        bot = safe_bot(chat=Chat(down=m.RemoteError("Telegram: Bad Gateway")))
        waits = []

        async def wait(seconds):
            waits.append(seconds)
            bot.stopping.set()
            if len(waits) > 3:
                raise AssertionError("the bot has been told to stop")
        bot.wait = wait
        await bot.safe_notice()
        self.assertEqual(waits, [60.0])

    async def test_a_sign_in_that_goes_through_later_is_told_too(self):
        """Told first that nothing can be withdrawn, the administrator hears when it can — LIVE_NOTIFY off, nobody subscribed."""
        bot = safe_bot({"POLL_SECONDS": "abc", "LIVE_NOTIFY": "off"})
        self.assertFalse(bot.live.signed_in)
        self.assertTrue(bot.live_notify("❌ 安全模式：Predict 没登录上", key="safe"))  # (what the start said: _run_live)
        await bot.drain_deliveries()
        self.assertEqual(bot.telegram.sent, [(ADMIN, "❌ 安全模式：Predict 没登录上")])
        bot.telegram.sent.clear()
        bot.live_last_signin = -1e9
        await bot.live_ensure_ready()
        await bot.drain_deliveries()
        self.assertTrue(bot.live.signed_in)
        self.assertEqual(bot.telegram.sent, [(ADMIN, "✅ Predict 登录成功：挂着的单能撤、账能查了（安全模式，不下单）。")])

    async def test_the_start_says_whether_the_orders_can_be_withdrawn(self):
        async def loops(bot):  # (Bot.run: Telegram's check passed; the loops themselves are not this test's)
            bot.telegram_ok = True
            return 0
        for refused, head in ((None, "🔒 安全模式：已登录 Predict 撤单、查账，不下单\n"), ("HTTP 502: Bad Gateway", "❌ 安全模式：Predict 没登录上，挂着的单暂时撤不了（每分钟自动重试；着急就到 predict.fun 自己撤）\n")):
            bot = safe_bot({"POLL_SECONDS": "abc", "LIVE_NOTIFY": "off"})
            if refused:
                async def ensure_auth(): raise m.RemoteError(refused)
                bot.live.api.ensure_auth = ensure_auth
            with mock.patch.object(m.Bot, "run", loops):
                self.assertEqual(await bot._run_live(), 0)
            bot.live_redeem_loop_task.cancel()
            await bot.drain_deliveries()
            self.assertEqual(bot.live.signed_in, refused is None)
            (text,) = [t for _, t in bot.telegram.sent]
            self.assertTrue(text.startswith(head), text)

    async def test_the_whole_run(self):
        """run() with a variable that does not read: the loops up, the notice out, the page's state served, a stop as ever."""
        config = safe_of({**ENV, "POLL_SECONDS": "abc", "PREOPEN_15M": "off", "RULE_TAKER": "off", "LIVE_NOTIFY": "off", "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                          "SSE_INDEX": "off", "BNB_TOUCH": "off", "PROBABILITY": "off", "WEB": "off"})
        bot = bot_of(config)
        bot.market = Market(config)
        self.assertEqual((bot.subscriptions(), config.live_notify), ({}, False), "nobody subscribed, the notices of real orders off: told all the same")
        runner = asyncio.create_task(bot.run())
        for _ in range(300):
            await asyncio.sleep(0.01)
            if len(bot.telegram.sent) >= 2 or runner.done():
                break
        self.assertFalse(runner.done(), runner)
        texts = [text for chat, text in bot.telegram.sent]
        self.assertEqual(sum(text == m.safe_text(bot.config) for text in texts), 1, texts)
        self.assertTrue(any(text.startswith("🔒 安全模式：已登录 Predict 撤单、查账，不下单") for text in texts), texts)
        self.assertEqual([c for c in bot.live.api.calls if c[0] == "create"], [])
        self.assertEqual([bot.telegram.calls.count(k) for k in ("getWebhookInfo", "getMe")], [1, 1], "one question about the token for the whole start")
        bot.stopping.set()
        self.assertEqual(await asyncio.wait_for(runner, 30), 0)

    async def test_the_whole_run_without_a_token(self):
        """The same with no token at all: signed in for the withdrawals, the log says what is out, nothing asked of Telegram."""
        config = m.start_config({**ENV, "TELEGRAM_BOT_TOKEN": "", "PREOPEN_15M": "off", "RULE_TAKER": "off", "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual", "HSI_FUTURES": "off",
                                 "KOSPI_INDEX": "off", "SSE_INDEX": "off", "BNB_TOUCH": "off", "PROBABILITY": "off", "WEB": "off"})
        bot = bot_of(config)
        bot.market = Market(config)
        with self.assertLogs(m.LOG, "WARNING") as log:
            runner = asyncio.create_task(bot.run())
            for _ in range(300):
                await asyncio.sleep(0.01)
                if bot.live.signed_in and any("Telegram 用不了" in line for line in log.output) or runner.done():
                    break
            self.assertFalse(runner.done(), runner)
            await asyncio.sleep(0.1)
            bot.stopping.set()
            self.assertEqual(await asyncio.wait_for(runner, 30), 0)
        said = [line for line in log.output if "Telegram 用不了" in line or "启动时 Telegram 不可用" in line]
        self.assertEqual(len(said), 1, said)
        self.assertIn("没有命令和提醒，撤单和控制台照常", said[0])
        self.assertTrue(bot.live.signed_in)
        self.assertEqual((bot.telegram.calls, bot.telegram.sent), ([], []))


class LedgerTests(unittest.IsolatedAsyncioTestCase):
    """A pre-open ledger file that does not open: that mode stands still, the rest runs."""

    def damaged(self, folder: str) -> str:
        path = pathlib.Path(folder) / "bot.preopen.sqlite3"
        path.write_bytes(b"this is no database " * 400)
        return str(path)

    async def test_the_rest_runs_and_it_is_told(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.damaged(folder)
            bot = bot_of(m.Config.from_env({**ENV, **TRADER, "PREOPEN_DB": path, "RULE_TAKER": "off", "PREOPEN_EXCLUSIVE": "off", "LIVE_MAX_DAILY_LOSS_USD": "0"}))
            waits = []
            bot.preopen_retry = lambda seconds, why: waits.append((seconds, why))
            await bot.live_prepare()
            for _ in range(7):
                await bot.preopen_apply()  # (its first, and the tries after it)
            self.assertIsNone(bot.preopen)
            self.assertEqual([s for s, _ in waits], [45.0, 90.0, 180.0, 360.0, 600.0, 600.0, 600.0], "less and less often")
            await bot.drain_deliveries()
            (text,) = [t for _, t in bot.telegram.sent if "预挂" in t]  # (one an hour of a kind)
            for want in ("⚠️ 开盘前预挂模式没有启动成功：", "45 秒后自动再试", "其他部分照常运行", "PREOPEN_DB", str(pathlib.Path(folder) / "bot.preopen-new.sqlite3"), "/live cancel account"):
                self.assertIn(want, text)
            # the original strategy goes on: an order placed at the same step
            await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
            self.assertEqual(len(bot.live.api.open), 1)
            # /preopen and the page say why
            answer = str(await bot.cmd_preopen(m.Request("/preopen", [], ADMIN, 0, ADMIN)))
            self.assertIn("还没启动成功", answer)
            self.assertIn("not a database", answer)
            status = bot.live_status(NOW)
            self.assertIn("not a database", status["preopen_down"])
            bot.control_payload(); bot.live.summary_lines()
            self.assertEqual(sum("没有启动成功" in str(e) for e in status["errors"]), 1, ("the page keeps ten lines: not one a try", status["errors"]))
            # the file replaced (or PREOPEN_DB pointed at another): the next try starts it, and nothing says it is down
            pathlib.Path(path).unlink()
            made = []
            bot.preopen_factory = lambda owner: made.append(P.Ledger(path)) or types.SimpleNamespace(ledger=made[0], alive=True, settings=owner.config.preopen, start=lambda: None, winding="",
                                                                                                       wind_down=lambda why: None, pnl=lambda now=None: 0.0, run=lambda: asyncio.sleep(0))
            with contextlib.suppress(AttributeError, TypeError):  # (the stand-in is no controller: what matters is that it was made)
                await bot.preopen_apply()
            self.assertEqual(len(made), 1)
            self.assertEqual((bot.preopen_start_tries, bot.preopen_down()), (0, ""))
            made[0].conn.close() if hasattr(made[0], "conn") else made[0].close()

    async def test_it_is_told_when_it_runs_after_all(self):
        bot = bot_of(m.Config.from_env({**ENV, **TRADER, "RULE_TAKER": "off", "PREOPEN_EXCLUSIVE": "off", "LIVE_NOTIFY": "off"}))
        bot.preopen_retry = lambda seconds, why: None

        def refuse(owner): raise sqlite3.OperationalError("disk I/O error")
        bot.preopen_factory = refuse
        await bot.preopen_apply()
        await bot.drain_deliveries()
        self.assertEqual([t.split("：")[0] for _, t in bot.telegram.sent], ["⚠️ 开盘前预挂模式没有启动成功"])
        bot.stall_watch(NOW)
        await bot.drain_deliveries()
        self.assertEqual(len(bot.telegram.sent), 1, "still not running: nothing to say yet")
        running = asyncio.Event()
        bot.preopen_factory = lambda owner: types.SimpleNamespace(alive=True, settings=owner.config.preopen, winding="", pnl=lambda now=None: 0.0, run=running.wait)
        await bot.preopen_apply()
        self.addCleanup(bot.preopen_task.cancel)
        self.assertEqual(bot.preopen_down(), "")
        bot.stall_preopen = lambda now_ms: []  # (its parts are test_stall_watch's; the stand-in has none)
        bot.preopen_began -= 3600.0  # (an hour on)
        bot.stall_watch(NOW)
        await bot.drain_deliveries()
        self.assertEqual([t.split("，")[0] for _, t in bot.telegram.sent[1:]], ["✅ 开盘前预挂已自动重新启动"])
        bot.preopen = None

    async def test_under_a_daily_loss_line_the_notice_says_what_else_waits(self):
        """The day's pre-open P&L is in that file: with a loss line set (the owner's choice, 1.155.10) the original strategy and the rule
        taker open nothing until it reads — the notice does not say that the rest goes on as usual."""
        with tempfile.TemporaryDirectory() as folder:
            path = self.damaged(folder)
            bot = bot_of(m.Config.from_env({**ENV, **TRADER, "PREOPEN_DB": path, "RULE_TAKER": "off", "PREOPEN_EXCLUSIVE": "off"}))
            self.assertEqual(bot.config.live_max_daily_loss_usd, 50)
            bot.preopen_retry = lambda seconds, why: None
            await bot.live_prepare()
            await bot.preopen_apply()
            await bot.drain_deliveries()
            (text,) = [t for _, t in bot.telegram.sent if "没有启动成功" in t]
            self.assertIn("设了日亏损停机线（LIVE_MAX_DAILY_LOSS_USD），预挂今天的盈亏读不出来就没法判断有没有到线，所以原策略和规则吃单也先不开新单，读出来或换了新文件就自动恢复；其他部分照常运行。", text)
            self.assertNotIn("机器人的其他部分照常运行", text)
            await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
            self.assertEqual(bot.live.api.open, {})
            # a new file (PREOPEN_DB pointed at it, or the damaged one moved away): it goes on by itself
            pathlib.Path(path).unlink()
            bot.preopen_day_read = None  # (read again a minute on: that minute over)
            await step(bot, NOW + 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 60_000))
            self.assertEqual((bot.preopen_day_hold(), len(bot.live.api.open)), ("", 1))

    async def test_the_wind_down_of_a_mode_that_is_off(self):
        """Off, and its records hold orders that may rest: the controller to withdraw them failing is no end of the bot either."""
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_15M": "off", "RULE_TAKER": "off"}))
        waits, notes = [], []
        bot.preopen_retry = lambda seconds, why: waits.append(seconds)
        bot.live_notify = lambda text, key="": notes.append(text) or True
        bot.preopen_left = lambda: (3, 0)

        def refuse(owner): raise sqlite3.OperationalError("disk I/O error")
        bot.preopen_factory = refuse
        await bot.preopen_apply()
        self.assertEqual(waits, [45.0])
        self.assertIn("开盘前预挂的收尾（模式关着，上次还有单没了结）没有启动成功：disk I/O error", notes[0])
        self.assertEqual(bot.preopen_down(), "", "the mode is off: nothing is said to be down")
        bot.preopen_left = lambda: (0, 2)
        await bot.preopen_apply()
        self.assertEqual(waits, [45.0, 90.0])

    async def test_after_a_hand_over_the_orders_are_withdrawn_so_nothing_says_they_rest(self):
        bot = bot_of(m.Config.from_env({**ENV, "RULE_TAKER": "off"}))
        bot.preopen_retry, withdrawn = lambda seconds, why: None, []

        async def withdraw(until): withdrawn.append(until)
        bot.preopen_handed, bot.preopen_left_said = types.SimpleNamespace(remove_unrecorded=withdraw, stop_unknown=withdraw), lambda handed: "挂单已全部撤掉"
        await bot.preopen_start_failed(sqlite3.OperationalError("disk I/O error"))
        self.assertEqual((len(withdrawn), bot.preopen_down()), (2, "disk I/O error（会自动再试）"))
        bot.preopen_handed = None
        self.assertIn("没人管", bot.preopen_down())


# --- the page, in a browser: the safe mode on top, the hard switch's words left to the hard switch -----------------------------------
PAGE_JS = """
async (state) => {
  data = state; key = "abcdefghijkl"; liveOn = false; render();
  const bar = document.getElementById("safebar"), box = bar.getBoundingClientRect();
  return {hidden: bar.hidden, text: bar.textContent, lines: Math.round(box.height), role: bar.getAttribute("role"),
          live: document.getElementById("livestate").textContent, ex: document.getElementById("exlist").textContent};
}
"""


async def page_states() -> dict:
    """The control page drawn from three real payloads: the safe mode, a plain one, a pre-open mode that does not start."""
    with tempfile.TemporaryDirectory() as folder:
        broken = pathlib.Path(folder) / "p.sqlite3"
        broken.write_bytes(b"no database " * 400)
        states = {"safe": safe_bot().control_payload(), "bot": m.Bot(safe_of({**ENV, "PREDICT_ACCOUNT": "0x12"}), m.Store(":memory:"), FM(NOW), Chat()).control_payload(),
                  "shut": bot_of(m.Config.from_env({**ENV, "LIVE_TRADING_ALLOWED": "off", "PREOPEN_15M": "off", "RULE_TAKER": "off"})).control_payload()}
        bot = bot_of(m.Config.from_env({**ENV, "PREOPEN_DB": str(broken), "RULE_TAKER": "off"}))
        bot.preopen_retry = lambda *a: None
        await bot.preopen_apply()
        states["down"] = bot.control_payload()
        L.orders_shut("")
        return states


def in_the_browser() -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        if os.environ.get("REQUIRE_BROWSER"):
            raise
        print("SAFE_MODE_PAGE skipped (no playwright)")
        return
    import json
    states = json.loads(json.dumps(asyncio.run(page_states()), default=str))
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for width in (390, 1200):
                tab = browser.new_page(viewport={"width": width, "height": 900})
                errors = []
                tab.on("pageerror", lambda e: errors.append(str(e)))
                tab.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=m.CONTROL_PAGE) if route.request.resource_type == "document" else route.abort())
                tab.goto("http://127.0.0.1:9/w/x/control")
                seen = {name: tab.evaluate(PAGE_JS, state) for name, state in states.items()}
                assert not errors, errors
                assert not seen["safe"]["hidden"] and seen["safe"]["text"] == states["safe"]["safe"] and seen["safe"]["lines"] > 60, seen["safe"]
                assert seen["safe"]["live"].endswith("｜安全模式：不下单") and "LIVE_TRADING_ALLOWED" not in seen["safe"]["live"] + seen["safe"]["ex"], seen["safe"]
                assert not seen["bot"]["hidden"] and "撤不了单" in seen["bot"]["text"], seen["bot"]
                assert seen["shut"]["hidden"] and seen["shut"]["live"].endswith("｜硬开关 LIVE_TRADING_ALLOWED=off") and "LIVE_TRADING_ALLOWED=off：不会真实下单" in seen["shut"]["ex"], seen["shut"]
                assert "开盘前预挂是开着的，但没有启动成功：" in seen["down"]["ex"] and "PREOPEN_DB" in seen["down"]["ex"], seen["down"]
                assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), "the page is no wider than the screen"
                tab.close()
        finally:
            browser.close()
    print("SAFE_MODE_PAGE_OK")


if __name__ == "__main__":
    result = unittest.main(exit=False, argv=[sys.argv[0]]).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    in_the_browser()
    print("SAFE_MODE_OK")
