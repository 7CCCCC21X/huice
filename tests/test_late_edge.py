"""1.155.48 (the owner, 12-24: "上证 恒生 长鑫 宇树等这些最后一小时 30个点优势挂 买"): the last hour before a daily card's close has an entry
bar of its own — SIM_LATE_EDGE_CENTS (30¢ a share), for the last SIM_LATE_MINUTES (60) of the day's continuous trading and on to
the close, on every daily index / stock card (SIM_LATE_MARKETS names some). A taker buys and a resting order is placed only with
that much net edge; one resting with less is withdrawn. Outside those minutes, on every other kind of card and with either figure
at 0 nothing changes.

Checked: the settings (defaults, bounds, the control page, a change in force at once, the records' version); when the stretch is,
per exchange, on Hong Kong's half day and on Korea's late opening; the bars, taker and maker, beside the after-hours and the
deep-bid ones; orders end to end through sim_step; an order no look can judge once the stretch has begun (its card without odds, or holding
its suggestion); a real decision that waited, and a real taker's unfilled rest; what the pages and the texts say.

Run: python tests/test_late_edge.py
"""
import asyncio
import datetime as dt
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile((ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0], "test_trading_head", "exec"), T)

D = m.D


def bj(d, h, mi=0, s=0, mo=12, y=2026):
    return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)


NOW, CLOSE = bj(22, 14, 10), bj(22, 15)  # a Tuesday, ten minutes into Shanghai's last hour
SLUG = "sse-composite-index-up-or-down-on-december-22-2026"
ENV = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT,CXMTUSDT,SKHYNIXUSDT,HK0625USDT", "SIM_WAYS": "both", "SIM_MARKETS": "all", "WEB_PORT": "8080",
       # (the resting-order rules off, as test_sim's LEGACY: an order rests as placed)
       "SIM_MAKER_MIN_BID": "0", "SIM_MAKER_EXIT_CENTS": "0", "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off", "SIM_MAKER_SPREAD_CENTS": "10",
       "SIM_TAKER_MAX_SHARES": "0", "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAKER_DEEPER": "off", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0",
       "SIM_MAKER_SWEEP_SETTLE_SECONDS": "0", "SIM_MAKER_FLOOR_SHARES": "0", "SIM_MARKET_BLEND": "none", "SIM_MAX_FAIR_CENTS": "100"}


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def make(**env):
    bot = m.Bot(m.Config.from_env({**ENV, **env}), m.Store(":memory:"), FM(NOW), None)
    bot.world = []
    bot.sim_markets = lambda now: bot.world
    return bot


def card(at, fair=0.60, late=True, session=True, key="SSE", item="上证指数", bids=(("0.10", "300"),), asks=(("0.40", "400"),), kind="close", **kw):
    """A daily card whose 涨 side the model has at 60¢, 400 shares offered at 40¢ (a taker's net edge under 20¢)."""
    book = m.PredictBook(key, SLUG, "101", "t", tuple((D(p), D(q)) for p, q in bids), tuple((D(p), D(q)) for p, q in asks), at, None)
    return m.SimMarket(SLUG, item, kind, key, fair, book, 0.03, "", ("涨", "跌"),
                       {"key": key, "target": "2026-12-22", "line": 3830.1, "close_ms": CLOSE},
                       {"basis": {"fair_up": fair, "ref": 3830.1}, "sources": [{"what": "现货", "source": "sina"}]},
                       in_session=session, late=late, move=0.002, sigma_day=0.01, **kw)


async def step(bot, at, *markets):
    bot.market.now, bot.sim_ran = at, -1e9
    if markets:
        bot.world = list(markets)
    return await bot.sim_step(at)


def orders(bot, way: str = "") -> dict:
    """{side|way: (status, price: a resting order's own, a taker's average before its fee)} of the trader's records (of one ``way``)."""
    return {name: (t["status"], t["price"] if t["maker"] else t["avg"])
            for tid, t in bot.sim_trades().items() if way in (name := tid.partition("|")[2])}


def settings() -> None:
    c, fields = m.Config.from_env(ENV), m.Config.__dataclass_fields__
    assert (c.sim_late_edge, c.sim_late_minutes, c.sim_late_markets) == (0.30, 60, frozenset()), "on without being asked for: the owner's figures"
    assert (fields["sim_late_edge"].default, fields["sim_late_minutes"].default, fields["sim_late_markets"].default) == (0.30, 60, frozenset())
    own = m.Config.from_env({**ENV, "SIM_LATE_EDGE_CENTS": "12.5", "SIM_LATE_MINUTES": "90", "SIM_LATE_MARKETS": "sse, HSI"})
    assert (own.sim_late_edge, own.sim_late_minutes, own.sim_late_markets) == (0.125, 90, frozenset({"SSE", "HSI"}))
    for bad in ({"SIM_LATE_EDGE_CENTS": "51"}, {"SIM_LATE_EDGE_CENTS": "-1"}, {"SIM_LATE_EDGE_CENTS": "nan"}, {"SIM_LATE_MINUTES": "1441"}, {"SIM_LATE_MINUTES": "-1"},
                {"SIM_LATE_MINUTES": "1.5"}):
        try:
            m.Config.from_env({**ENV, **bad})
        except ValueError as error:
            assert next(iter(bad)) in str(error), (bad, error)
        else:
            raise AssertionError(bad)
    # the list of markets, typed: "all" is all of them, whatever the commas; a code that is no daily card's is refused — never a bar that
    # silently holds for no card ("all" was a market of that name, a full-width comma one name of two)
    lists = lambda text: m.Config.from_env({**ENV, "SIM_LATE_MARKETS": text}).sim_late_markets
    assert [lists(x) for x in ("", "all", "ALL ", "all,SSE", " , ")] == [frozenset()] * 5
    assert [lists(x) for x in ("hsi，sse", "HSI、SSE", "HSI SSE", "HSI;SSE", "sse,HSI,")] == [frozenset({"HSI", "SSE"})] * 5
    assert lists("UNITREEUSDT,CXMTUSDT,SKHYNIXUSDT,HK0625USDT,ZHIPUUSDT,KOSPI") == frozenset({"UNITREEUSDT", "CXMTUSDT", "SKHYNIXUSDT", "HK0625USDT", "ZHIPUUSDT", "KOSPI"}), \
        "a stock's card not followed now (智谱 here) is a card all the same: taken off SYMBOLS later, the list still reads"
    own = {**ENV, "EXCHANGE_TICKERS": m.DEFAULT_TICKERS + ", xyzusdt=hk:00700", "SIM_LATE_MARKETS": "XYZUSDT"}  # (a ticker of the owner's own, its contract followed or not)
    assert [m.Config.from_env({**own, "SYMBOLS": ENV["SYMBOLS"] + more}).sim_late_markets for more in ("", ",XYZUSDT")] == [frozenset({"XYZUSDT"})] * 2
    assert m.Config.from_env({**ENV, "SYMBOLS": ENV["SYMBOLS"] + ",ABCUSDT", "SIM_LATE_MARKETS": "ABCUSDT"}).sim_late_markets == {"ABCUSDT"}, "a contract with no exchange has a chip too"
    long = "0x" + "ab" * 32
    for bad, words in (("上证", "不认识：上证"), ("HSI,HIS", "不认识：HIS"), ("none", "不认识：NONE"), ("BTC-15M", "不认识：BTC-15M"), ("A,B,C,D", "有 4 个不认识"), (long, "有 1 个不认识")):
        try:
            lists(bad)
        except ValueError as error:
            assert words in str(error) and "只认 HSI、KOSPI、SSE、UNITREEUSDT" in str(error) and long.upper() not in str(error), (bad, error)
        else:
            raise AssertionError(bad)
    # the control page: beside SIM_QUIET_MINUTES, in the strategy's group, the markets inside the first one's card
    keys, hints = [k for k, _, _ in m.CONTROL_KEYS], {k: (label, hint) for k, label, hint in m.CONTROL_KEYS}
    at = keys.index("SIM_LATE_EDGE_CENTS")
    assert keys[at - 1:at + 3] == ["SIM_QUIET_MINUTES", "SIM_LATE_EDGE_CENTS", "SIM_LATE_MINUTES", "SIM_LATE_MARKETS"]
    label, hint = hints["SIM_LATE_EDGE_CENTS"]
    assert label == "收盘前最后一段的门槛（¢/份）" and "默认 30" in hint and "0" in hint and "撤" in hint, hint
    assert "15:00" in hints["SIM_LATE_MINUTES"][1] and "16:10" in hints["SIM_LATE_MINUTES"][1] and "14:30" in hints["SIM_LATE_MINUTES"][1] and "默认 60" in hints["SIM_LATE_MINUTES"][1]
    assert m.CONTROL_FORMS["SIM_LATE_EDGE_CENTS"] == {"kind": "number", "group": "策略", "presets": ["0", "15", "20", "25", "30", "40"], "unit": "¢", "zero": "不另设"}
    assert m.CONTROL_FORMS["SIM_LATE_MINUTES"] == {"kind": "number", "group": "策略", "presets": ["0", "30", "45", "60", "90", "120"], "unit": "分钟", "zero": "不另设"}
    assert m.CONTROL_FORMS["SIM_LATE_MARKETS"] == {"kind": "detail", "group": "策略"}
    assert 'SIM_LATE_EDGE_CENTS:{key:"SIM_LATE_MARKETS",mode:"include",kinds:["close"]}' in m.CONTROL_PAGE and '["SIM_LATE_EDGE_CENTS","收盘前门槛","¢"]' in m.CONTROL_PAGE
    bot = make()
    page = lambda b: {x["key"]: x for x in b.control_payload()["settings"]}
    assert [page(bot)[k]["value"] for k in ("SIM_LATE_EDGE_CENTS", "SIM_LATE_MINUTES", "SIM_LATE_MARKETS")] == ["30", "60", ""]
    # changed on the page: in force at once; back to the environment's; a figure that is none of it refused
    bot.config = m.dataclasses.replace(bot.config, web_control_key="k" * 24)
    mk = card(NOW)
    assert bot.sim_late(mk) and bot.control_set({"SIM_LATE_EDGE_CENTS": "0"})["ok"] and not bot.sim_late(mk)
    assert bot.control_set({"SIM_LATE_EDGE_CENTS": "20", "SIM_LATE_MARKETS": "HSI"})["ok"] and bot.config.sim_late_edge == 0.2 and not bot.sim_late(mk)
    assert bot.sim_late(card(NOW, key="HSI", item="恒生指数")) and page(bot)["SIM_LATE_MARKETS"]["value"] == "HSI"
    assert bot.control_set({"SIM_LATE_EDGE_CENTS": None, "SIM_LATE_MARKETS": None})["ok"] and bot.sim_late(mk) and bot.config.sim_late_edge == 0.30
    assert not bot.control_set({"SIM_LATE_EDGE_CENTS": "90"})["ok"] and bot.config.sim_late_edge == 0.30
    # every chip the page draws in that card (the daily markets of the catalogue) is one the setting takes, alone and all together
    chips = [str(row["key"]).upper() for row in bot.sim_catalog(NOW) if row["kind"] == "close"]
    assert {"HSI", "KOSPI", "SSE", *bot.config.symbols} == set(chips) and len(bot.config.symbols) >= 1, (chips, bot.config.symbols)
    for text in (*chips, ",".join(sorted(chips))):
        assert bot.control_set({"SIM_LATE_MARKETS": text})["ok"] and page(bot)["SIM_LATE_MARKETS"]["value"] == text, text
    assert bot.control_set({"SIM_LATE_MARKETS": ""})["ok"] and bot.config.sim_late_markets == frozenset() and bot.control_set({"SIM_LATE_MARKETS": None})["ok"]
    refused = bot.control_set({"SIM_LATE_MARKETS": "上证"})
    assert not refused["ok"] and "不认识：上证" in refused["message"] and bot.config.sim_late_markets == frozenset() and bot.sim_late(mk), refused
    # what 上证 does under it is said where it is set: its fair price is the market's for eight tenths
    assert "上证默认八成按市场价" in hint and "基本不会吃" in hint and dict(m.Config.from_env(ENV).sim_market_blend) == {} and m.DEFAULT_SIM_MARKET_BLEND == (("SSE", 0.8),), hint
    # the record's version says the rule it was made under — while there is one
    version = make().sim_version()
    assert (version["sim_late_edge"], version["sim_late_minutes"]) == (0.3, 60) and "sim_late_markets" not in version, version
    assert make(SIM_LATE_MARKETS="SSE").sim_version()["sim_late_markets"] == ["SSE"], make(SIM_LATE_MARKETS="SSE").sim_version()
    for off in ({"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_MINUTES": "0"}):
        assert not [k for k in make(**off, SIM_LATE_MARKETS="SSE").sim_version() if k.startswith("sim_late")], off
    assert [m.VERSION_KNOBS[k][0] for k in ("sim_late_edge", "sim_late_minutes", "sim_late_markets")] == ["SIM_LATE_EDGE_CENTS", "SIM_LATE_MINUTES", "SIM_LATE_MARKETS"]
    for want in ('sim_late_edge:"', 'sim_late_minutes:"', 'sim_late_markets:"'):
        assert want in m.JOURNAL_PAGE, want
    print("settings ok")


def close_of(bot, title, day, at):
    """(end of continuous trading, official close) of ``title``'s target ``day`` as Beijing HH:MM, and SimMarket.late at ``at``."""
    hm = lambda ms: dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).strftime("%H:%M")
    return hm(bot.target_session_end(title, day)), hm(bot.target_close(title, day)[0])


def when() -> None:
    """The stretch as sim_markets_round marks it on real cards: per exchange, on the short and the late days."""
    bot = m.Bot(m.Config.from_env(ENV), m.Store(":memory:"), FM(NOW), None)
    day, half, late_open = dt.date(2026, 12, 22), dt.date(2026, 12, 24), dt.date(2027, 1, 4)
    ends = {title: close_of(bot, title, day, NOW) for title in ("上证指数", "恒生指数", "KOSPI", "宇树 UNITREE｜UNITREEUSDT", "长鑫 CXMT｜CXMTUSDT",
                                                                "SK 海力士｜SKHYNIXUSDT", "SHEIN 希音｜HK0625USDT")}
    assert ends == {"上证指数": ("15:00", "15:00"), "恒生指数": ("16:00", "16:10"), "KOSPI": ("14:30", "14:30"), "宇树 UNITREE｜UNITREEUSDT": ("15:00", "15:00"),
                    "长鑫 CXMT｜CXMTUSDT": ("15:00", "15:00"), "SK 海力士｜SKHYNIXUSDT": ("14:30", "14:30"), "SHEIN 希音｜HK0625USDT": ("16:00", "16:10")}, ends
    assert close_of(bot, "恒生指数", half, NOW) == ("12:00", "12:10") == close_of(bot, "SHEIN 希音｜HK0625USDT", half, NOW), "Hong Kong's half day"
    assert close_of(bot, "上证指数", half, NOW) == ("15:00", "15:00") and close_of(bot, "KOSPI", late_open, NOW) == ("14:30", "14:30")
    assert close_of(bot, "KOSPI", dt.date(2026, 11, 19), NOW) == ("15:30", "15:30"), "the exam day: the whole session an hour late"

    def marked(title, day, at, **env):
        """SimMarket.late of ``title``'s card for ``day`` as sim_markets_round makes it at ``at``."""
        bot = m.Bot(m.Config.from_env({**ENV, **env}), m.Store(":memory:"), FM(at), None)
        odds = m.close_odds(title, D("3823.62"), D("3830.10"), 0.01, 0.002, day, D("0.01"), "昨收", "现货", "σ")
        bot.odds_items = lambda ms, only=None: [(title, odds)]
        key = bot.predict_key(title)
        bot.predict.books[key] = m.PredictBook(key, m.predict_slug(bot.config.predict_slugs[key], day), "1", "t", ((D("0.40"), D("10")),), ((D("0.44"), D("10")),), at)
        out = [mk for mk in bot.sim_markets_round(at) if mk.kind == "close"]
        assert len(out) == 1 and out[0].key == key, (title, out)
        return out[0].late

    for title, first, last in (("上证指数", (14, 0), (14, 59, 59)), ("恒生指数", (15, 0), (16, 9, 59)), ("KOSPI", (13, 30), (14, 29, 59)),
                               ("宇树 UNITREE｜UNITREEUSDT", (14, 0), (14, 59, 59)), ("长鑫 CXMT｜CXMTUSDT", (14, 0), (14, 59, 59)),
                               ("SK 海力士｜SKHYNIXUSDT", (13, 30), (14, 29, 59)), ("SHEIN 希音｜HK0625USDT", (15, 0), (16, 9, 59))):
        begin, end = bj(22, *first), bj(22, *last)
        got = [marked(title, day, at) for at in (begin - 1000, begin, end, end + 1000)]
        assert got == [False, True, True, False], (title, got)
    assert [marked("恒生指数", half, at) for at in (bj(24, 10, 59, 59), bj(24, 11, 0), bj(24, 12, 9, 59), bj(24, 12, 10))] == [False, True, True, False]
    # the evening before, and the next day's card right after the close: its own close is a day away
    assert not marked("上证指数", day, bj(21, 20)) and not marked("上证指数", dt.date(2026, 12, 23), bj(22, 15, 5))
    # another length; none
    assert [marked("上证指数", day, at, SIM_LATE_MINUTES="30") for at in (bj(22, 14, 29, 59), bj(22, 14, 30))] == [False, True]
    assert not marked("上证指数", day, bj(22, 14, 59), SIM_LATE_MINUTES="0")
    assert not marked("恒生指数", day, bj(22, 16, 5), SIM_LATE_MINUTES="0"), "0 minutes: nor in the auction after the session's end"
    print("when ok")


def the_bars() -> None:
    bot, near, far = make(), card(NOW), card(NOW, late=False)
    c = bot.config
    assert (bot.sim_late(near), bot.sim_late(far)) == (True, False)
    # the entry bar of an order, taker and maker: 30¢ in the last hour, as set outside it
    assert bot.sim_taker_bar(near) == 0.30 and bot.sim_taker_bar(far) == bot.sim_edge_bar(far) == c.sim_edge
    assert bot.sim_maker_mode(near) == (0.30, "收盘前 60 分钟", "收盘前撤单线") and bot.sim_maker_mode(far) == (c.sim_edge, "", "撤单线")
    assert bot.sim_maker_line(far) < c.sim_edge < bot.sim_maker_line(near) <= 0.30, (bot.sim_maker_line(near), bot.sim_maker_line(far))
    # only ever tighter: a higher bar in force stands
    assert make(SIM_EDGE_CENTS="35").sim_taker_bar(near) == 0.35 and make(SIM_EDGE_CENTS="35").sim_maker_mode(near)[0] == 0.35
    # the auction after the session (Hong Kong 16:00–16:10): beside the after-hours bars, the highest one wins
    after = card(NOW, session=False)
    modes = make(SIM_TAKER_AFTER_HOURS_CENTS="15", SIM_MAKER_AFTER_HOURS_CENTS="10")
    assert modes.sim_taker_bar(after) == 0.30 and modes.sim_maker_mode(after) == (0.30, "盘后、收盘前 60 分钟", "盘后收盘前撤单线"), modes.sim_maker_mode(after)
    assert modes.sim_taker_bar(card(NOW, session=False, late=False)) == 0.15 and modes.sim_maker_mode(card(NOW, session=False, late=False))[0] == 0.10
    high = make(SIM_TAKER_AFTER_HOURS_CENTS="40")
    assert high.sim_taker_bar(after) == 0.40 and high.sim_taker_bar(near) == 0.30
    # a deep-bid order in the last hour: 30¢ over its own 25¢
    deep = make(SIM_MAKER_DEEP_CENTS="25")
    assert deep.sim_maker_mode(near)[0] == 0.30 and deep.sim_maker_mode(far)[0] == 0.25, (deep.sim_maker_mode(near), deep.sim_maker_mode(far))
    # which cards: all of them, or the ones named; never another kind (its market is never marked: SimMarket.late)
    some = make(SIM_LATE_MARKETS="HSI,UNITREEUSDT")
    assert not some.sim_late(near) and some.sim_late(card(NOW, key="HSI")) and some.sim_late(card(NOW, key="UNITREEUSDT"))
    assert m.SimMarket.__dataclass_fields__["late"].default is False
    for off in ({"SIM_LATE_EDGE_CENTS": "0"},):
        assert not make(**off).sim_late(near) and make(**off).sim_taker_bar(near) == c.sim_edge and make(**off).sim_maker_mode(near) == make(**off).sim_maker_mode(far)
    print("the_bars ok")


async def end_to_end() -> None:
    # 涨 at 60¢ by the model, offered at 40¢: a net edge of some 19¢ — bought outside the last hour, not in it
    bot = make(SIM_WAYS="taker")
    await step(bot, NOW, card(NOW, late=False))
    assert orders(bot) == {"up|吃": ("filled", 0.40)}, bot.sim_trades()
    bot = make(SIM_WAYS="taker")
    await step(bot, NOW, card(NOW))
    assert orders(bot) == {}, orders(bot)
    gap = bot.sim_taker_gap(card(NOW), bot.sim_trades(), NOW)
    assert gap["bar"] == 0.30 and gap["late"] == 60 and gap["state"] == "near" and 0.10 < gap["gap"] < 0.12, gap
    # ...offered at 28¢ (30¢ and more, fee paid): bought at once
    await step(bot, NOW + 60_000, card(NOW + 60_000, asks=(("0.28", "400"),)))
    assert orders(bot) == {"up|吃": ("filled", 0.28)}, orders(bot)
    # a bid that leaves 30¢ is placed and stays; one with less is withdrawn as the hour begins, and nothing takes its place
    maker = {"SIM_MAKER_SPREAD_CENTS": "0", "SIM_WAYS": "maker"}
    world = lambda at, bid, late: card(at, late=late, bids=((bid, "300"),), asks=(("0.70", "400"),))
    before = bj(22, 13, 59)
    bot = make(**maker)
    await step(bot, before, world(before, "0.45", False))
    assert orders(bot, "up|挂") == {"up|挂": ("resting", 0.45)}, orders(bot)
    await step(bot, NOW, world(NOW, "0.45", True))
    assert {s for s, _ in orders(bot, "up|挂").values()} == {"cancelled"}, orders(bot)
    note = next(t for tid, t in bot.sim_trades().items() if "|up|" in tid)["note"]
    assert "收盘前撤单线" in note, note
    bot = make(**maker)
    await step(bot, before, world(before, "0.25", False))
    await step(bot, NOW, world(NOW, "0.25", True))
    assert orders(bot, "up|挂") == {"up|挂": ("resting", 0.25)} and bot.sim_trades()[f"{SLUG}|up|挂"]["opened"] == before, orders(bot)
    # ...placed within the hour too, when there is that much
    bot = make(**maker)
    await step(bot, NOW, world(NOW, "0.45", True))
    assert orders(bot, "up|挂") == {}, orders(bot)
    await step(bot, NOW + 60_000, world(NOW + 60_000, "0.25", True))
    assert orders(bot, "up|挂") == {"up|挂": ("resting", 0.25)}, orders(bot)
    # off, or this card not among the ones named: as outside the hour
    for env in ({"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_MARKETS": "HSI"}):
        bot = make(**env, SIM_WAYS="taker")
        await step(bot, NOW, card(NOW))
        assert orders(bot) == {"up|吃": ("filled", 0.40)}, (env, orders(bot))
        bot = make(**env, **maker)
        await step(bot, NOW, world(NOW, "0.45", True))
        assert orders(bot, "up|挂") == {"up|挂": ("resting", 0.45)}, (env, orders(bot))
    # the quiet minutes before the close stand as they were: nothing at all, whatever the edge
    for at, want in ((bj(22, 14, 50), {}), (bj(22, 14, 44), {"up|吃": ("filled", 0.10)})):
        bot = make(SIM_WAYS="taker", SIM_QUIET_MINUTES="15")
        await step(bot, at, card(at, bids=(("0.05", "300"),), asks=(("0.10", "400"),)))
        assert orders(bot) == want, (at, orders(bot))
    print("end_to_end ok")


async def unjudged() -> None:
    """An order resting on a card no look can judge (no odds; its suggestion held) as the stretch begins: the ordinary clock
    (SIM_NO_ODDS_WITHDRAW_MINUTES) kept it half an hour more, for good at 0, however little edge it had."""
    maker = {"SIM_MAKER_SPREAD_CENTS": "0", "SIM_WAYS": "maker"}
    world = lambda at, bid, fair=0.60: card(at, fair=fair, late=at >= bj(22, 14), bids=((bid, "300"),), asks=(("0.95", "400"),))
    blind = {"no odds": lambda at, bid: None, "held": lambda at, bid: m.dataclasses.replace(world(at, bid), hold="数据源之间对不上")}
    mine = lambda bot: [t for tid, t in bot.sim_trades().items() if "|up|" in tid][-1]

    async def look(bot, at, *markets):
        bot.world = [mk for mk in markets if mk is not None]
        await step(bot, at)

    WHY = "收盘前 60 分钟只挂净优势 ≥ 30.0¢ 的，这张最近一次算的是 {}，卡片现在判断不了，撤单"
    for name, gone in blind.items():
        for minutes in ("30", "0"):
            # 15¢ of edge: withdrawn by the stretch's first look, not before it
            bot = make(**maker, SIM_NO_ODDS_WITHDRAW_MINUTES=minutes)
            await look(bot, bj(22, 13, 50), world(bj(22, 13, 50), "0.45"))
            assert orders(bot, "up|挂") == {"up|挂": ("resting", 0.45)}, orders(bot)
            for at in (bj(22, 13, 58), bj(22, 13, 59, 59)):
                await look(bot, at, gone(at, "0.45"))
                assert mine(bot)["status"] == "resting", (name, minutes, at)
            await look(bot, bj(22, 14), gone(bj(22, 14), "0.45"))
            assert mine(bot)["status"] == "cancelled" and WHY.format("15.0¢") in mine(bot)["note"], (name, minutes, mine(bot))
            assert orders(bot, "down|挂") == {"down|挂": ("resting", 0.05)}, ("the other side's 5¢ bid (35¢ of edge) rests on", orders(bot))
            # ...35¢: it waits for the ordinary clock, as ever
            bot = make(**maker, SIM_NO_ODDS_WITHDRAW_MINUTES=minutes)
            await look(bot, bj(22, 13, 50), world(bj(22, 13, 50), "0.25"))
            for at in (bj(22, 13, 58), bj(22, 14), bj(22, 14, 27, 59)):
                await look(bot, at, gone(at, "0.25"))
                assert mine(bot)["status"] == "resting", (name, minutes, at)
            await look(bot, bj(22, 14, 28), gone(bj(22, 14, 28), "0.25"))
            assert (mine(bot)["status"], "已超过 30 分钟" in str(mine(bot).get("note"))) == (("cancelled", True) if minutes == "30" else ("resting", False)), (name, minutes, mine(bot))
        # what counts is the edge last seen, not the one it was placed with: 35¢ gone to 20¢ before the odds went, 15¢ grown to 35¢
        for bid, then, status in (("0.25", 0.45, "cancelled"), ("0.45", 0.80, "resting")):
            bot = make(**maker)
            await look(bot, bj(22, 13, 50), world(bj(22, 13, 50), bid))
            await look(bot, bj(22, 13, 57), world(bj(22, 13, 57), bid, fair=then))
            assert mine(bot)["status"] == "resting" and {(k[1], round(edge, 9)) for k, edge in bot.sim_edge_seen.items()} \
                == {("up", round(then - float(bid), 9)), ("down", round(1 - then - 0.05, 9))}, bot.sim_edge_seen
            await look(bot, bj(22, 13, 58), gone(bj(22, 13, 58), bid))
            await look(bot, bj(22, 14), gone(bj(22, 14), bid))
            assert mine(bot)["status"] == status and (status == "resting" or WHY.format("20.0¢") in mine(bot)["note"]), (name, bid, mine(bot))
            assert {k[1] for k in bot.sim_edge_seen} == {t["side"] for t in bot.sim_trades().values() if t["status"] == "resting"}, ("of an order gone nothing is kept", bot.sim_edge_seen)
    # a restart: no look of this process has judged it — as it was placed
    with tempfile.TemporaryDirectory() as folder:
        for bid, status in (("0.45", "cancelled"), ("0.25", "resting")):
            path = str(Path(folder) / f"{bid}.sqlite3")
            first = m.Bot(m.Config.from_env({**ENV, **maker}), m.Store(path), FM(NOW), None)
            first.sim_markets = lambda now, b=first: b.world
            await look(first, bj(22, 13, 50), world(bj(22, 13, 50), bid))
            assert mine(first)["status"] == "resting"
            first.store.close()
            again = m.Bot(m.Config.from_env({**ENV, **maker}), m.Store(path), FM(NOW), None)
            again.sim_markets = lambda now, b=again: b.world
            assert mine(again)["status"] == "resting" and again.sim_edge_seen == {}
            await look(again, bj(22, 14, 20))
            assert mine(again)["status"] == status, (bid, mine(again))
            again.store.close()
    # when, from the record alone: its exchange's hours on its own day (Hong Kong's half day, Korea's exam day), the settings as they are now
    bot = make()
    rec = lambda key, day, edge=0.15, **kw: {"kind": "close", "key": key, "maker": True, "status": "resting", "market": "x", "side": "up", "opened": 1, "price": 0.4, "edge": edge,
                                             "settle": {"key": key, "target": day}, **kw}
    for key, day, begin in (("SSE", "2026-12-22", bj(22, 14)), ("CXMTUSDT", "2026-12-22", bj(22, 14)), ("UNITREEUSDT", "2026-12-22", bj(22, 14)), ("HSI", "2026-12-22", bj(22, 15)),
                            ("HK0625USDT", "2026-12-22", bj(22, 15)), ("HSI", "2026-12-24", bj(24, 11)), ("KOSPI", "2026-12-22", bj(22, 13, 30)), ("SKHYNIXUSDT", "2026-12-22", bj(22, 13, 30)),
                            ("KOSPI", "2026-11-19", bj(19, 14, 30, mo=11))):
        assert [bool(bot.sim_late_unjudged(rec(key, day), at)) for at in (begin - 1000, begin)] == [False, True], (key, day)
    at = bj(22, 14, 10)
    assert bot.sim_late_unjudged(rec("SSE", "2026-12-23"), at) == "", "the next day's card"
    assert [bool(bot.sim_late_unjudged(rec("SSE", "2026-12-22", edge), at)) for edge in (0.289, 0.29, 0.30)] == [True, False, False], "a cent of room, as a judged one's"
    assert [bool(make(**env).sim_late_unjudged(rec("SSE", "2026-12-22"), at)) for env in ({"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_MINUTES": "0"}, {"SIM_LATE_MARKETS": "HSI"},
                                                                                         {"SIM_LATE_MARKETS": "SSE"}, {"SIM_LATE_MINUTES": "30"}, {"SIM_LATE_EDGE_CENTS": "15"})] \
        == [False, False, False, True, False, False]
    # off (either at 0) it is off whatever the edge and the moment, a losing one's too, the close behind it too
    for env in ({"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_MINUTES": "0"}):
        assert [make(**env).sim_late_unjudged(rec("SSE", "2026-12-22", edge), at) for edge in (-0.05, 0.15) for at in (bj(22, 14, 10), bj(22, 14, 59, 59), bj(22, 15, 30))] == [""] * 6, env
    assert 0.57 - 0.28 < 0.30 - 0.01 and bot.sim_late_unjudged(rec("SSE", "2026-12-22", 0.57 - 0.28), at) == "", "29¢ to the cent, the float a hair under"
    # not another kind of card, nor a record without its day or of a market with no exchange; never a taker
    for other in (rec("SSE", "2026-12-22", kind="touch"), rec("SSE", ""), {**rec("SSE", "2026-12-22"), "settle": None}, rec("BTCUSDT", "2026-12-22")):
        assert bot.sim_late_unjudged(other, at) == "", other
    assert bot.sim_unpriced_reason(rec("SSE", "2026-12-22"), None, at) and bot.sim_unpriced_reason(rec("SSE", "2026-12-22", maker=False), None, at) == ""
    print("unjudged ok")


async def waited() -> None:
    """Real trading (test_trading's fakes): a decision held back (a cooldown, a sign-in) is a new order when it goes out — in the last
    stretch with the bar's edge or not at all; a taker's unfilled rest has a resting order's cent of room there."""
    H = lambda h, mi=0, s=0: int(dt.datetime(2026, 10, 5, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)  # 恒生's day there: the stretch is 15:00–16:10
    late, early = H(15, 20), H(14, 20)
    hsi = lambda fair, bid, ask, at: m.dataclasses.replace(T["hsi"](fair, [(bid, "300")], [(ask, "400")], at), late=H(15) <= at < H(16, 10), in_session=True)

    async def held(maker, at, decided, now, bid="0.25", ask="0.30"):
        """An order decided at ``at`` on the fair price ``decided``, held back five seconds, the fair price ``now`` by then: (its limit
        as sent or None, its record)."""
        bot = T["make_bot"](SIM_WAYS="maker" if maker else "taker", SIM_MAKER_SPREAD_CENTS="0", SIM_MAKER_EXIT_CENTS="5")
        bot.market.now = at
        await bot.live_prepare()
        ask = "0.95" if maker else ask
        T["world"]["markets"] = [hsi(decided, bid, ask, at)]
        await bot.live_prefetch(at)

        async def wait(now_ms): return None
        bot.live_place_pending = wait
        await T["step"](bot, at)
        tid = f"{T['HSI_SLUG']}|up|" + ("挂" if maker else "吃")
        opened = bot.sim_trades()[tid]["opened"]
        assert bot.sim_trades()[tid]["live"]["state"] == "pending", bot.sim_trades()[tid]["live"]
        del bot.__dict__["live_place_pending"]
        bot.live_synced_at = bot.market.now = at + 5_000
        T["world"]["markets"] = [hsi(now, bid, ask, at + 5_000)]
        await bot.live_place_pending(at + 5_000)
        sent = [int(b["data"]["pricePerShare"]) / 1e18 for kind, b in bot.live.api.calls if kind == "create"]
        return (next((x for x in sent if not maker or abs(x - float(bid)) < 1e-9), None),  # (a maker's 跌 side bids 5¢ beside it)
                next(t for t in bot.sim_trades().values() if t["opened"] == opened and t["side"] == "up"))

    # a taker of the 30¢ asks (its fee 0.6¢): 31.4¢ of edge when decided. Still over 30¢: sent; 28.4¢ (within the 2¢ a rest keeps): void
    assert (await held(False, late, 0.62, 0.615))[0] is not None
    limit, gone = await held(False, late, 0.62, 0.59)
    assert limit is None and "5 秒前的吃单决定作废" in str(gone.get("note")) + str(gone["live"].get("error")), (limit, gone)
    assert (await held(False, early, 0.42, 0.405))[0] is not None, "outside the stretch the 2¢ are kept (10¢ the bar here: 9.9¢)"
    # a resting order at 25¢: with 30¢ and more sent; at 29.5¢ — which one resting already may stay with — void
    assert (await held(True, late, 0.56, 0.55))[0] == 0.25
    limit, gone = await held(True, late, 0.56, 0.545)
    assert limit is None and "收盘前 60 分钟只挂净优势 ≥ 30.0¢ 的，现 29.5¢" in str(gone.get("note")) + str(gone["live"].get("error")), (limit, gone)
    assert (await held(True, early, 0.36, 0.345))[0] == 0.25, "outside the stretch as ever: the exit line's room"
    # the rest of a taker that did not fill at once: a cent of room in the stretch, two outside it
    bot = T["make_bot"](SIM_WAYS="taker")
    bps = 200
    for at, fairs in ((late, (0.6005, 0.5905)), (early, (0.395, 0.38))):
        full = bot.sim_taker_bar(hsi(0.6, "0.25", "0.30", at))
        caps = [bot.sim_taker_cap(hsi(f, "0.25", "0.30", at), "up", bps, slack=room) for f in fairs for room in (0.01, 0.02)]
        trade = {"side": "up", "maker": False, "price": 0.30, "cap": 0.30, "shares": 0.0, "order": 100.0, "live": {"want": {"limit": 0.30, "cap": 0.30}}}
        why = [bot.live_taker_stale(trade, hsi(f, "0.25", "0.30", at), at) for f in fairs]
        room = "1.0¢" if at == late else "2.0¢"
        assert why[0] == "" and f"（按门槛低 {room} 的撤单线算），剩余吃单撤掉" in why[1], (at, full, caps, why)
    # 28.4¢ in the stretch: within two cents of the bar, not within one
    assert bot.live_taker_stale(trade, hsi(0.590, "0.25", "0.30", late), late) and bot.sim_taker_cap(hsi(0.590, "0.25", "0.30", late), "up", bps, slack=0.02) >= 0.30
    print("waited ok")


def said() -> None:
    """What the owner reads: 为什么挂 / 不挂单, 距吃单 with its tag, /sim, the review page's checks."""
    bot = make(SIM_MAKER_SPREAD_CENTS="0")
    mk = card(NOW, bids=(("0.35", "300"),))
    bot.world = [mk]
    why = bot.sim_why(mk, bot.sim_trades(), NOW)
    assert "净优势 25.0¢，低于收盘前 60 分钟的门槛 30.0¢" in why["maker"]["sides"][0]["text"], why["maker"]
    assert "卖1 40.0¢，封顶 29.0¢，差 11.0¢" in why["taker"]["sides"][0]["text"], why["taker"]
    row = bot.sim_checks(NOW)[0]
    assert row["taker"].startswith("收盘前 60 分钟只吃净优势 ≥ 30.0¢ 的：涨："), row
    near = bot.sim_near(bot.sim_taker_gaps(NOW))
    assert near and near[0]["late"] == 60, near
    text = bot.sim_text()
    assert "指数/个股日涨跌收盘前最后 60 分钟净优势 ≥ 30.0¢ 才吃、才挂（SIM_LATE_EDGE_CENTS）" in text and "差 11.0¢（收盘前）" in text, text
    # ...and none of it outside the hour, or with the rule off
    bot.world = [card(NOW, late=False, bids=(("0.35", "300"),))]
    assert "收盘前" not in bot.sim_checks(NOW)[0]["taker"] and "late" not in bot.sim_near(bot.sim_taker_gaps(NOW))[0]
    assert "收盘前" not in bot.sim_why(bot.world[0], {}, NOW)["maker"]["sides"][0]["text"]
    for off in ({"SIM_LATE_EDGE_CENTS": "0"}, {"SIM_LATE_MINUTES": "0"}):
        assert "SIM_LATE_EDGE_CENTS" not in make(**off).sim_text(), off
    assert "只管 HSI" in make(SIM_LATE_MARKETS="HSI").sim_text(), make(SIM_LATE_MARKETS="HSI").sim_text()
    # ...the bar in force where the ordinary one is higher; one way of trading alone; no such card in the scope: no sentence
    assert "最后 60 分钟净优势 ≥ 35.0¢ 才吃、才挂（" in make(SIM_EDGE_CENTS="35").sim_text()
    for ways, word in (("maker", "才挂（"), ("taker", "才吃（")):
        assert f"最后 60 分钟净优势 ≥ 30.0¢ {word}" in make(SIM_WAYS=ways).sim_text(), make(SIM_WAYS=ways).sim_text()
    assert "SIM_LATE_EDGE_CENTS" not in make(SIM_MARKETS="touch").sim_text()
    # the pages: the tag beside 距吃单 (a card's own line, the trader's list), the record's setting in ¢, the control page's shortcut with its default
    for want in ('if(t.late)d.append($("span","tkm","收盘前 "+t.late+" 分钟"));', 'if(g.late)s.append($("span","tkm","收盘前"));'):
        assert want in m.WEB_PAGE, want
    cents = m.JOURNAL_PAGE.partition('"sim_after_hours_max_price","sim_maker_deep"')[2].partition("]")[0]
    assert '"sim_late_edge"' in cents, cents
    assert 'SIM_LATE_EDGE_CENTS:"30"}' in m.CONTROL_PAGE.partition("const QUICK_DEFAULT={")[2].partition(";")[0]
    print("said ok")


settings()
when()
the_bars()
asyncio.run(end_to_end())
asyncio.run(unjudged())
asyncio.run(waited())
said()
print("LATE_EDGE_OK")
