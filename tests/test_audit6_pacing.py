"""1.155.10 — outside audits of 12-04, the pacing and cancel-path findings (fix F2): fakes only, offline.

A R01   withdraw_all: ids Predict's answer left out are 结果未知 (the stop not green), a dead controller's "noop" no miss,
        the batch status no longer calls them 已不在簿上
A R05   a batch withdrawal (more than BULK_MIN_IDS) goes on a further key while the first key's cooldown holds a cancel
B P1-01 a cooldown only a General answer (or an order read's) began holds no cancel: remove_in_batches, the rule taker's
        follow-up (its own client, the bot's own) — a shared cooldown and an order's 429 still hold it
B P1-07 the automatic limits take Trading from the orders' own answers once their window is known, never the order reads'
        figure; each controller takes them afresh
B P2-01 the order reads apart only where they are at the paces before any cut; an order read's lane by its own pacer (and
        read_final / monitor_pair say so); its 429 in /preopen's count
B P2-02 a pacer's minute counted by age, not by 4,096 entries
B P1-10 a GET retried once, on a new connection; a redirect's connection pooled only once its answer was read to the end
B P2-04 a redirect followed to http or https alone

Run: python tests/test_audit6_pacing.py
"""
import asyncio
import copy
import pathlib
import sys
import time
import types
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
HTTP_GET = m._http_get  # (the real one: test_trading's head below puts its fake in its place)
if m.touch_spec("NVDA-2027") not in m.TOUCH_MARKETS:  # (the stop's fixture lists it, as tests/test_audit_xreview.py)
    m.TOUCH_MARKETS = (*m.TOUCH_MARKETS, m.touch_spec("NVDA-2027"))
import live as L
import preopen as P
import rules as R
import test_preopen as T
import test_morekeys as MK
import test_rules as TR

# test_trading's fakes (make_bot, step, hsi …) without running its suites, as tests/test_audit_xreview.py takes them
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
TT: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), TT)

KEY = "pre-key"
TABLES = (m.PREDICT_PACERS, m.PREDICT_TRADE_PACERS, m.PREDICT_ORDERS_PACERS, m.PREDICT_RATE_OF, m.PREDICT_TRADE_OF, m.PREDICT_ORDERS_OF,
          m.PREDICT_BUCKETS_SAID, m.PREDICT_WRITES_TAKEN, m.PREOPEN_CUTS, m.PREOPEN_AUTO_LIMITS)
KEPT = [dict(t) for t in TABLES]
KEPT_PACING = m.PREDICT_PACING


def fresh() -> None:
    for t in TABLES:
        t.clear()
    m.KEYS_APART.clear()
    m.PREDICT_PACING = False


def answer(group: str, headers: dict, key: str = KEY) -> None:
    """One answer's rate-limit headers kept as the bot keeps them (predict_bucket_sample) — a second after the last (one a group a second)."""
    for sample in (m.PREDICT_BUCKETS_SAID.get(key) or {}).values():
        sample["at"] -= m.BUCKET_SAMPLE_S
    m.predict_bucket_sample(key, group, headers, 200)


def plain(limit: int, reset: int) -> dict:
    return {"x-ratelimit-limit": str(limit), "x-ratelimit-remaining": str(limit - 10), "x-ratelimit-reset": str(reset)}


def policy(limit: int, window: int = 60) -> dict:
    return {"ratelimit-limit": str(limit), "ratelimit-remaining": str(limit - 10), "ratelimit-reset": "1" if window < 60 else "30",
            "ratelimit-policy": f'"{"burst" if window < 60 else "rpm"}";q={limit};w={window}'}


# --- A R01: the stop's pre-open line names the ids Predict's answer left out ---------------------------------------------------------
async def stop_names_the_unanswered() -> None:
    async def book(windows, alive, ahead="60"):
        rows = [T.market(at=T.NOW + k * 15 * 60_000, mid=200 + k) for k in range(1, windows + 1)]
        ctl, api, _ = T.controller(rows, PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES=ahead, PREOPEN_SHARES="10")
        for r in rows:
            assert await ctl.place_pair(P.candidate(r, T.NOW, ctl.owner.config, ctl.settings)) == "", r["id"]
        ctl.alive = alive  # False: crashed, still attached — no loop to try again
        return ctl, api

    def up(api):
        return sum(1 for r in api.rows.values() if r["status"] == "OPEN")

    def silent(api):
        async def remove(ids):  # Predict's answer naming none of them: neither removed nor "noop"
            api.removed.extend(ids)
            return {"removed": [], "noop": []}
        api.remove_orders = remove

    async def stop(ctl):
        """The real stop path (as tests/test_audit_xreview.py stop_ok_preopen): a LiveBot with one resting maker order over the controller."""
        bot = TT["make_bot"](SIM_WAYS="maker")
        await bot.live_prepare(); await bot.live_prefetch(TT["NOW"])
        await TT["step"](bot, TT["NOW"], TT["hsi"](0.70, [("0.55", "300")], [("0.58", "400")], TT["NOW"]))
        bot.preopen = ctl
        out = await bot.live_control("stop", {})
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        ctl.ledger.close()
        assert bot.live_paused() == "紧急停止" and out["message"].split("\n")[1].startswith("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔"), out
        return out

    # a small book (8 ids: the few, one try) whose removals Predict answers naming none: red, running or crashed — it was green
    for alive in (True, False):
        ctl, api = await book(4, alive)
        assert sum(len(P.removable_ids(x)) for x in ctl.ledger.rows.values()) == 8 <= P.BULK_MIN_IDS
        silent(api)
        out = await stop(ctl)
        assert not out["ok"] and up(api) == 8, (alive, out)
        assert ("预挂单有 8 张结果未知（Predict 的应答里没有它们：可能已撤，也可能还挂着；本模式的撤单循环稍后接着撤）" if alive else
                "预挂模式已停止：8 张结果未知（Predict 的应答里没有它们：可能已撤，也可能还挂着；各自到期前仍可能挂着") in out["message"], (alive, out)
    # a crashed controller's book of 50 (the batches, here and now): every order gone already, Predict answering "noop" — no miss
    # (a recount of the ledger, "open" until the reconcile reads them, said 50 没撤成: a red stop over orders long gone)
    ctl, api = await book(25, False, ahead="1440")
    for row in api.rows.values():
        row["status"] = "CANCELLED"
        api.stuck.add(row["id"])
    out = await stop(ctl)
    assert out["ok"] and "预挂模式已停止：50 张预挂单已撤" in out["message"] and "没撤成" not in out["message"], out
    # ...and left out of every answer there (three tries each): 结果未知, red
    ctl, api = await book(25, False, ahead="1440")
    silent(api)
    out = await stop(ctl)
    assert not out["ok"] and "预挂模式已停止：30 秒内撤了 0 张；50 张结果未知（" in out["message"] and up(api) == 50, out
    # the batch status of a running controller's withdrawal: those ids are no "已不在簿上"
    ctl, api = await book(25, True, ahead="1440")
    silent(api)
    result = await ctl.cancel_all("到时撤单或真实交易暂停", free=True)
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert len(result["unanswered"]) == 50 and ctl.bulk_last["unknown"] == 50 and ctl.bulk_last["quiet"] == 0, ctl.bulk_last
    line = ctl.bulk_line()
    assert "；50 张结果未知（Predict 的应答里没有它们），稍后接着撤" in line and "已不在簿上" not in line, line
    ctl.ledger.close()


# --- A R05: a batch withdrawal goes on a further key while the first key's cooldown holds a cancel ----------------------------------------
async def batch_cancel_on_a_further_key() -> None:
    cool = 2.0
    ctl, api, clock = T.controller(**MK.KEYS)
    api.api_key, api.low = KEY, True
    e2, e3 = MK.stand_in(ctl, api, "k2"), MK.stand_in(ctl, api, "k3")
    ctl.more = [e2, e3]
    ctl.owner.rules = types.SimpleNamespace(alive=True, api=types.SimpleNamespace(blocked_until=0.0), now=lambda: 0, busy_in=lambda now: None)
    c2, c3 = MK.stand_in(ctl, api, "k2"), MK.stand_in(ctl, api, "k3")
    c2.rows = c3.rows = api.rows  # one Predict behind every key
    ctl.more_cancel = {id(e2): c2, id(e3): c3}
    ctl.cancel_made = ctl.cancel_api  # the mode's own cancel client (the stand-in taken for it)
    ctl.bulk_api = api                # ...and the batch client on the same (first) key: one cooldown
    seed = P.candidate(T.market(), T.NOW, ctl.owner.config, ctl.settings)
    assert await ctl.place_pair({**seed, "market": T.market(), "read_ms": T.NOW}) == ""
    first = next(iter(ctl.ledger.rows.values()))
    pairs = []
    for k in range(21):  # 42 ids due at one cancel time: more than BULK_MIN_IDS, the patient path
        pair = copy.deepcopy(first)
        pair.update(slug=f"A#{k}", phase="active", checked_ms=10 ** 15)
        for side, order in pair["orders"].items():
            oid, digest = f"A{k}{side[0]}", f"0xA{k:04d}{side}"
            order.update(id=oid, hash=digest, state="open", filled=0.0)
            order.pop("api_hash", None)
            api.rows[digest] = {"id": oid, "order": {"hash": digest}, "amount": "50", "amountFilled": "0", "status": "OPEN"}
        ctl.ledger.save(pair)
        pairs.append(pair)
    ctl.ledger.delete(first["slug"])
    for o in first["orders"].values():
        api.rows.pop(o["hash"], None)
    api.removed.clear()
    assert ctl.bulk_now() is api, "no cooldown: the batch client itself"
    api.blocked_until = time.monotonic() + cool  # a 429 on the first key (a cancel's: it holds one)
    assert ctl.bulk_now() is c2
    began = time.monotonic()
    result = await ctl.cancel_many(pairs, "到时撤单或真实交易暂停", free=True)
    took = time.monotonic() - began
    assert len(result["removed"]) == 42 and len(c2.removed) == 42 and not api.removed and took < cool / 2, (took, len(c2.removed), len(api.removed))
    await T.PreopenTests.finish(None, ctl)


# --- B P1-01: what holds a cancel ----------------------------------------------------------------------------------------------------
async def cooldowns_and_cancels() -> None:
    sent, refuse = [], set()
    real_http = m._http_get

    def http(url, payload=None, timeout=15, headers=None):
        path = url.split("/v1", 1)[-1] if "/v1" in url else url
        sent.append(path)
        if path in refuse:
            raise m.RemoteError("HTTP 429: Too Many Requests")
        if path == "/orders/remove":
            return m.json.dumps({"success": True, "data": {"removed": payload["data"]["ids"], "noop": []}}).encode()
        return m.json.dumps({"success": True, "data": {"id": 1, "outcomes": []}}).encode()

    def client(shared=None):
        api = P.safe_api("https://api.example/v1", "k", None, None, shared) if shared is not None else L.PredictApi("https://api.example/v1", "k", None)
        api.jwt, api.jwt_exp = "t", 0  # (signed in)
        return api

    async def batch(api, patient):
        return await L.remove_in_batches(api, ["55"], L.RemoveLimit(), workers=1, patient=patient, deadline=time.monotonic() + 0.5)

    m._http_get = http
    try:
        # (a) a market's 429 on the client: the batch withdrawal sends its cancel, the few's (impatient) and the book's (patient) alike
        for patient in (False, True):
            api = client()
            refuse.add("/markets/7")
            try:
                await api.market("7"); raise AssertionError("no 429")
            except m.RemoteError:
                pass
            assert api.blocked_until - time.monotonic() > 15 and L.cancel_cooling(api) <= 0
            sent.clear()
            out = await batch(api, patient)
            assert out["removed"] == ["55"] and sent == ["/orders/remove"], (patient, out, sent)
        # (e) an order read's 429 (its own group, 订单): no more than a General one — the cancel goes; the reads wait it out
        api = client()
        refuse.add("/orders/0xabc")
        try:
            await api.order("", "0xabc"); raise AssertionError("no 429")
        except m.RemoteError:
            pass
        sent.clear()
        out = await batch(api, False)
        assert out["removed"] == ["55"] and sent == ["/orders/remove"], (out, sent)
        try:
            await api.orders("OPEN"); raise AssertionError("not held")
        except m.RemoteError as error:
            assert "限流冷却中" in str(error)
        # ...an order's 429 (下单撤单: the cancels' own bucket) holds it, nothing sent
        api = client()
        refuse.add("/orders")
        try:
            await api.create_order({"data": {"order": {"hash": "0xh"}}}); raise AssertionError("no 429")
        except m.RemoteError:
            pass
        sent.clear()
        out = await batch(api, False)
        assert out["left"] == ["55"] and sent == [] and L.cancel_cooling(api) > 15, (out, sent)
        # a cooldown shared from another client on the key (preopen.safe_api: one blocked_until): 1.155.18 (the sixth outside audit,
        # P1-01) — the kind of answer that began it is shared too, so a market's 429 there holds no cancel here either (it held
        # them all, 1.154.33 【18】 kept: the kind was the other client's alone)
        shared = client()
        sibling = client(shared)
        try:
            await shared.market("7"); raise AssertionError("no 429")
        except m.RemoteError:
            pass
        assert L.cancel_cooling(shared) <= 0 and L.cancel_cooling(sibling) <= 0 and sibling.blocked_until - time.monotonic() > 15
        sent.clear()
        out = await batch(sibling, False)
        assert out["removed"] == ["55"] and sent == ["/orders/remove"], (out, sent)
        # ...while an order's 429 on the other client holds it here as there
        shared = client()
        sibling = client(shared)
        try:
            await shared.create_order({"data": {"order": {"hash": "0xh"}}}); raise AssertionError("no 429")
        except m.RemoteError:
            pass
        assert L.cancel_cooling(sibling) > 15 and L.cancel_cooling(shared) > 15
        sent.clear()
        out = await batch(sibling, False)
        assert out["left"] == ["55"] and sent == [], (out, sent)
        # a client of the tests' own (no cooling of its own): its blocked_until, as before
        assert L.cancel_cooling(types.SimpleNamespace(blocked_until=time.monotonic() + 5)) > 4
        assert L.cancel_cooling(types.SimpleNamespace()) < 0
    finally:
        m._http_get = real_http


async def rule_taker_withdraws_in_a_general_cooldown() -> None:
    """(c) the taker's key cooling down: its follow-up's withdrawals on its own client where that cooldown holds no cancel, else on
    the bot's own where the bot's own one holds none — both read blocked_until, a market's 429 holding the rest ~20 s on the book."""
    slug = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
    general = lambda method, path: -1.0 if (method, path) == ("POST", "/orders/remove") else 30.0  # a General answer's cooldown
    held = lambda method, path: 30.0  # an order's (or a shared one): it holds a cancel

    async def setup():
        t, api, clock, x = TR.taker("on", RULE_SHARES="40")
        api.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api.listed.add(slug)
        api.books["901"] = {"bids": [], "asks": [[0.51, 30]]}
        api.fill[1] = 30.0
        await t.tick()
        order = t.record(slug)["orders"][0]
        reads, mine, own = [], [], []
        plain_read = api.order

        async def counted(oid, digest=""):
            reads.append(digest)
            return await plain_read(oid, digest)

        async def taker_remove(ids):
            mine.append(list(ids))
            return {"removed": list(ids), "noop": []}

        async def own_remove(ids):
            own.append(list(ids))
            return {"removed": list(ids), "noop": []}
        api.order, api.remove_orders, x.owner.live.api.remove_orders = counted, taker_remove, own_remove
        api.blocked_until = x.owner.live.api.blocked_until = time.monotonic() + 30  # one cooldown on the key (the taker on the bot's key)
        clock.ms += R.FILL_READ_MS
        return t, api, clock, x, order, reads, mine, own

    # the bot's own client's cooldown a market's 429 began, the taker's an order's: withdrawn on the bot's own (spare_client said None)
    t, api, clock, x, order, reads, mine, own = await setup()
    api.cooling, x.owner.live.api.cooling = held, general
    assert t.spare_client() is x.owner.live.api
    await t.tick()
    assert (reads, mine, own, order["state"], order.get("removed")) == ([], [], [["1"]], "cancelling", clock.ms), (reads, mine, own, order)
    # the taker's own client's cooldown a market's 429 began, the bot's own held: withdrawn on the taker's own (it waited the cooldown out)
    t, api, clock, x, order, reads, mine, own = await setup()
    api.cooling, x.owner.live.api.cooling = general, held
    assert t.spare_client() is None
    await t.tick()
    assert (reads, mine, own, order["state"], order.get("removed")) == ([], [["1"]], [], "cancelling", clock.ms), (reads, mine, own, order)
    # both held: nothing (as before)
    t, api, clock, x, order, reads, mine, own = await setup()
    api.cooling = x.owner.live.api.cooling = held
    await t.tick()
    assert (reads, mine, own, order["state"]) == ([], [], [], "open"), (reads, mine, own, order)


# --- B P1-07: the automatic limits -------------------------------------------------------------------------------------------------------
async def automatic_limits() -> None:
    fresh()
    auto = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "PREOPEN_API_KEY": KEY})
    assert auto.preopen.app_auto
    # the first answers at a start: the account snapshot's (an order read: 订单 4,000) and a probe's (General 1,000) — no Trading
    answer("订单", plain(4000, 40))
    answer("市场", plain(1000, 40))
    assert m.predict_said_limits(KEY) == (4000, 1000)
    assert not m.preopen_auto_freeze(auto) and KEY not in m.PREOPEN_AUTO_LIMITS and m.preopen_paces(auto) == (0.0, 0.0), m.PREOPEN_AUTO_LIMITS
    # one order's answer, its count ending within the second and no window said: not known yet — a second's (the trade burst) or a minute's
    answer("下单撤单", plain(320, 1))
    orders = m.PREDICT_BUCKETS_SAID[KEY]["下单撤单"]
    assert m.bucket_minute(orders) == 320 and not m.bucket_settled(orders) and not m.preopen_auto_freeze(auto), m.PREOPEN_AUTO_LIMITS
    for _ in range(m.BURST_RESETS - 2):
        answer("下单撤单", plain(320, 1))
        assert not m.bucket_settled(m.PREDICT_BUCKETS_SAID[KEY]["下单撤单"]) and not m.preopen_auto_freeze(auto)
    answer("下单撤单", plain(320, 1))  # the fifth: a second's
    orders = m.PREDICT_BUCKETS_SAID[KEY]["下单撤单"]
    assert m.bucket_settled(orders) and orders["burst"] == (320, 1) and m.bucket_minute(orders) == 0
    assert not m.preopen_auto_freeze(auto) and m.preopen_paces(auto) == (0.0, 0.0)
    # the orders' minute said (a policy): taken at once — and General beside it
    answer("下单撤单", policy(2000))
    assert m.bucket_settled(m.PREDICT_BUCKETS_SAID[KEY]["下单撤单"]) and m.preopen_auto_freeze(auto) and m.PREOPEN_AUTO_LIMITS[KEY] == (2000, 1000)
    # ...or a plain one whose count ends later than the next second: a minute's, known at the first answer
    fresh()
    answer("市场", plain(1000, 40))
    answer("下单撤单", plain(2000, 30))
    assert m.bucket_settled(m.PREDICT_BUCKETS_SAID[KEY]["下单撤单"]) and m.preopen_auto_freeze(auto) and m.PREOPEN_AUTO_LIMITS[KEY] == (2000, 1000)
    # no reset said at all (never to be told): a minute's, as predict_bucket_sample takes it
    assert m.bucket_settled({"limit": 2000, "remaining": 1990, "reset": None, "policies": False, "resets": 0, "reset_top": 0})
    # each controller takes them afresh: the one before's (an order read's 4,000 here) not kept when the answers say no Trading now
    fresh()
    answer("订单", plain(4000, 40))
    answer("市场", plain(1000, 40))
    m.PREOPEN_AUTO_LIMITS[KEY] = (4000, 1000)
    ctl, api, clock = T.controller(PREOPEN_API_KEY=KEY)
    assert ctl.settings.app_auto and KEY not in m.PREOPEN_AUTO_LIMITS and (ctl.trade_pace, ctl.read_pace) == (0.0, 0.0) and not ctl.fast()
    assert KEY not in m.PREDICT_TRADE_OF, m.PREDICT_TRADE_OF
    await T.PreopenTests.finish(None, ctl)
    # ...and, said now, the new figures
    answer("下单撤单", policy(2000))
    m.PREOPEN_AUTO_LIMITS[KEY] = (4000, 1000)
    ctl, api, clock = T.controller(PREOPEN_API_KEY=KEY)
    assert m.PREOPEN_AUTO_LIMITS[KEY] == (2000, 1000) and ctl.fast() and m.PREDICT_TRADE_OF.get(KEY) == ctl.trade_pace
    await T.PreopenTests.finish(None, ctl)


# --- B P2-01: the order reads' pace, lane and refusals --------------------------------------------------------------------------------------
async def order_reads_apart() -> None:
    base = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "PREOPEN_API_KEY": KEY}
    # (1) one bucket (订单 said as the orders' — 11-26): apart neither before a 429's cut nor after it — it gave the order reads 900
    # beside the orders' 700, the cut undone
    fresh()
    for group, headers in (("订单", policy(2000)), ("下单撤单", policy(2000)), ("市场", policy(1000))):
        answer(group, headers)
    cfg = m.Config.from_env({**base, "PREOPEN_APP_TRADING_PER_MIN": "1500", "PREOPEN_APP_GENERAL_PER_MIN": "1000"})
    assert m.preopen_paces(cfg)[0] == 1200.0 and m.preopen_orders_pace(cfg) == 0.0
    assert m.preopen_refused(cfg, "trade", 875) == (1200.0, 700.0)
    assert m.preopen_orders_pace(cfg) == 0.0 and KEY not in m.PREDICT_ORDERS_OF, m.PREDICT_ORDERS_OF
    # ...today's figures (订单 4,000 apart, the orders' a burst): apart before the cut and after it, as before
    fresh()
    for group, headers in (("订单", policy(4000)), ("下单撤单", policy(320, 1)), ("市场", policy(2000))):
        answer(group, headers)
    cfg = m.Config.from_env({**base, "PREOPEN_APP_TRADING_PER_MIN": "2000", "PREOPEN_APP_GENERAL_PER_MIN": "2000"})
    assert m.preopen_paces(cfg)[0] == 1600.0 and m.preopen_orders_pace(cfg) == 1600.0
    assert m.preopen_refused(cfg, "trade", 1500) == (1600.0, 1200.0) and m.preopen_orders_pace(cfg) == 2000.0
    # (2) an order read's lane by the pacer it takes its token from: the orders' bucket busy, the order reads' full — home, not the
    # further key (it was sent there, or held for a token there); an order still by the orders' bucket
    fresh()
    m.PREDICT_PACING = True
    for group, headers in (("订单", policy(4000)), ("下单撤单", policy(320, 1)), ("市场", policy(2000))):
        answer(group, headers)
    ctl, api, clock = T.controller(PREOPEN_API_KEY=KEY, PREDICT_API_KEY="main-key", PREOPEN_API_KEYS="more-key",
                                   PREOPEN_APP_TRADING_PER_MIN="2000", PREOPEN_APP_GENERAL_PER_MIN="2000")
    api.api_key, api.low = KEY, True
    m.set_predict_rates(ctl.owner.config)
    ctl.go_fast()
    more = T.Api(ctl, list(api.markets.values()))
    more.api_key, more.jwt, more.blocked_until = "more-key", "t", 0.0
    ctl.more = [more]
    assert ctl.fast() and m.PREDICT_ORDERS_OF.get(KEY) == ctl.orders_pace() > 0
    trade, reads, further = m.predict_pacer(KEY, True), m.predict_pacer_for(KEY, "GET", "/orders/abc"), m.predict_pacer("more-key")
    assert reads is m.PREDICT_ORDERS_PACERS[KEY] and P.Controller.lane_pacer(api, True, True) is reads and P.Controller.lane_pacer(api, True) is trade

    def tokens():
        for pacer, n in ((trade, -6.0), (reads, 8.0), (further, 8.0)):
            pacer.tokens, pacer.at = n, time.monotonic()
    seen = []

    async def call(client):
        seen.append(client)
        return {"id": "1"}
    tokens()
    began = time.monotonic()
    await ctl.through(api, call, trade=True, orders=True)
    assert seen == [api] and time.monotonic() - began < 0.2, seen
    tokens()
    await ctl.through(api, call, trade=True)
    assert seen == [api, more], "an order: the orders' bucket busy, the further key (as before)"
    # read_final and monitor_pair say their reads are order reads
    asked = []
    real = ctl.through

    async def spy(home, run, first=False, trade=False, orders=False):
        asked.append((trade, orders))
        return await real(home, run, first, trade, orders)
    ctl.more = []
    m.PREDICT_PACING = False
    c = P.candidate(T.market(), T.NOW, ctl.owner.config, ctl.settings)
    assert await ctl.place_pair(c) == ""
    pair = ctl.ledger.rows[c["slug"]]
    ctl.through = spy
    pair.update(created_ms=clock.ms - 60_000, checked_ms=0)
    ctl.account_at, ctl.listed_ids = clock.ms, set()
    await ctl.monitor_pair(pair)
    assert asked == [(True, True), (True, True)], asked
    asked.clear()
    ctl.api_made = ctl.api  # (read_final's through: the mode's own client — the tests' api stands for it)
    await ctl.read_final(pair["orders"]["up"], pair, late=True)
    assert asked == [(True, True)], asked
    # (3) a 429 on an order read — noted on the order reads' pacer — in /preopen's count
    m.predict_pacer(KEY)
    reads.note_429()
    line = ctl.speed_line()
    assert "被拒绝（429）：最近 10 分钟 1 次、24 小时 1 次" in line, line
    await T.PreopenTests.finish(None, ctl)


# --- B P2-02: a pacer's minute by age ------------------------------------------------------------------------------------------------------
async def pacer_minute_by_age() -> None:
    m.PREDICT_PACING = False
    pacer = m.PredictPacer(8000)
    for _ in range(5000):
        await pacer.take(write=True)
    assert pacer.last_minute() == 5000, pacer.last_minute()  # (4,096 entries: 4,096 — and a 429's cut made from that, twice as deep)
    gone = time.monotonic() - pacer.KEEP_S - 1
    for _ in range(10):
        pacer.sent.appendleft(gone)
    pacer.waits.appendleft((gone, 2.0))
    pacer.waits.append((time.monotonic(), 0.5))
    await pacer.take()
    assert len(pacer.sent) == 5001 and pacer.last_minute() == 5001 and pacer.waited_last() == (1, 0.5) and len(pacer.waits) == 1


# --- B P1-10, P2-04: the kept-alive HTTP client ---------------------------------------------------------------------------------------------
class Answer:
    """tests/test_http.py's, and http.client's isclosed: closed once read to the end. ``fail``: the body's read times out."""
    def __init__(self, status=200, body=b"", headers=None, will_close=False, fail=False):
        self.status, self.body, self.headers, self.will_close, self.fail, self.pos = status, body, dict(headers or {}), will_close, fail, 0

    def read(self, n=-1):
        if self.fail:
            raise TimeoutError("timed out")
        chunk = self.body[self.pos:self.pos + n] if n is not None and n >= 0 else self.body[self.pos:]
        self.pos += len(chunk)
        return chunk

    def isclosed(self):
        return not self.fail and self.pos >= len(self.body)

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


SCRIPT: dict = {}  # host -> the answers in order: an Answer, "timeout" (no answer within the timeout), "timeout-meanwhile" (...and
LOG: list = []     #   another request hands a connection back to the pool meanwhile); LOG: (connection id, method, path)
CONNS: dict = {}


class FakeConn:
    made = 0

    def __init__(self, host, port, timeout=None, context=None):
        FakeConn.made += 1
        self.id, self.host, self.port, self.closed, self.pending, self.sock = FakeConn.made, host, port, False, None, None
        CONNS[self.id] = self

    def request(self, method, path, body=None, headers=None):
        assert not self.closed
        LOG.append((self.id, method, path))
        self.pending = SCRIPT[self.host].pop(0)

    def getresponse(self):
        if self.pending == "timeout-meanwhile":
            m._pool_put(self.host, self.port, FakeConn(self.host, self.port))
        if str(self.pending).startswith("timeout"):
            raise TimeoutError("timed out")
        return self.pending

    def close(self):
        self.closed = True


def keepalive() -> None:
    host = "api.example.test"
    real_conn, real_proxies, real_urlopen = m.HTTPS_CONNECTION, urllib.request.getproxies, urllib.request.urlopen
    m.HTTPS_CONNECTION = FakeConn
    urllib.request.getproxies = lambda: {}
    handed = []

    def urlopen(req, *args, **kwargs):
        handed.append(getattr(req, "full_url", req))
        raise OSError("offline")
    urllib.request.urlopen = urlopen
    m._POOL.clear()
    try:
        # P1-10 (1): three pooled connections, the request timing out on each — sent twice: on the pooled one, then once on a new one
        # (each retry took the pool's next connection, itself reused and so retried: four sends here, thirteen with twelve pooled)
        for _ in range(3):
            m._pool_put(host, 443, FakeConn(host, 443))
        pooled = {c.id for c, _ in m._POOL[(host, 443)]}
        m.HTTP_STATS.update(new=0, reused=0, retried=0)
        SCRIPT[host] = ["timeout"] * 4 + [Answer(200, b"late")]
        try:
            HTTP_GET(f"https://{host}/slow", timeout=1); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error).startswith("网络错误"), error
        assert len(LOG) == 2 and LOG[0][0] in pooled and LOG[1][0] not in pooled and m.HTTP_STATS["retried"] == 1, (LOG, pooled, m.HTTP_STATS)
        # (2) a connection handed back to the pool while the first try waited: the retry on a new one all the same (not that one)
        m._POOL.clear(); LOG.clear()
        m._pool_put(host, 443, FakeConn(host, 443))
        SCRIPT[host] = ["timeout-meanwhile", "timeout", Answer(200, b"late")]
        try:
            HTTP_GET(f"https://{host}/slow", timeout=1); raise AssertionError("no error")
        except m.RemoteError:
            pass
        returned = FakeConn.made - 1
        assert len(LOG) == 2 and LOG[1][0] == FakeConn.made and LOG[1][0] != returned, (LOG, returned)
        # (3) a redirect whose answer could not be read to the end: its connection closed, not pooled (the next request took its rest)
        m._POOL.clear(); LOG.clear()
        SCRIPT[host] = [Answer(302, b"<html>moved</html>", {"Location": f"https://{host}/moved"}, fail=True), Answer(200, b"here")]
        assert HTTP_GET(f"https://{host}/old") == b"here"
        assert len(LOG) == 2 and LOG[0][0] != LOG[1][0] and CONNS[LOG[0][0]].closed, LOG
        assert all(c.id != LOG[0][0] for c, _ in m._POOL.get((host, 443), [])), "not in the pool"
        # ...one read to the end: kept, the next hop on it (as before)
        m._POOL.clear(); LOG.clear()
        SCRIPT[host] = [Answer(302, b"<html>moved</html>", {"Location": f"https://{host}/moved"}), Answer(200, b"here")]
        assert HTTP_GET(f"https://{host}/old") == b"here" and LOG[0][0] == LOG[1][0], LOG
        # P2-04: a redirect anywhere but http or https — refused, never handed to urllib (whose handlers read a local file)
        for where in ("file:///etc/hostname", "data:text/plain,hello", "ftp://ftp.example.test/x"):
            SCRIPT[host] = [Answer(302, b"", {"Location": where})]
            try:
                HTTP_GET(f"https://{host}/x"); raise AssertionError("no error")
            except m.RemoteError as error:
                assert str(error) == "HTTP 302: 重定向没有跟随（去向不是 http/https 网址）", (where, error)
        assert handed == [], handed
        # ...plain http refused too (1.155.14, outside audit E5: it went the urllib way, in clear — tests/test_http.py)
        SCRIPT[host] = [Answer(301, b"", {"Location": "http://plain.example.test/x"})]
        try:
            HTTP_GET(f"https://{host}/y"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error) == "HTTP 301: 重定向没有跟随（从 https 降为 http）", error
        assert handed == [], handed
    finally:
        m.HTTPS_CONNECTION, urllib.request.getproxies, urllib.request.urlopen = real_conn, real_proxies, real_urlopen
        m._POOL.clear()


async def main() -> None:
    fresh()
    await stop_names_the_unanswered()
    fresh()
    await batch_cancel_on_a_further_key()
    fresh()
    await cooldowns_and_cancels()
    fresh()
    await rule_taker_withdraws_in_a_general_cooldown()
    await automatic_limits()
    await order_reads_apart()
    fresh()
    await pacer_minute_by_age()
    keepalive()


try:
    asyncio.run(main())
finally:
    for t, was in zip(TABLES, KEPT):
        t.clear(); t.update(was)
    m.KEYS_APART.clear()
    m.PREDICT_PACING = KEPT_PACING
print("AUDIT6_PACING_OK")
