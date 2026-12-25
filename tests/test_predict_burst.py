"""1.154.98 — a limit Predict's answers say for a window shorter than a minute is not a minute's. 12-01 the pre-open key's order
answers (下单撤单) said 320, and 1.154.67 on held the Trading given (2,000 a minute, the console's figure) to it: 256 a minute. The
owner, from Predict's page: a second's limit — the "trade burst" Predict put on orders and cancels.

Here: the draft headers read policy by policy (their windows); a limit said for a shorter window kept apart ("burst") and never
taken for a minute's (predict_said_limits, predict_group_said: the orders' minute unsaid where their answers said a burst alone);
the resets telling a second's limit where no window is said; the words of the status and /diag; the pre-open paces and the
order reads' (the given Trading not held to the burst, never above the burst as a steady pace); the auto limits; the status's
pace line.

Run: python tests/test_predict_burst.py
"""
import asyncio
import pathlib
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

HOST = "api.predict.fun"
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "PREOPEN_API_KEY": "pre-key",
        "PREOPEN_APP_TRADING_PER_MIN": "2000", "PREOPEN_APP_GENERAL_PER_MIN": "2000"}
# an order's answer as Predict's trade burst would say it (the draft's headers, as the answers of 11-26 came — its window a second)
BURST = {"ratelimit-limit": "320", "ratelimit-remaining": "317", "ratelimit-reset": "1",
         "ratelimit-policy": '"burst";q=320;w=1', "ratelimit": '"burst";r=317;t=1'}
READS = {"ratelimit-limit": "4000", "ratelimit-remaining": "3670", "ratelimit-reset": "18",
         "ratelimit-policy": '"rpm";q=4000;w=60', "ratelimit": '"rpm";r=3670;t=18'}
MARKETS = {"ratelimit-limit": "2000", "ratelimit-remaining": "1883", "ratelimit-reset": "22",
           "ratelimit-policy": '"rpm";q=2000;w=60', "ratelimit": '"rpm";r=1883;t=22'}
TABLES = (m.PREDICT_SENT, m.PREDICT_BUCKETS_SAID, m.PREDICT_LIMITS_SAID, m.PREDICT_PACERS, m.PREDICT_TRADE_PACERS, m.PREDICT_ORDERS_PACERS,
          m.PREDICT_RATE_OF, m.PREDICT_TRADE_OF, m.PREDICT_ORDERS_OF, m.PREDICT_WRITES_TAKEN, m.PREOPEN_CUTS, m.PREOPEN_AUTO_LIMITS)


def answer(headers):
    return types.SimpleNamespace(headers=dict(headers))


def say(key, method, path, headers):
    """One answer on ``key`` (through note_limit_headers, as the client keeps them) — never kept twice within the second otherwise."""
    for sample in (m.PREDICT_BUCKETS_SAID.get(key) or {}).values():
        sample["at"] -= m.BUCKET_SAMPLE_S
    m.note_limit_headers(HOST, {"x-api-key": key}, 200, answer(headers), method, path)


class Burst(unittest.TestCase):
    def setUp(self):
        self.kept = [dict(t) for t in TABLES]
        for t in TABLES:
            t.clear()
        m.KEYS_APART.clear()

    def tearDown(self):
        for t, was in zip(TABLES, self.kept):
            t.clear(); t.update(was)
        m.KEYS_APART.clear()

    def test_the_draft_headers_read_policy_by_policy(self):
        items = m._ratelimit_items
        self.assertEqual(items('"rpm";q=2000;w=60'), [{"name": "rpm", "q": 2000, "w": 60}])
        self.assertEqual(items("240;w=60"), [{"name": "", "q": 240, "w": 60}], "draft 3: the quota bare")
        self.assertEqual(items('"rpm";q=2000;w=60, "burst";q=320;w=1'), [{"name": "rpm", "q": 2000, "w": 60}, {"name": "burst", "q": 320, "w": 1}])
        self.assertEqual(items("10, 10;w=1, 50;w=60"), [{"name": "", "q": 10}, {"name": "", "q": 10, "w": 1}, {"name": "", "q": 50, "w": 60}])
        self.assertEqual(items('"burst";r=317;t=1'), [{"name": "burst", "r": 317, "t": 1}])
        self.assertEqual(items("lots"), [{"name": "lots"}])
        self.assertEqual(items(""), [])

    def test_a_minute_said_as_before(self):
        say("pre-key", "GET", "/v1/markets/1", MARKETS)
        sample = m.PREDICT_BUCKETS_SAID["pre-key"]["市场"]
        self.assertEqual((sample["limit"], sample["window"], sample["minute"], sample["burst"]), (2000, 60.0, 2000, None))
        self.assertEqual(m.bucket_words(sample), "每分钟 2000 次")
        say("q", "GET", "/v1/markets/1", {"x-ratelimit-limit": "240", "x-ratelimit-remaining": "12", "ratelimit-policy": "240;w=60"})
        self.assertEqual(m.PREDICT_BUCKETS_SAID["q"]["市场"]["minute"], 240)
        # an hour's limit: a minute's share of it
        say("h", "GET", "/v1/markets/1", {"ratelimit-policy": '"rph";q=36000;w=3600', "ratelimit": '"rph";r=35000;t=900'})
        self.assertEqual((m.PREDICT_BUCKETS_SAID["h"]["市场"]["minute"], m.predict_said_limits("h")), (600, (0, 600)))

    def test_a_second_limit_is_no_minute_s(self):
        say("pre-key", "POST", "/v1/orders", BURST)
        orders = m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]
        self.assertEqual((orders["limit"], orders["remaining"], orders["reset"], orders["window"], orders["minute"], orders["burst"]),
                         (320, 317, 1, 1.0, 0, (320, 1)))
        self.assertEqual(m.bucket_words(orders), "每秒 320 次（突发上限，不是每分钟的）")
        self.assertEqual(m.predict_burst_said("pre-key"), (320, 1))
        say("pre-key", "GET", "/v1/orders?status=OPEN", READS)
        say("pre-key", "GET", "/v1/markets/1", MARKETS)
        # the orders' minute unsaid (their answers said a second's alone); the order reads' 4,000 theirs, not the orders'
        self.assertEqual(m.predict_said_limits("pre-key"), (0, 2000))
        self.assertEqual((m.predict_group_said("pre-key", "订单"), m.predict_group_said("pre-key", "下单撤单")), (4000, 0))
        # the pre-open paces: the given Trading not held to it (1.154.67 held it to 320: 256 a minute) — the order reads apart (1.154.97)
        config = m.Config.from_env(BASE)
        self.assertEqual(m.preopen_app_capped(config), [])
        self.assertEqual(m.preopen_app_limits(config), (2000, 2000, "后台"))
        self.assertEqual(m.preopen_paces(config), (1600.0, 1600.0))
        self.assertEqual(m.preopen_orders_pace(config), 1600.0, "3,200 of the reads' 4,000 less the orders' 1,600")
        self.assertIsNone(m.preopen_writes_uncapped(config))
        # the status's words: the window said, the given figure going on
        line = m.predict_buckets_line("pre-key", (2000, 2000))
        self.assertIn("Trading：下单撤单 每秒 320 次（突发上限，不是每分钟的）、读订单 每分钟 4000 次——", line)  # (1.155.52: 读订单, it said 订单)
        self.assertTrue(line.endswith("。→ 填的 Trading 2000 照跑：Predict 应答里下单撤单只报了每秒 320 次的突发上限，不是每分钟的"), line)
        self.assertNotIn("按 Predict 报的 320 跑", line)
        line = m.predict_buckets_line("pre-key", (0, 0))
        self.assertTrue(line.endswith("。→ “Predict 限额”的 General 可以填 2000；Trading 照 Predict 开发者后台 Rate limits 页上每分钟的数填"
                                      "（Predict 应答里下单撤单只报了每秒 320 次的突发上限，不是每分钟的）"), line)
        self.assertTrue(m.predict_buckets_line("pre-key", (0, 2000)).endswith(
            "。→ 还没填 Trading（两项都填了才生效）：照 Predict 开发者后台 Rate limits 页上每分钟的数填（Predict 应答里下单撤单只报了每秒 320 次的突发上限，不是每分钟的）"))
        say("pre-key", "POST", "/v1/orders/remove", BURST)  # (the latest of the orders' kind: /diag says its window)
        self.assertEqual(m.predict_buckets_short("pre-key"), "Predict 报：General 每分钟 2000 次（剩 1883）、Trading（下单撤单） 每秒 320 次（突发上限，不是每分钟的）（剩 317）")
        # auto (no figures given): no minute's figure for the orders said — not taken for one
        auto = m.Config.from_env({k: v for k, v in BASE.items() if not k.startswith("PREOPEN_APP_")})
        self.assertFalse(m.preopen_auto_freeze(auto))
        self.assertNotIn("pre-key", m.PREOPEN_AUTO_LIMITS)
        # another key's pace by its own figures (PREDICT_RATE_AUTO): its General's alone, as before an order of its said anything
        self.assertEqual(m.predict_said_limits("pre-key")[0], 0)

    def test_both_windows_said(self):
        both = {**BURST, "ratelimit-policy": '"rpm";q=2000;w=60, "burst";q=320;w=1'}
        say("pre-key", "POST", "/v1/orders", both)
        orders = m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]
        self.assertEqual((orders["window"], orders["minute"], orders["burst"]), (1.0, 2000, (320, 1)), "the count the burst's (its name in \"ratelimit\")")
        self.assertEqual(m.bucket_words(orders), "每分钟 2000 次（另有突发上限：每秒 320 次）")
        self.assertEqual(m.predict_said_limits("pre-key"), (2000, 0))
        config = m.Config.from_env({**BASE, "PREOPEN_APP_TRADING_PER_MIN": "5000"})
        self.assertEqual(m.preopen_app_capped(config), [("Trading", 5000, 2000)], "the minute's figure said: held to it as ever")
        # no name to tell the count's policy by: the one of the limit said
        say("k", "POST", "/v1/orders", {"ratelimit-limit": "320", "ratelimit-remaining": "300", "ratelimit-policy": "2000;w=60, 320;w=1"})
        self.assertEqual((m.PREDICT_BUCKETS_SAID["k"]["下单撤单"]["window"], m.PREDICT_BUCKETS_SAID["k"]["下单撤单"]["minute"]), (1.0, 2000))
        # draft 3: the policies after the quota in the limit's own header
        say("d", "POST", "/v1/orders", {"ratelimit-limit": "320, 320;w=1, 2000;w=60", "ratelimit-remaining": "300"})
        self.assertEqual((m.PREDICT_BUCKETS_SAID["d"]["下单撤单"]["minute"], m.PREDICT_BUCKETS_SAID["d"]["下单撤单"]["burst"]), (2000, (320, 1)))

    def test_no_window_said_the_resets_tell(self):
        plain = {"x-ratelimit-limit": "320", "x-ratelimit-remaining": "319", "x-ratelimit-reset": "1"}
        config = m.Config.from_env(BASE)
        for n in range(1, m.BURST_RESETS):
            say("pre-key", "POST", "/v1/orders", {**plain, "x-ratelimit-reset": str(n % 2)})
            # not yet told: a minute's, as before — the given Trading held to it
            self.assertEqual(m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]["minute"], 320, n)
            self.assertEqual(m.preopen_app_capped(config), [("Trading", 2000, 320)])
        say("pre-key", "POST", "/v1/orders", plain)
        orders = m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]
        self.assertEqual((orders["minute"], orders["burst"], orders["window"], orders["resets"]), (0, (320, 1), 1.0, m.BURST_RESETS))
        self.assertEqual((m.preopen_app_capped(config), m.preopen_paces(config)), ([], (1600.0, 1600.0)))
        # one count ending later: a minute's after all
        say("pre-key", "POST", "/v1/orders", {**plain, "x-ratelimit-reset": "37"})
        self.assertEqual((m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]["minute"], m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]["burst"]), (320, None))
        for _ in range(m.BURST_RESETS + 2):
            say("pre-key", "POST", "/v1/orders", plain)
        self.assertEqual(m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]["minute"], 320, "the latest 37 stands for that limit")
        # another limit: told afresh
        for _ in range(m.BURST_RESETS):
            say("pre-key", "POST", "/v1/orders", {**plain, "x-ratelimit-limit": "300", "x-ratelimit-remaining": "299", "x-ratelimit-reset": "0"})
        self.assertEqual(m.PREDICT_BUCKETS_SAID["pre-key"]["下单撤单"]["burst"], (300, 1))
        # a minute's bucket's resets spread over its minute: never a second's
        for reset in (40, 0, 1, 0, 1, 0, 1):
            say("w", "GET", "/v1/markets/1", {"x-ratelimit-limit": "2000", "x-ratelimit-remaining": "1990", "x-ratelimit-reset": str(reset)})
        self.assertEqual(m.PREDICT_BUCKETS_SAID["w"]["市场"]["minute"], 2000)

    def test_never_above_the_burst_as_a_steady_pace(self):
        say("pre-key", "POST", "/v1/orders", {**BURST, "ratelimit-limit": "5", "ratelimit-remaining": "4", "ratelimit-policy": '"burst";q=5;w=1',
                                              "ratelimit": '"burst";r=4;t=1'})
        config = m.Config.from_env(BASE)
        self.assertEqual(m.preopen_paces(config), (240.0, 1600.0), "5 a second: 300 a minute, 80% of it")

    def test_the_status_pace_line(self):
        import preopen as P
        import test_preopen as tp

        async def run() -> None:
            m.PREDICT_PACING, pacing = True, m.PREDICT_PACING
            try:
                with tempfile.TemporaryDirectory() as folder:
                    env = {k: v for k, v in BASE.items() if k not in ("TELEGRAM_BOT_TOKEN", "PREOPEN_15M")}
                    ctl, api, clock = tp.controller(STATE_DB=str(pathlib.Path(folder) / "s.sqlite3"), **env)
                    say("pre-key", "POST", "/v1/orders", BURST)
                    say("pre-key", "GET", "/v1/orders?status=OPEN", READS)
                    m.set_predict_rates(ctl.owner.config)
                    ctl.go_fast()
                    self.assertEqual((ctl.trade_pace, ctl.orders_pace()), (1600.0, 1600.0))
                    words = ctl.pace_line()
                    self.assertIn("按 Predict 后台给这个 App 的限额跑（Trading 2000、General 2000 次/分钟，PREOPEN_APP_*）", words)
                    # 1.155.22: the order reads apart at the orders' own pace (1,600 each: the owner's 12-10 setup) — said apart, and
                    # counted apart (they were folded into "下单、撤单和读订单" and left out of its count: 0 for 757 sent)
                    self.assertTrue(ctl.orders_apart())
                    self.assertEqual(ctl.trade_words(), "下单和撤单")
                    self.assertIn("下单和撤单每分钟最多 1600 次、读订单另算最多 1600 次（Predict 报的读订单限额 4000 用到 80%、扣掉下单撤单的）", words)
                    api.api_key = "pre-key"
                    for pacers in (m.PREDICT_PACERS, m.PREDICT_TRADE_PACERS, m.PREDICT_ORDERS_PACERS):
                        pacers.pop("pre-key", None)
                    now = time.monotonic()
                    m.predict_pacer("pre-key").sent.extend([now] * 182)
                    m.predict_pacer_for("pre-key", "POST", "/orders").sent.extend([now] * 58)
                    m.predict_pacer_for("pre-key", "GET", "/orders?status=OPEN").sent.extend([now] * 812)
                    self.assertIs(m.predict_pacer_for("pre-key", "GET", "/orders/0xabc"), m.PREDICT_ORDERS_PACERS["pre-key"], "the reads' own pacer")
                    line = ctl.speed_line()
                    self.assertIn("预挂专用 Key 最近 1 分钟：下单和撤单 58 次（节拍每分钟 1600）、读订单 812 次（节拍 1600）、其他请求 182 次（节拍 1600）", line)
                    # no read made yet on their pacer: said, at 0
                    m.PREDICT_ORDERS_PACERS.pop("pre-key", None)
                    self.assertIn("下单和撤单 58 次（节拍每分钟 1600）、读订单 0 次（节拍 1600）、其他请求 182 次", ctl.speed_line())
                    self.assertIn("Predict 应答里下单撤单报的 320 是每秒的突发上限、不是每分钟的，不拿它压填的 Trading；", words)
                    self.assertNotIn("比 Predict 报的大，按报的", words)
                    await tp.PreopenTests.finish(None, ctl)
            finally:
                m.PREDICT_PACING = pacing
            self.assertTrue(P.SNIFF_S > 0)  # (the module in use)

        asyncio.run(run())


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    if result.wasSuccessful():
        print("PREDICT_BURST_OK")
    sys.exit(0 if result.wasSuccessful() else 1)
