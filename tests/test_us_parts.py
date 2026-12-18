"""1.155.40 (the owner: "加个美股预挂只挂盘后的功能，盘前不挂，然后美股的盘前预挂可以单独设置撤单时间，一键设置包含这些") — PREOPEN_US_HOURS
in parts, and PREOPEN_US_PRE_CANCEL_SECONDS.

- Predict's 23 hours of a US stock card in four parts by a window's start on the New York clock (core.us_session_of): the night
  21:00–04:00, the pre-market 04:00–09:30, the regular session 09:30–16:00, the after-hours 16:00–20:00. PREOPEN_US_HOURS takes any of
  them (English or Chinese, comma separated): 23h is all four, regular the regular session alone — both exactly as before — and the
  control page's choices add three, one click each: post (只挂盘后), regular,post (常规 + 盘后), night,regular,post (盘前不挂).
- A part not chosen is no window to quote: left out at the candidate check and in the discovery, and withdrawn at a start (differs),
  in the words of its part; the two auctions and the reopen's first are left out as before.
- PREOPEN_US_PRE_CANCEL_SECONDS: the twelve US cards' pre-market windows cancelled that long before their start — before a card's own
  cancel time; 0 is each card's own, as before. Checked against every signed expiry and entry cut-off it meets (the general ones,
  a US card's own), a refusal saying what to change first. A pair taken over at a start gets it as well.

Run: python tests/test_us_parts.py
"""
import asyncio
import dataclasses
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)
import test_us23 as T23  # (its clocks and expected_23h; its suite runs only as __main__)

est, edt, NVDA, Q = T23.est, T23.edt, T23.NVDA, T23.Q
ON = {"PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
PRE_OFF = "英伟达盘前（纽约 04:00–09:30）的场次不挂（控制台“美股卡挂哪些时段”没选盘前）"
NIGHT_OFF = "英伟达夜盘（纽约 21:00–次日 04:00）的场次不挂（控制台“美股卡挂哪些时段”没选夜盘）"
REGULAR_OFF = "英伟达常规（纽约 09:30–16:00）的场次不挂（控制台“美股卡挂哪些时段”没选常规）"


def settings(**env):
    return m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env}).preopen


class UsPartsTests(unittest.IsolatedAsyncioTestCase):
    def test_the_setting(self):
        """The value: 23h / regular as ever; the parts in any order and either language, kept in the clock's order; all four is 23h;
        a word not understood is regular. The control page: three more one-click choices, the pre-market cancel time beside them."""
        value = m.us_hours_value
        self.assertEqual([value(x) for x in ("", "23h", "23小时", "all", "regular", "常规")], ["23h", "23h", "23h", "23h", "regular", "regular"])
        self.assertEqual([value(x) for x in ("post", "盘后", "Post , Regular", "盘后，常规", "regular+post", "night,regular,post", "盘前,夜盘")],
                         ["post", "post", "regular,post", "regular,post", "regular,post", "night,regular,post", "night,pre"])
        self.assertEqual([value(x) for x in ("night,pre,regular,post", "夜盘、盘前、常规、盘后", "after-hours", "pre-market", "overnight")],
                         ["23h", "23h", "post", "pre", "night"])
        self.assertEqual([value(x) for x in ("nope", "post,nope", "24h", ",", "23 hours")], ["regular"] * 5, "not understood: the narrower")
        self.assertEqual((m.us_sessions_of("23h"), m.us_sessions_of("regular"), m.us_sessions_of("regular,post"), m.us_sessions_of("??")),
                         (frozenset(m.US_SESSION_KEYS), {"regular"}, {"regular", "post"}, {"regular"}))
        self.assertEqual((settings(PREOPEN_US_HOURS="盘后").us_hours, settings(PREOPEN_US_HOURS="盘后").us_sessions), ("post", {"post"}))
        self.assertEqual(settings().us_sessions, frozenset(m.US_SESSION_KEYS))
        self.assertEqual(dataclasses.replace(settings(), us_hours="post"), settings(PREOPEN_US_HOURS="post"))
        form = m.CONTROL_FORMS["PREOPEN_US_HOURS"]
        self.assertEqual([v for v, _ in form["options"]], ["23h", "regular", "post", "regular,post", "night,regular,post"])
        self.assertEqual([cap for _, cap in form["options"][2:]], ["只挂盘后（纽约 16:00–20:00）", "常规 + 盘后（盘前、夜盘不挂）", "盘前不挂（夜盘、常规、盘后照挂）"])
        hints = {k: (label, h) for k, label, h in m.CONTROL_KEYS}
        for said in ("夜盘 21:00–次日 04:00、盘前 04:00–09:30、常规 09:30–16:00、盘后 16:00–20:00", "只挂盘后（post）", "常规 + 盘后（regular,post）",
                     "盘前不挂（night,regular,post", "北京时间冬令时盘前是 17:00–22:30"):
            self.assertIn(said, hints["PREOPEN_US_HOURS"][1], said)
        label, hint = hints["PREOPEN_US_PRE_CANCEL_SECONDS"]
        self.assertEqual(label, "美股盘前场次：开场前几秒撤单")
        for said in ("纽约时间 04:00–09:30", "0（默认）= 跟各卡平时的一样", "比卡自己的设置优先", "不挂盘前时这一项不起作用"):
            self.assertIn(said, hint, said)
        keys = [k for k, _, _ in m.CONTROL_KEYS]
        self.assertEqual(keys.index("PREOPEN_US_PRE_CANCEL_SECONDS"), keys.index("PREOPEN_US_HOURS") + 1)
        self.assertEqual(m.CONTROL_FORMS["PREOPEN_US_PRE_CANCEL_SECONDS"],
                         {"kind": "number", "group": "预挂", "presets": ["0", "10", "20", "30", "60", "120"], "unit": "秒", "zero": "跟各卡一样"})
        shown = lambda key, **env: m.Bot.control_value(types.SimpleNamespace(config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env})), key)
        self.assertEqual((shown("PREOPEN_US_HOURS", PREOPEN_US_HOURS="post, regular"), shown("PREOPEN_US_PRE_CANCEL_SECONDS"),
                          shown("PREOPEN_US_PRE_CANCEL_SECONDS", PREOPEN_US_PRE_CANCEL_SECONDS="60")), ("regular,post", "0", "60"))

    def test_the_control_page_saves_them(self):
        """Saved on the page as any setting, applied at once: a one-click choice, the pre-market cancel time — and one that cannot stand
        with the expiry and the entry cut-off refused in words, nothing changed."""
        class FM:
            def __init__(self, now): self.now = now
            def now_ms(self): return self.now
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **ON}),
                    m.Store(":memory:"), FM(tp.NOW), None)
        try:
            said = bot.control_set({"PREOPEN_US_HOURS": "post"})
            self.assertTrue(said["ok"], said)
            self.assertIn("PREOPEN_US_HOURS=post（原 23h）", said["message"])
            self.assertEqual((bot.config.preopen.us_hours, bot.control_value("PREOPEN_US_HOURS")), ("post", "post"))
            self.assertTrue(bot.control_set({"PREOPEN_US_HOURS": "night,regular,post"})["ok"])
            self.assertEqual(bot.config.preopen.us_sessions, {"night", "regular", "post"})
            self.assertTrue(bot.control_set({"PREOPEN_US_PRE_CANCEL_SECONDS": "60"})["ok"])
            self.assertEqual((bot.config.preopen.us_pre_cancel_seconds, bot.control_value("PREOPEN_US_PRE_CANCEL_SECONDS")), (60, "60"))
            refused = bot.control_set({"PREOPEN_US_PRE_CANCEL_SECONDS": "5"})
            self.assertFalse(refused["ok"], refused)
            self.assertIn("美股盘前场次的撤单时间", refused["message"])
            self.assertEqual(bot.config.preopen.us_pre_cancel_seconds, 60, "refused: nothing changed")
        finally:
            bot.store.close()

    def test_the_parts_of_the_clock(self):
        """us_session_of: by a window's start on the New York clock, in winter and in summer."""
        for clock in (est, edt):
            day = (12, 8) if clock is est else (6, 9)
            at = lambda h, mi=0: clock(*day, h, mi)
            self.assertEqual([m.us_session_of(at(h, mi)) for h, mi in ((3, 45), (4, 0), (9, 15), (9, 30), (15, 45), (16, 0), (19, 45), (21, 0), (23, 45), (0, 0))],
                             ["night", "pre", "pre", "regular", "regular", "post", "post", "night", "night", "night"], clock)
        self.assertEqual(T23.bj(est(12, 8, 4)), "12-08 17:00", "the pre-market's start: 17:00 Beijing in winter")
        self.assertEqual(T23.bj(edt(6, 9, 4)), "06-09 16:00", "...16:00 in summer")

    def test_the_windows(self):
        """The discovery of an NVDA card over a day for each choice: Predict's 23 hours' windows (test_us23's expected_23h) of the parts
        chosen, nothing else; regular exactly as before; BTC's whatever is chosen."""
        ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda,btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_OPEN_QUIET_MINUTES="15")
        try:
            config, s23 = ctl.owner.config, ctl.settings
            for now in (est(12, 7, 19), est(12, 8, 2), edt(6, 9, 12), est(12, 11, 19)):
                every = P.window_starts(now, config, s23)
                for hours in ("post", "regular,post", "night,regular,post", "pre", "night,post"):
                    chosen = dataclasses.replace(s23, us_hours=hours)
                    got = P.window_starts(now, config, chosen)
                    parts = m.us_sessions_of(hours)
                    self.assertEqual([s for r, s in got if r.key == "NVDA-15M"],
                                     [s for s in T23.expected_23h(now, s23) if m.us_session_of(s) in parts], (hours, T23.bj(now)))
                    self.assertEqual([s for r, s in got if r.key == "BTC-15M"], [s for r, s in every if r.key == "BTC-15M"])
            post = [s for r, s in P.window_starts(est(12, 7, 19), config, dataclasses.replace(s23, us_hours="post")) if r.key == "NVDA-15M"]
            self.assertEqual(post, [est(12, 7, 19, 15), est(12, 7, 19, 30), est(12, 7, 19, 45)] + list(range(est(12, 8, 16, 15), est(12, 8, 19) + 1, Q)),
                             "Monday's last three, Tuesday's from 16:15 (the 16:00 close left out) to the day ahead's end")
            reg = dataclasses.replace(s23, us_hours="regular")
            self.assertEqual(P.window_starts(est(12, 7, 19), config, reg), T23.old_window_starts(est(12, 7, 19), config, reg))
        finally:
            ctl.ledger.close()

    def test_the_candidate_check(self):
        """candidate_problem says which part is not chosen; the auctions keep their own words; a part chosen is quoted."""
        post, _, _ = tp.controller(PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_HOURS="post")
        no_pre, _, _ = tp.controller(PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_HOURS="night,regular,post")
        try:
            why = lambda c, at: P.candidate_problem(tp.market("nvda", at=at, mid=7), tp.NOW, c.owner.config, c.settings)
            # tp.NOW: Thursday 2026-11-05 20:00 New York
            self.assertEqual([why(post, at) for at in (est(11, 6, 2), est(11, 6, 5), est(11, 6, 10), est(11, 6, 16), est(11, 6, 17))],
                             [NIGHT_OFF, PRE_OFF, REGULAR_OFF, T23.CLOSE_WHY, ""])
            self.assertEqual([why(no_pre, at) for at in (est(11, 6, 2), est(11, 6, 5), est(11, 6, 9, 15), est(11, 6, 10), est(11, 6, 17))],
                             ["", PRE_OFF, PRE_OFF, "", ""])
            self.assertEqual(why(no_pre, est(11, 6, 9, 30)), T23.OPEN_WHY, "the auction's own words first")
            self.assertEqual(P.market_shut(NVDA, est(11, 6, 5)), T23.SHUT_REGULAR, "no settings: the card's own hours, as ever")
            self.assertEqual(P.us_session_off(est(11, 6, 5), types.SimpleNamespace(us_hours="post")), PRE_OFF[len("英伟达"):], "a settings object with the value alone")
        finally:
            post.ledger.close()
            no_pre.ledger.close()

    async def test_what_rests_at_a_start(self):
        """Switched from 23h to 只挂盘后: the night's, the pre-market's and the regular session's pairs are withdrawn (free withdrawals), the
        after-hours' rests on; to 盘前不挂: the pre-market's alone."""
        night, pre, ten, after = est(11, 6, 2), est(11, 6, 5), est(11, 6, 10), est(11, 6, 17)
        markets = [tp.market("nvda", at=at, mid=80 + i) for i, at in enumerate((night, pre, ten, after))]
        slug = lambda at: f"nvda-updown-15m-{at // 1000}"
        for hours, kept in (("post", {after}), ("night,regular,post", {night, ten, after})):
            with self.subTest(hours=hours), tempfile.TemporaryDirectory() as folder:
                env = {"STATE_DB": str(Path(folder) / "s.sqlite3")}
                ctl, api, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", **env)
                for mk in markets:
                    c = P.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
                    self.assertEqual(await ctl.place_pair(c), "", c["slug"])
                ctl.keep_on_stop = True
                await ctl.on_stop()
                ctl.ledger.close()
                again, _, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_HOURS=hours, **env)
                again.api = again.cancel_api = api
                api.ctl = again
                rows = again.ledger.rows
                self.assertEqual({at for at in (night, pre, ten, after) if again.differs(rows[slug(at)]) == ""}, kept)
                again.adopt()
                for at in (night, pre, ten, after):
                    if at in kept:
                        self.assertEqual(rows[slug(at)]["phase"], "active", T23.bj(at))
                    else:
                        self.assertEqual((rows[slug(at)]["phase"], rows[slug(at)].get("free"), rows[slug(at)].get("reason")), T23.WITHDRAWN, T23.bj(at))
                again.keep_on_stop = True
                await again.on_stop()
                again.ledger.close()

    def test_the_pre_market_cancel_time(self):
        """A US card's pre-market window is cancelled at PREOPEN_US_PRE_CANCEL_SECONDS, before the card's own cancel time; any other window,
        any other card, and a call without the start as before; 0 is as before."""
        s = settings(PREOPEN_US_PRE_CANCEL_SECONDS="60")
        pre, after, ten = est(11, 6, 5), est(11, 6, 17), est(11, 6, 10)
        self.assertEqual((s.us_pre_cancel_seconds, settings().us_pre_cancel_seconds), (60, 0))
        self.assertEqual([s.timing("NVDA-15M", at).cancel_seconds for at in (pre, est(11, 6, 9, 15), after, ten)], [60, 60, 20, 20])
        self.assertEqual((s.timing("NVDA-15M").cancel_seconds, s.timing("BTC-15M", pre).cancel_seconds, settings().timing("NVDA-15M", pre).cancel_seconds),
                         (20, 20, 20))
        self.assertEqual(s.timing("NVDA-15M", pre).expiry_seconds, 10, "the cancel time alone")
        own = settings(PREOPEN_US_PRE_CANCEL_SECONDS="60", PREOPEN_OWN_MARKETS="nvda", PREOPEN_NVDA15_CANCEL_SECONDS="30")
        self.assertEqual([own.timing("NVDA-15M", at).cancel_seconds for at in (pre, after)], [60, 30], "before the card's own; its own elsewhere")
        self.assertEqual(m.us_card_keys(), {c.key for c in m.WINDOW_UPDOWN_MARKETS if c.hours == "us"})
        self.assertEqual(len(m.us_card_keys()), 12)
        # the pair it makes, by its start
        ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_PRE_CANCEL_SECONDS="60")
        try:
            pair = lambda at: P.candidate(tp.market("nvda", at=at, mid=9), tp.NOW, ctl.owner.config, ctl.settings)
            self.assertEqual([pair(at)["start_ms"] - pair(at)["cancel_ms"] for at in (pre, after)], [60_000, 20_000])
            self.assertEqual([at // 1000 - pair(at)["expires"] for at in (pre, after)], [10, 10])
        finally:
            ctl.ledger.close()

    def test_the_check(self):
        """It must stand with every signed expiry and entry cut-off it meets — the general ones and a US card's own — or the settings
        are refused in words that say what to change first; a negative value too. 0 (as before) is checked against nothing."""
        ok = lambda **env: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **ON, **env}).preopen
        self.assertEqual(ok(PREOPEN_US_PRE_CANCEL_SECONDS="120").us_pre_cancel_seconds, 120)
        self.assertEqual(ok(PREOPEN_US_PRE_CANCEL_SECONDS="").us_pre_cancel_seconds, 0)
        for env, words in (({"PREOPEN_US_PRE_CANCEL_SECONDS": "5"}, ("按所有卡的签名到期和新挂截止算", "至少多 1 秒")),
                           ({"PREOPEN_US_PRE_CANCEL_SECONDS": "150"}, ("按所有卡的", "新挂截止改成 210 或更大")),
                           ({"PREOPEN_US_PRE_CANCEL_SECONDS": "-1"}, ("不能是负数",)),
                           ({"PREOPEN_US_PRE_CANCEL_SECONDS": "60", "PREOPEN_OWN_MARKETS": "nvda", "PREOPEN_NVDA15_ENTRY_SECONDS": "100"},
                            ("按英伟达", "新挂截止改成 120 或更大")),
                           ({"PREOPEN_US_PRE_CANCEL_SECONDS": "12", "PREOPEN_OWN_MARKETS": "nvda", "PREOPEN_NVDA15_EXPIRY_SECONDS": "15", "PREOPEN_NVDA15_CANCEL_SECONDS": "20"},
                            ("按英伟达", "至少多 1 秒"))):
            with self.assertRaises(ValueError) as caught:
                ok(**env)
            for word in ("美股盘前场次的撤单时间", *words):
                self.assertIn(word, str(caught.exception), (env, word))
        self.assertEqual(ok(PREOPEN_US_PRE_CANCEL_SECONDS="150", PREOPEN_ENTRY_SECONDS="300").us_pre_cancel_seconds, 150, "the entry cut-off raised first")
        self.assertEqual(ok(PREOPEN_US_PRE_CANCEL_SECONDS="60", PREOPEN_OWN_MARKETS="btc", PREOPEN_BTC15_ENTRY_SECONDS="100").us_pre_cancel_seconds, 60,
                         "a card that is no US one is not weighed")
        self.assertEqual(settings(PREOPEN_US_PRE_CANCEL_SECONDS="5").us_pre_cancel_seconds, 0, "the mode off: read leniently, as every pre-open setting")

    async def test_a_pair_taken_over_gets_it(self):
        """A pre-market pair placed before the setting rests on through a start, its cancel time the setting's from then; an
        after-hours pair keeps the card's."""
        pre, after = est(11, 6, 5), est(11, 6, 17)
        markets = [tp.market("nvda", at=at, mid=90 + i) for i, at in enumerate((pre, after))]
        slug = lambda at: f"nvda-updown-15m-{at // 1000}"
        with tempfile.TemporaryDirectory() as folder:
            env = {"STATE_DB": str(Path(folder) / "s.sqlite3")}
            ctl, api, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", **env)
            for mk in markets:
                c = P.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
                self.assertEqual(await ctl.place_pair(c), "")
            self.assertEqual([ctl.ledger.rows[slug(at)]["cancel_ms"] for at in (pre, after)], [pre - 20_000, after - 20_000])
            ctl.keep_on_stop = True
            await ctl.on_stop()
            ctl.ledger.close()
            again, _, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_PRE_CANCEL_SECONDS="45", **env)
            again.api = again.cancel_api = api
            api.ctl = again
            again.adopt()
            rows = again.ledger.rows
            self.assertEqual([(rows[slug(at)]["phase"], rows[slug(at)]["cancel_ms"]) for at in (pre, after)], [("active", pre - 45_000), ("active", after - 20_000)])
            again.keep_on_stop = True
            await again.on_stop()
            again.ledger.close()

    async def test_the_status_says_which(self):
        """/preopen says the parts quoted and those not, the auctions and the reopen where they fall in them, the pre-market's cancel time."""
        for env, said in (({"PREOPEN_US_HOURS": "post"}, "英伟达只挂 Predict 23 小时里的盘后（16:00–20:00），不挂夜盘、盘前、常规（纽约时间；控制台“美股卡挂哪些时段”），16:00 收盘那一场不挂"),
                          ({"PREOPEN_US_HOURS": "night,regular,post"},
                           "英伟达只挂 Predict 23 小时里的夜盘（21:00–次日 04:00）、常规（09:30–16:00）、盘后（16:00–20:00），不挂盘前（纽约时间；控制台“美股卡挂哪些时段”），"
                           "09:30 开盘那一场不挂，16:00 收盘那一场不挂，重开后头 15 分钟不挂"),
                          ({"PREOPEN_US_PRE_CANCEL_SECONDS": "60"}, "、09:30 开盘和 16:00 收盘那一场不挂；盘前（纽约 04:00–09:30）开始的场次开场前 60 秒撤单"),
                          ({"PREOPEN_US_HOURS": "pre", "PREOPEN_US_PRE_CANCEL_SECONDS": "60"},
                           "英伟达只挂 Predict 23 小时里的盘前（04:00–09:30），不挂夜盘、常规、盘后（纽约时间；控制台“美股卡挂哪些时段”）；"
                           "盘前（纽约 04:00–09:30）开始的场次开场前 60 秒撤单")):
            ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda,btc", **env)
            self.assertIn(said, ctl.status(), env)
            await tp.PreopenTests.finish(None, ctl)
        for env in ({"PREOPEN_US_HOURS": "post", "PREOPEN_US_PRE_CANCEL_SECONDS": "60"}, {"PREOPEN_US_HOURS": "regular", "PREOPEN_US_PRE_CANCEL_SECONDS": "60"}):
            ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda", **env)
            self.assertNotIn("开场前 60 秒撤单", ctl.status(), "no pre-market quoted: nothing to say of its cancel time")
            await tp.PreopenTests.finish(None, ctl)

    async def test_the_cancel_study_says_the_pre_market(self):
        """/export 预挂明细's cancel study says a US stock card's pre-market cancel time beside its own where it is set and the
        pre-market quoted — nothing for another card, or with none set, or no pre-market quoted."""
        def record(key: str, stem: str, start: int) -> dict:  # settled, 20 a side at 47¢, the Up side's fill seen 75 s before the start
            orders = {"up": {"hash": f"0x{start}up", "state": "final", "filled": 20, "index_set": 2, "fill_ms": start - 75_000},
                      "down": {"hash": f"0x{start}down", "state": "final", "filled": 0, "index_set": 1}}
            return {"key": key, "slug": f"{stem}-{start // 1000}", "name": key, "price": "0.47", "shares": "20", "start_ms": start,
                    "created_ms": start - 3_600_000, "phase": "closed", "accounted": True, "result": "down", "pnl": -9.4, "attempt": 0, "orders": orders}
        now = est(12, 17, 23)  # Thursday 12-17, 23:00 New York time
        rows = [record("NVDA-15M", "nvda-updown-15m", est(12, 17, 8)), record("BTC-5M", "btc-updown-5m", est(12, 17, 8))]  # each at 08:00, the pre-market
        study = P.cancel_study([P.quote_of(rows[0])])
        self.assertIn("；现在开场前 20 秒撤单（盘前开始的场次 60 秒）\n", P.cancel_study_text("英伟达", study, 20, 60))
        for pre_s in (None, 0, 20):
            self.assertNotIn("盘前开始的场次", P.cancel_study_text("英伟达", study, 20, pre_s), pre_s)
        clock = types.SimpleNamespace(config=None, now_ms=lambda: now)
        for env, nvda in (({"PREOPEN_US_PRE_CANCEL_SECONDS": "60"}, "；现在开场前 20 秒撤单（盘前开始的场次 60 秒）\n"),
                          ({"PREOPEN_US_PRE_CANCEL_SECONDS": "60", "PREOPEN_US_HOURS": "night,pre"}, "；现在开场前 20 秒撤单（盘前开始的场次 60 秒）\n"),
                          ({"PREOPEN_US_PRE_CANCEL_SECONDS": "60", "PREOPEN_US_HOURS": "post"}, "；现在开场前 20 秒撤单\n"),
                          ({"PREOPEN_US_PRE_CANCEL_SECONDS": "60", "PREOPEN_US_HOURS": "regular"}, "；现在开场前 20 秒撤单\n"),
                          ({}, "；现在开场前 20 秒撤单\n")):
            bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREOPEN_15M": "off", **env}), m.Store(":memory:"), clock, None)
            bot.preopen_rows = lambda: rows
            bot.tally_fetch = lambda source, symbol, chunks: None  # (no candles here: the prices blank, the rows kept)
            _, said = await bot.cmd_export(m.Request("export", ["预挂明细", "nvda-15m"], 1, 0, 1))
            self.assertTrue(said.startswith(f"📊 {m.tally_name(m.tally_card('NVDA-15M'))}：1 条已结算的成交，合计 −$9.40" + nvda), (env, said))
            _, said = await bot.cmd_export(m.Request("export", ["预挂明细", "btc-5m"], 1, 0, 1))
            self.assertIn("1 条已结算的成交，合计 −$9.40；现在开场前", said, env)
            self.assertNotIn("盘前开始的场次", said, (env, "not a US stock card"))


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(UsPartsTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("US_PARTS_OK")
