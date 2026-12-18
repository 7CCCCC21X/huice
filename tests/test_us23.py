"""1.155.14 (美股 23 小时) — PREOPEN_US_HOURS, 美股卡挂哪些时段. Since Sunday 2026-12-06 21:00 New York time Predict lists the twelve US
stock cards' windows 23 hours a day: every quarter hour from 21:00 to 20:00 the next day, none 20:00–21:00 (the week before: the regular
session alone, 09:30–16:00). The overnight, pre-market and after-hours windows resolve Up or Down like the others.

- 23h (the default): the pre-open mode quotes a US card over Predict's hours (core.us23_session: from 21:00 the evening before a New York
  trading date to 20:00 on it, 13:00 on a half day); the shut stretches between them (20:00–21:00, Friday 20:00 to Sunday 21:00, a holiday
  from 20:00 the evening before, a half day from 13:00) are left out (core.us23_shuts, market_shuts("us23")), and so are the first window
  after each reopen (21:00; PREOPEN_OPEN_QUIET_MINUTES lengthens it) and the regular session's two auction windows — the one starting at
  09:30 and the one at 16:00 (preopen.us_auction) — at the candidate check, in the discovery (window_starts) and at a start (differs);
- regular: as from 1.151.0, to the window (the old code is kept here as the reference);
- the switch is a change of the settings: the mode starts again and what the new hours leave out is withdrawn (23h -> regular: the
  overnight windows), what they keep rests on;
- the model trader and the rule taker as they were.

Run: python tests/test_us23.py
"""
import asyncio
import dataclasses
import datetime as dt
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

Q = 15 * 60_000
est = lambda mo, d, h, mi=0, y=2026: m.et_ms(y, mo, d, h, mi, -5)  # New York wall clock, winter (EST)
edt = lambda mo, d, h, mi=0, y=2026: m.et_ms(y, mo, d, h, mi, -4)  # ...and summer (EDT)
bj = lambda ms: dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).strftime("%m-%d %H:%M")
CARDS = {c.key: c for c in m.WINDOW_UPDOWN_MARKETS}
NVDA = CARDS["NVDA-15M"]
US = ",".join(c.short for c in m.WINDOW_UPDOWN_MARKETS if c.hours == "us")
SHUT23 = "英伟达休市（Predict 的 23 小时以外：纽约时间每天 20:00–21:00、周五 20:00 到周日 21:00，美国假日从前一天 20:00 到当天 21:00，半日市 13:00 后）"
SHUT_REGULAR = "英伟达休市（美股常规交易时段以外：纽约时间 09:30–16:00 以外、周末、美国假日，半日市 13:00 后）"
AUCTION = "竞价在开场那一刻成交、指数跟着跳，买卖失衡开场前就公开了"
OPEN_WHY = f"英伟达开盘竞价那一场（纽约 09:30 开始）不挂：{AUCTION}"
CLOSE_WHY = f"英伟达收盘竞价那一场（纽约 16:00 开始）不挂：{AUCTION}"
WITHDRAWN = ("closing", True, "设置不同，撤掉后重新报价")


def settings(**env):
    return m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env}).preopen


# --- the reference: preopen's checks and discovery as they were before 1.155.14, word for word --------------------------------------
def old_market_shut(rolling, start_ms):
    hours = getattr(rolling, "hours", "")
    if hours and m.market_shuts(hours, start_ms, rolling.end_of(start_ms)):
        return f"{rolling.coin}休市（{m.SHUT_TEXT[hours]}）"
    return ""


def old_session_opening(rolling, start_ms, holidays, quiet_ms):
    if quiet_ms <= 0:
        return False
    if hours := getattr(rolling, "hours", ""):
        return m.reopened_within(hours, start_ms, quiet_ms)
    if not rolling.exchange:
        return False
    tz = dt.timezone(dt.timedelta(hours=m.STOCK_MARKETS[rolling.exchange].utc_offset))
    day = dt.datetime.fromtimestamp(start_ms / 1000, tz).date()
    return any(seg_open <= start_ms < seg_open + quiet_ms for seg_open, _ in m.session_segments(rolling.exchange, day, holidays))


def old_window_starts(now_ms, config, settings):
    out = []
    quiet_ms = P.open_quiet_ms(settings)
    for rolling in m.preopen_cards():
        if rolling.key not in settings.markets:
            continue
        holidays = config.holidays.get(rolling.exchange, frozenset()) if rolling.exchange else frozenset()
        timed = settings.timing(rolling.key)
        start = rolling.first_start(now_ms + timed.entry_cutoff * 1000)
        while start <= now_ms + timed.ahead_minutes * 60_000:
            if (rolling.exists(start, holidays) and not old_market_shut(rolling, start) and not old_session_opening(rolling, start, holidays, quiet_ms)
                    and not P.leaning_window(rolling, start) and P.weekend_ok(settings, rolling.key, start)):
                out.append((rolling, start))
            start = rolling.next_start(start)
    return sorted(out, key=lambda rs: (rs[1], rs[0].key))


def expected_23h(now_ms, settings, key="NVDA-15M"):
    """A US card's windows under 23h, worked out on the New York wall clock from the rules as Predict lists them — not from us23_shuts:
    a window belongs to the trading date it ends before (one starting at 21:00 or later to the next day), which must be a weekday and
    no holiday; the evening's first windows after 21:00 (the quiet minutes) are left out; a day's other windows end by 20:00 (13:00 on
    a half day) and are not the ones starting at 09:30 or 16:00."""
    card, timed = CARDS[key], settings.timing(key)
    quiet = P.open_quiet_ms(settings) // 60_000
    out, start = [], card.first_start(now_ms + timed.entry_cutoff * 1000)
    while start <= now_ms + timed.ahead_minutes * 60_000:
        at, end = m.et_clock(start), m.et_clock(start + Q)
        evening = at.hour >= 21
        day = at.date() + dt.timedelta(days=1 if evening else 0)
        close = (13 if day in m.US_HALF_DAYS else 20) * 60
        if day.weekday() < 5 and day not in m.US_MARKET_HOLIDAYS and (
                (at.hour - 21) * 60 + at.minute >= quiet if evening
                else end.hour * 60 + end.minute <= close and (at.hour, at.minute) not in {(9, 30), (16, 0)}):
            out.append(start)
        start += Q
    return out


class Us23Tests(unittest.IsolatedAsyncioTestCase):
    def test_the_setting(self):
        """PREOPEN_US_HOURS: 23h by default (empty too; 23 / 23小时 as 23h), regular the regular session; anything else reads as regular
        (a second re-check of 1.155.14: it read as the default, the wider of the two). A change of it is a change of the settings (the
        mode starts again: LiveBot.preopen_apply); the control page offers both in the 预挂 group."""
        self.assertEqual((m.PreopenSettings().us_hours, settings().us_hours, m.PREOPEN_US_HOURS_DEFAULT), ("23h", "23h", "23h"))
        self.assertEqual(settings(PREOPEN_US_HOURS="regular").us_hours, "regular")
        self.assertEqual(settings(PREOPEN_US_HOURS=" Regular ").us_hours, "regular")
        for word in ("", "  ", "23h", " 23H ", "23", "23小时"):
            self.assertEqual(settings(PREOPEN_US_HOURS=word).us_hours, "23h", word)
        for bad in ("24h", "on", "off", "us", "常规", "23 hours", "nope"):
            self.assertEqual(settings(PREOPEN_US_HOURS=bad).us_hours, "regular", bad)
        on = settings(PREOPEN_15M="on", LIVE="on", PREDICT_PRIVATE_KEY="a" * 64, PREOPEN_US_HOURS="regular")
        self.assertEqual((on.enabled, on.us_hours), (True, "regular"))
        self.assertNotEqual(settings(), settings(PREOPEN_US_HOURS="regular"))
        self.assertEqual(dataclasses.replace(settings(), us_hours="regular"), settings(PREOPEN_US_HOURS="regular"))
        form = m.CONTROL_FORMS["PREOPEN_US_HOURS"]
        self.assertEqual((form["kind"], form["group"], form["options"][:2]),
                         ("choice", "预挂", [["23h", "23h Predict 开的 23 小时"], ["regular", "regular 只挂常规时段（纽约 09:30–16:00）"]]))
        self.assertEqual([v for v, _ in form["options"][2:]], ["post", "regular,post", "night,regular,post"], "1.155.40: three parts' choices (test_us_parts)")
        keys = [k for k, _, _ in m.CONTROL_KEYS]
        self.assertIn("PREOPEN_US_HOURS", m.CONTROL_KEY_SET)
        self.assertEqual(keys.index("PREOPEN_US_HOURS"), keys.index("PREOPEN_WEEKEND_MARKETS") + 1, "beside the other 'which windows' settings")
        name, hint = next((label, text) for key, label, text in m.CONTROL_KEYS if key == "PREOPEN_US_HOURS")
        self.assertEqual(name, "美股卡挂哪些时段")
        for said in ("23h（默认）", "21:00 到次日 20:00", "北京时间冬令时 10:00 到次日 09:00", "每天 20:00–21:00", "周五 20:00 到周日 21:00",
                     "美国假日（前一天 20:00 到假日当天 21:00）", "半日市 13:00 以后", "21:00 那场", "09:30 开始的那场（开盘竞价）",
                     "16:00 开始的那场（收盘竞价）", "regular = 只挂常规时段（纽约 09:30–16:00）", "按“设置不同”撤掉", "原策略不受影响"):
            self.assertIn(said, hint, said)
        self.assertIn("选 23h 时是纽约时间 21:00", dict((k, h) for k, _, h in m.CONTROL_KEYS)["PREOPEN_OPEN_QUIET_MINUTES"])
        shown = lambda **env: m.Bot.control_value(types.SimpleNamespace(config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env})), "PREOPEN_US_HOURS")
        self.assertEqual((shown(), shown(PREOPEN_US_HOURS="regular"), shown(PREOPEN_US_HOURS="nope")), ("23h", "regular", "regular"))
        self.assertIn("填了别的值（不认识的）按 regular", hint)

    def test_the_control_page_saves_it(self):
        """Saved on the page as any setting: applied at once, said in the answer."""

        class FM:
            def __init__(self, now): self.now = now
            def now_ms(self): return self.now
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                       "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}), m.Store(":memory:"), FM(tp.NOW), None)
        try:
            self.assertEqual(bot.control_value("PREOPEN_US_HOURS"), "23h")
            said = bot.control_set({"PREOPEN_US_HOURS": "regular"})
            self.assertTrue(said["ok"], said)
            self.assertIn("PREOPEN_US_HOURS=regular（原 23h）", said["message"])
            self.assertEqual((bot.config.preopen.us_hours, bot.control_value("PREOPEN_US_HOURS")), ("regular", "regular"))
            self.assertTrue(bot.control_set({"PREOPEN_US_HOURS": None})["ok"])  # (恢复环境变量: the default)
            self.assertEqual(bot.config.preopen.us_hours, "23h")
        finally:
            bot.store.close()

    def test_the_schedule(self):
        """core.us23_session / us23_shuts, market_shuts("us23"): a day from 21:00 the evening before to 20:00, the gaps between them —
        and New York's wall clock across both daylight-time switches."""
        self.assertEqual(m.us23_session(dt.date(2026, 12, 8)), (est(12, 7, 21), est(12, 8, 20)), "Tuesday: Monday 21:00 to 20:00")
        self.assertEqual(m.us23_session(dt.date(2026, 12, 7)), (est(12, 6, 21), est(12, 7, 20)), "Monday: from Sunday 21:00")
        self.assertEqual(m.us23_session(dt.date(2026, 12, 24)), (est(12, 23, 21), est(12, 24, 13)), "a half day ends at 13:00")
        self.assertEqual([m.us23_session(dt.date(2026, 12, d)) for d in (12, 13, 25)], [None, None, None], "weekend, Christmas")
        self.assertEqual(m.SHUT_TEXT["us23"], SHUT23[len("英伟达休市（"):-1])
        # Monday to Thursday: 20:00–21:00; a window may end at 20:00 and start at 21:00
        self.assertEqual(m.us23_shuts(est(12, 8, 0), est(12, 9, 0)), [(est(12, 8, 20), est(12, 8, 21))])
        self.assertEqual(m.us23_shuts(est(12, 8, 19, 45), est(12, 8, 20)) + m.us23_shuts(est(12, 8, 21), est(12, 8, 21, 15)), [])
        # Friday 20:00 to Sunday 21:00
        self.assertEqual(m.us23_shuts(est(12, 11, 12), est(12, 14, 0)), [(est(12, 11, 20), est(12, 13, 21))])
        # a holiday: from 20:00 the evening before to 21:00 on it — Thanksgiving (Thursday), New Year's Day (a Friday: to Sunday's 21:00),
        # Martin Luther King Day 2027 (a Monday: from Friday's 20:00)
        self.assertTrue({dt.date(2026, 11, 26), dt.date(2026, 12, 25), dt.date(2027, 1, 1), dt.date(2027, 1, 18)} <= m.US_MARKET_HOLIDAYS)
        self.assertEqual(m.us23_shuts(est(11, 25, 12), est(11, 26, 23)), [(est(11, 25, 20), est(11, 26, 21))])
        self.assertEqual(m.us23_shuts(est(12, 31, 12), est(1, 4, 0, 0, 2027)), [(est(12, 31, 20), est(1, 3, 21, 0, 2027))])
        self.assertEqual(m.us23_shuts(est(1, 15, 12, 0, 2027), est(1, 19, 0, 0, 2027)), [(est(1, 15, 20, 0, 2027), est(1, 18, 21, 0, 2027))])
        # a half day from 13:00: the day after Thanksgiving to Sunday's 21:00; Christmas Eve, Christmas Day (Friday) and the weekend in one
        self.assertEqual(m.us23_shuts(est(11, 27, 0), est(11, 30, 0)), [(est(11, 27, 13), est(11, 29, 21))])
        self.assertEqual(m.us23_shuts(est(12, 24, 0), est(12, 28, 0)), [(est(12, 24, 13), est(12, 27, 21))])
        # the daylight-time switches: Sunday 2027-03-14 (Friday's 20:00 EST to Sunday's 21:00 EDT — 09:00 Beijing on Monday either side of
        # it) and Sunday 2026-11-01 (Friday's 20:00 EDT to Sunday's 21:00 EST)
        spring = m.us23_shuts(est(3, 12, 12, 0, 2027), edt(3, 16, 0, 0, 2027))
        self.assertEqual(spring, [(est(3, 12, 20, 0, 2027), edt(3, 14, 21, 0, 2027)), (edt(3, 15, 20, 0, 2027), edt(3, 15, 21, 0, 2027))])
        self.assertEqual([bj(x) for x in spring[0]], ["03-13 09:00", "03-15 09:00"])
        self.assertEqual([(m.et_clock(x).hour, m.us_eastern_offset(x)) for x in spring[0]], [(20, -5), (21, -4)])
        fall = m.us23_shuts(edt(10, 30, 12), est(11, 3, 0))
        self.assertEqual(fall, [(edt(10, 30, 20), est(11, 1, 21)), (est(11, 2, 20), est(11, 2, 21))])
        self.assertEqual([bj(x) for x in fall[0]], ["10-31 08:00", "11-02 10:00"])
        # market_shuts names it; "us" (the regular session, the model trader's) is as it was
        self.assertEqual(m.market_shuts("us23", est(12, 11, 12), est(12, 14, 0)), m.us23_shuts(est(12, 11, 12), est(12, 14, 0)))
        self.assertEqual(m.market_shuts("us", est(12, 8, 0), est(12, 9, 0)), [(est(12, 7, 16), est(12, 8, 9, 30)), (est(12, 8, 16), est(12, 9, 9, 30))])
        self.assertEqual(m.reopened_within("us23", est(12, 8, 21), Q), True)
        self.assertEqual((m.reopened_within("us23", est(12, 8, 9, 30), Q), m.reopened_within("us23", est(12, 8, 21, 15), Q)), (False, False))
        self.assertEqual(m.reopened_within("us23", edt(3, 14, 21, 0, 2027), Q), True, "Sunday's reopen, the first after the switch")

    def test_the_card_hours(self):
        """card_hours: a US card's hours are Predict's 23 hours under 23h, the regular session under regular or with no settings (the
        model trader's); every other card's its own."""
        s23, reg = settings(), settings(PREOPEN_US_HOURS="regular")
        self.assertEqual([P.card_hours(NVDA, x) for x in (s23, reg, None)], ["us23", "us", "us"])
        self.assertEqual([P.card_hours(CARDS[k], s23) for k in ("XAU-15M", "BTC-15M", "SKHYNIX-15M")], ["cme", "", ""])
        self.assertEqual(P.card_hours(m.HOURLY_UPDOWN_MARKETS[0], s23), "")
        self.assertEqual(P.card_hours(NVDA, types.SimpleNamespace()), "us23", "a settings object without the field: the default")

    def test_window_starts(self):
        """The discovery over a day of an NVDA card: 23h quotes every window Predict lists but the shut, the reopen's first and the two
        auction windows; regular is the regular session but its first — exactly as before."""
        ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda,btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_OPEN_QUIET_MINUTES="15")
        try:
            config, s23 = ctl.owner.config, ctl.settings
            reg = dataclasses.replace(s23, us_hours="regular")
            now = est(12, 7, 19)  # Monday 19:00 New York (08:00 Beijing on Tuesday): the next 24 hours
            got = P.window_starts(now, config, s23)
            nvda = [s for r, s in got if r.key == "NVDA-15M"]
            left = {est(12, 7, 20), est(12, 7, 20, 15), est(12, 7, 20, 30), est(12, 7, 20, 45), est(12, 7, 21), est(12, 8, 9, 30), est(12, 8, 16)}
            self.assertEqual(nvda, [s for s in range(est(12, 7, 19, 15), est(12, 8, 19) + 1, Q) if s not in left])
            self.assertEqual((len(nvda), nvda, len([s for r, s in got if r.key == "BTC-15M"])), (89, expected_23h(now, s23), 96))
            for at in (est(12, 7, 19, 45), est(12, 7, 21, 15), est(12, 8, 3), est(12, 8, 4), est(12, 8, 9, 15), est(12, 8, 9, 45),
                       est(12, 8, 15, 45), est(12, 8, 16, 15), est(12, 8, 18, 45)):
                self.assertIn(at, nvda, m.et_clock(at))
            for at in (est(12, 7, 20), est(12, 7, 20, 45), est(12, 7, 21), est(12, 8, 9, 30), est(12, 8, 16)):
                self.assertNotIn(at, nvda, m.et_clock(at))
            self.assertEqual((nvda[3], bj(nvda[3])), (est(12, 7, 21, 15), "12-08 10:15"), "the first after the reopen: 10:15 Beijing in winter")
            # regular: 09:45–15:45 New York (the 09:30 open's first left out) — and every card's windows exactly as before
            regular = P.window_starts(now, config, reg)
            self.assertEqual([s for r, s in regular if r.key == "NVDA-15M"], list(range(est(12, 8, 9, 45), est(12, 8, 15, 45) + 1, Q)))
            self.assertEqual(regular, old_window_starts(now, config, reg))
            # the quiet minutes lengthen the reopen's (21:00 and 21:15 at 30), not the auction's (09:45 quoted)
            longer = [s for r, s in P.window_starts(now, config, dataclasses.replace(s23, open_quiet_minutes=30)) if r.key == "NVDA-15M"]
            self.assertEqual((est(12, 7, 21) in longer, est(12, 7, 21, 15) in longer, est(12, 7, 21, 30) in longer), (False, False, True))
            self.assertEqual((est(12, 8, 9, 30) in longer, est(12, 8, 9, 45) in longer, est(12, 8, 16) in longer), (False, True, False))
            self.assertEqual(longer, expected_23h(now, dataclasses.replace(s23, open_quiet_minutes=30)))
            # Friday: the last ends at 20:00, nothing until Sunday's 21:15
            friday = [s for r, s in P.window_starts(est(12, 11, 19), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual((friday[0], len(friday)), (est(12, 11, 19, 15), 3), "19:15, 19:30, 19:45")
            sunday = [s for r, s in P.window_starts(est(12, 13, 12), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual(sunday[0], est(12, 13, 21, 15))
            # Christmas Eve's half day: its last window ends at 13:00, its 09:30 left out; then nothing until Sunday 12-27's 21:15
            eve = [s for r, s in P.window_starts(est(12, 24, 0), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual((eve[0], eve[-1], est(12, 24, 9, 30) in eve, est(12, 24, 9, 15) in eve, len(eve)), (est(12, 24, 0, 15), est(12, 24, 12, 45), False, True, 50))
            self.assertEqual([s for r, s in P.window_starts(est(12, 25, 12), config, s23) if r.key == "NVDA-15M"], [])
            # Martin Luther King Day: from Friday's 20:00 to Monday's 21:00
            mlk = [s for r, s in P.window_starts(est(1, 17, 23, 0, 2027), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual(mlk[0], est(1, 18, 21, 15, 2027))
            # the daylight-time switches: Sunday's first after the reopen at 21:15 New York either way — 09:15 / 10:15 Beijing
            spring = [s for r, s in P.window_starts(edt(3, 14, 12, 0, 2027), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual((spring[0], bj(spring[0])), (edt(3, 14, 21, 15, 2027), "03-15 09:15"))
            fall = [s for r, s in P.window_starts(est(11, 1, 12), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual((fall[0], bj(fall[0])), (est(11, 1, 21, 15), "11-02 10:15"))
            friday_fall = [s for r, s in P.window_starts(edt(10, 30, 12), config, s23) if r.key == "NVDA-15M"]
            self.assertEqual((m.et_clock(friday_fall[-1]).strftime("%H:%M"), bj(friday_fall[-1])), ("19:45", "10-31 07:45"))
        finally:
            ctl.ledger.close()

    def test_every_card_over_weeks(self):
        """Every card, every few hours over weeks with holidays, half days and both switches: under regular the discovery is the old
        one window for window; under 23h the other cards' are too, and each US card's are those Predict's hours give (expected_23h)."""
        ctl, _, _ = tp.controller(PREOPEN_MARKETS="all", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_OPEN_QUIET_MINUTES="15")
        us, _, _ = tp.controller(PREOPEN_MARKETS=US, PREOPEN_AHEAD_MINUTES="1440", PREOPEN_OPEN_QUIET_MINUTES="30")
        try:
            s23 = ctl.settings
            reg = dataclasses.replace(s23, us_hours="regular")
            nows = ([edt(10, 29, 1) + i * 19 * 3600_000 for i in range(6)] + [est(11, 24, 2) + i * 17 * 3600_000 for i in range(8)]
                    + [est(12, 22, 3) + i * 23 * 3600_000 for i in range(14)] + [est(3, 11, 6, 0, 2027) + i * 21 * 3600_000 for i in range(5)])
            for now in nows:
                regular = P.window_starts(now, ctl.owner.config, reg)
                self.assertEqual(regular, old_window_starts(now, ctl.owner.config, reg), bj(now))
                got = P.window_starts(now, ctl.owner.config, s23)
                not_us = lambda starts: [x for x in starts if getattr(x[0], "hours", "") != "us"]
                self.assertEqual(not_us(got), not_us(old_window_starts(now, ctl.owner.config, s23)), bj(now))
                for key in ("NVDA-15M", "QQQ-15M"):
                    self.assertEqual([s for r, s in got if r.key == key], expected_23h(now, s23, key), (key, bj(now)))
                quiet30 = P.window_starts(now, us.owner.config, us.settings)
                self.assertEqual([s for r, s in quiet30 if r.key == "MSFT-15M"], expected_23h(now, us.settings, "MSFT-15M"), bj(now))
                self.assertTrue({r.key for r, _ in quiet30} <= {c.key for c in CARDS.values() if c.hours == "us"})
            # the checks themselves: as before for every card under regular, and for every card but the US ones under 23h
            holidays = frozenset()
            for card in m.preopen_cards():
                for start in range(card.first_start(est(12, 24, 0)), est(12, 29, 0), card.cycle_ms):
                    self.assertEqual(P.market_shut(card, start, reg), old_market_shut(card, start), (card.key, bj(start)))
                    self.assertEqual(P.session_opening(card, start, holidays, Q, reg), old_session_opening(card, start, holidays, Q), (card.key, bj(start)))
                    if getattr(card, "hours", "") != "us":
                        self.assertEqual(P.market_shut(card, start, s23), old_market_shut(card, start), (card.key, bj(start)))
                        self.assertEqual(P.session_opening(card, start, holidays, Q, s23), old_session_opening(card, start, holidays, Q))
        finally:
            ctl.ledger.close()
            us.ledger.close()

    def test_the_candidate_check(self):
        """candidate_problem — the listings' check — says why: Predict's shut, the two auctions under 23h; the regular session's shut
        under regular (its reopen's first is the discovery's to leave out, as before)."""
        # tp.NOW: Thursday 2026-11-05 20:00 New York (EST), Friday 09:00 Beijing
        ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440")
        reg, _, _ = tp.controller(PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_HOURS="regular")
        try:
            why = lambda c, at: P.candidate_problem(tp.market("nvda", at=at, mid=7), tp.NOW, c.owner.config, c.settings)
            self.assertEqual([why(ctl, at) for at in (est(11, 6, 9, 30), est(11, 6, 16), est(11, 5, 20, 30), est(11, 6, 19, 45), est(11, 6, 20))],
                             [OPEN_WHY, CLOSE_WHY, SHUT23, "", SHUT23])
            self.assertEqual([why(ctl, at) for at in (est(11, 5, 21, 15), est(11, 6, 3), est(11, 6, 9, 15), est(11, 6, 9, 45), est(11, 6, 16, 15))],
                             ["", "", "", "", ""])
            self.assertIsNone(P.candidate(tp.market("nvda", at=est(11, 6, 9, 30), mid=7), tp.NOW, ctl.owner.config, ctl.settings))
            self.assertEqual([why(reg, at) for at in (est(11, 6, 3), est(11, 6, 16), est(11, 6, 9, 30), est(11, 6, 10))], [SHUT_REGULAR, SHUT_REGULAR, "", ""])
            # the checks with the settings given; with none, the card's own hours (the regular session) as ever
            self.assertEqual((P.market_shut(NVDA, est(11, 6, 9, 30), ctl.settings), P.market_shut(NVDA, est(11, 6, 9, 30))), (OPEN_WHY, ""))
            self.assertEqual(P.market_shut(NVDA, est(11, 6, 3)), SHUT_REGULAR)
            self.assertEqual((P.us_auction(est(11, 6, 9, 30)), P.us_auction(est(11, 6, 16)), P.us_auction(est(11, 6, 9, 45))),
                             (OPEN_WHY[len("英伟达"):], CLOSE_WHY[len("英伟达"):], ""))
            self.assertEqual((P.us_auction(est(11, 26, 9, 30)), P.us_auction(est(11, 7, 9, 30))), ("", ""), "no session: a holiday, a Saturday")
            self.assertEqual(P.us_auction(est(11, 27, 13)), "收盘竞价那一场（纽约 13:00 开始）不挂：" + AUCTION, "a half day's close…")
            self.assertEqual(P.market_shut(NVDA, est(11, 27, 13), ctl.settings), SHUT23, "…is where Predict's hours end: the shut said")
            # us_auction's day cache (core.us_auction_starts) against the plain reading of us_session, across both switches and holidays
            for first in (edt(10, 26, 0), est(11, 23, 0), est(12, 21, 0), est(3, 8, 0, 0, 2027)):
                for ms in range(first, first + 14 * m.DAY_MS, Q):
                    session = m.us_session(m.et_date(ms))
                    self.assertEqual(bool(P.us_auction(ms)), bool(session) and ms in session, bj(ms))
        finally:
            ctl.ledger.close()
            reg.ledger.close()

    async def test_what_rests_at_a_start(self):
        """differs / adopt — what a start (a settings change) keeps: under 23h an overnight window and a regular one rest on, the two
        auction windows are withdrawn (placed here with the check patched out: no version quotes them — regular leaves 09:30 out as
        the open's first, 16:00 as shut); switched to regular, the overnight window is withdrawn too, a free withdrawal, and the
        regular one rests on; switched back, what regular kept rests on. With 改设置只对新挂的生效 (PREOPEN_KEEP_PLACED) on as well as
        off: a window the hours leave out is no quote to keep as placed (differs' None)."""
        overnight, ten, opening, closing = est(11, 6, 3), est(11, 6, 10), est(11, 6, 9, 30), est(11, 6, 16)
        markets = [tp.market("nvda", at=at, mid=70 + i) for i, at in enumerate((overnight, ten, opening, closing))]
        slug = lambda at: f"nvda-updown-15m-{at // 1000}"
        for keep in ("off", "on"):
            with self.subTest(keep=keep), tempfile.TemporaryDirectory() as folder:
                env = {"STATE_DB": str(Path(folder) / "s.sqlite3"), "PREOPEN_KEEP_PLACED": keep}
                ctl, api, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", **env)
                for mk in markets[:2]:
                    c = P.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
                    self.assertEqual(await ctl.place_pair(c), "", c["slug"])
                with patch.object(P, "market_shut", lambda rolling, start, settings=None: ""):  # (the check patched out)
                    for mk in markets[2:]:
                        c = P.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
                        self.assertEqual(await ctl.place_pair(c), "", c["slug"])
                self.assertEqual({k: r["phase"] for k, r in ctl.ledger.rows.items()}, {slug(at): "active" for at in (overnight, ten, opening, closing)})
                ctl.keep_on_stop = True
                await ctl.on_stop()
                ctl.ledger.close()

                # the mode started again under 23h: the auction windows withdrawn, the others taken over
                again, _, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", **env)
                again.api = again.cancel_api = api
                api.ctl = again
                rows = again.ledger.rows
                self.assertEqual([again.differs(rows[slug(at)]) for at in (overnight, ten, opening, closing)], ["", "", None, None])
                # ...for the reasons the candidate check gives (market_shut with the settings in force): the two auctions
                self.assertEqual([P.market_shut(NVDA, at, again.settings) for at in (overnight, ten, opening, closing)], ["", "", OPEN_WHY, CLOSE_WHY])
                again.adopt()
                self.assertEqual([(rows[slug(at)]["phase"], rows[slug(at)].get("free"), rows[slug(at)].get("reason")) for at in (opening, closing)], [WITHDRAWN] * 2)
                self.assertEqual((rows[slug(overnight)]["phase"], rows[slug(ten)]["phase"], again.resumed), ("active", "active", 2))
                for at in (opening, closing):
                    await again.cancel_pair(rows[slug(at)], rows[slug(at)]["reason"])
                await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
                again.keep_on_stop = True
                await again.on_stop()
                again.ledger.close()

                # switched to regular: the overnight window is withdrawn (a free withdrawal), the 10:00 one rests on
                regular, _, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_US_HOURS="regular", **env)
                regular.api = regular.cancel_api = api
                api.ctl = regular
                rows = regular.ledger.rows
                self.assertEqual((regular.differs(rows[slug(overnight)]), regular.differs(rows[slug(ten)])), (None, ""))
                self.assertEqual((P.market_shut(NVDA, overnight, regular.settings), P.market_shut(NVDA, ten, regular.settings)), (SHUT_REGULAR, ""))
                regular.adopt()
                pair = rows[slug(overnight)]
                self.assertEqual((pair["phase"], pair.get("free"), pair.get("reason")), WITHDRAWN)
                self.assertEqual((rows[slug(ten)]["phase"], regular.resumed), ("active", 1))
                await regular.cancel_pair(pair, pair["reason"])
                await asyncio.gather(*list(regular.settling.values()), return_exceptions=True)
                self.assertNotEqual(pair["phase"], "active", "withdrawn, its final reads to come")
                self.assertEqual(sorted(api.removed), sorted(str(o["id"]) for at in (opening, closing, overnight) for o in rows[slug(at)]["orders"].values()))
                # it is not quoted again under regular: the discovery leaves it out
                self.assertNotIn(overnight, [s for _, s in P.window_starts(tp.NOW, regular.owner.config, regular.settings)])
                regular.keep_on_stop = True
                await regular.on_stop()
                regular.ledger.close()

                # and back to 23h: the 10:00 window regular kept rests on
                back, _, _ = tp.controller(markets, PREOPEN_MARKETS="nvda", PREOPEN_AHEAD_MINUTES="1440", **env)
                back.api = back.cancel_api = api
                api.ctl = back
                back.adopt()
                self.assertEqual((back.ledger.rows[slug(ten)]["phase"], back.resumed), ("active", 1))
                back.keep_on_stop = True
                await back.on_stop()
                back.ledger.close()

    async def test_the_status_says_which(self):
        """/preopen says the hours in force, the reopen's minutes with them; the round-the-clock cards say nothing of it."""
        words23 = ("英伟达、微软挂 Predict 开的 23 小时（纽约时间 21:00 到次日 20:00，半日市到 13:00；每天 20:00–21:00、周末、美国假日不挂），"
                   "重开后头 {} 分钟、09:30 开盘和 16:00 收盘那一场不挂")
        regular = "英伟达、微软只挂美股常规交易时段内的场次（纽约时间 09:30–16:00，美国假日、半日市按日历），开盘后头 {} 分钟的不挂"
        for env, said, unsaid in (({}, words23.format(15), "只挂美股常规交易时段"),
                                  ({"PREOPEN_OPEN_QUIET_MINUTES": "30"}, words23.format(30), "只挂美股常规交易时段"),
                                  ({"PREOPEN_US_HOURS": "regular"}, regular.format(15), "Predict 开的 23 小时"),
                                  ({"PREOPEN_US_HOURS": "regular", "PREOPEN_OPEN_QUIET_MINUTES": "30"}, regular.format(30), "Predict 开的 23 小时")):
            ctl, _, _ = tp.controller(PREOPEN_MARKETS="nvda,msft,btc", **env)
            status = ctl.status()
            self.assertIn("；" + said, status, env)
            self.assertNotIn(unsaid, status, env)
            await tp.PreopenTests.finish(None, ctl)
        btc, _, _ = tp.controller(PREOPEN_MARKETS="btc")
        self.assertNotIn("23 小时", btc.status())
        self.assertNotIn("常规交易时段", btc.status())
        await tp.PreopenTests.finish(None, btc)

    def test_the_model_trader_and_the_rule_taker_as_they_were(self):
        """The model trader keeps a US card to the regular session whatever PREOPEN_US_HOURS says (window_hours_hold); the rule taker's
        windows are gold's and oil's (CME's hours)."""
        hold = lambda at: m.window_hours_hold(NVDA.window_spec(at))
        self.assertEqual(hold(est(12, 8, 3)), SHUT_REGULAR + "：指数不动，暂不给建议")
        self.assertEqual(hold(est(12, 8, 9, 30)), "英伟达重新开盘后的第一场：休市期间的消息在指数动之前就已公开，暂不给建议")
        self.assertEqual((hold(est(12, 8, 9, 45)), hold(est(12, 8, 15, 45))), ("", ""))
        self.assertEqual(hold(est(12, 8, 16)), SHUT_REGULAR + "：指数不动，暂不给建议")
        import rules
        self.assertEqual({CARDS[r.card].hours if r.card in CARDS else "" for r in rules.RULES}, {"cme"})


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Us23Tests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("US23_OK")
