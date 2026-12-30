"""1.155.54 — a card at its own daily loss line goes on with half its size instead of stopping (the owner, 12-30: "加一个假如一个策略已经充分验证
具有稳定正期望，我宁愿把每次的仓位降低一半，长期持续运行，也不愿意每天因为亏损达到某个金额就停止交易。"; asked how, he chose "到线后减半继续").

- PREOPEN_HALVE_MARKETS (none, the default): the cards that do, named as PREOPEN_MARKETS's. A card not picked stops at its line as ever
  (tests/test_preopen_card_stop.py); one with no line has nothing to come to.
- Half (half_ladder): of a card's levels every second one or so is withdrawn — the ones left were never touched and keep their places in the
  queue; where whole levels make no half (a single level), each is withdrawn and quoted again at half its shares, given the time.
- The rounds that start before the Beijing day's end alone; a level with a fill stays; tomorrow's rounds as ever. The same trip as a stop's:
  kept over a restart, lifted by the line raised or taken off, over at midnight. A card picked, or let go, after its trip: at once.

Run: python tests/test_preopen_halve.py
"""
import asyncio
import dataclasses
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal as D

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)

# (the card stop's own rig: two crypto cards, a Monday night, the day's settled P&L by card — its helpers alone, none of its tests)
_src = (ROOT / "tests" / "test_preopen_card_stop.py").read_text(encoding="utf-8").split("\n# --- the settings")[0]
CS = {"__file__": str(ROOT / "tests" / "test_preopen_card_stop.py")}
exec(compile(_src, "test_preopen_card_stop_head", "exec"), CS)
m, P, tp, make_bot, controller, markets, settled, slug = (CS[k] for k in ("m", "P", "tp", "make_bot", "controller", "markets", "settled", "slug"))
quote_all, loop_until, read_back, finish, set_lines, how_all, how_own, stop_note, lift_note, bj = (
    CS[k] for k in ("quote_all", "loop_until", "read_back", "finish", "set_lines", "how_all", "how_own", "stop_note", "lift_note", "bj"))
T, NIGHT, E, EVENING, TODAY, MIDNIGHT = (CS[k] for k in ("T", "NIGHT", "E", "EVENING", "TODAY", "MIDNIGHT"))

LADDER = "48x10,47x20,46x20,45x20"  # under the first level's 49¢ × 10: five levels, 80 shares a side
KEPT, GONE = (0, 2, 4), (1, 3)      # ...and its half: 49¢×10, 47¢×20, 45¢×20 — 50 of the 80
HALF = {"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "50", "PREOPEN_LEVELS": LADDER, "PREOPEN_HALVE_MARKETS": "btc"}
WORDS = ("它今天剩下的场次，每边从 80 份减到 50 份：留 49¢×10、47¢×20、45¢×20，另外 2 档撤掉（留下的单不动，排队位置还在；已有成交的档不动）。"
         "明天（北京时间 0 点以后）开场的场次照原份数")


def key_of(window: str, level: int) -> str:
    return f"{window}#{level}" if level else window


def rounds(stem: str, starts: list[int], levels=range(5)) -> list[str]:
    return sorted(key_of(slug(stem, at), level) for at in starts for level in levels)


def half_note(name: str, pnl: str, line: str, words: str, how: str) -> str:
    return (f"🌗 开盘前预挂：{name}今天预挂已结算 {pnl}，到了这张卡的当日止损线 {line}——按你选的“减半继续”，{words}；别的卡照常。"
            f"想今天恢复原份数：{how}，保存后马上恢复；想让它今天停：在“到线后减半继续的卡”里点灭它。不改的话北京时间 0 点自动恢复。")


def set_halves(ctl, *cards: str) -> None:
    """The control page saving the pick: the bot's configuration replaced (Bot.apply_config), no controller restarted."""
    ctl.owner.config = dataclasses.replace(ctl.owner.config, preopen_card_halves=frozenset(cards))


def ids(ctl, names: list[str]) -> list[str]:
    return sorted(o["id"] for s in names for o in ctl.ledger.rows[s]["orders"].values())


def active(ctl) -> list[str]:
    return sorted(s for s, x in ctl.ledger.rows.items() if x["phase"] == "active")


# --- the setting: none by default; its cards; its place, its words and its value on the control page -------------------------------------
def the_settings() -> None:
    base = {"TELEGRAM_BOT_TOKEN": "offline"}
    read = lambda text: m.Config.from_env({**base, "PREOPEN_HALVE_MARKETS": text}).preopen_card_halves
    fields = {f.name: f for f in dataclasses.fields(m.Config)}
    assert fields["preopen_card_halves"].default == frozenset() == m.Config.from_env(base).preopen_card_halves
    everyone = frozenset(key for key, *_ in m.preopen_own_table())
    assert len(everyone) == 29
    for text, cards in (("", set()), (" ", set()), ("none", set()), ("btc5", {"BTC-5M"}), ("btc5，ETH", {"BTC-5M", "ETH-15M"}), ("btc,eth,btc1h", {"BTC-15M", "ETH-15M", "BTC-1H"}),
                        ("BTC-5M", {"BTC-5M"}), ("all", everyone), ("btc,all", everyone)):
        assert read(text) == cards, (text, read(text))
    try:
        read("btc5,xyz")
    except ValueError as error:
        assert str(error).startswith("PREOPEN_HALVE_MARKETS（到线后减半继续的卡）只能是 ") and str(error).endswith("（逗号分隔）、all 或 none"), error
    else:
        raise AssertionError("a name that is no card")
    # (the cards with settings of their own read as before: the six for an empty one, their own words in a refusal)
    assert m.preopen_own_pick({}) == m.PREOPEN_OWN_DEFAULT and m.preopen_own_pick({"PREOPEN_OWN_MARKETS": "none"}) == frozenset()
    try:
        m.preopen_own_pick({"PREOPEN_OWN_MARKETS": "xyz"})
    except ValueError as error:
        assert str(error).startswith("PREOPEN_OWN_MARKETS（单独设置哪几张卡）只能是 "), error
    # the control page: right under every card's line, picked by the same chips, its first sentence short enough for the closed hint
    keys = [k for k, _, _ in m.CONTROL_KEYS]
    assert keys.index("PREOPEN_HALVE_MARKETS") == keys.index("PREOPEN_CARD_MAX_DAILY_LOSS_USD") + 1
    label, hint = next((label, hint) for k, label, hint in m.CONTROL_KEYS if k == "PREOPEN_HALVE_MARKETS")
    assert label == "到线后减半继续的卡" and hint.startswith("点亮的卡亏到当日止损线时不停，减半接着挂。") and "默认都不点亮" in hint, hint
    for part in ("没有线的卡，点亮了也不会减", "隔一档撤一档", "留下的单不动、排队位置还在", "撤掉后按一半份数重新挂", "已经有成交的档不动", "开场的场次照原份数",
                 "减半以后再亏，不会再减、也不会停", "到了照样全停"):
        assert part in hint, part
    form = m.CONTROL_FORMS["PREOPEN_HALVE_MARKETS"]
    assert form["kind"] == "multi" and form["group"] == "预挂" and form["none"] == "none" and form["options"] is m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"], form
    assert form["nonecap"] == "无（到线都停到明天）" and "今天已经减半的卡马上停，今天开场的挂单撤掉" in form["offask"], form
    own = next(hint for k, _, hint in m.CONTROL_KEYS if k == "PREOPEN_BTC5_MAX_DAILY_LOSS_USD")
    assert "在“到线后减半继续的卡”里点亮了它的话，到线不停、减半接着挂（1.155.54）" in own, own
    line = next(hint for k, _, hint in m.CONTROL_KEYS if k == "PREOPEN_CARD_MAX_DAILY_LOSS_USD")
    assert "在下面“到线后减半继续的卡”里点亮它（1.155.54）" in line, line
    rows = {x["card"]: x for x in m.preopen_card_line_rows(m.Config.from_env({**base, "PREOPEN_HALVE_MARKETS": "btc5"}))}
    assert len(rows) == 29 and [k for k, x in rows.items() if x["half"]] == ["BTC-5M"], [k for k, x in rows.items() if x["half"]]


# --- the half of a ladder ------------------------------------------------------------------------------------------------------------------
def the_ladder() -> None:
    lad = lambda *levels: {i: (D(str(c)) / 100, D(str(s))) for i, (c, s) in enumerate(levels)}
    say = lambda half: P.ladder_words(half)
    # the owner's BTC 5 minutes: 3,140 shares a side in thirteen levels -> 1,670 in seven of them, whole
    his = lad((49, 30), (48, 30), (47, 120), (46, 240), (45, 240), (44, 240), *((c, 320) for c in range(43, 36, -1)))
    half = P.half_ladder(his)
    assert say(half) == "49¢×30、47¢×120、45¢×240、43¢×320、41¢×320、39¢×320、37¢×320" and sum(s for _, s in half.values()) == 1670, say(half)
    assert all(half[i] == his[i] for i in half) and list(half) == [0, 2, 4, 6, 8, 10, 12]
    assert say(P.half_ladder(lad((49, 10), (48, 10), (47, 20), (46, 20), (45, 20)))) == "49¢×10、47¢×20、45¢×20"
    assert say(P.half_ladder(lad((49, 30), (48, 30)))) == "49¢×30"
    # levels that double: every second one, whichever count of them — within a point of a third or two thirds
    assert say(P.half_ladder(lad((49, 10), (48, 20), (47, 40), (46, 80)))) == "49¢×10、47¢×40"
    assert say(P.half_ladder(lad((49, 10), (48, 20), (47, 40), (46, 80), (45, 160)))) == "49¢×10、47¢×40、45¢×160"
    # ...at the band's own edges: 32% and 68% of the shares are a half of whole levels, a share past either is not
    assert say(P.half_ladder(lad((49, 32), (48, 68)))) == "49¢×32" and say(P.half_ladder(lad((49, 31), (48, 69)))) == "49¢×15、48¢×34"
    assert say(P.half_ladder(lad((49, 68), (48, 32)))) == "49¢×68" and say(P.half_ladder(lad((49, 69), (48, 31)))) == "49¢×34、48¢×15"
    assert say(P.half_ladder(lad((49, 10), (48, 30), (44, 60)))) == "49¢×5、48¢×15、44¢×30"  # (the first and the last would be 70 of the 100)
    # whole levels make no half: each level at half its shares, whole ones, never under a dollar a side
    assert say(P.half_ladder(lad((49, 30)))) == "49¢×15" and say(P.half_ladder(lad((49, 31)))) == "49¢×15"
    assert say(P.half_ladder(lad((49, 300), (48, 3)))) == "49¢×150、48¢×3" and say(P.half_ladder(lad((49, 10), (47, 200)))) == "49¢×5、47¢×100"
    assert say(P.half_ladder(lad((49, 3)))) == "49¢×3" and say(P.half_ladder(lad((49, 5)))) == "49¢×3" and say(P.half_ladder(lad((1, 150)))) == "1¢×100"
    assert P.half_ladder({}) == {} and P.half_shares("0.49", "30") == 15 and P.half_shares(0.0, 30) == 30
    # any ladder: the first level always stays, what is kept is as it was — and so near half at every depth (what fills, fills from the top)
    dice = random.Random(54)
    whole = 0
    for _ in range(4000):
        cents = sorted(dice.sample(range(5, 51), dice.randint(1, 16)), reverse=True)
        ladder = lad(*((c, dice.choice([s for s in (3, 10, 20, 30, 60, 120, 240, 320, 500) if c * s >= 100])) for c in cents))  # (a dollar a side at least)
        half, total = P.half_ladder(ladder), sum(s for _, s in ladder.values())
        kept = sum(s for _, s in half.values())
        assert 0 in half and list(half) == sorted(half) and set(half) <= set(ladder)
        if len(half) == len(ladder) and half == ladder:
            assert all(p * s < 2 for p, s in ladder.values()), "each at Predict's smallest already: nothing to halve"
        elif all(half[i] == ladder[i] for i in half):
            whole += 1
            assert 32 * total <= 100 * kept <= 68 * total, (P.ladder_words(ladder), P.ladder_words(half))
            for depth in range(1, len(ladder) + 1):
                sofar, stays = sum(ladder[i][1] for i in range(depth)), sum(half[i][1] for i in half if i < depth)
                biggest = max(ladder[i][1] for i in range(depth))
                assert abs(2 * stays - sofar) <= biggest, (depth, P.ladder_words(ladder), P.ladder_words(half))
        else:
            assert set(half) == set(ladder) and all(half[i] == (p, P.half_shares(p, s)) for i, (p, s) in ladder.items())
            assert all(half[i][1] * 2 <= s + 1 or float(half[i][0]) * float(half[i][1]) < 1.6 for i, (_, s) in ladder.items())
    assert whole > 3000, whole


# --- a card at its line: half its levels of today, its rounds of tomorrow and the other card untouched ----------------------------------
async def goes_on_with_half() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    placed, held = await quote_all(ctl)
    assert placed == sorted(rounds("btc", NIGHT) + rounds("eth", NIGHT)) and held == [], (len(placed), held)
    rows, today = ctl.ledger.rows, NIGHT[:2]
    first = {s: ids(ctl, [s]) for s in placed}
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -30.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and notes == [] and ctl.due(clock.ms) == []
    assert ("\n单张卡止损：每张卡当日止损线 $50；到线后减半继续的：BTC 15 分钟；今天没有卡停；离线最近的：BTC 15 分钟 今天 −$30.00（再亏 $20.00 就减半）\n"
            in ctl.status() + "\n"), ctl.card_loss_text()
    ctl.ledger.save(settled("s2", "BTC-15M", clock.ms, -25.0))
    doomed = ids(ctl, rounds("btc", today, GONE))
    await loop_until(ctl, lambda: len(api.removed) >= 8 and len(notes) == 1)
    assert sorted(api.removed) == doomed and len(doomed) == 8, (api.removed, doomed)
    assert active(ctl) == sorted(rounds("btc", today, KEPT) + rounds("btc", NIGHT[2:]) + rounds("eth", NIGHT)), active(ctl)
    assert all(first[s] == ids(ctl, [s]) for s in active(ctl)), "what stays was never touched: the same orders, their places in the queue"
    assert all(rows[s].get("free") and not P.counts_against(rows[s]) for s in rounds("btc", today, GONE)), "free: none of the window's attempts used up"
    trip = {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True}}
    assert ctl.card_stops == trip and ctl.ledger.kept(P.CARD_STOP_KEY) == trip and ctl.card_stop_until == {} and ctl.card_half["BTC-15M"][0] == MIDNIGHT
    assert notes == [half_note("BTC 15 分钟", "−$55.00", "$50", WORDS, how_all("BTC 15 分钟", "$55"))], notes
    assert ctl.owner.note_keys == [f"preopen:card:half:BTC-15M:{T}"], ctl.owner.note_keys
    assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.cards_stopped() == [] and not ctl.card_stopped("BTC-15M", NIGHT[0]) and ctl.withdrawing() == ""
    assert ctl.card_day() == {"pnl": {"BTC-15M": -55.0}, "stops": {"BTC-15M": {"at": T, "pnl": -55.0, "line": 50.0, "half": True}}}, ctl.card_day()
    said = ("\n单张卡止损：每张卡当日止损线 $50；到线后减半继续的：BTC 15 分钟；今天减半（只减它自己，北京时间 0 点恢复原份数，或改大它的线）："
            "BTC 15 分钟（23:20 亏到 −$55.00，线 $50；每边 50 份，原来 80 份）\n")
    assert said in ctl.status() + "\n", ctl.card_loss_text()
    assert ctl.check().splitlines()[0].endswith("：有问题") and said.strip() in ctl.check().splitlines(), ctl.check()
    assert ctl.unplaced() == (0, 0, 0.0) and "已发布未挂" not in ctl.status() and ctl.due(clock.ms) == []
    # told once, written once; and a further loss of the card is no second halving, no stop
    writes: list[str] = []
    kept = ctl.ledger.kept
    ctl.ledger.kept = lambda name, value=None: (writes.append(name) if value is not None else None) or kept(name, value)
    ctl.ledger.save(settled("s3", "BTC-15M", clock.ms, -400.0))
    ctl.check_card_stops(clock.ms + 500)
    ctl.ledger.kept = kept
    assert len(notes) == 1 and writes == [] and ctl.due(clock.ms) == [] and ctl.cards_halved() == ["BTC 15 分钟"]
    # the withdrawn levels read back: a whole pass asks for none of them again
    await read_back(ctl, clock)
    sent = len(api.sent)
    assert await quote_all(ctl) == ([], []) and len(api.sent) == sent and ctl.unplaced() == (0, 0, 0.0)
    # the other card, not picked, at its line: stopped, as ever — the one beside it on half goes on
    ctl.ledger.save(settled("e1", "ETH-15M", clock.ms, -60.0))
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["ETH 15 分钟"] and ctl.cards_halved() == ["BTC 15 分钟"]
    assert notes[1:] == [stop_note("ETH 15 分钟", "−$60.00", "$50", how_all("ETH 15 分钟", "$60"))], notes[1:]
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == rounds("eth", today)
    text = ctl.card_loss_text()
    assert "；今天已停（只停它自己，北京时间 0 点恢复，或改大它的线）：ETH 15 分钟（23:21 亏到 −$60.00，线 $50）；今天减半（只减它自己" in text and "今天没有卡停" not in text, text
    await finish(ctl)


# --- a round about to start as the line is reached: the levels that go, go all the same (only one to be quoted again needs time for that) -----
async def about_to_start() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    await quote_all(ctl)
    clock.ms = NIGHT[0] - 60_000
    assert ctl.settings.timing("BTC-15M").entry_cutoff * 1000 > 60_000 and ctl.due(clock.ms) == []  # (nothing new goes into it any more)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.check_card_stops(clock.ms)
    assert [p["slug"] for p in ctl.due(clock.ms)] == [s for at in NIGHT[:2] for s in rounds("btc", [at], GONE)], "the nearest round first"
    await loop_until(ctl, lambda: len(api.removed) >= 8)
    assert sorted(api.removed) == ids(ctl, rounds("btc", NIGHT[:2], GONE)) and set(rounds("btc", NIGHT[:2], KEPT)) <= set(active(ctl))
    await finish(ctl)


# --- the totals' own lines stop everything, as ever: what a card on half still has as well ---------------------------------------------------
async def the_totals_stop_all() -> None:
    for total in ("PREOPEN_MAX_DAILY_LOSS_USD", "LIVE_MAX_DAILY_LOSS_USD"):
        ctl, api, clock, notes = controller(markets(NIGHT), **{**HALF, total: "100"})
        await quote_all(ctl)
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -60.0))
        await loop_until(ctl, lambda: len(api.removed) >= 8)
        left = active(ctl)
        assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.withdrawing() == "" and left == sorted(rounds("btc", NIGHT[:2], KEPT) + rounds("btc", NIGHT[2:]) + rounds("eth", NIGHT))
        ctl.ledger.save(settled("s2", "BTC-15M", clock.ms, -45.0))  # (no second halving: the total is what is left to stop it)
        assert ctl.withdrawing() and sorted(p["slug"] for p in ctl.due(clock.ms)) == left, (total, ctl.withdrawing())
        gone = len(api.removed) + 2 * len(left)
        await loop_until(ctl, lambda: len(api.removed) >= gone)
        assert active(ctl) == [] and len(api.removed) == gone and ctl.cards_halved() == ["BTC 15 分钟"], (total, active(ctl))
        await read_back(ctl, clock)
        sent = len(api.sent)
        assert ctl.blocked() and (await quote_all(ctl))[0] == [] and active(ctl) == [] and len(api.sent) == sent
        # the total's line raised: quoting goes on — the card's rounds of today at half still
        ctl.owner.config = dataclasses.replace(ctl.owner.config, **{total.lower(): 500.0})
        ctl.check_loss_stop(clock.ms)
        assert ctl.withdrawing() == "" and ctl.blocked() == "", (total, ctl.blocked())
        placed, held = await quote_all(ctl)
        assert held == [] and active(ctl) == left, (total, [s for s in left if s not in active(ctl)], [s for s in active(ctl) if s not in left])
        await finish(ctl)


# --- what is quoted from then on: the half for a round of today, the whole ladder for one of tomorrow ---------------------------------------
async def found_since() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    api.unlisted = {slug("btc", at) for at in NIGHT[1:]}
    placed, _ = await quote_all(ctl)
    assert placed == sorted(rounds("btc", NIGHT[:1]) + rounds("eth", NIGHT)), placed
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.check_card_stops(clock.ms)
    api.unlisted = set()  # 23:45 of today, 00:00 and 00:15 of tomorrow are listed since
    assert ctl.levels_now("BTC-15M", NIGHT[1]) == ctl.half_of("BTC-15M", NIGHT[1]) and list(ctl.levels_now("BTC-15M", NIGHT[1])) == list(KEPT)
    assert ctl.half_of("BTC-15M", NIGHT[2]) is None and ctl.half_of("ETH-15M", NIGHT[1]) is None and list(ctl.levels_now("BTC-15M", NIGHT[2])) == list(range(5))
    assert await quote_all(ctl) == (sorted(rounds("btc", NIGHT[1:2], KEPT) + rounds("btc", NIGHT[2:])), [])
    await finish(ctl)
    # a listing between two full scans: the card is probed for its next one as any card is — a stopped card is not asked for
    for halved in (True, False):
        ctl, api, clock, notes = controller(markets(EVENING), now=E, **{**HALF, "PREOPEN_HALVE_MARKETS": "btc" if halved else "none"})
        late = {slug(s, at) for s in ("btc", "eth") for at in EVENING[2:]}
        api.unlisted = set(late)
        await quote_all(ctl)
        ctl.ledger.save(settled("lost", "BTC-15M", clock.ms, -60.0))
        ctl.check_card_stops(clock.ms)
        api.unlisted = set()
        seen: set[str] = set()
        for turn in (0, 1):
            api.calls.clear()
            ctl.probe_turn = turn
            ctl.full_scan_ms = ctl.now()
            await ctl.discover()
            seen |= {c.removeprefix("/categories/") for c in api.calls}
        asked = {s for s in seen if s.startswith("btc-")}
        assert asked == ({slug("btc", at) for at in EVENING[2:]} if halved else set()), (halved, asked)
        assert sorted(s for s in ctl.queued if s.startswith("btc-")) == (rounds("btc", EVENING[2:], KEPT) if halved else []), (halved, sorted(ctl.queued))
        await finish(ctl)


# --- on its way as the line is reached: waiting in the queue, at the last gate, between its two orders ---------------------------------------
async def on_its_way() -> None:
    def candidates(ctl, clock, stem: str, at: int) -> dict[int, dict]:
        market = next(x for x in markets(NIGHT) if x["categorySlug"] == slug(stem, at))
        c = P.candidate(market, clock.ms, ctl.owner.config, ctl.settings)
        return {level: {**c, "slug": key_of(c["slug"], level), "window": c["slug"], "level": level, "price": str(price), "shares": str(shares), "market": market, "read_ms": clock.ms}
                for level, (price, shares) in enumerate(ctl.settings.levels_for(c["key"]))}

    def lose(ctl, clock) -> None:
        if not ctl.card_stops:
            ctl.ledger.save(settled("lost", "BTC-15M", clock.ms, -60.0))
            ctl.check_card_stops(clock.ms)

    # in the queue: a level past the half is dropped unread and without a word, one of the half goes out; tomorrow's goes out whole
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    lose(ctl, clock)
    today, tomorrow = candidates(ctl, clock, "btc", NIGHT[0]), candidates(ctl, clock, "btc", NIGHT[2])
    for level in range(5):
        for c, sent in ((today[level], level in KEPT), (tomorrow[level], True)):
            before = len(api.sent)
            assert await ctl.place_pair(c) == "" and len(api.sent) - before == (2 if sent else 0) and (c["slug"] in ctl.ledger.rows) == sent, (c["slug"], len(api.sent))
    assert ctl.error == "", ctl.error
    await finish(ctl)
    # at the last gate: the line reached as the first order waits its turn — neither side is sent, and the reason says which half it is
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)

    async def trip():
        lose(ctl, clock)
    api.before = trip
    c = candidates(ctl, clock, "btc", NIGHT[0])
    assert await ctl.place_pair(c[1]) == "" and api.sent == [] and c[1]["slug"] not in ctl.ledger.rows
    assert ctl.error.endswith("BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一档不挂"), ctl.error
    await finish(ctl)
    # ...a level of the half is sent whatever is reached meanwhile
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    api.before = trip
    c = candidates(ctl, clock, "btc", NIGHT[0])
    assert await ctl.place_pair(c[2]) == "" and len(api.sent) == 2 and active(ctl) == [c[2]["slug"]] and api.removed == []
    await finish(ctl)
    # between the two: both are out as the line is reached — withdrawn at once, free
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    real = api.create_order

    async def create_order(body):
        answer = await real(body)
        if len(api.sent) == 2:
            lose(ctl, clock)
        return answer
    api.create_order = create_order
    c = candidates(ctl, clock, "btc", NIGHT[0])
    assert await ctl.place_pair(c[3]) == "" and len(api.sent) == 2
    pair = ctl.ledger.rows[c[3]["slug"]]
    assert sorted(api.removed) == ids(ctl, [c[3]["slug"]]) and pair["phase"] != "active" and pair.get("free") and not P.counts_against(pair), (api.removed, pair["phase"])
    assert pair["reason"] == "BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一档不挂", pair["reason"]
    await finish(ctl)
    # ...real trading paused instead as both are out, or one side not confirmed as the line is reached: the withdrawal says that, not the line
    for paused in (True, False):
        ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
        real, api.fail_side = api.create_order, 0 if paused else 2

        async def create_order(body):
            try:
                return await real(body)
            finally:
                if len(api.sent) == 2:
                    if paused:
                        ctl.owner.live_paused = lambda: "真实交易已暂停"
                    else:
                        lose(ctl, clock)
        api.create_order = create_order
        c = candidates(ctl, clock, "btc", NIGHT[0])
        await ctl.place_pair(c[3])
        pair = ctl.ledger.rows[c[3]["slug"]]
        assert len(api.sent) == 2 and pair["phase"] != "active" and pair["reason"] == "单边未确认或已到撤单时间" and bool(pair.get("free")) == paused, (paused, pair)
        await finish(ctl)


# --- a level with a fill stays: its other side makes the round whole --------------------------------------------------------------------------
async def a_fill_stays() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    await quote_all(ctl)
    filled = rounds("btc", NIGHT[:1], GONE[:1])[0]
    ctl.ledger.rows[filled]["orders"]["up"]["filled"] = 3.0
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.check_card_stops(clock.ms)
    due = sorted(p["slug"] for p in ctl.due(clock.ms))
    assert due == [s for s in rounds("btc", NIGHT[:2], GONE) if s != filled] and len(due) == 3, due
    # (a card that stops takes a level with a fill off as well, as ever: nothing of the day rests)
    set_halves(ctl)
    ctl.check_card_stops(clock.ms)
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == rounds("btc", NIGHT[:2])
    await finish(ctl)


# --- a single level: withdrawn and quoted again at half its shares, where there is the time ------------------------------------------------------
async def a_single_level() -> None:
    env = {"PREOPEN_CARD_MAX_DAILY_LOSS_USD": "50", "PREOPEN_SHARES": "30", "PREOPEN_HALVE_MARKETS": "btc"}
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(markets(NIGHT), **env, **db)
        cut = ctl.settings.timing("BTC-15M").entry_cutoff * 1000
        near = cut + P.HALF_AGAIN_MS
        assert P.HALF_AGAIN_MS == P.LATE_FILL_MS + 120_000 == 180_000
        assert len((await quote_all(ctl))[0]) == 8
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
        ctl.check_card_stops(clock.ms)
        again = -(-near // 60_000)
        words = (f"它今天剩下的场次，每边从 30 份减到 15 份：撤掉后按 49¢×15 重新挂（要两三分钟，重新排队；{again} 分钟内开场的、已有成交的不动）。"
                 "明天（北京时间 0 点以后）开场的场次照原份数")
        assert notes == [half_note("BTC 15 分钟", "−$55.00", "$50", words, how_all("BTC 15 分钟", "$55"))], notes
        # 23:30 to the millisecond the time runs out for it: due before, at rest as it is after (nothing would stand in its place)
        clock.ms = NIGHT[0] - near
        assert [p["slug"] for p in ctl.due(clock.ms)] == [slug("btc", at) for at in NIGHT[:2]]
        clock.ms += 1
        assert [p["slug"] for p in ctl.due(clock.ms)] == [slug("btc", NIGHT[1])]
        old = ctl.ledger.rows[slug("btc", NIGHT[0])]
        assert ctl.line_holds(old, resting=True) == "" and ctl.line_holds(old) == "BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一档不挂", "none at 30 shares is sent now"
        await loop_until(ctl, lambda: len(api.removed) >= 2)
        assert sorted(api.removed) == ids(ctl, [slug("btc", NIGHT[1])]) and ctl.ledger.rows[slug("btc", NIGHT[0])]["phase"] == "active"
        assert ctl.unplaced()[:2] == (1, 1), "waiting to be quoted again, said so"
        clock.ms += 1
        await read_back(ctl, clock)
        assert await quote_all(ctl) == ([slug("btc", NIGHT[1])], [])
        pair = ctl.ledger.rows[slug("btc", NIGHT[1])]
        assert P.pair_quote(pair) == (0.49, 15.0) and pair["phase"] == "active" and [b["data"]["order"]["takerAmount"] for b in api.sent[-2:]] == [str(CS["L"].to_wei(15))] * 2
        assert ctl.due(clock.ms) == [] and ctl.unplaced() == (0, 0, 0.0) and "每边 15 份，原来 30 份" in ctl.card_loss_text(), ctl.card_loss_text()
        # the way out (a deploy): on half still, the pairs taken over as they rest — at 15 shares, at 30, tomorrow's at 30: nothing withdrawn
        resting = {s: ids(ctl, [s]) for s in active(ctl)}
        assert len(resting) == 8
        await finish(ctl)
        ctl, api, clock2, notes = controller(markets(NIGHT), now=clock.ms, **env, **db)
        assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "" == ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[0])])
        ctl.adopt()
        assert {s: ids(ctl, [s]) for s in active(ctl)} == resting and ctl.kept == {} and ctl.frozen == {}
        ctl.check_card_stops(clock2.ms)
        assert notes == [] and ctl.due(clock2.ms) == [] and ctl.wanted_levels(slug("btc", NIGHT[1]), NIGHT[1], {}, {"pending": 0}, "BTC-15M") == []
        # ...its line raised past the loss: full size again — for what is quoted from now on; the pair at 15 rests as it is
        set_lines(ctl, 60)
        ctl.check_card_stops(clock2.ms)
        assert ctl.card_stops == {} and ctl.card_half == {} and ctl.due(clock2.ms) == [] and list(ctl.levels_now("BTC-15M", NIGHT[1]).values())[0][1] == 30
        assert notes == ["▶️ 开盘前预挂：BTC 15 分钟的止损已解除——这张卡的当日止损线现在是 $60，它今天预挂已结算 −$55.00；恢复原来的份数（今天已经按一半重新挂上的"
                         "场次不动），撤掉还没重新挂的，场次还没到“距开场不足几秒不再新挂”的会重新挂。这张卡今天再亏到 −$60.00 会再减半"], notes
        assert await quote_all(ctl) == ([], []) and P.pair_quote(ctl.ledger.rows[slug("btc", NIGHT[1])]) == (0.49, 15.0)
        await finish(ctl)
        # ...a start with another size, or another price: neither the whole of it nor its half — as after any change of the ladder
        for other in ({"PREOPEN_SHARES": "40"}, {"PREOPEN_PRICE_CENTS": "48"}):
            ctl, api, clock3, notes = controller(markets(NIGHT), now=clock.ms, **{**env, **other}, **db)
            ctl.check_card_stops(clock3.ms)
            assert ctl.half_of("BTC-15M", NIGHT[1]) == {0: (P.D(other.get("PREOPEN_PRICE_CENTS", "49")) / 100, P.D(other.get("PREOPEN_SHARES", "30")) / 2)}, (other, ctl.card_half)
            assert ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "ladder", other
            await finish(ctl)
        # ...and the next start, half its size no more: at 15 shares it is not as the settings say
        ctl, api, clock3, notes = controller(markets(NIGHT), now=clock.ms, **{**env, "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "60"}, **db)
        ctl.check_card_stops(clock3.ms)
        assert ctl.card_stops == {} and ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "ladder"
        await finish(ctl)
    # each level at Predict's smallest order already: nothing to halve — said, and left as it is
    ctl, api, clock, notes = controller(markets(NIGHT), **{**env, "PREOPEN_SHARES": "3"})
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.check_card_stops(clock.ms)
    assert notes == [half_note("BTC 15 分钟", "−$55.00", "$50", "它每档已经是 Predict 收的最小份数（每边 3 份），没法再减，今天照原样挂", how_all("BTC 15 分钟", "$55"))], notes
    assert ctl.due(clock.ms) == [] and ctl.cards_halved() == ["BTC 15 分钟"]
    await finish(ctl)


# --- a restart: the trip read back, no second halving --------------------------------------------------------------------------------------------
async def across_a_restart() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(markets(NIGHT), **HALF, **db)
        await quote_all(ctl)
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
        await loop_until(ctl, lambda: len(api.removed) >= 8 and len(notes) == 1)
        await read_back(ctl, clock)
        resting = {s: ids(ctl, [s]) for s in active(ctl)}
        assert len(resting) == 40 - 4
        await finish(ctl)
        again, api, clock2, notes = controller(markets(NIGHT), now=clock.ms, **HALF, **db)
        assert again.card_stops == {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True}} and list(again.card_half["BTC-15M"][1]) == list(KEPT)
        again.adopt()
        again.check_card_stops(clock2.ms)
        assert {s: ids(again, [s]) for s in active(again)} == resting and notes == [] and again.due(clock2.ms) == []
        assert await quote_all(again) == ([], []) and api.sent == [], "the levels withdrawn stay away"
        # a start with the card let go meanwhile (saved while the bot was down): the trip stops it from the first look
        await finish(again)
        third, api, clock3, notes = controller(markets(NIGHT), now=clock.ms, **{**HALF, "PREOPEN_HALVE_MARKETS": "none"}, **db)
        third.adopt()
        third.check_card_stops(clock3.ms)
        assert third.cards_stopped() == ["BTC 15 分钟"] and third.cards_halved() == [] and len(notes) == 1
        assert sorted(p["slug"] for p in third.due(clock3.ms)) == rounds("btc", NIGHT[:2], KEPT)
        await finish(third)


# --- the card picked, or let go, once its line has been reached: at once ----------------------------------------------------------------------------
async def picked_and_let_go() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **{**HALF, "PREOPEN_HALVE_MARKETS": "none"})
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    ctl.check_card_stops(clock.ms)
    assert notes == [stop_note("BTC 15 分钟", "−$55.00", "$50", how_all("BTC 15 分钟", "$55"))] and "half" not in ctl.card_stops["BTC-15M"], notes
    today = NIGHT[:2]
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == rounds("btc", today)
    # picked before a level is withdrawn: half of them stay where they are
    clock.ms += 60_000
    set_halves(ctl, "BTC-15M")
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True}} and ctl.ledger.kept(P.CARD_STOP_KEY) == ctl.card_stops
    assert notes[1:] == [f"🌗 开盘前预挂：BTC 15 分钟改成“减半继续”——它今天 23:20 到了当日止损线 $50，本来停到明天；现在{WORDS}。"], notes[1:]
    assert ctl.owner.note_keys[-1] == f"preopen:card:half:BTC-15M:{clock.ms}" and sorted(p["slug"] for p in ctl.due(clock.ms)) == rounds("btc", today, GONE)
    ctl.check_card_stops(clock.ms + 500)
    assert len(notes) == 2, "said once"
    # let go again: stopped, the rest of the day's levels withdrawn
    set_halves(ctl)
    ctl.check_card_stops(clock.ms + 1000)
    assert notes[2:] == ["🛑 开盘前预挂：BTC 15 分钟改成“停到明天”——它今天 23:20 到了当日止损线 $50，本来减半继续；现在它今天开场的挂单撤掉、今天不再挂，"
                         "明天（北京时间 0 点以后）开场的场次留着不动。"], notes[2:]
    assert ctl.owner.note_keys[-1] == f"preopen:card:stop:BTC-15M:{clock.ms + 1000}" and ctl.cards_stopped() == ["BTC 15 分钟"] and ctl.card_half == {}
    await loop_until(ctl, lambda: len(api.removed) >= 20)
    assert sorted(api.removed) == ids(ctl, rounds("btc", today)) and active(ctl) == sorted(rounds("btc", NIGHT[2:]) + rounds("eth", NIGHT))
    # ...and picked once more, everything of the day withdrawn by now: the half is quoted again (new orders), the rest is not
    await read_back(ctl, clock)
    set_halves(ctl, "BTC-15M", "ETH-15M")
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_halved() == ["BTC 15 分钟"] and len(notes) == 4 and ctl.unplaced()[:2] == (2, 6)
    assert await quote_all(ctl) == (rounds("btc", today, KEPT), [])
    assert ctl.unplaced() == (0, 0, 0.0) and ctl.due(clock.ms) == []
    await finish(ctl)


# --- let back to its full size: its line raised past the loss, or taken off --------------------------------------------------------------------------
async def lifted() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    await loop_until(ctl, lambda: len(api.removed) >= 8 and len(notes) == 1)
    await read_back(ctl, clock)
    today = NIGHT[:2]
    # raised, not past the loss: on half still, at the new line — said again
    set_lines(ctl, 52)
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops["BTC-15M"] == {"day": TODAY, "line": 52.0, "pnl": -55.0, "at": clock.ms, "half": True} and notes[1:] == [
        half_note("BTC 15 分钟", "−$55.00", "$52", WORDS, how_all("BTC 15 分钟", "$55"))], notes[1:]
    assert await quote_all(ctl) == ([], [])
    # past it: the levels withdrawn are quoted again
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    back = ("▶️ 开盘前预挂：BTC 15 分钟的止损已解除——这张卡的当日止损线现在是 $60，它今天预挂已结算 −$55.00；恢复原来的份数，撤掉的档，场次还没到"
            "“距开场不足几秒不再新挂”的会重新挂。这张卡今天再亏到 −$60.00 会再减半")
    assert ctl.card_stops == {} and ctl.card_half == {} and ctl.cards_halved() == [] and notes[2:] == [back], notes[2:]
    assert ctl.unplaced()[:2] == (2, 4) and await quote_all(ctl) == (rounds("btc", today, GONE), [])
    # at the new line: half again; taken off for this card alone (不停这张卡): lifted, no line to come to
    ctl.ledger.save(settled("s2", "BTC-15M", clock.ms, -5.0))
    ctl.check_card_stops(clock.ms)
    assert len(notes) == 4 and notes[-1].startswith("🌗 ") and sorted(p["slug"] for p in ctl.due(clock.ms)) == rounds("btc", today, GONE)
    set_lines(ctl, own={"BTC-15M": 0.0})
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.due(clock.ms) == [] and notes[-1].endswith("恢复原来的份数，撤掉的档，场次还没到“距开场不足几秒不再新挂”的会重新挂"), notes[-1]
    assert "；BTC 15 分钟 选了减半，但没有当日止损线，不会减；" in ctl.card_loss_text(), ctl.card_loss_text()
    # a stop lifted reads as it did (the card not picked), and the next time a card not picked says 停
    set_halves(ctl)
    set_lines(ctl, own={"BTC-15M": 60.0})
    ctl.check_card_stops(clock.ms)
    assert ctl.cards_stopped() == ["BTC 15 分钟"]
    set_lines(ctl, own={"BTC-15M": 70.0})
    ctl.check_card_stops(clock.ms)
    assert notes[-1] == lift_note("BTC 15 分钟", "$70", "−$60.00", again="−$70.00"), notes[-1]
    await finish(ctl)


# --- the next Beijing day: whole again, without a word ------------------------------------------------------------------------------------------------
async def the_next_day() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    await loop_until(ctl, lambda: len(api.removed) >= 8 and len(notes) == 1)
    clock.ms = bj(10, 0, 0, 1)
    assert ctl.cards_halved() == [] and ctl.half_of("BTC-15M", NIGHT[3]) is None and not any(p["slug"].startswith(slug("btc", NIGHT[3])) for p in ctl.due(clock.ms))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_stops == {} and ctl.card_half == {} and ctl.ledger.kept(P.CARD_STOP_KEY) == {} and len(notes) == 1, "no word at midnight: the notice said it"
    assert "今天没有卡停" in ctl.card_loss_text() and "到线后减半继续的：BTC 15 分钟" in ctl.card_loss_text()
    await finish(ctl)


# --- rounds kept as placed under another ladder (PREOPEN_KEEP_PLACED): the half of their own levels ----------------------------------------------------
async def kept_as_placed() -> None:
    def next_start(api, clock, db, **env):
        """A start with other settings: the resting orders the same exchange's (the rows and ids of the one before)."""
        ctl, new, at, notes = controller(markets(NIGHT), now=clock.ms, **{**HALF, "PREOPEN_KEEP_PLACED": "on", **env}, **db)
        new.rows, new.sent = api.rows, list(api.sent)
        ctl.adopt()
        return ctl, new, at, notes

    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(markets(NIGHT), **HALF, **db)
        api.unlisted = {slug("btc", NIGHT[1])}  # (23:45 is listed after the ladder has changed)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40")
        old = rounds("btc", NIGHT[:1])
        assert [ctl.kept_how(ctl.ledger.rows[s]) for s in old] == ["", *["ladder"] * 4], old  # (the first level is the settings' still)
        assert ctl.frozen_window(slug("btc", NIGHT[0])) and len(active(ctl)) == 35
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
        # the settings' half is 49¢×10 and 44¢×40; the round placed as it was keeps the half of what it has
        assert P.ladder_words(ctl.half_levels("BTC-15M")) == "49¢×10、44¢×40", P.ladder_words(ctl.half_levels("BTC-15M"))
        await loop_until(ctl, lambda: len(api.removed) >= 4 and len(notes) == 1)
        assert sorted(api.removed) == ids(ctl, rounds("btc", NIGHT[:1], GONE)), (api.removed, ids(ctl, rounds("btc", NIGHT[:1], GONE)))
        assert ctl.half_window(slug("btc", NIGHT[0])) == P.half_ladder({0: ("0.49", 10), 1: ("0.48", 10), 2: ("0.47", 20), 3: ("0.46", 20), 4: ("0.45", 20)})
        assert set(rounds("btc", NIGHT[:1], KEPT)) <= set(active(ctl)) and ctl.due(clock.ms) == []
        # 23:45, listed since: the settings' half
        assert await quote_all(ctl) == (rounds("btc", NIGHT[1:2], (0, 2)), [])
        assert [P.pair_quote(ctl.ledger.rows[s]) for s in rounds("btc", NIGHT[1:2], (0, 2))] == [(0.49, 10.0), (0.44, 40.0)]
        await read_back(ctl, clock)
        resting = {s: ids(ctl, [s]) for s in active(ctl)}
        await finish(ctl)
        # another start: the levels withdrawn are among the round's records — no half of the half
        ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40")
        ctl.check_card_stops(clock.ms)
        assert {s: ids(ctl, [s]) for s in active(ctl)} == resting and ctl.due(clock.ms) == [] and notes == []
        assert await quote_all(ctl) == ([], [])
        assert set(ctl.half_windows) == {slug("btc", NIGHT[0])}  # (looked at twice a second: worked out once)
        clock.ms = bj(10, 0, 0, 1)
        ctl.check_card_stops(clock.ms)
        assert ctl.half_windows == {}, "the day's rounds are not kept in memory for good"
        await finish(ctl)
    # a round of one level, kept as placed at 30 shares where the settings say 20 now: whole levels make no half of it — withdrawn whole, and
    # (nothing of the old ladder left in it) quoted again as the settings' half says; one with no time for that rests as it is
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        one = {"PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"}
        ctl, api, clock, notes = controller(markets(NIGHT), **{**HALF, **one}, **db)
        await quote_all(ctl)
        await finish(ctl)
        clock.ms = NIGHT[0] - ctl.settings.timing("BTC-15M").entry_cutoff * 1000 - P.HALF_AGAIN_MS + 1000
        ctl, api, clock, notes = next_start(api, clock, db, **{**one, "PREOPEN_SHARES": "20"})
        ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
        ctl.check_card_stops(clock.ms)
        assert [p["slug"] for p in ctl.due(clock.ms)] == [slug("btc", NIGHT[1])] and ctl.half_window(slug("btc", NIGHT[1])) == {0: (D("0.49"), D(0))}
        await loop_until(ctl, lambda: len(api.removed) >= 2)
        await read_back(ctl, clock)
        assert not ctl.frozen_window(slug("btc", NIGHT[1])) and await quote_all(ctl) == ([slug("btc", NIGHT[1])], [])
        assert P.pair_quote(ctl.ledger.rows[slug("btc", NIGHT[1])]) == (0.49, 10.0) and P.pair_quote(ctl.ledger.rows[slug("btc", NIGHT[0])]) == (0.49, 30.0)
        assert ctl.due(clock.ms) == []
        await finish(ctl)


# --- an order somebody else took off: the levels of the half come back, the others are said not to ------------------------------------------------------
async def taken_off_meanwhile() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    await quote_all(ctl)
    ctl.ledger.save(settled("s1", "BTC-15M", clock.ms, -55.0))
    quoted = {("BTC-15M", at) for at in NIGHT}
    fate = lambda at, level: ctl.taken_fate({**ctl.ledger.rows[key_of(slug("btc", at), level)], "phase": "closed", "accounted": True}, {}, quoted)
    assert [fate(NIGHT[1], level) for level in range(5)] == ["back"] * 5  # (another record of the level rests: the fake's copy stands beside it)
    for pair in ctl.ledger.rows.values():
        pair["phase"] = "closed"
    assert [fate(NIGHT[1], level) for level in range(5)] == ["soon"] * 5
    ctl.check_card_stops(clock.ms)
    assert [fate(NIGHT[1], level) for level in range(5)] == ["soon", "stopped", "soon", "stopped", "soon"] and [fate(NIGHT[2], level) for level in range(5)] == ["soon"] * 5
    await finish(ctl)


# --- /preopen's line of it ---------------------------------------------------------------------------------------------------------------------------------
async def the_line() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), PREOPEN_HALVE_MARKETS="btc")
    assert ctl.card_loss_text() == "\n单张卡止损：选了到线后减半继续的卡，但一条当日止损线也没设——线设了才会减半", ctl.card_loss_text()
    # /preopen check: any one of them is a thing to see
    ctl.hold, first = (lambda: ""), (lambda: ctl.check().splitlines()[0].partition("：")[2].partition("；")[0])
    assert first() == "正常", ctl.check()
    ctl.ledger.save(doubt := settled("d", "BTC-15M", clock.ms, 0.0))
    doubtful = {**doubt, "accounted": False, "orders": {s: {**o, "state": "unknown"} for s, o in doubt["orders"].items()}}
    for name, said in (("hold", lambda: "账户快照过期"), ("cooldown", lambda: "冷却"), ("card_holds", {"ETH-15M": "x"}), ("cards_halved", lambda: ["BTC 15 分钟"]),
                       ("cards_stopped", lambda: ["BTC 15 分钟"]), ("stuck_pairs", lambda now: [doubt]), ("errors", [(clock.ms, "x")]), ("alive", False)):
        was = getattr(ctl, name)
        setattr(ctl, name, said)
        assert first() == "有问题", name
        setattr(ctl, name, was)
    ctl.ledger.rows["d"], was = doubtful, ctl.ledger.rows["d"]
    assert first() == "有问题", "an order whose state is not known"
    ctl.ledger.rows["d"] = was
    assert first() == "正常"
    set_halves(ctl)
    assert ctl.card_loss_text() == ""
    # every card quoted picked, every card's line set; a card quoted not at all among the picked is not spoken of
    set_lines(ctl, 50)
    set_halves(ctl, "BTC-15M", "ETH-15M", "XAU-15M")
    assert "\n单张卡止损：每张卡当日止损线 $50；到线后减半继续的：在挂的卡都是；今天没有卡停" == ctl.card_loss_text(), ctl.card_loss_text()
    # two picked, a line for one of them alone
    set_lines(ctl, 0, own={"BTC-15M": 50.0})
    assert ctl.card_loss_text() == ("\n单张卡止损：没设所有卡共用的线（BTC 15 分钟 $50 用自己的）；到线后减半继续的：BTC 15 分钟；"
                                    "ETH 15 分钟 选了减半，但没有当日止损线，不会减；今天没有卡停"), ctl.card_loss_text()
    # one picked that is not quoted: nothing of it
    set_halves(ctl, "XAU-15M")
    assert "减半" not in ctl.card_loss_text(), ctl.card_loss_text()
    # on half, and won some back since: what it is now is said beside
    set_halves(ctl, "BTC-15M")
    ctl.ledger.save(settled("a", "BTC-15M", clock.ms, -60.0))
    ctl.check_card_stops(clock.ms)
    ctl.ledger.save(settled("b", "BTC-15M", clock.ms, 25.0))
    assert ("；今天减半（只减它自己，北京时间 0 点恢复原份数，或改大它的线）：BTC 15 分钟（23:20 亏到 −$60.00，线 $50，现在 −$35.00；每边 5 份，原来 10 份）"
            in ctl.card_loss_text()), ctl.card_loss_text()
    await finish(ctl)
    # more than six of them named: the first six and how many
    many = "btc,eth,bnb,btc5,eth5,bnb5,btc1h,eth1h"
    ctl, api, clock, notes = controller(markets(NIGHT), PREOPEN_MARKETS=many + ",xau", PREOPEN_HALVE_MARKETS=many, PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
    assert "；到线后减半继续的：" in ctl.card_loss_text() and " 等 8 张；今天没有卡停" in ctl.card_loss_text(), ctl.card_loss_text()
    for n in (8, 7, 6):  # (six are named one by one)
        set_halves(ctl, *sorted(set(ctl.settings.markets) - {"XAU-15M"})[:n])
        said = ctl.card_loss_text().rpartition("；到线后减半继续的：")[2].partition("；")[0]
        assert said.count("、") == 5 and said.endswith(f" 等 {n} 张") == (n > 6) and (" 等 " in said) == (n > 6), said
    await finish(ctl)


# --- the bot: saved on the page with no controller restarted, the page's block, the resume's reply ---------------------------------------------------------
async def the_bot() -> None:
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_MARKETS="btc,eth5,bnb",
                 PREOPEN_LEVELS=LADDER)
    await r.live_prepare()
    ctl = r.preopen = P.Controller(r)
    now = r.market.now_ms()
    assert r.control_value("PREOPEN_HALVE_MARKETS") == "none"
    got = r.control_set({"PREOPEN_HALVE_MARKETS": "eth5,btc"})
    assert got["ok"] and r.preopen is ctl and r.config.preopen_card_halves == {"BTC-15M", "ETH-5M"} == ctl.halved_cards(), got
    assert r.control_value("PREOPEN_HALVE_MARKETS") == "btc,eth5", r.control_value("PREOPEN_HALVE_MARKETS")  # (in the order of the page's chips)
    assert not r.control_set({"PREOPEN_HALVE_MARKETS": "xyz"})["ok"] and ctl.halved_cards() == {"BTC-15M", "ETH-5M"}
    for card, pnl in (("BTC-15M", -55.0), ("ETH-5M", -70.0), ("BNB-15M", -51.0)):
        ctl.ledger.save(settled(card, card, now, pnl))
    ctl.check_card_stops(now)
    r.__dict__.pop("preopen_page_held", None)  # (the page's copy, past its PREOPEN_PAGE_SECONDS)
    block = r.preopen_page()
    assert block["card_halves"] == ["BTC 15 分钟", "ETH 5 分钟"] and block["card_stops"] == ["BNB 15 分钟"], block
    assert {k: x.get("half") for k, x in block["card_day"]["stops"].items()} == {"BTC-15M": True, "ETH-5M": True, "BNB-15M": None}
    assert {x["card"] for x in r.control_payload()["card_lines"] if x["half"]} == {"BTC-15M", "ETH-5M"}
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert reply == ("▶️ 真实交易已恢复：满足条件的建议会重新下单；开盘前预挂的 BNB 15 分钟 今天仍不挂（各自亏到了这张卡的当日止损线：把它的线改大就恢复，不改的话北京时间 0 点恢复）；"
                     "开盘前预挂的 BTC 15 分钟、ETH 5 分钟 今天仍按约一半份数挂（到了这张卡的当日止损线：把它的线改大就恢复原份数，不改的话北京时间 0 点恢复）。"), reply
    ctl.alive = False
    assert await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1)) == "▶️ 真实交易已恢复：满足条件的建议会重新下单。"
    ctl.alive = True
    # every card at once and none: the page's own words, the same controller on; a card let go stops at the next look
    everyone = {key for key, *_ in m.preopen_own_table()}
    assert r.control_set({"PREOPEN_HALVE_MARKETS": "all"})["ok"] and r.control_value("PREOPEN_HALVE_MARKETS") == "all" and r.config.preopen_card_halves == everyone
    ctl.check_card_stops(now)
    assert ctl.cards_stopped() == [] and len(ctl.cards_halved()) == 3
    assert r.control_set({"PREOPEN_HALVE_MARKETS": "none"})["ok"] and r.preopen is ctl
    ctl.check_card_stops(now)
    assert ctl.cards_halved() == [] and len(ctl.cards_stopped()) == 3
    r.__dict__.pop("preopen_page_held", None)
    assert "card_halves" not in r.preopen_page()
    ctl.ledger.close()
    r.store.close()


# --- in a browser: the table's rows and badges, the day's row, the question before a resume, the chips -------------------------------------------------------
CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key, wide, going] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: Number(wide), height: 900 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
  await page.waitForSelector('#livelines .k', { timeout: 15000 });
  const r = { errors };
  r.rows = await page.$$eval('#livelines .k', ks => ks.map(k => [k.textContent, k.nextElementSibling.textContent]));
  if (going) {  // the pause lifted since the page was read (its button is off with none): no question, the cards on half their size named
    await page.evaluate(() => { resumeAsk(); });
    await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('不需要恢复'), null, { timeout: 8000 });
    r.ask = await page.$eval('#toast', e => e.textContent);
    console.log(JSON.stringify(r));
    return browser.close();
  }
  await page.click('[data-act="resume"]');
  await page.waitForSelector('#dlgtext', { timeout: 8000 });
  r.ask = await page.$eval('#dlgtext', e => e.textContent);
  await page.click('.dbtns button:has-text("取消")');
  await page.click('#gtabs .gtab[data-tab="预挂"]');
  r.head = await page.$eval('#cardlines .cl-head', e => e.textContent);
  r.table = {};
  for (const stem of ['BTC15', 'ETH5', 'BNB15', 'BTC5', 'ETH15'])
    r.table[stem] = await page.$eval('#cardlines .cl-row[data-key="PREOPEN_' + stem + '_MAX_DAILY_LOSS_USD"]', e => [e.className, e.querySelector('.cl-now').textContent, getComputedStyle(e).backgroundColor]);
  await page.click('#cardlines .cl-row[data-key="PREOPEN_BTC15_MAX_DAILY_LOSS_USD"] .badge.tip');
  r.tip = await page.$eval('#toast', e => e.textContent);
  const card = '#cards .set[data-key="PREOPEN_HALVE_MARKETS"]';
  const lit = () => page.$$eval(card + ' button.opt.sel', bs => bs.map(b => b.textContent));
  r.chips = await lit();
  r.title = await page.$eval(card + ' .ttl', e => e.textContent);
  r.below = await page.evaluate(sel => document.querySelector(sel).getBoundingClientRect().top - document.querySelector('#cardlines').getBoundingClientRect().bottom, card);
  r.over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  if (wide === '1280') {  // a chip pressed: saved at once (the card stopped today goes on with half from the server's next look)
    await page.click(card + ' button.opt[data-v="bnb"]');
    await page.waitForFunction(sel => document.querySelectorAll(sel).length === 4, card + ' button.opt.sel', { timeout: 15000 });
    r.after = await lit();
  }
  console.log(JSON.stringify(r));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    node = shutil.which("node")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_MARKETS="btc,eth,bnb,btc5,eth5",
                 PREOPEN_LEVELS=LADDER, PREOPEN_HALVE_MARKETS="btc,eth5,btc5", WEB_CONTROL_KEY=key)
    await r.live_prepare()
    ctl = r.preopen = P.Controller(r)
    now = r.market.now_ms()
    for card, pnl in (("BTC-15M", -55.0), ("ETH-5M", -30.0), ("BNB-15M", -51.0)):
        ctl.ledger.save(settled(card, card, now, pnl))
    ctl.check_card_stops(now)
    assert "已暂停" in await r.cmd_live(m.Request("/live", ["pause"], 1, 0, 1))
    web = m.WebServer(r, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")

            async def look(wide: int, *going: str) -> dict:
                r.__dict__.pop("preopen_page_held", None)
                proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{token}/control", key, str(wide), *going,
                                                            stdout=asyncio.subprocess.PIPE, env={**os.environ})
                out, _ = await asyncio.wait_for(proc.communicate(), 150)
                seen = json.loads(out.decode().strip().splitlines()[-1])
                assert "failed" not in seen and not seen["errors"], (wide, seen)
                return seen
            phone = await look(390)
            seen = await look(1280)
            ctl.check_card_stops(now)
            picked = (r.config.preopen_card_halves, r.preopen is ctl, ctl.cards_halved(), ctl.cards_stopped())
            assert "已恢复" in await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
            set_lines(ctl, 0, own={"BTC-15M": 50.0, "BNB-15M": 50.0})  # (no line for every card: the two on half their size by their own)
            ctl.check_card_stops(now)
            going = await look(1280, "going")
            ctl.ledger.save(settled("ETH-15M", "ETH-15M", now, -60.0))  # ...and one stopped beside them
            set_lines(ctl, 0, own={"BTC-15M": 50.0, "BNB-15M": 50.0, "ETH-15M": 50.0})
            ctl.check_card_stops(now)
            beside = await look(1280, "going")
    finally:
        await web.stop()
        ctl.ledger.close()
        r.store.close()
    for page in (seen, phone):
        today = dict(page["rows"])["今日"]
        assert today.endswith("；每张卡各自的当日止损线 $50（今天已停 BNB 15 分钟：只停这几张，改大它的线就恢复）（今天减半 BTC 15 分钟：按约一半份数接着挂）"), today
        assert ("\n\n开盘前预挂的 BNB 15 分钟 也不会因此恢复——" in page["ask"]
                and "\n\n开盘前预挂的 BTC 15 分钟 今天到了自己的当日止损线，仍按约一半份数挂：把它的线改大就恢复原份数，不改的话北京时间 0 点恢复。" in page["ask"]), page["ask"]
        assert page["head"] == "按市场设置5 张在挂 · 今天已停 1 张 · 今天减半 1 张", page["head"]
        assert {stem: (kind, now) for stem, (kind, now, _) in page["table"].items()} == {
            "BTC15": ("cl-row half tick", "线 $50跟所有卡已减半 10:00（线 $50） ⓘ"), "BNB15": ("cl-row stop tick", "线 $50跟所有卡已停 10:00（线 $50） ⓘ"),
            "ETH5": ("cl-row tick", "线 $50跟所有卡再亏 $20 减半"), "BTC5": ("cl-row tick", "线 $50跟所有卡到线减半"), "ETH15": ("cl-row tick", "线 $50跟所有卡")}, page["table"]
        colours = {stem: colour for stem, (_, _, colour) in page["table"].items()}
        assert len({colours["BTC15"], colours["BNB15"], colours["ETH5"]}) == 3 and colours["ETH5"] == colours["ETH15"], colours
        assert page["tip"].removesuffix("×") == ("今天亏到这张卡的当日止损线，今天剩下的场次按约一半份数挂。要今天恢复原份数：把它的线调大（大过今天已亏的 −$55.00），"
                                                 "或选“不停这张卡”；想让它今天停：在下面“到线后减半继续的卡”里点灭它"), page["tip"]
        assert page["chips"] == ["BTC", "BTC 5分", "ETH 5分"] and page["title"].startswith("到线后减半继续的卡当前 btc,btc5,eth5"), (page["chips"], page["title"])
        assert page["below"] >= 0 and page["over"] <= 0, (page["below"], page["over"])
    assert seen["after"] == ["BTC", "BNB", "BTC 5分", "ETH 5分"], seen["after"]
    assert picked == ({"BTC-15M", "BNB-15M", "BTC-5M", "ETH-5M"}, True, ["BNB 15 分钟", "BTC 15 分钟"], []), picked
    assert going["ask"].removesuffix("×") == ("现在没有暂停，也没有停机：不需要恢复。开盘前预挂的 BNB 15 分钟、BTC 15 分钟 今天到了自己的当日止损线，按约一半份数挂："
                                             "把它的线改大就恢复原份数，不改的话北京时间 0 点恢复。"), going["ask"]
    assert dict(going["rows"])["今日"].endswith("；每张卡各自的当日止损线 没设共用的（今天减半 BNB 15 分钟、BTC 15 分钟：按约一半份数接着挂）"), going["rows"]
    assert beside["ask"].removesuffix("×") == going["ask"].removesuffix("×").replace(
        "不需要恢复。", "不需要恢复。开盘前预挂的 ETH 15 分钟 今天各自亏到了这张卡的当日止损线：把它的线改大就恢复，不改的话北京时间 0 点恢复。"), beside["ask"]
    print("browser ok")


async def main() -> None:
    the_settings()
    the_ladder()
    await goes_on_with_half()
    await about_to_start()
    await the_totals_stop_all()
    await found_since()
    await on_its_way()
    await a_fill_stays()
    await a_single_level()
    await across_a_restart()
    await picked_and_let_go()
    await lifted()
    await the_next_day()
    await kept_as_placed()
    await taken_off_meanwhile()
    await the_line()
    await the_bot()
    await browser_check()


asyncio.run(main())
print("PREOPEN_HALVE_OK")
