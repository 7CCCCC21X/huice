"""1.155.43 (the full review of 1.155.42, P1-001): one card's error is that card's alone.

The trader's step, the odds and the refreshes went over the cards in bare loops: one card raising (a feed's field come as None)
ended the round for all of them — nothing decided, settled or withdrawn, and in real trading the orders already out not read back,
for as long as it kept raising — while the express lane, which prices one card alone, went on opening new orders, and the hold on a
stale account asked for a *failed* read, which a read never made is not. Now:
- a card that raises is skipped, noted (Bot.card_faults, /diag) and logged; the others are priced, decided, refreshed as ever; the
  note stands until the card has not failed for five minutes: a turn that asked nothing of it (its quote on hold) is no recovery;
- a record that raises is skipped, what had changed before the error is saved, the other records settle;
- the real trader reads its orders back even in a step that raised, and the step still ends as failed;
- 150 seconds without a sync that got through hold every new order, whatever kept it from getting through;
- a cancellation (the job's time limit, the bot stopping) is held back by none of this;
- 1.155.46 (the tenth outside review, P2-001): a look that raised breaks its taker's run of buyable looks (SIM_TAKER_HOLD_SECONDS) as
  one that cannot judge the market does — the run went on over it, and the taker bought on "ten seconds in a row" with one unseen.
  So does a daily card's odds raising, which leaves that one card out and the others priced; and a resting record that raises is
  passed over in the express lane too, as in the step, its market judged all the same: it ended the run at every look there.

Run: python tests/test_card_faults.py
"""
import asyncio
import dataclasses
import datetime as dt
import pathlib
import sys
import time
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import retired
retired.november()  # 1.155.51: the long-running cards over since are off main's tables; this suite's bots list them
import live as L

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, HSI_SLUG, world, book, CLOSE = (T[k] for k in ("make_bot", "step", "hsi", "NOW", "HSI_SLUG", "world", "book", "CLOSE"))
MIN = 60_000
MAKER = f"{HSI_SLUG}|up|挂"


class FM:
    """The bot's clock."""
    config = None

    def __init__(self, now=NOW): self.now = now

    def now_ms(self): return self.now


def paper(**env) -> "m.Bot":
    """The paper trader (nothing sent anywhere), its resting-order rules off: 100 at the 买1 when 10¢ are there."""
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_PORT": "8080",
                                    "SIM_WAYS": "maker", "SIM_MARKETS": "all", "SIM_MAKER_MIN_BID": "0", "SIM_MAKER_EXIT_CENTS": "0",
                                    "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off", "SIM_MAKER_SPREAD_CENTS": "10",
                                    "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0", "SIM_MAKER_SWEEP_SETTLE_SECONDS": "0", "SIM_MAKER_FLOOR_SHARES": "0",
                                    "SIM_MAKER_DEEPER": "off", "SIM_GROUP_USD": "0", "PREDICT_WS": "off", **env}), m.Store(":memory:"), FM(), None)


def market(name: str, at=NOW, fair=0.70, bids=(("0.55", "300"),), asks=(("0.58", "400"),)) -> "m.SimMarket":
    """A card of its own, at fair 70¢ over a 55/58 book: a maker at 55¢ has 15¢ of edge."""
    return m.SimMarket(f"slug-{name}", f"{name} 卡", "close", name, fair, book(bids, asks, at, f"slug-{name}", name), 0.03, "", ("涨", "跌"),
                       {"key": name, "target": "2026-10-05", "line": 24600.0, "close_ms": CLOSE})


def faults(bot, part: str = "") -> dict[str, dict]:
    return {row["key"]: row for row in bot.card_faults() if not part or row["part"] == part}


def counted(bot) -> dict[tuple[str, str], int]:
    return {(row["part"], row["key"]): row["n"] for row in bot.card_faults()}


def over_in(bot, seconds: float) -> bool:
    """Whether no card is said to fail any more when ``seconds`` have gone by without a failure (asked, not lived through)."""
    real, rows = time.monotonic, dict(bot.__dict__.get("card_fault_rows") or {})
    with mock.patch("time.monotonic", lambda: real() + seconds):
        none = not bot.card_faults()
    bot.__dict__["card_fault_rows"] = rows
    return none


# --- the guard -------------------------------------------------------------------------------------------------------------------
def guard() -> None:
    bot = paper()
    assert bot.card_faults() == [] and bot.card_faults_text([]) == ""
    ran = []
    for turn in range(3):
        for key in ("A", "B"):
            with bot.card_guard("概率", key, f"{key} 卡") as look:
                if key == "A":
                    raise TypeError("unsupported operand type(s) for -: 'NoneType' and 'float'")
                ran.append(key)
            assert bool(look.why) == (key == "A"), look.why
    assert ran == ["B"] * 3, "the round goes on past the card that raised"
    (row,) = bot.card_faults()
    assert (row["part"], row["key"], row["name"], row["n"]) == ("概率", "A", "A 卡", 3), row
    assert row["why"].startswith("TypeError：unsupported operand"), row
    with bot.card_guard("概率", "C") as look:  # an error without words: its type's name
        raise AssertionError
    assert look.why == "AssertionError" and set(faults(bot)) == {"A", "C"}
    # two parts of one card are told apart; a turn that passes adds nothing and takes nothing away
    with bot.card_guard("刷新", "A", "A 卡"):
        raise m.RemoteError("HTTP 503")
    with bot.card_guard("概率", "A", "A 卡") as look:
        pass
    assert look.why == "" and counted(bot) == {("概率", "A"): 3, ("概率", "C"): 1, ("刷新", "A"): 1}, bot.card_faults()
    # a cancellation (the job's time limit, the bot stopping) and an exit are never held back, nor noted
    for stop in (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        try:
            with bot.card_guard("概率", "D"):
                raise stop()
        except stop:
            pass
        else:
            raise AssertionError(f"{stop.__name__} was held back")
    assert "D" not in faults(bot)
    # how long, how often; the longest first; a card not looked at any more is no longer said to fail
    real = time.monotonic
    with mock.patch("time.monotonic", lambda: real() + 130):
        with bot.card_guard("刷新", "A", "A 卡"):
            raise m.RemoteError("HTTP 503")
        with bot.card_guard("决策", "E", "E 卡"):
            raise ValueError("x")
        rows = bot.card_faults()
        assert [(r["part"], r["key"]) for r in rows] == [("概率", "A"), ("概率", "C"), ("刷新", "A"), ("决策", "E")], rows
        text = bot.card_faults_text(rows, 3)
        assert text.startswith("A 卡（概率，3 次，最近一次 2 分钟前：TypeError：") and text.endswith("；另有 1 处"), text
        assert "；A 卡（刷新，2 分钟里 2 次：RemoteError：HTTP 503）；" in text, text
        assert "；E 卡（决策，1 次：ValueError：x）" in bot.card_faults_text(rows), bot.card_faults_text(rows)
    assert not over_in(bot, bot.CARD_FAULT_KEEP_S - 1), "five minutes without a failure, not less"
    with mock.patch("time.monotonic", lambda: real() + 130 + bot.CARD_FAULT_KEEP_S + 1):
        assert bot.card_faults() == [], bot.card_faults()
        with bot.card_guard("决策", "E", "E 卡"):
            raise ValueError("x")
        assert faults(bot)["E"]["n"] == 1, "a new failure after a long silence starts its count anew"
    # ...also when nobody asked for the list in between (/diag, the watchdog): the row found is an old one
    quiet = paper()
    with quiet.card_guard("决策", "E", "E 卡"):
        raise ValueError("x")
    with mock.patch("time.monotonic", lambda: real() + bot.CARD_FAULT_KEEP_S + 1):
        with quiet.card_guard("决策", "E", "E 卡"):
            raise ValueError("x")
        (row,) = quiet.card_faults()
        assert row["n"] == 1 and row["last"] - row["since"] < 1, row
    # the names a card goes by: the daily ones, the contracts, and each market's own (a first-touch one by its two lines)
    names = bot.card_names()
    assert names["HSI"] == "恒生指数" and names["UNITREEUSDT"] == m.NAMES["UNITREEUSDT"], names
    assert names["BTC-2027"] == "BTC 先触 70k/90k" and names["SOL"] == "SOL 先触 60/140", {k: v for k, v in names.items() if "先触" in v}
    assert not [key for key, name in names.items() if not name or key != str(key)], names
    print("GUARD_OK")


# --- the odds and the markets ---------------------------------------------------------------------------------------------------
def odds_apart() -> None:
    """The seven daily cards: one that raises says so in its own place."""
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "WEB_PORT": "8080"}), m.Store(":memory:"), FM(), None)
    bot.hsi_odds = lambda now_ms: "等待行情（测试）"
    bot.sse_odds = lambda now_ms: "等待行情（测试）"

    def broken(now_ms):
        raise TypeError("float() argument must be a string or a real number, not 'NoneType'")
    healthy = dict(bot.odds_items(NOW))
    assert "KOSPI" in healthy and not bot.card_faults(), (healthy, bot.card_faults())
    bot.kospi_odds = broken
    items = dict(bot.odds_items(NOW))
    assert list(items) == list(healthy), "every card in its place, in its order"
    assert items["恒生指数"] == items["上证指数"] == "等待行情（测试）"
    assert items["KOSPI"].startswith("计算出错（TypeError：float() argument"), items["KOSPI"]
    assert {k: v for k, v in items.items() if k != "KOSPI"} == {k: v for k, v in healthy.items() if k != "KOSPI"}
    assert list(faults(bot, "概率")) == ["KOSPI"] and faults(bot)["KOSPI"]["name"] == "KOSPI"
    assert dict(bot.odds_items(NOW, "HSI")) == {"恒生指数": "等待行情（测试）"} and dict(bot.odds_items(NOW, "KOSPI")) == {"KOSPI": items["KOSPI"]}
    bot.kospi_odds = lambda now_ms: "等待行情（测试）"
    before = counted(bot)
    assert dict(bot.odds_items(NOW))["KOSPI"] == "等待行情（测试）" and counted(bot) == before, "in order again: its failures count no further"
    assert over_in(bot, bot.CARD_FAULT_KEEP_S + 1), "...and the note goes with time"
    print("ODDS_APART_OK")


class Card:
    """An up/down card as sim_markets_round reads one: its odds given, or raised."""
    def __init__(self, key: str, fair: float | Exception, slug: str = ""):
        self.spec = types.SimpleNamespace(key=key, name=f"{key} 卡", slug=slug or f"slug-{key}")
        self.fair, self.asked = fair, 0

    def odds(self, now_ms):
        self.asked += 1
        if isinstance(self.fair, Exception):
            raise self.fair
        return m.UpDownOdds(self.fair, 0.0, 1 - self.fair, 0.0, m.D("100"), m.D("101"), 0.001)

    def model_swing(self, odds): return 0.0
    def price_problem(self, now_ms): return ""


def board(bot, **cards) -> dict[str, Card]:
    """``bot`` with these up/down cards alone, each with a book."""
    bot.odds_items = lambda now_ms, only=None: []
    bot.touches, bot.flips, bot.ranges, bot.caps = {}, {}, {}, {}
    bot.updowns = {key: Card(key, fair) for key, fair in cards.items()}
    bot.updown_book = lambda spec: (book([("0.55", "300")], [("0.58", "400")], bot.market.now, spec.slug, spec.key), "")
    bot.updown_hold = lambda mkt, odds, now_ms: ("", "")
    bot.updown_settle = lambda spec: {"slug": spec.slug, "end": CLOSE}
    bot.updown_line_problem = lambda mkt, odds: ""
    return bot.updowns


def markets_apart() -> None:
    bot = paper()
    cards = board(bot, A=0.70, B=0.60, C=0.65)
    rounds = []
    whole = bot.sim_markets_round
    bot.sim_markets_round = lambda now_ms, only=None: rounds.append(only) or whole(now_ms, only)
    assert [mk.key for mk in bot.sim_markets(NOW)] == ["A", "B", "C"] and rounds == [None], "in order: one pass, as before"
    assert [c.asked for c in cards.values()] == [1, 1, 1] and not bot.card_faults()
    cards["B"].fair = ZeroDivisionError("float division by zero")
    rounds.clear()
    out = bot.sim_markets(NOW)
    assert [(mk.key, mk.fair_up) for mk in out] == [("A", 0.70), ("C", 0.65)], out
    assert rounds[0] is None and {"A", "B", "C"} < set(rounds), rounds
    assert list(faults(bot, "定价")) == ["B"] and faults(bot)["B"]["name"] == "B 卡" and "ZeroDivisionError" in faults(bot)["B"]["why"]
    # the express lane's one key: the healthy card priced as ever, the broken one's look is empty and noted, and neither touches the other's note
    assert [mk.key for mk in bot.sim_markets_for("A", NOW)] == ["A"] and list(faults(bot, "定价")) == ["B"]
    assert bot.sim_markets_for("B", NOW) == [] and faults(bot)["B"]["n"] == 2
    cards["B"].fair = 0.60
    assert [mk.key for mk in bot.sim_markets_for("B", NOW)] == ["B"] and faults(bot)["B"]["n"] == 2
    cards["B"].fair = KeyError("x")
    bot.sim_markets(NOW)
    assert faults(bot)["B"]["n"] == 3 and "KeyError" in faults(bot)["B"]["why"], "the latest error's words"
    cards["B"].fair = 0.60
    assert len(bot.sim_markets(NOW)) == 3 and counted(bot) == {("定价", "B"): 3}, "in order again: priced, its failures count no further"
    print("MARKETS_APART_OK")


# --- the step's decisions and records -------------------------------------------------------------------------------------------
async def decide(bot, at: int) -> list:
    bot.market.now, bot.sim_ran = at, -1e9
    return await bot.sim_decide(at)


async def decisions_apart() -> None:
    bot = paper()
    bot.sim_markets = lambda now_ms, only=None: [market(name, now_ms) for name in ("A", "B", "C") if only in (None, name)]
    quote = bot.sim_quote

    def raising(mk, trades, now_ms, changed, **kw):
        if mk.key == "A":
            raise TypeError("'<' not supported between instances of 'NoneType' and 'float'")
        return quote(mk, trades, now_ms, changed, **kw)
    bot.sim_quote = raising
    await decide(bot, NOW)
    assert sorted(bot.sim_trades()) == ["slug-B|up|挂", "slug-C|up|挂"], (sorted(bot.sim_trades()), "the first card raised: the two after it are decided all the same")
    assert list(faults(bot, "决策")) == ["A#"] and faults(bot)["A#"]["name"] == "A 卡", bot.card_faults()
    said = [line for line in bot.diag_state(NOW) if line.startswith("⚠️ 近 5 分钟出错、被单独跳过的（别的卡照常）：")]
    assert len(said) == 1 and "A 卡（决策，1 次：TypeError：" in said[0], (said, "/diag names it")
    # the express lane on the broken card: nothing raised out of it, nothing opened; on a healthy one it decides
    bot.sim_quote = raising
    assert await bot.sim_express_look("A", NOW) == [] and faults(bot)["A#"]["n"] == 2
    bot.sim_quote = quote
    await decide(bot, NOW + 5_000)
    assert "slug-A|up|挂" in bot.sim_trades() and faults(bot, "决策")["A#"]["n"] == 2, "in order again: decided, no further failure"
    # the index's own check raising is no reason not to trade
    other = paper()
    other.sim_markets = lambda now_ms, only=None: [market("A", now_ms)]
    other.sim_index_check = mock.Mock(side_effect=RuntimeError("index"))
    other.sim_ran = -1e9
    await other.sim_step(NOW)
    other.sim_index_check.assert_called()
    assert list(other.sim_trades()) == ["slug-A|up|挂"] and list(faults(other)) == ["sim_index"]
    print("DECISIONS_APART_OK")


async def runs_broken() -> None:
    """1.155.46 (the tenth outside review, P2-001): SIM_TAKER_HOLD_SECONDS buys a side found buyable at every look for that long. Card A
    raises at the look five seconds in, card B is looked at as ever: B is bought at ten seconds, A only ten seconds after it was
    first judged again — by the step or by the express lane, whether its decision raised or its price could not be worked out."""
    slot = lambda name: f"slug-{name}|up|吃"
    bought = lambda bot: sorted(t["key"] for t in bot.sim_trades().values() if not t.get("maker"))
    since = lambda bot: {tid.partition("|")[0][5:]: (at - NOW) // 1000 for tid, at in bot.sim_taker_seen.items()}

    def fresh(fair=0.70):
        bot = paper(SIM_WAYS="taker", SIM_TAKER_HOLD_SECONDS="10", SIM_TAKER_MAX_SHARES="0", SIM_TAKER_SWEEP_SHARES="0")
        bot.card_names = lambda: {name: f"{name} 卡" for name in ("A", "B")}
        bot.sim_markets_round = lambda now_ms, only=None: [market(name, now_ms, fair) for name in ("A", "B") if only in (None, name)]
        return bot

    async def look(bot, second, how="step"):
        bot.market.now = NOW + second * 1000
        if how == "step":
            await decide(bot, bot.market.now)
        else:
            for name in ("A", "B"):
                await bot.sim_express_look(name, bot.market.now)

    def broken(bot, part):
        """A's look raises in ``part``; what undoes it."""
        kept = bot.__dict__.get(part)
        real = getattr(bot, part)

        def raising(*a, **kw):
            of = (a[1] if len(a) > 1 else kw.get("only")) if part == "sim_markets_round" else a[0].key
            if of == "A" or of is None:  # (every card priced in one go: A's error is the round's)
                raise ZeroDivisionError("float division by zero")
            return real(*a, **kw)
        setattr(bot, part, raising)
        return lambda: bot.__dict__.pop(part) if kept is None else setattr(bot, part, kept)

    whole = fresh()  # nothing raising: both at ten seconds
    for second in (0, 5, 10):
        await look(whole, second)
    assert bought(whole) == ["A", "B"], bought(whole)
    for how, part, fair, side in [(how, part, fair, side) for how in ("step", "express") for part in ("sim_take", "sim_markets_round")
                                  for fair, side in ((0.70, "up"), (0.25, "down"))]:  # (at 25¢ the other side is the cheap one)
        bot = fresh(fair)
        await look(bot, 0)
        assert since(bot) == {"A": 0, "B": 0} and bought(bot) == [], (how, part, since(bot))
        assert set(bot.sim_taker_seen) == {f"slug-{name}|{side}|吃" for name in ("A", "B")}, (side, bot.sim_taker_seen)
        mend = broken(bot, part)
        await look(bot, 5, how)
        assert since(bot) == {"B": 0}, (how, part, since(bot), "A was not judged: its run is over, B's goes on")
        assert [(r["part"], r["n"]) for r in bot.card_faults()] == [("决策" if part == "sim_take" else "定价", 1)], bot.card_faults()
        mend()
        await look(bot, 10)
        assert bought(bot) == ["B"] and since(bot)["A"] == 10, (how, part, bought(bot), since(bot), "ten seconds in a row: not for A")
        await look(bot, 19)
        assert bought(bot) == ["B"], (how, part)
        await look(bot, 20)
        assert bought(bot) == ["A", "B"], (how, part, bought(bot))
    # the makers' half of a look raising cuts it short before the taker's: not judged either
    for how in ("step", "express"):
        bot = paper(SIM_WAYS="both", SIM_TAKER_HOLD_SECONDS="10", SIM_TAKER_MAX_SHARES="0", SIM_TAKER_SWEEP_SHARES="0", SIM_MAKER_MIN_BID="1000")
        bot.sim_markets = lambda now_ms, only=None: [market(name, now_ms) for name in ("A", "B") if only in (None, name)]
        await look(bot, 0)
        mend = broken(bot, "sim_quote")
        await look(bot, 5, how)
        mend()
        await look(bot, 10)
        assert bought(bot) == ["B"], (how, bought(bot))
    # a card with nothing to price (its odds paused, no error) is not said to have failed, an error of a minute ago is no error of now
    bot = fresh()
    mend = broken(bot, "sim_markets_round")
    began = time.monotonic()
    bot.sim_markets(NOW, "A")
    assert bot.card_failed("定价", "A", began) and not bot.card_failed("定价", "B", began) and not bot.card_failed("决策", "A", began)
    mend()
    assert not bot.card_failed("定价", "A", time.monotonic() + 0.001)
    await look(bot, 0)
    bot.sim_markets_round = lambda now_ms, only=None: []
    await look(bot, 5, "express")
    assert since(bot) == {"A": 0, "B": 0}, "the express lane handed nothing without an error: as before"
    assert bot.sim_taker_cards == {"slug-A": "A", "slug-B": "B"}
    await look(bot, 6)
    assert since(bot) == {} and bot.sim_taker_cards == {}, "the step: markets gone are forgotten, their cards with them"
    assert slot("A") not in bot.sim_trades()
    print("RUNS_BROKEN_OK")


async def daily_runs_broken() -> None:
    """...the same for a daily card (恒生指数), whose odds are worked out beside the others' (odds_items) and noted as 概率: left out of a
    look that prices the other cards on it, its run is over — and theirs goes on."""
    bought = lambda bot: sorted(t["key"] for t in bot.sim_trades().values() if not t.get("maker"))
    since = lambda bot: {tid.partition("|")[0]: (at - NOW) // 1000 for tid, at in bot.sim_taker_seen.items()}
    day = dt.date(2026, 10, 5)
    good = m.close_odds("恒生指数", m.D("24600"), m.D("24720"), 0.01, 0.5, day, m.D("0.01"), "昨收", "恒指现货（盘中直接用现货）", "σ")

    def fresh():
        bot = paper(HSI_FUTURES="on", SIM_WAYS="taker", SIM_TAKER_HOLD_SECONDS="10", SIM_TAKER_MAX_SHARES="0", SIM_TAKER_SWEEP_SHARES="0")
        priced = type(bot).odds_items.__get__(bot)
        board(bot, A=0.70)
        bot.odds_items = priced  # (board's cards beside the real daily ones)
        bot.hsi_odds, bot.sse_odds, bot.kospi_odds = (lambda now_ms: good), (lambda now_ms: None), (lambda now_ms: None)
        return bot, m.predict_slug(bot.config.predict_slugs["HSI"], day)

    async def look(bot, slug, second, key=""):
        bot.market.now = NOW + second * 1000
        bot.predict.books["HSI"] = book([("0.55", "300")], [("0.58", "400")], bot.market.now, slug, "HSI")
        await (bot.sim_express_look(key, bot.market.now) if key else decide(bot, bot.market.now))

    def raising(now_ms):
        raise TypeError("float() argument must be a string or a real number, not 'NoneType'")
    for how in ("step", "express"):
        bot, slug = fresh()
        await look(bot, slug, 0)
        assert since(bot) == {"slug-A": 0, slug: 0} and bot.sim_taker_cards == {"slug-A": "A", slug: "HSI"}, (since(bot), bot.sim_taker_cards)
        bot.hsi_odds = raising
        await look(bot, slug, 5, "HSI" if how == "express" else "")
        if how == "express":
            assert since(bot) == {"slug-A": 0}, (how, since(bot), "not judged at five seconds: its run is over")
            await look(bot, slug, 5, "A")
        assert since(bot) == {"slug-A": 0} and list(faults(bot, "概率")) == ["HSI"], (how, since(bot), bot.card_faults())
        bot.hsi_odds = lambda now_ms: good
        await look(bot, slug, 10)
        assert bought(bot) == ["A"] and since(bot)[slug] == 10, (how, bought(bot), since(bot))
        await look(bot, slug, 20)
        assert bought(bot) == ["A", "HSI"], (how, bought(bot))
    # a card of two markets, one of them handed over priced: the run of that one goes on, the other's is over
    bot = paper()
    bot.sim_taker_cards = {"one": "A", "two": "A", "else": "B"}
    bot.sim_taker_seen = {f"{slug}|{side}|吃": NOW for slug in bot.sim_taker_cards for side in ("up", "down")}
    bot.sim_taker_unpriced("A", {"one"})
    assert bot.sim_taker_cards == {"one": "A", "else": "B"} and {tid.partition("|")[0] for tid in bot.sim_taker_seen} == {"one", "else"}, bot.sim_taker_seen
    for how in ("step", "express"):  # ...and as a look goes: the one priced at five seconds is bought at ten, the other ten seconds from there
        bot = paper(SIM_WAYS="taker", SIM_TAKER_HOLD_SECONDS="10", SIM_TAKER_MAX_SHARES="0", SIM_TAKER_SWEEP_SHARES="0")

        def two(now_ms, only=None):
            one = market("A", now_ms)
            with bot.card_guard("概率", "A", "A 卡") as looked:
                if now_ms == NOW + 5_000:
                    raise TypeError("float() argument must be a string or a real number, not 'NoneType'")
            return [one] if looked.why else [one, dataclasses.replace(market("A", now_ms), market="slug-A2")]
        bot.sim_markets_round = two
        at = {}
        for second in (0, 5, 10, 15, 20):
            bot.market.now = NOW + second * 1000
            await (bot.sim_express_look("A", bot.market.now) if how == "express" else decide(bot, bot.market.now))
            for t in bot.sim_trades().values():
                at.setdefault(t["market"], second)
        assert at == {"slug-A": 10, "slug-A2": 20}, (how, at)
    print("DAILY_RUNS_BROKEN_OK")


async def record_beside_its_market() -> None:
    """A resting record that raises whenever it is looked at (a damaged row), its market looked at by the express lane between the
    steps: passed over there as in the step — the market is judged, its taker bought after ten seconds in a row like the other's."""
    async def bought_at(damaged: bool) -> tuple[dict[str, int], "m.Bot"]:
        bot = paper(SIM_WAYS="both", SIM_TAKER_HOLD_SECONDS="10", SIM_TAKER_MAX_SHARES="0", SIM_TAKER_SWEEP_SHARES="0")
        bot.card_names = lambda: {name: f"{name} 卡" for name in ("A", "B")}
        bot.sim_markets_round = lambda now_ms, only=None: [market(name, now_ms) for name in ("A", "B") if only in (None, name)]
        await decide(bot, NOW)
        assert {t["key"]: t["status"] for t in bot.sim_trades().values()} == {"A": "resting", "B": "resting"}
        if damaged:
            bot.sim_trades()["slug-A|up|挂"]["version"] = "damaged"
        at: dict[str, int] = {}
        for second in range(1, 31):
            bot.market.now = NOW + second * 1000
            if second % 5 == 0:
                await decide(bot, bot.market.now)
            elif second % 3 == 0:
                for name in ("A", "B"):
                    await bot.sim_express_look(name, bot.market.now)
            for t in bot.sim_trades().values():
                if not t.get("maker"):
                    at.setdefault(t["key"], second)
        return at, bot
    whole, bot = await bought_at(False)
    assert whole == {"A": 10, "B": 10} and not bot.card_faults(), (whole, bot.card_faults())
    broken, bot = await bought_at(True)
    assert broken == whole, (broken, "the record's error is the record's alone, in the express lane as in the step")
    assert {(r["part"], r["key"]) for r in bot.card_faults()} == {("记录", "slug-A|up|挂")}, bot.card_faults()
    print("RECORD_BESIDE_ITS_MARKET_OK")


async def records_apart() -> None:
    """Three resting orders; the sellers come down through two of them, and one record raises after its fill was booked."""
    bot = paper()
    seen = {}  # the book each card shows (none: 55/58)
    bot.sim_markets = lambda now_ms, only=None: [market(name, now_ms, **seen) for name in ("A", "B", "C") if only in (None, name)]
    await decide(bot, NOW)
    assert all(t["status"] == "resting" for t in bot.sim_trades().values()) and len(bot.sim_trades()) == 3
    seen.update(bids=(("0.50", "300"),), asks=(("0.54", "400"),))  # sellers through every 55¢ order
    markout = bot.sim_markout

    def raising(trade, mk, now_ms):
        if trade["key"] == "A":
            raise TypeError("markout")
        return markout(trade, mk, now_ms)
    bot.sim_markout = raising
    await decide(bot, NOW + 5_000)
    trades = bot.sim_trades()
    assert {t["key"]: (t["status"], t["shares"]) for t in trades.values()} == {k: ("filled", 100.0) for k in "ABC"}, trades
    assert list(faults(bot, "记录")) == ["slug-A|up|挂"] and faults(bot)["slug-A|up|挂"]["name"] == "A 卡", bot.card_faults()
    kept = m.Bot(bot.config, bot.store, FM(NOW + 5_000), None).sim_trades()  # what the database holds: a restart's view
    assert kept["slug-A|up|挂"]["status"] == "filled" and kept["slug-A|up|挂"]["shares"] == 100.0, "the fill booked before the error is saved"
    # the results in: the broken record keeps its error to itself, the two others settle
    bot.sim_markout = markout

    def result(trade, now_ms):
        if trade["key"] == "A":
            raise KeyError("close")
        return (1.0, "收盘 涨（测试）", {})
    bot.sim_result = result
    bot.sim_markets = lambda now_ms, only=None: []
    at = CLOSE + 5 * MIN
    await decide(bot, at)
    assert {t["key"]: t["status"] for t in bot.sim_trades().values()} == {"A": "filled", "B": "settled", "C": "settled"}, bot.sim_trades()
    bot.sim_result, before = (lambda trade, now_ms: (1.0, "收盘 涨（测试）", {})), counted(bot)
    await decide(bot, at + 5_000)
    assert {t["status"] for t in bot.sim_trades().values()} == {"settled"} and counted(bot) == before, "in order again: it settles"
    # a record that cannot even be read at all (a damaged row: no market) neither ends the round
    odd = paper()
    odd.sim_markets = lambda now_ms, only=None: [market("B", now_ms)]
    await decide(odd, NOW)
    odd.sim_trades()["slug-B|up|挂"].pop("market")
    odd.sim_markets = lambda now_ms, only=None: [market("C", now_ms)]
    await decide(odd, NOW + 5_000)
    assert "slug-C|up|挂" in odd.sim_trades(), "the other card's order is opened"
    print("RECORDS_APART_OK")


async def requotes_apart() -> None:
    """Two orders withdrawn in one look (the fair price fell under their exit line) and their slots quoted again at the new 买1:
    the first card raises as its slot is quoted again, then as its withdrawn record is moved out of the slot. The other card's
    fresh order goes out in the same look either way."""
    async def followed(**broken):
        bot = paper(SIM_MAKER_EXIT_CENTS="8")
        seen = {}
        bot.sim_markets = lambda now_ms, only=None: [market(name, now_ms, **seen) for name in ("A", "B") if only in (None, name)]
        await decide(bot, NOW)
        assert {t["price"] for t in bot.sim_trades().values()} == {0.55} and len(bot.sim_trades()) == 2
        seen.update(fair=0.62, bids=(("0.50", "300"),))  # 7¢ of edge left at 55¢, 12¢ at the 买1: both orders are withdrawn and placed there
        for name, raising in broken.items():
            setattr(bot, name, raising(getattr(bot, name)))
        await decide(bot, NOW + 5_000)
        kept = m.Bot(bot.config, bot.store, FM(NOW + 5_000), None).sim_trades()  # as a restart reads them
        assert {tid: t["status"] for tid, t in kept.items()} == {tid: t["status"] for tid, t in bot.sim_trades().items()}
        return bot, bot.sim_trades()

    def requote(quote):
        calls = []

        def raising(mk, trades, now_ms, changed, **kw):
            calls.append(mk.key)
            if mk.key == "A" and calls.count("A") == 2:  # the step's own look first (the slot taken: nothing), then the slot just freed
                raise TypeError("quote")
            return quote(mk, trades, now_ms, changed, **kw)
        return raising
    bot, trades = await followed(sim_quote=requote)
    assert (trades["slug-B|up|挂"]["status"], trades["slug-B|up|挂"]["price"]) == ("resting", 0.5), "the other card's slot is quoted again"
    assert "slug-A|up|挂" not in trades and trades["slug-A|up|挂#1"]["status"] == "cancelled", trades
    assert list(faults(bot, "补挂")) == ["A#"] and faults(bot)["A#"]["name"] == "A 卡", bot.card_faults()

    def rekey(move):
        def raising(tid, trade):
            if tid.startswith("slug-A"):
                raise RuntimeError("move")
            return move(tid, trade)
        return raising
    bot, trades = await followed(sim_rekey=rekey)
    assert (trades["slug-B|up|挂"]["status"], trades["slug-B|up|挂"]["price"]) == ("resting", 0.5) and trades["slug-B|up|挂#1"]["status"] == "cancelled", trades
    assert "slug-A|up|挂" in trades and trades["slug-A|up|挂"]["status"] == "cancelled", "the record that could not be moved is kept, withdrawn, in its slot"
    assert "slug-A|up|挂" in faults(bot, "记录") and faults(bot, "记录")["slug-A|up|挂"]["name"] == "A 卡", bot.card_faults()
    print("REQUOTES_APART_OK")


def closes_apart() -> None:
    """The day's closes noted by contract: one that cannot be read keeps none of the others from being kept."""
    bot = paper(SYMBOLS="UNITREEUSDT,CXMTUSDT")
    first, second = bot.config.tickers
    close_ms = int(m.dt.datetime(2026, 10, 5, 15, 0, tzinfo=m.BEIJING).timestamp() * 1000)
    good = m.Baseline(m.D("75.5"), "k", "label", 0, close_ms, "", "测试")
    bot.stocks.closes = {first: dataclasses.replace(good, close_ms="?"), second: good}
    bot.sim_note_closes()
    assert bot.store.get(f"outcome:{second}:2026-10-05") == 75.5, "the contract after the one that raised is kept"
    assert list(faults(bot, "收盘价记录")) == [first] and faults(bot)[first]["name"] == m.NAMES.get(first, first), bot.card_faults()
    print("CLOSES_APART_OK")


# --- the refreshes --------------------------------------------------------------------------------------------------------------
async def refreshes_apart() -> None:
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "WEB_PORT": "8080"}), m.Store(":memory:"), FM(), None)
    ran: list[str] = []

    def card(key, error=None, **spec):
        async def refresh(now_ms):
            ran.append(key)
            if error:
                raise error
        return types.SimpleNamespace(spec=types.SimpleNamespace(key=key, name=f"{key} 卡", slug=key, from_creation=False, fixed_start=True,
                                                                created_ms=0, symbol="BTCUSDT", start_ms=0, **spec),
                                     refresh=refresh, learn=lambda rows, meta: None, error="", start_ms=0, times={}, calib=(1.0, 0),
                                     effective=lambda now_ms: (None, ""), close_of=lambda which: None)
    boom = TypeError("boom")
    for name, job in (("ranges", bot.refresh_ranges), ("caps", bot.refresh_caps), ("flips", bot.refresh_flip), ("touches", bot.refresh_touch),
                      ("updowns", bot.refresh_updown)):
        ran.clear()
        bot.updown_rolling = {}
        setattr(bot, name, {"A": card("A", boom), "B": card("B")})
        out = await job(NOW)
        assert ran == ["A", "B"], (name, ran, "the card after the one that raised is refreshed")
        assert out.status == "partial" and out.error == "A：TypeError：boom", (name, out)
        assert list(faults(bot, "刷新")) == ["A"] and faults(bot)["A"]["name"] == "A 卡", (name, bot.card_faults())
        setattr(bot, name, {"A": card("A"), "B": card("B")})
        assert (await job(NOW)).status == "ok" and counted(bot) == {("刷新", "A"): 1}, name
        # every card broken: the job says failed (so /diag and /status show it), as when their own errors say so
        setattr(bot, name, {"A": card("A", boom), "B": card("B", boom)})
        assert (await job(NOW)).status == "failed", name
        # the job's time limit reaches a card in the middle of its refresh: it ends the round
        setattr(bot, name, {"A": card("A", asyncio.CancelledError()), "B": card("B")})
        try:
            await job(NOW)
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError(f"{name}: a cancellation was held back")
        bot.__dict__.pop("card_fault_rows", None)
    # the 15-minute and daily cards: a card that raises keeps neither the express lane from the others' moves nor the cards from their next window
    woke, rolled = [], []
    bot.priced = lambda keys: woke.append(list(keys))
    bot.updown_roll = lambda now_ms: rolled.append(now_ms)
    moved = {"at": 0}

    class Index(m.IndexUpDownMarket):
        def __init__(self): self.spec, self.error, self.lead_code = types.SimpleNamespace(key="B", name="B 卡", slug="b"), "", ""
        async def refresh(self, now_ms): moved["at"] += 1
        def effective(self, now_ms): return (moved["at"], "")
    bot.updown_strike = mock.AsyncMock()
    bot.updowns = {"A": card("A", boom), "B": Index()}
    out = await bot.refresh_updown(NOW)
    assert woke == [["B"]] and rolled == [NOW] and out.error == "A：TypeError：boom", (woke, rolled, out)
    del bot.updown_roll
    # ... and a card whose own next window raises holds no other's roll
    seen = []

    class Rolling:
        def __init__(self, key): self.key = key
        def current(self, now_ms, holidays):
            seen.append(self.key)
            if self.key == "A":
                raise ValueError("no window")
            return types.SimpleNamespace(end_ms=0)
    bot.updown_holidays = lambda daily: frozenset()
    bot.updowns = {"A": types.SimpleNamespace(spec=types.SimpleNamespace(end_ms=0, name="A 卡")), "B": types.SimpleNamespace(spec=types.SimpleNamespace(end_ms=0, name="B 卡"))}
    bot.updown_rolling = {"A": Rolling("A"), "B": Rolling("B")}
    bot.updown_roll(NOW)
    assert seen == ["A", "B"] and list(faults(bot, "换场")) == ["A"], (seen, bot.card_faults())
    # the index price handed to the first-touch cards of one stock: one refusing it keeps it from none of the others
    told = []

    class Touch(m.StockTouchMarket):
        def __init__(self, key):
            self.spec = types.SimpleNamespace(key=key, name=f"{key} 卡", slug=key, symbol="NVDA", fixed_start=True, created_ms=0)
            self.error, self.start_ms, self.times = "", 0, {}
        def note_index(self, price, at_ms, now_ms):
            told.append((self.spec.key, price))
            if self.spec.key == "A":
                raise TypeError("index")
        async def refresh(self, now_ms): pass
    bot.index_markets = {"NVDAUSDT": [types.SimpleNamespace(price=m.D("180"), index_ms=1), types.SimpleNamespace(price=m.D("181"), index_ms=2)]}
    bot.touches = {"A": Touch("A"), "B": Touch("B")}
    assert (await bot.refresh_touch(NOW)).status == "ok", "the cards' own refresh ran"
    assert told == [("A", m.D("181")), ("B", m.D("181"))] and list(faults(bot, "指数价")) == ["A"], (told, bot.card_faults())
    print("REFRESHES_APART_OK")


# --- the real trader ------------------------------------------------------------------------------------------------------------
def card(at, fair=0.70):
    """The 恒生 card a maker at fair 70¢ bids under the 58¢ ask (as test_trading's)."""
    return hsi(fair, [("0.55", "300")], [("0.58", "400")], at)


async def real(**env):
    bot = make_bot(SIM_WAYS="maker", **env)
    bot.live_market_filter = False
    await bot.live_prepare()
    world["markets"] = [card(NOW)]
    await bot.live_prefetch(NOW)
    return bot


async def orders_read_back() -> None:
    """A step that raises reads the orders already out back all the same, and still ends as failed."""
    bot = await real()
    await step(bot, NOW, card(NOW))
    oid = bot.sim_trades()[MAKER]["live"]["order_id"]
    api = bot.live.api
    assert oid and [c[0] for c in api.calls].count("create") == 1, api.calls
    api.fill(oid, 100, done=True)
    whole = L.core.Bot.sim_step

    async def broken(self, now_ms):
        raise TypeError("a card's field is None")
    at = NOW + 10_000
    with mock.patch.object(L.core.Bot, "sim_step", broken):
        try:
            await step(bot, at, card(at))
        except TypeError as error:
            assert "a card's field is None" in str(error)
        else:
            raise AssertionError("the step ended as if nothing had happened: /diag would show it in order")
        t = bot.sim_trades()[MAKER]
        assert t["status"] == "filled" and float(t["shares"]) == 100 and t["live"]["state"] == "done", (t["status"], t["shares"], t["live"]["state"], "the fill is booked")
        assert bot.live_synced_at >= at and bot.live_send_hold(at) == "", (bot.live_synced_at - NOW, bot.live_send_hold(at))
        assert "原策略这一步出错：a card's field is None" in bot.live_errors[-1] and "照常核对" in bot.live_errors[-1], list(bot.live_errors)

    async def cut(self, now_ms):
        raise asyncio.CancelledError
    synced, at = bot.live_synced_at, at + 2 * bot.LIVE_IDLE_LIST_MS  # (its list is due: a sync would read it)
    with mock.patch.object(L.core.Bot, "sim_step", cut):
        try:
            await step(bot, at, card(at))
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("the step's cancellation was held back")
        assert bot.live_synced_at == synced, "a step cut short does not go on to its reads"
    assert L.core.Bot.sim_step is whole
    at += 10_000
    await step(bot, at, card(at))
    assert bot.live_synced_at >= at
    # a card that raises inside the decisions, end to end: the others' orders go out and are read back, the step is in order
    other = await real()
    quote = other.sim_quote

    def raising(mk, trades, now_ms, changed, **kw):
        if mk.key == "bad":
            raise TypeError("None")
        return quote(mk, trades, now_ms, changed, **kw)
    other.sim_quote = raising
    bad = dataclasses.replace(market("bad"), market="slug-bad")
    world["markets"] = [bad, card(NOW)]
    assert await step(other, NOW, bad, card(NOW)) is not False
    assert other.sim_trades()[MAKER]["live"]["state"] == "open" and other.live_synced_at == NOW, other.sim_trades()
    assert list(faults(other, "决策")) == ["bad#"], other.card_faults()
    # the details read ahead: the card that raises there keeps no other's from being read
    third = make_bot(SIM_WAYS="maker")
    third.live_market_filter = False
    await third.live_prepare()
    third.live.api.markets["101"] = T["market_json"]("101")
    world["markets"] = [bad, card(NOW)]
    reason = third.sim_maker_reason

    def why(mk, trades, now_ms, *a, **kw):
        if mk.key == "bad":
            raise TypeError("None")
        return reason(mk, trades, now_ms, *a, **kw)
    third.sim_maker_reason = why
    await third.live_prefetch(NOW)
    assert "101" in third.live.markets and list(faults(third, "预读市场")) == ["bad#"], (third.live.markets, third.card_faults())
    print("ORDERS_READ_BACK_OK")


async def stale_account_holds() -> None:
    """150 seconds without a sync that got through: no new order, also when no read failed (none was made)."""
    bot = await real()
    await step(bot, NOW, card(NOW))
    limit = bot.LIVE_SYNC_STALE_MS
    assert limit == 150_000 and bot.live_synced_at == NOW and not bot.live_sync_failed_ms
    assert bot.live_send_hold(NOW + limit) == "", bot.live_send_hold(NOW + limit)
    assert bot.live_send_hold(NOW + limit + 1_000) == "账户订单已 151 秒没有同步成功，暂不开新仓", bot.live_send_hold(NOW + limit + 1_000)
    # the express lane's own gate is the same one: nothing new is decided or sent on an account an hour old
    at = NOW + 60 * MIN
    bot.market.now = at
    late = hsi(0.20, [("0.55", "300")], [("0.58", "400")], at)  # the card favours 跌 now: a fresh order would go out
    world["markets"] = [late]
    sent = [c[0] for c in bot.live.api.calls].count("create")
    await bot.sim_express("HSI")
    assert [c[0] for c in bot.live.api.calls].count("create") == sent, "the express lane sent a new order on an account nobody had looked at for an hour"
    assert "3600 秒没有同步成功" in bot.live_send_hold(at), bot.live_send_hold(at)
    # a failed read is named as before; one sync that gets through opens the gate again
    bot.live_sync_failed_ms = at
    assert bot.live_send_hold(at) == "账户订单已 3600 秒没有同步成功（最近一次读取失败），暂不开新仓", bot.live_send_hold(at)
    await step(bot, at + 1_000, dataclasses.replace(late, book=dataclasses.replace(late.book, fetched_ms=at + 1_000)))
    assert bot.live_send_hold(at + 1_000) == "", bot.live_send_hold(at + 1_000)
    # the longest step a setting allows, nothing in flight: its account is read often enough never to be held by its age
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SIM_SECONDS": "60"}).sim_seconds == 60
    try:
        m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SIM_SECONDS": "61"})
    except ValueError:
        pass
    else:
        raise AssertionError("SIM_SECONDS over 60 is taken: the gate's 150 seconds want looking at again")
    idle = await real(SIM_SECONDS="60")
    world["markets"] = []
    worst = 0
    for k in range(1, 12):
        at = NOW + k * 60_000
        worst = max(worst, at - idle.live_synced_at)
        assert idle.live_send_hold(at) == "", (k, idle.live_send_hold(at))
        await step(idle, at)
    assert worst <= 120_000, worst
    print("STALE_ACCOUNT_HOLDS_OK")


async def run() -> None:
    guard()
    odds_apart()
    markets_apart()
    await decisions_apart()
    await runs_broken()
    await daily_runs_broken()
    await record_beside_its_market()
    await records_apart()
    await requotes_apart()
    closes_apart()
    await refreshes_apart()
    await orders_read_back()
    await stale_account_holds()
    print("CARD_FAULTS_OK")


asyncio.run(run())
