"""1.154.97 — the pre-open key's order reads paced apart, and a Trading figure Predict's answers said under what it took in a minute not
held to (the owner chose both, 12-01: "下单、撤单和读订单 257 次（节拍每分钟 256，跑满了）" with no order placed that minute; Predict's
answers said 下单撤单 320 a minute and 订单 4,000; the start's fastest minute had 1,116 orders taken, no 429 that day).

Run: python tests/test_preopen_orders_pace.py
"""
import asyncio
import pathlib
import sys
import tempfile
import time
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp

BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "PREOPEN_API_KEY": "pre-key",
        "PREOPEN_APP_TRADING_PER_MIN": "2000", "PREOPEN_APP_GENERAL_PER_MIN": "2000"}
TABLES = (m.PREDICT_PACERS, m.PREDICT_TRADE_PACERS, m.PREDICT_ORDERS_PACERS, m.PREDICT_RATE_OF, m.PREDICT_TRADE_OF, m.PREDICT_ORDERS_OF,
          m.PREDICT_BUCKETS_SAID, m.PREDICT_WRITES_TAKEN, m.PREOPEN_CUTS, m.PREOPEN_AUTO_LIMITS)
kept = [dict(t) for t in TABLES]
kept_pacing = m.PREDICT_PACING
for t in TABLES:
    t.clear()
m.KEYS_APART.clear()


def said(trade=320, orders=4000, general=2000, at=None):
    """Predict's answers on the pre-open key as 12-01 — an order's (下单撤单), an order read's (订单), a market read's — kept as the
    bot keeps them (predict_bucket_sample, from the answers' rate-limit headers)."""
    m.PREDICT_BUCKETS_SAID.pop("pre-key", None)
    for group, limit, used in (("下单撤单", trade, 20), ("订单", orders, 300), ("市场", general, 100)):
        m.predict_bucket_sample("pre-key", group, {"x-ratelimit-limit": str(limit), "x-ratelimit-remaining": str(limit - used),
                                                    "x-ratelimit-reset": "40"}, 200)
    if at is not None:
        for sample in m.PREDICT_BUCKETS_SAID["pre-key"].values():
            sample["at"] = at


try:
    config = m.Config.from_env(BASE)
    # nothing said yet: the figures given, the order reads with the orders
    assert m.preopen_paces(config) == (1600.0, 1600.0) and m.preopen_orders_pace(config) == 0.0
    said()
    assert m.predict_said_limits("pre-key") == (320, 2000) and m.predict_group_said("pre-key", "订单") == 4000
    # the Trading given held to what was said (1.154.67), nothing taken above it yet: the orders at 256 — the order reads apart
    assert m.preopen_app_capped(config) == [("Trading", 2000, 320)] and m.preopen_writes_uncapped(config) is None
    assert m.preopen_paces(config) == (256.0, 1600.0) and m.preopen_orders_pace(config) == 3200 - 256, m.preopen_orders_pace(config)
    m.set_predict_rates(config)
    assert (m.PREDICT_TRADE_OF["pre-key"], m.PREDICT_ORDERS_OF["pre-key"], m.PREDICT_RATE_OF["pre-key"]) == (256.0, 2944.0, 1600.0)
    pace = lambda method, path: m.predict_pacer_for("pre-key", method, path).per_min
    assert [pace("GET", "/orders?status=OPEN&first=100"), pace("GET", "/orders/0xabc"), pace("POST", "/orders"), pace("POST", "/orders/remove"),
            pace("GET", "/markets/12"), pace("GET", "/categories/btc")] == [2944.0, 2944.0, 256.0, 256.0, 1600.0, 1600.0]
    assert m.predict_pacer_for("pre-key", "GET", "/orders") is m.PREDICT_ORDERS_PACERS["pre-key"]
    assert m.predict_pacer_for("other-key", "GET", "/orders") is m.predict_pacer("other-key", True), "a key without their own pace: as before"
    # Predict took more orders in a minute than it said, refusing none: the Trading given stands
    assert m.note_writes_taken("pre-key", 1116, 1) and not m.note_writes_taken("pre-key", 900, 2) and not m.note_writes_taken("", 5000, 3)
    assert m.PREDICT_WRITES_TAKEN["pre-key"] == (1116, 1)
    assert m.preopen_writes_uncapped(config) == (1116, 320) and m.preopen_app_capped(config) == []
    assert m.preopen_app_limits(config) == (2000, 2000, "后台") and m.preopen_paces(config) == (1600.0, 1600.0)
    assert m.preopen_orders_pace(config) == 1600.0, "3,200 of the reads' 4,000 less the orders' 1,600: apart still"
    line = m.predict_buckets_line("pre-key", (2000, 2000))
    assert "填的 Trading 2000 比 Predict 报的 320 大——按填的 2000 跑：这把 Key 一分钟里被 Predict 放行过 1116 张下单、近 1 小时没被拒（429）" in line, line
    # an order refused (429): held to what was said again, at once
    m.predict_pacer("pre-key", True).note_429()
    assert m.preopen_writes_uncapped(config) is None and m.preopen_paces(config)[0] == 256.0
    assert "大——按 Predict 报的 320 跑" in m.predict_buckets_line("pre-key", (2000, 2000))
    # an order read refused (429): the reads with the orders again
    m.PREDICT_TRADE_PACERS.clear()
    m.set_predict_rates(config)
    # 1.155.10 (outside audits, 12-04: B P3-01): /diag's key line (LiveBot.live_key_load) — the order reads apart: their own count,
    # pace and 429s beside the orders', "读订单" out of the Trading label, their 429 in the key's 24 hours (it counted the General
    # pacer's alone, and the order reads among the orders at the orders' pace)
    owner = types.SimpleNamespace(config=config, KEY_SHARED_BELOW=L.LiveBot.KEY_SHARED_BELOW, preopen=None, predict=None, live_relief=None, key_lending=None)
    owner.preopen_own_key = lambda: L.LiveBot.preopen_own_key(owner)
    owner.book_own_key = lambda: L.LiveBot.book_own_key(owner)
    diag = lambda: L.LiveBot.live_key_load(owner)
    m.predict_pacer("pre-key"), m.predict_pacer("pre-key", True)
    m.PREDICT_ORDERS_PACERS["pre-key"].sent.extend([time.monotonic()] * 1500)
    line = diag()
    assert "Trading 一类（下单、撤单）另算" in line and "读订单另算，最近 60 秒 1500 次、节拍 1600 次" in line and "24 小时内 429" not in line, line
    m.PREDICT_ORDERS_PACERS["pre-key"].note_429()
    line = diag()
    assert "读订单另算，最近 60 秒 1500 次、节拍 1600 次、24 小时内 429 1 次" in line and "；24 小时内 429 1 次，当时前 60 秒 1500～1500 次" in line, line
    assert m.preopen_orders_pace(config) == 0.0
    m.set_predict_rates(config)
    assert "pre-key" not in m.PREDICT_ORDERS_OF and m.predict_pacer_for("pre-key", "GET", "/orders") is m.predict_pacer("pre-key", True)
    line = diag()
    assert "Trading 一类（下单、撤单、读订单）另算" in line and "读订单另算" not in line and "；24 小时内 429 1 次" in line, line
    m.PREDICT_ORDERS_PACERS.clear()
    # the order reads' figure unsaid (an answer half an hour old), or not above the orders': nothing apart
    said(orders=4000, at=time.time() - m.BUCKET_FRESH_S - 1)
    assert m.preopen_orders_pace(config) == 0.0
    said(orders=300)
    assert m.preopen_orders_pace(config) == 0.0, "300 a minute: under the orders' own"


    # --- the controller: what it took in a minute kept across starts (by the key's digest, never the key); the knobs and the words --------
    async def controller() -> None:
        m.PREDICT_WRITES_TAKEN.clear()
        m.PREDICT_TRADE_PACERS.clear(); m.PREDICT_ORDERS_PACERS.clear()
        said()
        m.PREDICT_PACING = True
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
            env = {k: v for k, v in BASE.items() if k not in ("TELEGRAM_BOT_TOKEN", "PREOPEN_15M")}
            ctl, api, clock = tp.controller(**db, **env)
            m.set_predict_rates(ctl.owner.config)
            ctl.go_fast()
            assert (ctl.trade_pace, ctl.orders_pace(), ctl.trade_words()) == (256.0, 2944.0, "下单和撤单")
            assert ctl.fast_verify() == min(P.FAST_VERIFY_MAX, max(2, -(-2944 // P.FAST_VERIFY_PER))) and ctl.account_page_s() == max(P.FAST_PAGE_S, P.ACCOUNT_PAGE_S * 220.0 / 2944)
            words = ctl.pace_line()
            assert "下单和撤单每分钟最多 256 次、读订单另算最多 2944 次（Predict 报的读订单限额 4000 用到 80%、扣掉下单撤单的）" in words, words
            for i in range(30):
                ctl.placed_at.append((clock.ms - 1000 + i, "w"))
            ctl.note_speed(clock.ms)
            assert ctl.fastest[0] == 30 and m.PREDICT_WRITES_TAKEN["pre-key"] == (30, clock.ms)
            assert ctl.ledger.kept("writes_taken") == {"key": P.key_digest("pre-key"), "count": 30, "at": clock.ms}
            assert "pre-key" not in str(ctl.ledger.conn.execute("SELECT body FROM settings").fetchall()), "the key itself is never written"
            ctl.ledger.kept("writes_taken", {"key": P.key_digest("pre-key"), "count": 1116, "at": 7})
            await tp.PreopenTests.finish(None, ctl)
            m.PREDICT_WRITES_TAKEN.clear()
            ctl, api, clock = tp.controller(**db, **env)  # the next start: what the key took before, back
            assert m.PREDICT_WRITES_TAKEN["pre-key"] == (1116, 7) and m.preopen_writes_uncapped(ctl.owner.config) == (1116, 320)
            m.set_predict_rates(ctl.owner.config)
            ctl.go_fast()
            assert ctl.trade_pace == 1600.0 and "Predict 报的下单撤单 320 不是每分钟的上限（这把 Key 一分钟里被放行过 1116 张下单、近 1 小时没被拒）" in ctl.pace_line()
            await tp.PreopenTests.finish(None, ctl)
            m.PREDICT_WRITES_TAKEN.clear()
            ctl, api, clock = tp.controller(**db, **{**env, "PREOPEN_API_KEY": "new-key"})  # another key: not its figure
            assert "new-key" not in m.PREDICT_WRITES_TAKEN and "pre-key" not in m.PREDICT_WRITES_TAKEN
            await tp.PreopenTests.finish(None, ctl)
        assert P.key_digest("") == "" and len(P.key_digest("pre-key")) == 16

    asyncio.run(controller())
finally:
    for t, was in zip(TABLES, kept):
        t.clear(); t.update(was)
    m.KEYS_APART.clear()
    m.PREDICT_PACING = kept_pacing
print("PREOPEN_ORDERS_PACE_OK")
