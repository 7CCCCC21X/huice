"""1.155.41 — a review of the newest code at the size the bot runs at (29 cards, 25,000 resting records), the pre-open mode's part:

- a window's removal leaves AT its cancel time: the cancellation loop sleeps until the soonest cancel time still ahead (it slept a
  fixed half second, so the removal left up to half a second late, a quarter second on average) — never before it, never in a spin;
- a cancel time's batches go side by side, up to CANCEL_PARALLEL (four at a time before: the fifth batch waited a round trip);
- an order of Predict's NEW protocol that the book itself closed (a post-only crossing: CANCELLED / REJECTED_POST_ONLY) is taken for
  Predict's refusal, as a legacy INVALIDATED one is — named in the status, quoted again only REFUSED_RETRY_MS on;
- the day's windows: each window's verdict is worked out once and kept (window_starts' ``kept``), the list the same element for element;
- the market re-reads go to the windows within the hour of their start first, REFRESH_FAR_SHARE of a pass kept for the far ones.

Offline. Run: python tests/test_review_preopen.py
"""
import asyncio
import dataclasses
import datetime as dt
import pathlib
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as p  # noqa: E402
import test_preopen as TP  # noqa: E402  (its helpers: controller, market, Api; its suite runs only as __main__)
import test_predict_preopen as V  # noqa: E402  (the new protocol's stand-in API)

NOW = TP.NOW
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "STATE_DB": ":memory:", "PREOPEN_AHEAD_MINUTES": "1440"}
# a card of every kind: 15-minute, 5-minute, hourly and daily crypto; gold and oil (CME's shut, the rule taker's windows); a US stock
# (Predict's 23 hours, the auctions, the parts of the day); a Korean and a Chinese stock (the exchange's sessions and holidays)
CARDS = "BTC-15M,BTC-5M,BTC-1H,BTC-1D,XAU-15M,CL-15M,AMZN-15M,SKHYNIX-15M,UNITREE-15M"


def config(**env):
    return m.Config.from_env({**BASE, "PREOPEN_MARKETS": CARDS, **env})


class audit_off:
    """The cross-check of the kept verdicts against the plain computation (core.TRADE_AUDIT: on in every test run) switched off for a
    stretch — to see what the kept path does by itself, as in production."""

    def __enter__(self):
        self.was, m.TRADE_AUDIT = m.TRADE_AUDIT, False

    def __exit__(self, *exc):
        m.TRADE_AUDIT = self.was


class ReviewPreopen(unittest.IsolatedAsyncioTestCase):
    async def finish(self, ctl):
        for task in ctl.settling.values():
            task.cancel()
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        ctl.ledger.close()

    # --- the cancel at its time ------------------------------------------------------------------------------------------------
    async def test_the_soonest_cancel_time_ahead_is_what_the_loop_sleeps_to(self):
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc")
        pairs = await TP.PreopenTests.book_of(self, ctl, api, 3)
        at = NOW + 600_000
        for k, pair in enumerate(pairs):
            pair["cancel_ms"] = at + k * 60_000
        ctl.ledger.save_many(pairs)
        self.assertEqual((ctl.next_cancel_ms, ctl.cancel_nap()), (float("inf"), p.CANCEL_TURN_S), "nothing looked at yet: a turn as ever")
        self.assertEqual((ctl.due(clock.ms), ctl.next_cancel_ms), ([], at))
        self.assertEqual(ctl.cancel_nap(), p.CANCEL_TURN_S, "ten minutes off: the turn as ever")
        clock.ms = at - 300
        self.assertEqual(ctl.due(clock.ms), [])
        self.assertAlmostEqual(ctl.cancel_nap(), 0.3)
        clock.ms = at - 1  # (a wake a millisecond early: the next turn at once — CANCEL_WAKE_MIN_S, never 0)
        self.assertEqual((ctl.due(clock.ms), ctl.cancel_nap()), ([], p.CANCEL_WAKE_MIN_S))
        clock.ms = at
        self.assertEqual((ctl.due(clock.ms), ctl.next_cancel_ms), ([pairs[0]], at + 60_000), "at its time it is due's to return — never waited for")
        clock.ms = at + 60_000 + 40  # the next one's time reached while the turn worked: the next turn at once
        self.assertEqual(ctl.cancel_nap(), p.CANCEL_WAKE_MIN_S)
        self.assertGreater(p.CANCEL_WAKE_MIN_S, 0)
        # a pair still being placed is place_pair's (due passes it over): its cancel time is not waited for
        clock.ms = at + 1
        ctl.placing.add(pairs[1]["slug"])
        self.assertEqual((ctl.due(clock.ms), ctl.next_cancel_ms), ([pairs[0]], at + 120_000))
        ctl.placing.clear()
        # a pair withdrawn is closing: its next try (retry_ms) comes with the loop's turns, it is no cancel time
        await ctl.cancel_many([pairs[0]], "到时撤单或真实交易暂停", free=True, patient=False)
        self.assertNotEqual(pairs[0]["phase"], "active")
        ctl.due(clock.ms)
        self.assertEqual(ctl.next_cancel_ms, at + 60_000)
        # an operator's stop: every resting pair is due now — none is waited for
        ctl.manual_pause = True
        due = ctl.due(clock.ms)
        self.assertLessEqual({pairs[1]["slug"], pairs[2]["slug"]}, {q["slug"] for q in due})
        self.assertEqual((ctl.next_cancel_ms, ctl.cancel_nap()), (float("inf"), p.CANCEL_TURN_S))
        await self.finish(ctl)

    async def one_cancel(self, ahead_ms: int) -> tuple[int, int]:
        """The real cancellation loop on a real clock, one pair's cancel time ``ahead_ms`` after the loop's first turn: how many
        milliseconds after its cancel time the removal left, and the turns the loop took till then."""
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc")
        pairs = await TP.PreopenTests.book_of(self, ctl, api, 2)
        began = time.monotonic()
        ctl.owner.market.now_ms = lambda: NOW + int((time.monotonic() - began) * 1000)
        at = ctl.now() + ahead_ms
        pairs[0]["cancel_ms"] = at
        ctl.ledger.save_many(pairs)
        sent, turns, plain, due = [], [], api.remove_orders, ctl.due

        async def remove_orders(ids):
            sent.append(ctl.now())
            return await plain(ids)

        def counted(now_ms):
            if not sent:
                turns.append(now_ms)
            return due(now_ms)
        api.remove_orders, ctl.due = remove_orders, counted
        loop = asyncio.create_task(ctl.cancellation_loop())
        try:
            for _ in range(600):
                if sent:
                    break
                ctl.account_at = ctl.now()
                await asyncio.sleep(0.005)
        finally:
            ctl.stop.set()
            await asyncio.wait_for(asyncio.gather(loop, return_exceptions=True), 5)
            await self.finish(ctl)
        self.assertTrue(sent, "the pair's removal went out")
        self.assertEqual(set(api.removed), set(p.removable_ids(pairs[0])) | {o["id"] for o in pairs[0]["orders"].values()}, "its orders, the other pair's left resting")
        return sent[0] - at, len(turns)

    async def test_a_windows_removal_leaves_at_its_cancel_time(self):
        """The loop's first turn finds the cancel time 120 ms ahead. It slept its half second all the same, so the removal left 380 ms
        late (anywhere from 0 to 500 ms by where the time fell in the sleep); now it wakes for the time. Never early: due returns a
        pair only at its time. A busy machine may hold one try up: any of three within the bound shows the wake (before: none)."""
        lates = []
        for _ in range(3):
            late, turns = await self.one_cancel(120)
            self.assertGreaterEqual(late, 0, "never before its cancel time")
            self.assertLessEqual(turns, 5, "the loop woke for the time: it did not spin up to it")
            lates.append(late)
            if late < 150:
                break
        self.assertLess(min(lates), 150, f"the removal left at its cancel time, not at the loop's next half second: {lates} ms after it")

    # --- a cancel time's batches side by side ------------------------------------------------------------------------------------
    async def test_a_cancel_times_batches_go_side_by_side(self):
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc")
        # (the mode's own clients, before the tests' stand-in took their place: the cancels' gate, the batches' as it was)
        self.assertEqual((ctl.cancel_made.gate._value, ctl.bulk_api.gate._value, ctl.cancel_made.read_gate._value),
                         (p.CANCEL_PARALLEL, L.PredictApi.PARALLEL, L.PredictApi.READ_PARALLEL))
        self.assertGreater(p.CANCEL_PARALLEL, p.BULK_WORKERS)
        pairs = await TP.PreopenTests.book_of(self, ctl, api, 40)
        ctl._remove_limit = L.RemoveLimit(ok=4, cap=5, at=NOW)  # four ids a request
        self.assertEqual(ctl.remove_limit().size(), 4)
        flying, most, plain = [0], [0], api.remove_orders

        async def remove_orders(ids):
            flying[0] += 1
            most[0] = max(most[0], flying[0])
            try:
                await asyncio.sleep(0.03)
                return await plain(ids)
            finally:
                flying[0] -= 1
        api.remove_orders = remove_orders

        hands, remove_ids = [], ctl.remove_ids

        async def noted(*a, **k):
            hands.append(k["workers"])
            return await remove_ids(*a, **k)
        ctl.remove_ids = noted

        async def withdraw(some, patient):
            most[0] = 0
            out = await ctl.cancel_many(some, "到时撤单或真实交易暂停", free=True, patient=patient)
            self.assertEqual((len(out["removed"]), out["left"], out["failed"]), (2 * len(some), [], []))
            return most[0]
        self.assertEqual(await withdraw(pairs[:14], False), 7, "a cancel time's seven batches: all at once (four at a time before)")
        self.assertEqual(await withdraw(pairs[14:16], False), 1, "one batch: one request")
        self.assertEqual(await withdraw(pairs[16:36], False), p.CANCEL_PARALLEL, "ten batches: as many as the cancel client lets through")
        self.assertEqual(await withdraw(pairs[36:], None), 2, "the few: one try each, as before")
        again = await TP.PreopenTests.book_of(self, ctl, api, 16)
        self.assertEqual(await withdraw(again, True), p.BULK_WORKERS, "a patient withdrawal (a pause, a settings change): four at a time, as before")
        self.assertEqual(hands, [7, p.BULK_WORKERS, p.CANCEL_PARALLEL, p.BULK_WORKERS, p.BULK_WORKERS],
                         "as many hands as there are batches — four at the least, as before; the cancel client's eight at the most")
        await self.finish(ctl)

    async def test_the_further_keys_cancel_clients_are_as_wide(self):
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc", PREDICT_API_KEY="main-key", PREOPEN_API_KEY="pre-key", PREOPEN_API_KEYS="more-1,more-2")
        self.assertEqual(len(ctl.more_cancel), 2)
        self.assertEqual({c.gate._value for c in ctl.more_cancel.values()}, {p.CANCEL_PARALLEL}, "cancel_now sends there while the first key cools down")
        await self.finish(ctl)

    # --- the new protocol's own closing of an order ---------------------------------------------------------------------------------
    async def test_an_order_predict_closed_itself_on_the_new_protocol_is_its_refusal(self):
        V.clear()
        self.addCleanup(V.clear)
        at = NOW + 3 * 3600_000
        new = [V.v2_market(at=at + k * 900_000, mid=200 + k, cond=V.COND + k) for k in range(6)]
        old = [TP.market(mid=300 + k, at=at + (6 + k) * 900_000) for k in range(2)]
        for mk in new:
            V.predict(mk["categorySlug"])
        ctl, api, clock = V.controller([*new, *old], PREOPEN_PREDICT_PROTOCOL="on", PREOPEN_AHEAD_MINUTES="600", PREOPEN_MARKETS="btc")
        pairs = []
        for mk in [*new, *old]:
            c = p.candidate(mk, NOW, ctl.owner.config, ctl.settings)
            self.assertEqual(await ctl.place_pair(c), "")
            pairs.append(ctl.ledger.rows[c["slug"]])
        self.assertEqual([p.pair_v2(q) for q in pairs], [True] * 6 + [False] * 2)
        await ctl.account()
        down = lambda q: q["orders"]["down"]
        v2 = lambda q: api.v2[down(q)["hash"]]
        v2(pairs[0]).update(status="CANCELLED", statusReason="REJECTED_POST_ONLY", amountRemaining="0")  # the book: it would have crossed
        v2(pairs[1]).update(status="CANCELLED", statusReason="USER", amountRemaining="0")                # the account's own removal (the site)
        v2(pairs[2]).update(status="CANCELLED", statusReason="SOMETHING_NEW", amountRemaining="0")        # a reason not known here: Predict's doing
        v2(pairs[3]).update(status="EXPIRED", statusReason=None, amountRemaining="0")                     # no reason given
        v2(pairs[4]).update(status="CANCELLED", statusReason="ONCHAIN", amountRemaining="0")              # the account's own, on the Exchange
        v2(pairs[5]).update(status="CANCELLED", statusReason="user", amountRemaining="0")                # ...the reason in another case: its own all the same
        api.rows[down(pairs[6])["hash"]].update(status="INVALIDATED")                                    # legacy: Predict's refusal, as ever
        api.rows[down(pairs[7])["hash"]].update(status="CANCELLED", statusReason="REJECTED_POST_ONLY")  # legacy: judged by its status alone, as ever
        clock.ms += 11_000
        await ctl.account()  # (the snapshot no longer lists them)
        for pair in pairs:
            await ctl.monitor_pair(pair)
        self.assertEqual([bool(down(q).get("refused")) for q in pairs], [True, False, True, False, False, False, True, False])
        self.assertEqual([p.refused_pair(q) for q in pairs], [True, False, True, False, False, False, True, False])
        self.assertEqual(down(pairs[0])["refused_why"], "CANCELLED：REJECTED_POST_ONLY")
        self.assertIn("挂上后被 Predict 作废（CANCELLED：REJECTED_POST_ONLY", p.refusal_words(pairs[0]))
        self.assertTrue(down(pairs[0])["refused_ctx"].get("crossing"), "named a post-only crossing, as an outright refusal that says so is")
        self.assertEqual(down(pairs[2])["refused_why"], "CANCELLED：SOMETHING_NEW")
        self.assertEqual(down(pairs[6])["refused_why"], "INVALIDATED")
        self.assertEqual(len(ctl.refusals), 3)
        self.assertTrue(all(q["phase"] != "active" for q in pairs), "a side ended unfilled: the other withdrawn, each of them")
        # each runs to its accounting (the withdrawn side's final read LATE_FILL_MS on); the refused level is not quoted again at once
        clock.ms += p.LATE_FILL_MS + 1_000
        for pair in pairs:
            await ctl.cancel_pair(pair, pair.get("reason") or "")
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertTrue(all(q.get("accounted") for q in pairs))
        self.assertEqual([ctl.supersedable(q) for q in pairs], [False, True, False, True, True, True, False, True],
                         "Predict's refusal is quoted again REFUSED_RETRY_MS on — the new protocol's was quoted again at once, into the same book")
        clock.ms += p.REFUSED_RETRY_MS
        self.assertTrue(all(ctl.supersedable(q) for q in pairs))
        await self.finish(ctl)

    # --- the day's windows: each verdict worked out once ----------------------------------------------------------------------------
    def test_the_kept_verdicts_give_the_same_windows(self):
        """Every kind of card, through a day and a half in steps of 23 minutes (a Friday into the weekend), under seven settings: the
        list with the verdicts kept is the plain one, element for element — and the same again from one dict handed on from one
        settings object to the next (each has its own verdicts: the weekend, the US hours, the quiet minutes)."""
        configs = [config(), config(PREOPEN_US_HOURS="regular"), config(PREOPEN_US_HOURS="post"), config(PREOPEN_US_HOURS="regular,post"),
                   config(PREOPEN_WEEKEND="off"), config(PREOPEN_WEEKEND="btc"), config(PREOPEN_OPEN_QUIET_MINUTES="45", PREOPEN_AHEAD_MINUTES="300")]
        moments = [NOW + k * 23 * 60_000 for k in range(95)]
        shared: dict = {}
        with audit_off():
            lists = set()
            for cfg in configs:
                own: dict = {}
                for at in moments:
                    plain = p.window_starts(at, cfg, cfg.preopen)
                    self.assertEqual(p.window_starts(at, cfg, cfg.preopen, own), plain)
                    self.assertEqual(p.window_starts(at, cfg, cfg.preopen, own), plain, "and again from what is kept")
                    self.assertEqual([(s, r.key) for r, s in plain], sorted((s, r.key) for r, s in plain), "soonest first, then by the card's key")
                lists.add(tuple((r.key, s) for r, s in p.window_starts(moments[0], cfg, cfg.preopen)))
            first, cards = p.window_starts(moments[0], configs[0], configs[0].preopen), [r.key for r in m.preopen_cards()]
            self.assertNotEqual(first, sorted(first, key=lambda rs: (cards.index(rs[0].key), rs[1])), "(not the order they are worked out in: card by card)")
            self.assertEqual(len(lists), len(configs), "the settings really differ in their windows (a Friday morning: every card has its day ahead)")
            for at in moments[::9]:
                for cfg in configs:  # one dict, a different settings object at every call
                    self.assertEqual(p.window_starts(at, cfg, cfg.preopen, shared), p.window_starts(at, cfg, cfg.preopen))
                    self.assertIs(shared["settings"], cfg.preopen)
        self.assertEqual(m.TRADE_AUDIT_FAILS, [])

    def test_a_verdict_is_worked_out_once_a_window(self):
        cfg = config()
        asked, real = [], p.market_shut

        def counted(rolling, start_ms, settings=None):
            asked.append((rolling.key, start_ms))
            return real(rolling, start_ms, settings)
        p.market_shut = counted
        self.addCleanup(setattr, p, "market_shut", real)
        kept: dict = {}
        with audit_off():
            first = p.window_starts(NOW, cfg, cfg.preopen, kept)
            walked = len(asked)
            self.assertGreater(walked, 500)
            self.assertEqual(len(set(asked)), walked)
            self.assertEqual((p.window_starts(NOW, cfg, cfg.preopen, kept), len(asked)), (first, walked), "the same moment again: nothing worked out")
            later = p.window_starts(NOW + 15 * 60_000, cfg, cfg.preopen, kept)
            self.assertLess(len(asked) - walked, 20, "a quarter hour on: only the windows that came into range")
            self.assertEqual(len(set(asked)), len(asked), "no window asked twice")
            n = len(asked)
            self.assertEqual(later, p.window_starts(NOW + 15 * 60_000, cfg, cfg.preopen))  # (the plain call works every one out, as ever)
            self.assertGreater(len(asked) - n, 500)
        # other settings (frozen: a change is another object), another holiday table: the verdicts are worked out afresh
        n = len(asked)
        other = dataclasses.replace(cfg.preopen, weekend=False)
        with audit_off():
            self.assertEqual(p.window_starts(NOW, cfg, other, kept), p.window_starts(NOW, cfg, other))
        self.assertGreater(len(asked) - n, 500)
        self.assertIs(kept["settings"], other)
        day = dt.datetime.fromtimestamp(NOW / 1000, m.BEIJING).date()
        closed = dataclasses.replace(cfg, holidays={**cfg.holidays, "kr": frozenset(cfg.holidays.get("kr", frozenset())) | {day}})
        with audit_off():
            plain_open, plain_closed = p.window_starts(NOW, cfg, other), p.window_starts(NOW, closed, other)
            self.assertNotEqual(plain_open, plain_closed, "(the Korean card's windows of the day are gone on a holiday)")
            self.assertEqual(p.window_starts(NOW, closed, other, kept), plain_closed)
            self.assertIs(kept["holidays"], closed.holidays)
            self.assertEqual(p.window_starts(NOW, cfg, other, kept), plain_open)

    def test_the_kept_verdicts_are_checked_against_the_plain_computation_in_the_tests(self):
        """core.TRADE_AUDIT (every test run): each call with ``kept`` works the plain list out too and notes a difference — what makes a
        verdict kept wrongly fail the whole run (tests/offline.py). Seen here with a verdict turned round by hand."""
        cfg = config()
        self.assertTrue(m.TRADE_AUDIT, "the tests run with the cross-checks on (tests/offline.py)")
        kept: dict = {}
        good = p.window_starts(NOW, cfg, cfg.preopen, kept)
        self.assertEqual(m.TRADE_AUDIT_FAILS, [])
        key = (good[0][0].key, good[0][1])
        self.assertIs(kept["ok"][key], True)
        kept["ok"][key] = False
        try:
            wrong = p.window_starts(NOW, cfg, cfg.preopen, kept)
            self.assertEqual((len(wrong), len(m.TRADE_AUDIT_FAILS)), (len(good) - 1, 1))
            self.assertTrue(m.TRADE_AUDIT_FAILS[0].startswith("preopen_windows"), m.TRADE_AUDIT_FAILS)
        finally:
            del m.TRADE_AUDIT_FAILS[:]

    def test_the_verdicts_of_windows_gone_by_are_let_go(self):
        cfg = config(PREOPEN_AHEAD_MINUTES="360")
        kept: dict = {}
        was, p.WINDOWS_KEPT_SLACK = p.WINDOWS_KEPT_SLACK, 0
        self.addCleanup(setattr, p, "WINDOWS_KEPT_SLACK", was)
        sizes = []
        with audit_off():
            for k in range(60):  # five days, two hours a step
                at = NOW + k * 2 * 3600_000
                out = p.window_starts(at, cfg, cfg.preopen, kept)
                self.assertEqual(out, p.window_starts(at, cfg, cfg.preopen))
                sizes.append(len(kept["ok"]))
                self.assertTrue(all(start >= at - 6 * 3600_000 for _, start in kept["ok"]), "none older than the last letting go leaves")
                self.assertTrue(out and all((r.key, start) in kept["ok"] for r, start in out), "the windows ahead keep theirs: only those gone by are let go")
        self.assertLess(max(sizes), 4 * sizes[0], f"bounded: {sizes[:12]}")
        self.assertTrue(any(b < a for a, b in zip(sizes, sizes[1:])), "the windows gone by were dropped on the way")
        p.WINDOWS_KEPT_SLACK = was
        kept = {}
        with audit_off():
            for k in range(60):
                p.window_starts(NOW + k * 2 * 3600_000, cfg, cfg.preopen, kept)
        self.assertGreater(len(kept["ok"]), 4 * sizes[0], "(with the slack as it is, a few days of nine cards are kept whole)")

    async def test_the_controller_keeps_the_verdicts_for_its_passes(self):
        seen, real = [], p.window_starts

        def spy(now_ms, config, settings, kept=None):
            seen.append(kept)
            return real(now_ms, config, settings, kept)
        p.window_starts = spy
        self.addCleanup(setattr, p, "window_starts", real)
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="240")
        self.assertEqual(ctl.windows_kept, {})
        audit = audit_off()  # (the cross-check's own plain call would be seen here too)
        audit.__enter__()
        self.addCleanup(audit.__exit__)
        await ctl.discover()  # (the listings probed, the known windows read again)
        ctl.unplaced()        # (the status' count of what is listed and not placed)
        self.assertGreaterEqual(len(seen), 3)
        self.assertTrue(all(k is ctl.windows_kept for k in seen), "every pass of the controller's own hands its dict")
        self.assertIs(ctl.windows_kept["settings"], ctl.settings)
        self.assertGreater(len(ctl.windows_kept["ok"]), 10)
        n = len(seen)
        fast, _, _ = TP.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="240", PREDICT_API_KEY="main-key", PREOPEN_API_KEY="pre-key",
                                   RULE_API_KEY="rule-key", PREOPEN_APP_TRADING_PER_MIN="5000", PREOPEN_APP_GENERAL_PER_MIN="5000")
        self.assertTrue(fast.fast())
        await fast.discover()  # (the fast re-read of the known windows: reread_known_fast)
        self.assertTrue(len(seen) > n and all(k is fast.windows_kept for k in seen[n:]))
        self.assertIsNot(fast.windows_kept, ctl.windows_kept, "each controller its own: a settings change makes a new one")
        # (a probe of what other settings would list is no pass of the controller's: worked out plainly — window_starts' default)
        self.assertEqual(real.__defaults__, (None,))
        await self.finish(ctl)
        await self.finish(fast)

    # --- the market re-reads: the windows about to start first -----------------------------------------------------------------------
    async def book(self, near: int, far: int, far_levels: int = 1):
        """A controller with ``near`` windows within the hour of their start (read 40 s ago and longer: due) and ``far`` further off
        (never read: the longest unread of all), a market each; the reads noted."""
        ctl, api, clock = TP.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440")
        c = p.candidate(TP.market(), NOW, ctl.owner.config, ctl.settings)
        reads: list = []
        orig = api.market
        api.market = lambda mid: (reads.append(mid), orig(mid))[1]

        def put(mid: int, start_ms: int, meta_ms: int, level: int = 0) -> None:
            api.markets[str(mid)] = TP.market(at=start_ms, mid=mid)
            ctl.ledger.save({**c, "slug": f"w{mid}" + (f"#{level}" if level else ""), "window": f"w{mid}", "market_id": str(mid), "level": level,
                             "start_ms": start_ms, "cancel_ms": start_ms - 3_000, "phase": "active", "created_ms": NOW, "meta_ms": meta_ms,
                             "orders": {"up": {"state": "open", "id": f"u{mid}-{level}", "hash": f"h{mid}-{level}", "filled": 0.0},
                                        "down": {"state": "open", "id": f"d{mid}-{level}", "hash": f"g{mid}-{level}", "filled": 0.0}}})
        for k in range(near):  # 100…: within the hour, the one read longest ago numbered first
            put(100 + k, NOW + (k + 1) * 60_000, NOW - 40_000 - (near - k) * 1_000)
        for k in range(far):   # 500…: hours off
            for level in range(far_levels):
                put(500 + k, NOW + 2 * 3600_000 + k * 900_000, 0, level)
        return ctl, api, clock, reads

    async def test_the_windows_about_to_start_are_read_first(self):
        ctl, api, clock, reads = await self.book(near=10, far=12)
        self.assertEqual(p.REFRESH_BATCH - p.REFRESH_FAR_SHARE, 6)
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), ["100", "101", "102", "103", "104", "105", "500", "501"],
                         "six of the windows within the hour (the longest unread of them), two of the far ones — the eight longest unread were all far ones")
        del reads[:]
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), ["106", "107", "108", "109", "502", "503", "504", "505"], "the near ones left, the rest of the pass to the far ones")
        del reads[:]
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), ["506", "507", "508", "509", "510", "511"], "nothing near is due again yet")
        del reads[:]
        clock.ms += p.REFRESH_MS
        await ctl.refresh_active()
        self.assertEqual(len(reads), 8)
        self.assertEqual(sum(1 for mid in reads if int(mid) < 500), 8, "half a minute on: the near ones are due again, no far one is (REFRESH_FAR_MS)")
        await self.finish(ctl)

    async def test_the_far_windows_keep_a_share_and_the_spare_reads_go_to_whoever_is_due(self):
        ctl, api, clock, reads = await self.book(near=12, far=1, far_levels=3)
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), ["100", "101", "102", "103", "104", "105", "106", "500"], "one far market due: seven near ones beside it")
        self.assertEqual({q["meta_ms"] for q in ctl.ledger.rows.values() if q["market_id"] == "500"}, {NOW}, "its three levels share the one read")
        await self.finish(ctl)
        ctl, api, clock, reads = await self.book(near=12, far=0)
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), [str(100 + k) for k in range(8)], "no far window due: the whole pass to the near ones")
        await self.finish(ctl)
        ctl, api, clock, reads = await self.book(near=0, far=12)
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), [str(500 + k) for k in range(8)], "no near window due: the whole pass to the far ones, as before")
        await self.finish(ctl)
        ctl, api, clock, reads = await self.book(near=3, far=12)
        await ctl.refresh_active()
        self.assertEqual(sorted(reads), ["100", "101", "102", "500", "501", "502", "503", "504"], "three near ones due: the reads they leave go to the far ones")
        api.markets["101"]["tradingStatus"] = "CANCEL_ONLY"  # a market taken off for orders is seen at the near ones' next read
        clock.ms += p.REFRESH_MS
        await ctl.refresh_active()
        self.assertEqual(ctl.ledger.rows["w101"]["phase"], "closed")
        await self.finish(ctl)


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=0).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("REVIEW_PREOPEN_OK")
