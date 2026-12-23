"""1.155.42 (the owner's pick, 12-23: "逆势不买可只管盘中吃单"): SIM_AGAINST_MOVE_TAKER_SESSION — the against-the-move rule
(SIM_AGAINST_MOVE_SIGMAS, 1.120.0) for the in-session taker alone. The owner's real fills to 12-23: the in-session taker's buys
against the day's move since 11-09 won 15 of 214 (−$1,232) while the buys against it after hours and the resting orders against
it were in profit — and the rule as it was refuses all three. Off by default, and off it changes nothing: every order as before.
On: a taker buy while the card is priced from the spot is refused; a buy after hours, a resting order to place and one already
resting are not judged by the rule at all."""
import asyncio, sys, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(12, 22, 10, 30)  # a Tuesday morning, Seoul and Hong Kong in session
SLUG = "sk-hynix-inc-up-or-down-on-december-22-2026"
CLOSE = BJ(12, 22, 14, 30)
ENV = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "SKHYNIXUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_WAYS": "both", "SIM_MARKETS": "all", "WEB_PORT": "8080",
       # (the resting-order rules off, as test_sim's LEGACY: an order rests as placed)
       "SIM_MAKER_MIN_BID": "0", "SIM_MAKER_EXIT_CENTS": "0", "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off", "SIM_MAKER_SPREAD_CENTS": "10",
       "SIM_TAKER_MAX_SHARES": "0", "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAKER_DEEPER": "off", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0",
       "SIM_MAKER_SWEEP_SETTLE_SECONDS": "0", "SIM_MAKER_FLOOR_SHARES": "0"}
RULE = {"SIM_AGAINST_MOVE_SIGMAS": "0.25"}
NARROW = {**RULE, "SIM_AGAINST_MOVE_TAKER_SESSION": "on"}
WIDE_WHY = "今日已跌 2.0%、0.4 个日 σ，不买涨、挂着的撤掉（SIM_AGAINST_MOVE_SIGMAS）"
NARROW_WHY = "今日已跌 2.0%、0.40 个日 σ，盘中不吃涨（SIM_AGAINST_MOVE_SIGMAS，只管盘中吃单）"


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def make(**env):
    bot = m.Bot(m.Config.from_env({**ENV, **env}), m.Store(":memory:"), FM(NOW), None)
    bot.world = []
    bot.sim_markets = lambda now: bot.world
    return bot


def card(at, fair=0.30, move=-0.02, session=True, key="SKHYNIXUSDT", item="SK 海力士", asks=(("0.15", "400"),), **kw):
    """The daily card of a stock 2% down on the day — 0.4 of its daily σ — whose 涨 side the model still has at 30¢: 400
    shares offered at 15¢ (a taker buy at twice the bar), the best bid 10¢ (a resting bid a cent over it)."""
    book = m.PredictBook(key, SLUG, "101", "t", ((D("0.10"), D("300")),), tuple((D(p), D(q)) for p, q in asks), at, None)
    return m.SimMarket(SLUG, item, "close", key, fair, book, 0.03, "", ("涨", "跌"),
                       {"key": key, "target": "2026-12-22", "line": 1_000_000.0, "close_ms": CLOSE},
                       {"basis": {"fair_up": fair, "ref": 1_000_000.0}, "sources": [{"what": "现货", "source": "naver"}]},
                       in_session=session, move=move, sigma_day=0.05, **kw)


async def step(bot, at, *markets):
    bot.market.now, bot.sim_ran = at, -1e9
    if markets:
        bot.world = list(markets)
    return await bot.sim_step(at)


def orders(bot) -> dict:
    return {tid.partition("|")[2]: t["status"] for tid, t in bot.sim_trades().items()}


def blocks(bot) -> dict:
    return {b["label"]: (b["why"], b.get("shares")) for b in bot.sim_blocks()}


def settings() -> None:
    off = m.Config.from_env(ENV)
    assert off.sim_against_move_taker_session is False and off.sim_against_move_sigmas == 0.0, "off unless set"
    assert m.Config.__dataclass_fields__["sim_against_move_taker_session"].default is False, "...and for a configuration made without the environment"
    assert m.Config.from_env({**ENV, "SIM_AGAINST_MOVE_TAKER_SESSION": "on"}).sim_against_move_taker_session is True
    assert m.Config.from_env({**ENV, "SIM_AGAINST_MOVE_TAKER_SESSION": "off"}).sim_against_move_taker_session is False
    keys = [k for k, _, _ in m.CONTROL_KEYS]
    assert keys.index("SIM_AGAINST_MOVE_TAKER_SESSION") == keys.index("SIM_AGAINST_MOVE_INDEX") + 1 == keys.index("SIM_AGAINST_MOVE_SIGMAS") + 2
    hint = dict((k, h) for k, _, h in m.CONTROL_KEYS)["SIM_AGAINST_MOVE_TAKER_SESSION"]
    assert "只拦盘中的吃单" in hint and "默认 off" in hint and "214 笔只赢 15 笔" in hint and "填 0.1 拦 195 笔" in hint and "逆势不买也管指数" in hint and "被拦下的机会" in hint
    assert m.CONTROL_FORMS["SIM_AGAINST_MOVE_TAKER_SESSION"] == {"kind": "choice", "group": "策略", "options": [["off", "吃单挂单、盘中盘后都管"], ["on", "只管盘中吃单"]]}
    assert m.CONTROL_FORMS["SIM_AGAINST_MOVE_SIGMAS"]["presets"] == ["0", "0.1", "0.25", "0.5", "1", "1.5", "2"], "the counts that matter in session are on the page"
    assert m.VERSION_KNOBS["sim_against_move_taker_session"] == ("SIM_AGAINST_MOVE_TAKER_SESSION", "", False)
    assert 'sim_against_move_taker_session:"逆势不买只管盘中吃单"' in m.JOURNAL_PAGE
    bot, narrow = make(**RULE), make(**NARROW)
    assert "sim_against_move_taker_session" not in bot.sim_version() and narrow.sim_version()["sim_against_move_taker_session"] is True
    assert bot.sim_version()["sim_against_move_sigmas"] == narrow.sim_version()["sim_against_move_sigmas"] == 0.25
    page = {x["key"]: x for x in bot.control_payload()["settings"]}
    assert page["SIM_AGAINST_MOVE_TAKER_SESSION"]["value"] == "off" and page["SIM_AGAINST_MOVE_TAKER_SESSION"]["label"] == "逆势不买只管盘中吃单"
    assert {x["key"]: x for x in narrow.control_payload()["settings"]}["SIM_AGAINST_MOVE_TAKER_SESSION"]["value"] == "on"
    # switched on the control page: in force at once, and back
    bot.config = m.dataclasses.replace(bot.config, web_control_key="k" * 24)
    answer = bot.control_set({"SIM_AGAINST_MOVE_TAKER_SESSION": "on"})
    assert answer["ok"] and bot.config.sim_against_move_taker_session is True and bot.sim_against_move(card(NOW), "up") == "", answer
    assert bot.sim_against_move(card(NOW), "up", taker=True) == NARROW_WHY
    assert bot.control_set({"SIM_AGAINST_MOVE_TAKER_SESSION": None})["ok"] and bot.config.sim_against_move_taker_session is False
    assert bot.sim_against_move(card(NOW), "up") == WIDE_WHY
    print("settings ok")


def the_rule() -> None:
    wide, narrow, none = make(**RULE), make(**NARROW), make(SIM_AGAINST_MOVE_TAKER_SESSION="on")
    live, after = card(NOW), card(NOW, session=False)
    lunch = card(NOW, session=False, lunch=True)
    # off (the default): every order, in session and after hours — as it always was, word for word
    for mk in (live, after, lunch):
        assert wide.sim_against_move(mk, "up") == wide.sim_against_move(mk, "up", taker=True) == WIDE_WHY
        assert wide.sim_against_move(mk, "down") == wide.sim_against_move(mk, "down", taker=True) == ""
    # on: the taker while the card is priced from the spot, nobody else
    assert narrow.sim_against_move(live, "up", taker=True) == NARROW_WHY
    assert narrow.sim_against_move(live, "up") == "", "a resting order — to place, or already resting — is not judged"
    assert narrow.sim_against_move(after, "up", taker=True) == narrow.sim_against_move(after, "up") == "", "nor anything after hours"
    assert narrow.sim_against_move(lunch, "up", taker=True) == "", "the lunch break is not the session (the after-hours rules apply there)"
    assert narrow.sim_against_move(m.dataclasses.replace(live, in_session=None), "up", taker=True) == "", "a card without sessions"
    assert narrow.sim_against_move(live, "down", taker=True) == "", "the side the day's move favours is never refused"
    up = card(NOW, move=0.03)
    assert narrow.sim_against_move(up, "down", taker=True) == "今日已涨 3.0%、0.60 个日 σ，盘中不吃跌（SIM_AGAINST_MOVE_SIGMAS，只管盘中吃单）" and narrow.sim_against_move(up, "up", taker=True) == ""
    # the count is the same count: at it refused, a hair under it not
    assert narrow.sim_against_move(card(NOW, move=-0.0125), "up", taker=True).startswith("今日已跌 1.2%、0.25 个日 σ") or narrow.sim_against_move(card(NOW, move=-0.0125), "up", taker=True).startswith("今日已跌 1.3%、0.25 个日 σ")
    assert narrow.sim_against_move(card(NOW, move=-0.0124), "up", taker=True) == "" and wide.sim_against_move(card(NOW, move=-0.0124), "up") == ""
    # the rule's own conditions stand: off at 0 whatever the switch, daily cards only, the index cards only with SIM_AGAINST_MOVE_INDEX
    assert none.sim_against_move(live, "up", taker=True) == none.sim_against_move(live, "up") == ""
    assert narrow.sim_against_move(m.dataclasses.replace(live, kind="updown"), "up", taker=True) == ""
    assert narrow.sim_against_move(m.dataclasses.replace(live, move=None), "up", taker=True) == narrow.sim_against_move(m.dataclasses.replace(live, sigma_day=0.0), "up", taker=True) == ""
    hsi = m.dataclasses.replace(live, key="HSI", item="恒生指数")
    assert narrow.sim_against_move(hsi, "up", taker=True) == "" and wide.sim_against_move(hsi, "up") == ""
    index = make(**NARROW, SIM_AGAINST_MOVE_INDEX="on")
    assert index.sim_against_move(hsi, "up", taker=True) == NARROW_WHY and index.sim_against_move(hsi, "up") == ""
    assert index.sim_against_move(m.dataclasses.replace(hsi, in_session=False), "up", taker=True) == ""
    # the two orders' own gates
    bid = m.BookEdge("涨", True, 0.11, 0.19, 300)
    assert wide.sim_maker_pick(live, {}, "up", bid, NOW)[1] == WIDE_WHY and narrow.sim_maker_pick(live, {}, "up", bid, NOW)[1] == ""
    quote = m.taker_quote(live.book, "up", 300, 200, 0.27)
    assert quote["got"] == 300
    assert wide.sim_taker_pick(live, {}, "up", quote, NOW)[1] == wide.sim_taker_pick(after, {}, "up", quote, NOW)[1] == WIDE_WHY
    assert narrow.sim_taker_pick(live, {}, "up", quote, NOW)[1] == NARROW_WHY and narrow.sim_taker_pick(after, {}, "up", quote, NOW)[1] == ""
    assert narrow.sim_taker_pick(live, {}, "down", quote, NOW)[1] == ""
    # a resting bid: withdrawn by the rule as it was, left be by the in-session taker's
    resting = {"kind": "close", "key": "SKHYNIXUSDT", "market": SLUG, "side": "up", "label": "挂涨", "maker": True, "status": "resting", "shares": 0.0, "order": 300.0,
               "price": 0.11, "settle": {"close_ms": CLOSE}}
    assert wide.sim_withdraw_reason(resting, live, NOW) == WIDE_WHY and narrow.sim_withdraw_reason(resting, live, NOW) == ""
    assert narrow.sim_withdraw_reason(resting, after, NOW) == "" and wide.sim_withdraw_reason(resting, card(NOW, move=-0.005), NOW) == ""
    print("the_rule ok")


async def end_to_end() -> None:
    # without the rule: both orders, in session and after hours
    for session in (True, False):
        bot = make()
        await step(bot, NOW, card(NOW, session=session))
        assert orders(bot) == {"up|吃": "filled", "up|挂": "resting"} and blocks(bot) == {}, (session, orders(bot))
    # the rule as it was: neither, in session and after hours — both noted as chances kept out
    for session in (True, False):
        bot = make(**RULE)
        await step(bot, NOW, card(NOW, session=session))
        assert orders(bot) == {} and blocks(bot) == {"吃涨": (WIDE_WHY, 100.0), "挂涨": (WIDE_WHY, None)}, (session, orders(bot), blocks(bot))
    # the in-session taker's alone — in session: the taker kept out (noted, with what it would have bought), the bid placed
    bot = make(**NARROW)
    await step(bot, NOW, card(NOW))
    assert orders(bot) == {"up|挂": "resting"} and blocks(bot) == {"吃涨": (NARROW_WHY, 100.0)}, (orders(bot), blocks(bot))
    gap = bot.sim_taker_gap(card(NOW), bot.sim_trades(), NOW)
    assert gap["state"] == "blocked" and gap["text"] == "吃涨可买 100 份，但" + NARROW_WHY, gap
    # ...the move deeper against it: the bid stays (the rule as it was would withdraw it), still no taker
    await step(bot, NOW + 60_000, card(NOW + 60_000, move=-0.04))
    assert orders(bot) == {"up|挂": "resting"}, orders(bot)
    # ...the move back inside the count: the taker buys
    await step(bot, NOW + 120_000, card(NOW + 120_000, move=-0.01))
    assert orders(bot) == {"up|吃": "filled", "up|挂": "resting"}, orders(bot)
    assert bot.sim_trades()[f"{SLUG}|up|吃"]["version"]["sim_against_move_taker_session"] is True, "the record says which rule it was made under"
    # after hours: both orders, as without the rule
    bot = make(**NARROW)
    await step(bot, NOW, card(NOW, session=False))
    assert orders(bot) == {"up|吃": "filled", "up|挂": "resting"} and blocks(bot) == {}, (orders(bot), blocks(bot))
    # the rule as it was withdraws the bid the moment the move reaches the count; the narrow one does not
    wide, narrow = make(**RULE, SIM_MAKER_SPREAD_CENTS="0"), make(**NARROW, SIM_MAKER_SPREAD_CENTS="0")
    for bot in (wide, narrow):
        await step(bot, NOW, card(NOW, move=-0.005, asks=(("0.40", "400"),)))  # (nothing to take: 40¢ asked on a 30¢ side; a bid on either)
        assert orders(bot) == {"up|挂": "resting", "down|挂": "resting"}, orders(bot)
        await step(bot, NOW + 60_000, card(NOW + 60_000, move=-0.02, asks=(("0.40", "400"),)))
    assert orders(wide) == {"down|挂": "resting", "up|挂#1": "cancelled"}, orders(wide)
    assert wide.sim_trades()[f"{SLUG}|up|挂#1"]["note"] == f"撤单：{WIDE_WHY}，一份都没成交" and blocks(wide) == {"挂涨": (WIDE_WHY, None)}
    assert orders(narrow) == {"up|挂": "resting", "down|挂": "resting"} and blocks(narrow) == {}, (orders(narrow), blocks(narrow))
    assert narrow.sim_trades()[f"{SLUG}|up|挂"]["opened"] == NOW, "the very order of the first look"
    # an index card: the rule's own switch first (SIM_AGAINST_MOVE_INDEX), then the same split
    hsi = lambda session: card(NOW, session=session, key="HSI", item="恒生指数")
    bot = make(**NARROW)
    await step(bot, NOW, hsi(True))
    assert orders(bot) == {"up|吃": "filled", "up|挂": "resting"}
    bot = make(**NARROW, SIM_AGAINST_MOVE_INDEX="on")
    await step(bot, NOW, hsi(True))
    assert orders(bot) == {"up|挂": "resting"} and list(blocks(bot)) == ["吃涨"]
    bot = make(**NARROW, SIM_AGAINST_MOVE_INDEX="on")
    await step(bot, NOW, hsi(False))
    assert orders(bot) == {"up|吃": "filled", "up|挂": "resting"}
    print("end_to_end ok")


async def one_note() -> None:
    """A side the rule keeps out for an afternoon: one note in ten minutes, whatever the day's move stands at at each look."""
    assert m.same_refusal(NARROW_WHY, NARROW_WHY.replace("2.0%", "2.3%").replace("0.40", "0.46")) and m.same_refusal(WIDE_WHY, WIDE_WHY.replace("2.0%", "2.4%").replace("0.4 ", "0.5 "))
    assert not m.same_refusal(NARROW_WHY, NARROW_WHY.replace("已跌", "已涨")) and not m.same_refusal(NARROW_WHY, NARROW_WHY.replace("不吃涨", "不吃跌")) and not m.same_refusal(NARROW_WHY, WIDE_WHY)
    assert m.same_refusal("签名被拒，30 秒后再试", "签名被拒，5 秒后再试") and not m.same_refusal("", "") and not m.same_refusal("a", "b")
    bot = make(**NARROW)
    writes: list = []
    put = bot.store.put
    bot.store.put = lambda key, value, *a, **k: (writes.append(key) if key.startswith("simblock:") else None, put(key, value, *a, **k))[1]
    for i, move in enumerate((-0.020, -0.021, -0.023, -0.019, -0.026)):
        at = NOW + i * 5_000
        await step(bot, at, card(at, move=move, asks=(("0.15", "400"),)))
    assert len(writes) == 1, writes
    note = bot.sim_blocks()[0]
    assert note["why"] == NARROW_WHY and note["at"] == note["first"] == NOW and note["shares"] == 100.0, note
    at = NOW + bot.SIM_BLOCK_NOTE_MS
    await step(bot, at, card(at, move=-0.03))
    assert len(writes) == 2 and bot.sim_blocks()[0]["why"].startswith("今日已跌 3.0%、0.60 个日 σ") and bot.sim_blocks()[0]["first"] == NOW, "ten minutes on: its time and figure again"
    print("one_note ok")


settings()
the_rule()
asyncio.run(end_to_end())
asyncio.run(one_note())
print("AGAINST_TAKER_OK")
