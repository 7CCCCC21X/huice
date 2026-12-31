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
import copy
import dataclasses
import itertools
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
KEEPS = [["0.49", "10"], ["0.47", "20"], ["0.45", "20"]]  # ...as the trip's record names it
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


def rests(ctl, api, at: int, stem: str = "btc") -> str:
    """What rests of a round, as a ladder is said (49¢×10、47¢×20) — by the records; and the exchange's book holds just that, on each side."""
    pairs = [p for p in ctl.ledger.rows.values() if p["phase"] == "active" and P.window_of(p) == slug(stem, at)]
    book = {r["id"]: r["status"] for r in api.rows.values()}
    assert all(book[o["id"]] == "OPEN" for p in pairs for o in p["orders"].values()), (at, pairs)
    mine = {o["id"] for p in ctl.ledger.rows.values() if P.window_of(p) == slug(stem, at) for o in p["orders"].values() if o.get("id")}
    assert sum(book[i] == "OPEN" for i in mine) == 2 * len(pairs), (at, [i for i in mine if book[i] == "OPEN"])
    return "、".join(f"{price * 100:g}¢×{shares:g}" for price, shares in sorted((P.pair_quote(p) for p in pairs), reverse=True))


def next_start(api, clock, db: dict, rows=None, **env):
    """A start with other settings an instant later: the records the file's, the orders the same exchange's."""
    ctl, new, at, notes = controller(markets(NIGHT) if rows is None else rows, now=clock.ms, **{**HALF, **env}, **db)
    new.rows, new.sent = api.rows, list(api.sent)
    ctl.adopt()
    return ctl, new, at, notes


P.CANCEL_TURN_S = 0.02  # (the cancellation loop's pause between two looks, half a second: nothing here is about its length)


async def minutes(ctl, clock, n: int = 1) -> list[str]:
    """The mode as it runs, a minute a step: what is due withdrawn, its final records read, the rounds looked for and quoted. What was quoted."""
    out: list[str] = []
    for _ in range(n):
        if ctl.due(clock.ms):
            await loop_until(ctl, lambda: not ctl.due(clock.ms) and not ctl.settling)
        ctl.account_at = clock.ms
        placed, held = await quote_all(ctl)
        assert held == [], held
        out += placed
        clock.ms += 60_000
    return out


def btc_quoted(names) -> list[str]:
    return sorted(s for s in names if s.startswith("btc"))


def lose(ctl, clock, pnl: float = -55.0, name: str = "lost", card: str = "BTC-15M") -> None:
    ctl.ledger.save(settled(name, card, clock.ms, pnl))
    ctl.check_card_stops(clock.ms)


def fill(ctl, api, name: str, side: str, shares: float) -> None:
    """A fill of one side of a level, on Predict's record and the ledger's."""
    pair = ctl.ledger.rows[name]
    order = pair["orders"][side]
    order["filled"] = shares
    api.rows[order["hash"]]["amountFilled"] = str(CS["L"].to_wei(str(shares)))
    ctl.ledger.save(pair)


async def taken_elsewhere(ctl, api, clock, *names: str) -> None:
    """Both orders of these levels withdrawn by the owner on Predict's page, and seen to be."""
    for name in names:
        for order in ctl.ledger.rows[name]["orders"].values():
            api.rows[order["hash"]]["status"] = "CANCELLED"
        clock.ms += 1
        await ctl.monitor_pair(ctl.ledger.rows[name])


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
                 "减半以后再亏，不会再减、也不会停", "到了照样全停", "撤掉的档重新挂；按一半挂着的撤掉后按原份数重新挂，快开场的不动"):
        assert part in hint, part
    form = m.CONTROL_FORMS["PREOPEN_HALVE_MARKETS"]
    assert form["kind"] == "multi" and form["group"] == "预挂" and form["none"] == "none" and form["options"] is m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"], form
    assert form["nonecap"] == "无（到线都停到明天）" and "今天已经减半的卡马上停，今天开场的挂单撤掉" in form["offask"], form
    own = next(hint for k, _, hint in m.CONTROL_KEYS if k == "PREOPEN_BTC5_MAX_DAILY_LOSS_USD")
    assert "在“到线后减半继续的卡”里点亮了它的话，到线不停、减半接着挂（1.155.54）" in own, own
    line = next(hint for k, _, hint in m.CONTROL_KEYS if k == "PREOPEN_CARD_MAX_DAILY_LOSS_USD")
    assert "在下面“到线后减半继续的卡”里点亮它——那张卡过了线还会接着亏，这条线就不再是它一天的上限（1.155.54）。" in line, line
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
    # ...and with what was kept as the card went on half (stay), its ladder changed since: those levels, as long as they make a half — a level put
    # in above, below or between, taken out or changed moves none of the others
    five = lad((49, 10), (48, 10), (47, 20), (46, 20), (45, 20))
    stay = list(P.half_ladder(five).values())
    kind = lambda ladder, kept=stay: say(P.half_ladder(ladder, kept))
    assert kind(five) == say(P.half_ladder(five)) == "49¢×10、47¢×20、45¢×20"
    for ladder in (lad((49, 10), (48, 10), (47, 20), (46, 20), (45, 20), (44, 20)), lad((49, 10), (48, 10), (48.5, 5), (47, 20), (46, 20), (45, 20)),
                   lad((49, 10), (47, 20), (46, 25), (45, 20)), lad((49, 10), (48, 12), (47, 20), (46, 25), (45, 20)), lad((49, 10), (48, 14), (47, 20), (46, 20), (45, 20), (44, 72))):
        assert kind(ladder) == "49¢×10、47¢×20、45¢×20", (say(ladder), kind(ladder))
    assert list(P.half_ladder(lad((49, 10), (48, 10), (48.5, 5), (47, 20), (46, 20), (45, 20)), stay)) == [0, 3, 5]  # (by the level, wherever it stands now)
    # ...at the band's own edges too: 68 or 32 of the 100 are a half still, where the walk alone would keep the other level
    assert kind(lad((49, 32), (48, 68)), [(D("0.48"), D(68))]) == "48¢×68" and kind(lad((49, 68), (48, 32)), [(D("0.48"), D(32))]) == "48¢×32"
    # ...a level is its price with its size: one changed is another level (what is left makes a half still: 30 of 85)
    assert kind(lad((49, 10), (48, 10), (47, 25), (46, 20), (45, 20))) == "49¢×10、45¢×20"
    # ...where they make none any longer (30 of 100), others join them from the first down, while that brings it nearer
    assert kind(lad((49, 10), (48, 10), (47, 40), (46, 20), (45, 20))) == "49¢×10、48¢×10、45¢×20"
    assert kind(five, [(D("0.49"), D(10))]) == "49¢×10、48¢×10、47¢×20" and kind(five, [(D("0.45"), D(20))]) == "49¢×10、48¢×10、45¢×20"
    # ...and where that makes none either, or they are too many by now, the half is worked out anew: every second one, or each at half its shares
    assert kind(lad((49, 10), (47, 20), (46, 20), (45, 20))) == "49¢×10、46¢×20"  # (50 of the 70 left)
    assert kind(lad((49, 10), (48, 30), (47, 30), (46, 30), (45, 400)), [(D("0.49"), D(10))]) == "49¢×5、48¢×15、47¢×15、46¢×15、45¢×200"
    assert kind(five, list(five.values())) == kind(five, [(D("0.30"), D(10))]) == "49¢×10、47¢×20、45¢×20"  # (all of them, or none: no half to go by)
    # ...and each at half its shares stays that, whatever levels are put in (stay: nothing kept whole)
    assert kind(lad((49, 30), (48, 120), (47, 150)), []) == "49¢×15、48¢×60、47¢×75" and kind(five, []) == "49¢×5、48¢×5、47¢×10、46¢×10、45¢×10"
    assert say(P.half_ladder(lad((49, 30), (48, 120), (47, 150)))) == "49¢×30、47¢×150", "...where the walk alone would keep two of them whole"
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
    trip = {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True, "since": T, "keep": KEEPS}}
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
    # (said on their records: quoted since then on half, at their whole shares — tomorrow's say nothing of it)
    marks = lambda *names: [{mark: ctl.ledger.rows[s][mark] for mark in ("trip", "half", "halved", "own") if mark in ctl.ledger.rows[s]} for s in names]
    assert marks(*rounds("btc", NIGHT[1:2], KEPT)) == [{"trip": T}] * 3 and marks(*rounds("btc", NIGHT[2:])) == [{}] * 10
    # (a card that stops: today's is not sent, tomorrow's is)
    set_halves(ctl)
    ctl.check_card_stops(clock.ms)
    assert [ctl.line_holds({"key": "BTC-15M", "start_ms": at, "price": "0.49", "shares": "10", "orders": {}}) != "" for at in NIGHT] == [True, True, False, False]
    await finish(ctl)
    # a listing between two full scans: the card is probed for its next one as any card is — a stopped card is not asked for
    for halved in (True, False):
        ctl, api, clock, notes = controller(markets(EVENING), now=E, **{**HALF, "PREOPEN_HALVE_MARKETS": "btc" if halved else "none"})
        late = {slug(s, at) for s in ("btc", "eth") for at in EVENING[2:]}
        api.unlisted = set(late)
        await quote_all(ctl)
        ctl.ledger.save(settled("lost", "BTC-15M", clock.ms, -60.0))
        ctl.check_card_stops(clock.ms)
        assert set(ctl.card_stops["BTC-15M"]) == {"day", "line", "pnl", "at", *(("half", "since", "keep") if halved else ())}, "a stop is written as ever"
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
    assert ctl.error.endswith("BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一单超出一半的份数"), ctl.error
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
    assert pair["reason"] == "BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一单超出一半的份数", pair["reason"]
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


# --- ...the line raised with one at half its shares on its way: not sent, quoted whole instead; and a round's levels are withdrawn together -------------
async def lifted_on_its_way() -> None:
    env = {**HALF, "PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"}
    ctl, api, clock, notes = controller(markets(EVENING), now=E, **env)
    api.unlisted = {slug("btc", EVENING[3])}
    await quote_all(ctl)
    lose(ctl, clock)
    await minutes(ctl, clock, 3)
    assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15", "49¢×15", ""]
    api.unlisted, ctl.account_at = set(), clock.ms
    ctl.full_scan_ms = 0
    await ctl.discover()
    _, name, c = ctl.queue.get_nowait()
    assert name == slug("btc", EVENING[3]) and (c["shares"], c["half"]) == ("15", "30") and c["trip"] == ctl.card_half["BTC-15M"][2] and "own" not in c
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    sent = len(api.sent)
    assert await ctl.place_pair(c) == "" and len(api.sent) == sent and name not in ctl.ledger.rows
    # ...lifted as its first order waits its turn: neither is sent, for that reason
    ctl.queued.discard(name)
    lose(ctl, clock, -5.0, "s1b")
    ctl.full_scan_ms = 0
    await ctl.discover()
    _, name, c = ctl.queue.get_nowait()

    async def lift():
        set_lines(ctl, 65)
        ctl.check_card_stops(clock.ms)
    set_lines(ctl, 60)
    assert c["half"] == "30" and ctl.cards_halved() == ["BTC 15 分钟"]
    api.before = lift
    assert await ctl.place_pair(c) == "" and len(api.sent) == sent and name not in ctl.ledger.rows and ctl.cards_halved() == []
    assert ctl.error.endswith("BTC 15 分钟今天的减半已解除：这一档按原来的份数重新挂"), ctl.error
    api.before = None
    # ...lifted between its two orders: withdrawn as soon as both are out, for the reason it is — and told whole on its record
    ctl.queued.discard(name)
    real = api.create_order

    async def create_order(body):
        answer = await real(body)
        if len(api.sent) == sent + 2:
            set_lines(ctl, 70)
            ctl.check_card_stops(clock.ms)
        return answer
    lose(ctl, clock, -5.0, "s2")
    assert ctl.cards_halved() == ["BTC 15 分钟"]
    ctl.full_scan_ms = 0
    await ctl.discover()
    _, name, c = ctl.queue.get_nowait()
    api.create_order = create_order
    assert await ctl.place_pair(c) == "" and len(api.sent) == sent + 2 and ctl.cards_halved() == []
    pair = ctl.ledger.rows[name]
    assert pair["phase"] != "active" and pair.get("free") and pair["reason"] == "BTC 15 分钟今天的减半已解除：这一档按原来的份数重新挂" and pair["halved"]["since"] == 0, pair
    api.create_order = real
    ctl.queued.discard(name)
    clock.ms += 60_000
    await minutes(ctl, clock, 3)
    assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×30"] * 3
    await finish(ctl)


# --- 1.155.57 (the outside audit of 12-30, P2-02): ...while a round's details are being read: quoted as its card is then. The half was queued with no
# word of it on the record, and rested at half its shares for good ------------------------------------------------------------------------------------
async def changed_while_it_is_read() -> None:
    for known in (False, True):
        for lifted, last in ((True, "49¢×30"), (False, "49¢×15")):
            ctl, api, clock, notes = controller(markets(EVENING), now=E, **{**HALF, "PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"})
            api.unlisted, name = {slug("btc", EVENING[3])}, slug("btc", EVENING[3])
            await quote_all(ctl)
            if lifted:
                lose(ctl, clock)
                await minutes(ctl, clock, 3)
            api.unlisted, ctl.account_at, ctl.full_scan_ms = set(), clock.ms, 0
            if known:  # (one of the known rounds, read again — not found at its listing)
                ctl.listed_by_card["BTC-15M"] = EVENING[3]
            reading, asked = P.category_market, []

            async def read(client, window):
                got = await reading(client, window)
                if window == name and not asked:
                    asked.append(window)
                    if lifted:
                        set_lines(ctl, 60)
                        ctl.check_card_stops(clock.ms)
                    else:
                        lose(ctl, clock)
                return got
            P.category_market = read
            try:
                await ctl.discover()
            finally:
                P.category_market = reading
            assert asked == [name] and ctl.cards_halved() == ([] if lifted else ["BTC 15 分钟"])
            queued = {c["slug"]: c for _, _, c in list(ctl.queue._queue)}
            got = queued[name]
            assert (got["shares"], got.get("half"), bool(got.get("trip")), got["fresh"]) == (("30", None, False, not known) if lifted else ("15", "30", True, not known)), got
            await quote_all(ctl)
            assert rests(ctl, api, EVENING[3]) == last, rests(ctl, api, EVENING[3])
            await minutes(ctl, clock, 3)
            assert [rests(ctl, api, at) for at in EVENING[1:]] == [last] * 3 and ctl.unplaced()[1] == 0, [rests(ctl, api, at) for at in EVENING[1:]]
            await finish(ctl)
    # ...of a ladder: the levels its card goes on with, all of them and no other
    ctl, api, clock, notes = controller(markets(EVENING), now=E, **HALF)
    name, st = slug("btc", EVENING[3]), {"found": 0, "pending": 0}
    wanted = ctl.wanted_levels(name, EVENING[3], {}, st, "BTC-15M")
    assert [level for _, level, _, _ in wanted] == [0, 1, 2, 3, 4]
    lose(ctl, clock)
    ctl.enqueue({**tp.market(at=EVENING[3], mid=900), "_from": "category"}, name, wanted, {}, st)
    assert sorted(c["slug"] for _, _, c in list(ctl.queue._queue)) == rounds("btc", EVENING[3:], KEPT) and all(c["trip"] and "half" not in c for _, _, c in list(ctl.queue._queue))
    # ...and its card stopped: nothing at all
    ctl, api, clock, notes = controller(markets(EVENING), now=E, **{**HALF, "PREOPEN_HALVE_MARKETS": "none"})
    lose(ctl, clock)
    assert ctl.cards_stopped() == ["BTC 15 分钟"]
    ctl.enqueue({**tp.market(at=EVENING[3], mid=900), "_from": "category"}, name, wanted, {}, st)
    assert ctl.queue.empty() and not ctl.queued
    await finish(ctl)


async def a_round_at_once() -> None:
    evening = markets(EVENING)
    for batch, first in ((1, 2), (2, 2), (3, 4), (4, 4), (99, 8)):
        ctl, api, clock, notes = controller(evening, now=E, **HALF)
        await quote_all(ctl)
        lose(ctl, clock)
        ctl.card_stop_batch = lambda: batch
        due = [p["slug"] for p in ctl.due(clock.ms)]
        assert sorted(due) == rounds("btc", EVENING[:first // 2], GONE) and ctl.portion == set(due), (batch, due)
        # (a card that stops is taken a portion at a time as ever)
        set_halves(ctl)
        ctl.check_card_stops(clock.ms)
        assert len(ctl.due(clock.ms)) == min(batch, 20), batch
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
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as aside:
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
        assert ctl.line_holds(old, resting=True) == "" and ctl.line_holds(old) == "BTC 15 分钟今天亏到了这张卡的当日止损线 $50，今天减半挂：这一单超出一半的份数", "none at 30 shares is sent now"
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
        resting, book, sent = {s: ids(ctl, [s]) for s in active(ctl)}, copy.deepcopy(api.rows), list(api.sent)
        assert len(resting) == 8 and pair["half"] == "30" and pair["trip"] == T and not pair.get("own"), pair
        await finish(ctl)
        half = {"STATE_DB": str(pathlib.Path(shutil.copytree(folder, pathlib.Path(aside) / "half")) / "state.sqlite3")}  # (the records now, for the starts further down)
        ctl, api, clock2, notes = controller(markets(NIGHT), now=clock.ms, **env, **db)
        assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "" == ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[0])])
        ctl.adopt()
        assert {s: ids(ctl, [s]) for s in active(ctl)} == resting and ctl.kept == {} and ctl.frozen == {}
        ctl.check_card_stops(clock2.ms)
        assert notes == [] and ctl.due(clock2.ms) == [] and ctl.wanted_levels(slug("btc", NIGHT[1]), NIGHT[1], {}, {"pending": 0}, "BTC-15M") == []
        # ...its line raised past the loss: the whole size again — of what is quoted from now on, and of the pair at 15: it makes room for 30
        set_lines(ctl, 60)
        ctl.check_card_stops(clock2.ms)
        assert ctl.card_stops == {} and ctl.card_half == {} and list(ctl.levels_now("BTC-15M", NIGHT[1]).values())[0][1] == 30
        lifted = ("▶️ 开盘前预挂：BTC 15 分钟的止损已解除——这张卡的当日止损线现在是 $60，它今天预挂已结算 −$55.00；恢复原来的份数：今天按一半挂着的，撤掉后按原来的"
                  f"份数重新挂（要两三分钟，重新排队；{again} 分钟内开场的、已有成交的不动）。这张卡今天再亏到 −$60.00 会再减半")
        assert notes == [lifted], notes
        ahead = lambda: [p["slug"] for p in ctl.due(clock2.ms) if int(p["start_ms"]) >= NIGHT[1]]  # (23:30's have come to their cancel time by then)
        clock2.ms = NIGHT[1] - near + 1  # (no time to quote it again: it rests on at 15)
        assert ahead() == [] and ctl.line_holds(ctl.ledger.rows[slug("btc", NIGHT[1])]) == ""
        clock2.ms = NIGHT[1] - near
        assert ahead() == [slug("btc", NIGHT[1])], "the pair at 15 alone: tomorrow's are whole"
        assert ctl.line_holds(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "BTC 15 分钟今天的减半已解除：这一档按原来的份数重新挂"
        api.rows, api.sent = copy.deepcopy(book), list(sent)
        await loop_until(ctl, lambda: set(resting[slug("btc", NIGHT[1])]) <= set(api.removed))
        assert ctl.ledger.rows[slug("btc", NIGHT[1])]["halved"] == {"since": 0, "ms": clock2.ms, "back": "15"} and "halved" not in ctl.ledger.rows[slug("btc", NIGHT[0])]
        clock2.ms += 1
        await read_back(ctl, clock2)
        assert await quote_all(ctl) == ([slug("btc", NIGHT[1])], []) and rests(ctl, api, NIGHT[1]) == "49¢×30" and ahead() == []
        pair = ctl.ledger.rows[slug("btc", NIGHT[1])]
        assert not any(mark in pair for mark in ("half", "halved", "trip", "own")) and not ctl.half_over(pair) and ctl.unplaced() == (0, 0, 0.0), pair
        # ...and at the new line on half again: no time for it by now, 23:45 rests on whole
        lose(ctl, clock2, -5.0, "s2")
        assert ctl.cards_halved() == ["BTC 15 分钟"] and clock2.ms > NIGHT[1] - near and ahead() == [] and rests(ctl, api, NIGHT[1]) == "49¢×30"
        await finish(ctl)
        # ...a start with another size, or another price: neither the whole of it nor its half — as after any change of the ladder
        for other in ({"PREOPEN_SHARES": "40"}, {"PREOPEN_PRICE_CENTS": "48"}):
            ctl, api, clock3, notes = controller(markets(NIGHT), now=clock.ms, **{**env, **other}, **half)
            ctl.check_card_stops(clock3.ms)
            assert ctl.half_of("BTC-15M", NIGHT[1]) == {0: (P.D(other.get("PREOPEN_PRICE_CENTS", "49")) / 100, P.D(other.get("PREOPEN_SHARES", "30")) / 2)}, (other, ctl.card_half)
            assert ctl.differs(ctl.ledger.rows[slug("btc", NIGHT[1])]) == "ladder", other
            await finish(ctl)
        # ...and a start with its line raised meanwhile (saved while the bot was down): taken over at 15 as it rests, and withdrawn for the whole
        # from the first look on
        ctl, new, clock3, notes = controller(markets(NIGHT), now=clock.ms, **{**env, "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "60"}, **half)
        new.rows, new.sent = book, list(sent)
        ctl.adopt()
        assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.due(clock3.ms) == [], "on half till the lines are judged"
        ctl.check_card_stops(clock3.ms)
        assert ctl.card_stops == {} and notes == [lifted] and [p["slug"] for p in ctl.due(clock3.ms)] == [slug("btc", NIGHT[1])]
        assert set(await minutes(ctl, clock3, 3)) == {slug("btc", NIGHT[1])} and rests(ctl, new, NIGHT[1]) == rests(ctl, new, NIGHT[2]) == "49¢×30"
        await finish(ctl)
    # one at half its shares with a fill stays so once its line is raised, through a start as well; the others are whole again
    with tempfile.TemporaryDirectory() as folder:
        db, evening = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, markets(EVENING)
        ctl, api, clock, notes = controller(evening, now=E, **env, **db)
        api.unlisted = {slug("eth", EVENING[3])}
        await quote_all(ctl)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        api.unlisted = set()
        assert await minutes(ctl, clock) == [slug("eth", EVENING[3])]  # (the last record made: another card's, whole)
        assert ctl.small, "those at half its shares are not forgotten for it"
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15"] * 3 and rests(ctl, api, EVENING[3], "eth") == "49¢×30"
        pair, trip = ctl.ledger.rows[slug("btc", EVENING[1])], ctl.card_half["BTC-15M"]
        ctl.card_half["BTC-15M"] = (trip[0], {0: (P.D("0.49"), P.D(10))}, trip[2] + 1)  # (its level smaller by now: one at half already is not halved again)
        assert not ctl.over_half(pair) and not ctl.to_halve(pair) and ctl.over_half({**pair, "half": None})
        ctl.card_half["BTC-15M"] = trip
        fill(ctl, api, slug("btc", EVENING[1]), "up", 4.0)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, **{**env, "PREOPEN_LEVELS": "", "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "60"})
        assert "half" not in list(ctl.ledger.rows.values())[-1] and ctl.small, "the other card's, whole, read last"
        ctl.check_card_stops(clock.ms)
        assert ctl.card_half == {} and not ctl.half_over(ctl.ledger.rows[slug("btc", EVENING[1])]) and ctl.half_over(ctl.ledger.rows[slug("btc", EVENING[2])])
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15", "49¢×30", "49¢×30"]
        await finish(ctl)
    # (the time it takes is counted by the card's own entry cut-off)
    ctl, api, clock, notes = controller(markets(NIGHT), **{"PREOPEN_MARKETS": "btc,btc5", "PREOPEN_BTC5_ENTRY_SECONDS": "300"})
    again = lambda key, seconds: ctl.time_again({"key": key, "start_ms": clock.ms + seconds * 1000})
    assert [again("BTC-5M", 480), again("BTC-5M", 479), again("BTC-15M", 360), again("BTC-15M", 359)] == [True, False, True, False]
    assert ctl.again_words("BTC-5M").startswith("要两三分钟，重新排队；8 分钟内开场的") and "；6 分钟内开场的" in ctl.again_words("BTC-15M")
    await finish(ctl)
    # each level at Predict's smallest order already: nothing to halve — said so, left as it is, and named on half nowhere
    ctl, api, clock, notes = controller(markets(NIGHT), **{**env, "PREOPEN_SHARES": "3"})
    await quote_all(ctl)
    lose(ctl, clock)
    assert notes == ["🌗 开盘前预挂：BTC 15 分钟今天预挂已结算 −$55.00，到了这张卡的当日止损线 $50——按你选的“减半继续”，它每档已经是 Predict 收的最小份数（每边 3 份），"
                     "没法再减，今天照原样挂；别的卡照常。想让它今天停：在“到线后减半继续的卡”里点灭它。"], notes
    assert ctl.due(clock.ms) == [] and ctl.cards_halved() == [] == ctl.cards_stopped() and not ctl.halvable("BTC-15M") and ctl.halvable("ETH-15M") is False
    assert ctl.card_day()["stops"]["BTC-15M"]["half"] == "least" and "；每边 3 份，已经是最小份数，没减）" in ctl.card_loss_text(), ctl.card_loss_text()
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    assert notes[1:] == ["▶️ 开盘前预挂：BTC 15 分钟的止损已解除——这张卡的当日止损线现在是 $60，它今天预挂已结算 −$55.00；它本来就没减（每档已经是最小份数），照原样挂。"
                         "这张卡今天再亏到 −$60.00 会再减半"] and ctl.due(clock.ms) == [], notes[1:]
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
        assert again.card_stops == {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True, "since": T, "keep": KEEPS}}
        assert again.card_half["BTC-15M"] == (MIDNIGHT, P.half_ladder(dict(enumerate(again.settings.levels_for("BTC-15M")))), T) and list(again.card_half["BTC-15M"][1]) == list(KEPT)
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
    assert ctl.card_stops == {"BTC-15M": {"day": TODAY, "line": 50.0, "pnl": -55.0, "at": T, "half": True, "since": clock.ms, "keep": KEEPS}}, ctl.card_stops
    assert ctl.ledger.kept(P.CARD_STOP_KEY) == ctl.card_stops
    assert notes[1:] == [f"🌗 开盘前预挂：BTC 15 分钟改成“减半继续”——它今天 23:20 到了当日止损线 $50，本来停到明天；现在它今天剩下的场次，每边从 80 份减到 50 份："
                         "只挂 49¢×10、47¢×20、45¢×20（已经撤掉的重新挂、重新排队，还没撤的不动；已有成交的档不动）。明天（北京时间 0 点以后）开场的场次照原份数。"], notes[1:]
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
    assert ctl.card_stops["BTC-15M"] == {"day": TODAY, "line": 52.0, "pnl": -55.0, "at": clock.ms, "half": True, "since": T, "keep": KEEPS} and notes[1:] == [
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


# --- rounds kept as placed under another ladder (PREOPEN_KEEP_PLACED): halved by their own levels, once, and their own come back -------------------------
KEEP = {"PREOPEN_KEEP_PLACED": "on"}


async def kept_as_placed() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(markets(NIGHT), **HALF, **db)
        api.unlisted = {slug("btc", NIGHT[1])}  # (23:45 is listed after the ladder has changed)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        old, near, far = rounds("btc", NIGHT[:1]), slug("btc", NIGHT[0]), slug("btc", NIGHT[2])
        assert [ctl.kept_how(ctl.ledger.rows[s]) for s in old] == ["", *["ladder"] * 4], old  # (the first level is the settings' still)
        assert ctl.frozen_window(near) and ctl.frozen_window(far) and len(active(ctl)) == 35
        first = {s: ids(ctl, [s]) for s in active(ctl)}
        # the settings' half is 49¢×10 and 44¢×40; a round placed as it was keeps the half of what it has — 00:00's, tomorrow's, all of it
        lose(ctl, clock)
        assert P.ladder_words(ctl.half_levels("BTC-15M")) == "49¢×10、44¢×40" and ctl.own_rounds("BTC-15M") == [near]
        assert notes == [half_note("BTC 15 分钟", "−$55.00", "$50", "它今天剩下的场次，每边从 80 份减到 50 份：留 49¢×10、44¢×40，另外 1 档撤掉（留下的单不动，排队位置还在；"
                                   "已有成交的档不动）。其中 1 场是按旧设置挂的，照它们自己的档位减半。明天（北京时间 0 点以后）开场的场次照原份数", how_all("BTC 15 分钟", "$55"))], notes
        ctl.manual_pause = "test"  # (all of them withdrawn then, and the settings' own again: no word of it)
        assert "其中" not in ctl.half_words("BTC-15M") and "恢复以后，它今天剩下的场次，每边从 80 份减到 50 份：按 49¢×10、44¢×40 挂。" in ctl.half_words("BTC-15M")
        ctl.manual_pause = ""
        await loop_until(ctl, lambda: len(api.removed) >= 4)
        assert sorted(api.removed) == ids(ctl, rounds("btc", NIGHT[:1], GONE)), (api.removed, ids(ctl, rounds("btc", NIGHT[:1], GONE)))
        assert ctl.half_window(near) == {0.49: 10, 0.47: 20, 0.45: 20} and rests(ctl, api, NIGHT[0]) == "49¢×10、47¢×20、45¢×20"
        assert rests(ctl, api, NIGHT[2]) == "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20" and ctl.due(clock.ms) == []
        assert [ctl.ledger.rows[s]["halved"] for s in rounds("btc", NIGHT[:1], GONE)] == [{"since": T, "ms": T, "back": "0", "own": True}] * 2
        # 23:45, listed since: the settings' half
        assert await quote_all(ctl) == (rounds("btc", NIGHT[1:2], (0, 2)), []) and rests(ctl, api, NIGHT[1]) == "49¢×10、44¢×40"
        assert [ctl.ledger.rows[s].get("trip") for s in rounds("btc", NIGHT[1:2], (0, 2))] == [T, T]
        await read_back(ctl, clock)
        assert ctl.frozen_window(near) and ctl.round_levels(near, "BTC-15M", NIGHT[0]) == {} and ctl.unplaced() == (0, 0, 0.0) and await quote_all(ctl) == ([], [])
        await finish(ctl)
        # another start, and one with another ladder still: the round rests as it was halved — no half of the half, nothing put on top of it
        for ladder in ("48x30,44x40", "48x30,47x5,43x60"):
            ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS=ladder, **KEEP)
            ctl.check_card_stops(clock.ms)
            assert ctl.halved_rounds == {near: T, slug("btc", NIGHT[1]): T} and ctl.due(clock.ms) == [] and notes == [], (ladder, ctl.halved_rounds)
            assert await quote_all(ctl) == ([], []) and rests(ctl, api, NIGHT[0]) == "49¢×10、47¢×20、45¢×20" and rests(ctl, api, NIGHT[1]) == "49¢×10、44¢×40"
            assert all(first[s] == ids(ctl, [s]) for s in rounds("btc", NIGHT[:1], KEPT)), "the very orders of the first start"
            if ladder == "48x30,44x40":
                await finish(ctl)
        # its line raised: the two levels the halving took come back, at the prices and sizes of their own ladder; 23:45's, never quoted, do not (nothing
        # says what they were) — each of them the old ladder's still (own), the next start's too
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        assert ctl.unplaced() == (1, 2, 2 * (0.48 * 10 + 0.46 * 20)), ctl.unplaced()
        assert await quote_all(ctl) == (rounds("btc", NIGHT[:1], GONE), []) and rests(ctl, api, NIGHT[0]) == "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"
        assert rests(ctl, api, NIGHT[1]) == "49¢×10、44¢×40" and ctl.unplaced() == (0, 0, 0.0) and ctl.due(clock.ms) == []
        back = [ctl.ledger.rows[s] for s in rounds("btc", NIGHT[:1], GONE)]
        assert all(x["own"] is True and "half" not in x and "trip" not in x and ctl.kept_how(x) == "ladder" for x in back), back
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40", **KEEP, PREOPEN_CARD_MAX_DAILY_LOSS_USD="60")
        ctl.check_card_stops(clock.ms)
        assert ctl.frozen_window(near) and ctl.due(clock.ms) == []
        # (23:45's is the ladder it was quoted by again: the settings', the level it never had quoted now)
        assert await quote_all(ctl) == (rounds("btc", NIGHT[1:2], [1]), []) and rests(ctl, api, NIGHT[1]) == "49¢×10、48¢×30、44¢×40"
        assert rests(ctl, api, NIGHT[0]) == "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"
        # ...and at the new line: half of its own again, the same three; the other start's mark says no other trip's
        lose(ctl, clock, -10.0, "s2")
        assert [p["slug"] for p in ctl.due(clock.ms)] == rounds("btc", NIGHT[:1], GONE) + rounds("btc", NIGHT[1:2], [1]) and ctl.card_half["BTC-15M"][2] == clock.ms > T
        await loop_until(ctl, lambda: len(api.removed) >= 6)
        assert [rests(ctl, api, at) for at in NIGHT[:2]] == ["49¢×10、47¢×20、45¢×20", "49¢×10、44¢×40"]
        assert ["own" in ctl.ledger.rows[s]["halved"] for s in rounds("btc", NIGHT[:1], GONE) + rounds("btc", NIGHT[1:2], [1])] == [True, True, False]
        # a new day: the day's rounds are not kept in memory for good
        assert set(ctl.half_windows) >= {near}
        clock.ms = bj(10, 0, 0, 1)
        ctl.check_card_stops(clock.ms)
        assert ctl.half_windows == {} == ctl.card_half
        await finish(ctl)


# --- ...one whose ladder is changed once it is on half; one of a level alone; one with a fill -----------------------------------------------------------
async def kept_and_changed_since() -> None:
    evening = markets(EVENING)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **KEEP, **db)
        await quote_all(ctl)
        lose(ctl, clock)
        assert await minutes(ctl, clock, 3) == [] and all(rests(ctl, api, at) == "49¢×10、47¢×20、45¢×20" for at in EVENING[1:])
        kept = {s: ids(ctl, [s]) for s in active(ctl) if s.startswith("btc")}
        await finish(ctl)
        # one level alone from now on, three times the size: what rests goes on as it was halved, never larger — through that start and another
        for _ in range(2):
            ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="", PREOPEN_SHARES="150", **KEEP)
            ctl.check_card_stops(clock.ms)
            assert notes == [] and P.ladder_words(ctl.half_levels("BTC-15M")) == "49¢×75"  # (no half of whole levels in it)
            assert await minutes(ctl, clock, 3) == [] and all(rests(ctl, api, at) == "49¢×10、47¢×20、45¢×20" for at in EVENING[1:])
            assert all(ids(ctl, [s]) == kept[s] for s in active(ctl) if s.startswith("btc"))
            await finish(ctl)
    # a level alone, 30 shares, kept as placed where the settings say 20 now: withdrawn, and quoted again at 15 — half of its own, not of theirs
    with tempfile.TemporaryDirectory() as folder:
        db, one = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **one}, **db)
        await quote_all(ctl)
        await finish(ctl)
        one["PREOPEN_SHARES"] = "20"
        ctl, api, clock, notes = next_start(api, clock, db, evening, **one, **KEEP)
        clock.ms = EVENING[0] - ctl.settings.timing("BTC-15M").entry_cutoff * 1000 - P.HALF_AGAIN_MS + 1000  # (22:30's has no time left for it)
        lose(ctl, clock)
        assert notes[0].count("其中 4 场是按旧设置挂的，照它们自己的档位减半。") == 1, notes
        assert [p["slug"] for p in ctl.due(clock.ms)] == rounds("btc", EVENING[1:], [0]) and ctl.half_window(slug("btc", EVENING[1])) == {0.49: 15}
        assert set(await minutes(ctl, clock, 3)) == set(rounds("btc", EVENING[1:], [0]))
        assert [rests(ctl, api, at) for at in EVENING] == ["49¢×30", *["49¢×15"] * 3] and ctl.due(clock.ms) == []
        again = [ctl.ledger.rows[s] for s in rounds("btc", EVENING[1:], [0])]
        assert all((x["half"], x["own"], x["trip"]) == ("30", True, ctl.card_half["BTC-15M"][2]) for x in again) and all(ctl.frozen_window(P.window_of(x)) for x in again)
        await finish(ctl)
        # another start: taken over at 15 as they rest; the line raised: 30 again, as they were placed
        ctl, api, clock, notes = next_start(api, clock, db, evening, **one, **KEEP)
        ctl.check_card_stops(clock.ms)
        assert await minutes(ctl, clock) == [] and rests(ctl, api, EVENING[2]) == "49¢×15"
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×30"] * 2 and [x.get("half") for x in ctl.ledger.rows.values() if x["phase"] == "active"] == [None] * len(active(ctl))
        await finish(ctl)
        # ...and the switch off: the settings' own, from the next start on
        ctl, api, clock, notes = next_start(api, clock, db, evening, **one, PREOPEN_CARD_MAX_DAILY_LOSS_USD="60")
        assert not any("own" in x for x in ctl.ledger.rows.values()) and ctl.frozen == {}
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×20"] * 2
        await finish(ctl)
    # a level with a fill stays, the other one comes back at half beside it (it was never quoted again)
    with tempfile.TemporaryDirectory() as folder:
        db, two = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_SHARES": "30", "PREOPEN_LEVELS": "48x120"}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **two}, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_SHARES="30", PREOPEN_LEVELS="48x100", **KEEP)
        fill(ctl, api, key_of(slug("btc", EVENING[1]), 1), "up", 10.0)
        fill(ctl, api, slug("btc", EVENING[2]), "down", 10.0)
        lose(ctl, clock)
        assert ctl.half_window(slug("btc", EVENING[1])) == {0.49: 15, 0.48: 60}
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15、48¢×120", "49¢×30、48¢×60", "49¢×15、48¢×60"]
        assert ctl.due(clock.ms) == [] and ctl.unplaced() == (0, 0, 0.0)
        await finish(ctl)


# --- ...what of a halved round as placed stands and what comes back, record by record (own_left), and the half of its own levels (half_window) ----------
async def record_by_record() -> None:
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    ladder, made = (("0.49", 10), ("0.48", 10), ("0.47", 20), ("0.46", 20), ("0.45", 20)), itertools.count(1)
    taken = lambda back="0", own=True: {"halved": {"since": T, "ms": T, "back": back, **({"own": True} if own else {})}}

    def put(*levels) -> str:
        """A round of these records: (level, what is other than closed, read to its end, with no fill, made before the halving)."""
        window = f"btc-updown-15m-9{next(made)}"
        for level, other in levels:
            other = {"price": ladder[level][0], "shares": str(ladder[level][1]), "phase": "closed", "accounted": True, "created_ms": T - 1000, "aside": "", "fill": 0.0, **other}
            row = {**settled("x", "BTC-15M", clock.ms, 0.0), "slug": key_of(window, level) + other.pop("aside"), "window": window, "level": level, "start_ms": NIGHT[0]}
            row["orders"]["up"]["filled"] = other.pop("fill")
            ctl.ledger.save({**row, **other})
        return window

    rests_, unread, filled = {"phase": "active", "accounted": False}, {"accounted": False}, {"fill": 3.0}
    three, two = [(0, rests_), (2, rests_), (4, rests_)], [(1, taken()), (3, taken())]
    back = {1: (D("0.48"), D(10)), 3: (D("0.46"), D(20))}
    one = lambda shares: {0: (D("0.49"), D(shares))}
    cases = [  # (the records; what own_left says while the card is on half; what it says once its line is raised)
        ("half of it stands", [*three, *two], (True, {}), (True, back)),
        ("what was taken not read to its end", [*three, *((level, {**mark, **unread}) for level, mark in two)], (True, {}), (True, back)),
        ("one more gone by another hand", [*three[:2], (4, {}), *two], (True, {}), (True, back)),
        ("...not read to its end", [*three[:2], (4, unread), *two], (True, {}), (True, {})),
        ("...with a fill, not read to its end", [*three[:2], (4, {**filled, **unread}), *two], (True, {}), (True, back)),
        ("all that stood filled and done", [(0, filled), (2, filled), (4, filled), *two], (False, {}), (True, back)),
        ("all that stood gone by another hand", [(0, {}), (2, {}), (4, {}), *two], (False, {}), (False, {})),
        ("...not read to its end", [(0, unread), (2, unread), (4, unread), *two], (True, {}), (True, {})),
        ("one of them filled, the others gone so", [(0, filled), (2, {}), (4, {}), *two], (False, {}), (False, {})),
        ("each level at half its shares, all taken", [(0, taken("5"))], (True, one(5)), (True, one(10))),
        ("...in a round of the settings'", [(0, taken("5", own=False))], (False, one(5)), (False, one(10))),
        ("one of its own quoted since", [(0, {**rests_, "created_ms": T + 5000, "own": True}), (2, {}), *two], (True, {}), (True, back)),
        ("one of the settings' quoted since", [(0, {**rests_, "created_ms": T + 5000}), (2, {}), *two], (False, {}), (True, back)),
        ("...or in the very instant of the halving", [(0, {**rests_, "created_ms": T}), (2, {}), *two], (True, {}), (True, back)),
        ("a place held by a record moved aside", [*three, (1, {"price": "0.50", "aside": "@7", **filled}), *two], (True, {}), (True, back)),
        ("...by one with a fill", [*three, (1, {"price": "0.50", **filled}), (1, {**taken(), "aside": "@7"}), (3, taken())], (True, {}), (True, {3: back[1], 5: back[3]})),
        ("...and the first level's gone: the next free one under it", [(0, {}), (2, {**rests_, "price": "0.44"}), (3, rests_), (2, {**taken(), "aside": "@7"})], (True, {}),
         (True, {1: (D("0.47"), D(20))})),
        ("...by one gone by another hand", [*three, (1, {"price": "0.50"}), (1, {**taken(), "aside": "@7"}), (3, taken())], (True, {}), (True, back)),
        ("a place held by another level", [(0, rests_), (1, {**rests_, "price": "0.44"}), (3, taken()), (2, {**taken(), "price": "0.48", "aside": "@7"})], (True, {}),
         (True, {2: (D("0.48"), D(20)), 3: (D("0.46"), D(20))})),
        ("...at the price of the one taken", [(0, rests_), (1, {**rests_, "price": "0.47", "created_ms": T + 5000, "own": True}), (2, taken()), (4, taken())], (True, {}),
         (True, {4: (D("0.45"), D(20))})),
        ("one of the two quoted again since", [*three, (1, {**taken(), "aside": "@0"}), (1, {**rests_, "created_ms": T + 5000, "own": True}), (3, taken())],
         (True, {}), (True, {3: back[3]})),
    ]
    windows = [put(*rows) for _, rows, _, _ in cases]
    lose(ctl, clock)
    assert ctl.cards_halved() == ["BTC 15 分钟"]
    for (name, _, half, _), window in zip(cases, windows):
        assert ctl.own_left(window) == half, (name, "on half", ctl.own_left(window))
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    for (name, _, _, whole), window in zip(cases, windows):
        assert ctl.own_left(window) == whole, (name, "let back", ctl.own_left(window))
    # the half of its own levels: of those resting, filled, on their way off the book and taken by the halving — not of one gone by another hand; at
    # their whole shares
    ten = lambda cents, **other: (0, {"price": f"0.{cents}", "shares": "10", "aside": f"@{cents}", **other})
    window = put(ten(49, **rests_), ten(48), ten(47, **filled), ten(46, **unread), ten(45, **taken()), ten(44, **rests_))
    assert ctl.half_window(window) == {0.49: 10, 0.46: 10, 0.44: 10}, ctl.half_window(window)
    window = put((0, {**rests_, "shares": "15", "half": "30"}), (1, {**rests_, "shares": "30"}), (2, {**rests_, "shares": "30"}))
    assert ctl.half_window(window) == {0.49: 30, 0.47: 30} and ctl.half_window(window) is ctl.half_window(window), "worked out once"
    # (a round with levels quoted while its card was on half: all it has is the half, but what the halving took — not with one quoted on the card's whole
    # size since, nor at half its level's shares)
    on, since, already, once_more = {**rests_, "trip": T}, {**rests_, "created_ms": T + 5000}, {0.49: 10, 0.47: 20, 0.45: 20}, {0.49: 10, 0.45: 20}
    for levels, half in (([(0, on), (2, on), (4, on)], already), ([(0, rests_), (2, on), (4, on)], already), ([(0, {**rests_, "created_ms": T}), (2, on), (4, on)], already),
                         ([(0, rests_), (1, taken(own=False)), (2, on), (4, on)], already), ([(0, rests_), (1, taken(own=False)), (2, rests_), (4, rests_)], {0.49: 10, 0.47: 20}),
                         ([(0, since), (2, on), (4, on)], once_more), ([(0, on), (2, on), (4, since)], once_more), ([(0, on), (2, {**on, "half": "40"})], {0.49: 5, 0.47: 20})):
        window = put(*levels)
        assert ctl.half_window(window) == half, (levels, ctl.half_window(window))
    assert ctl.half_window("btc-updown-15m-90000") == {}, "nothing of it"
    # (one at half its shares among what a start reads is not forgotten for a whole one read after it)
    ctl.small = False
    for row in ({"slug": "a", "window": "a", "trip": T, "half": "30"}, {"slug": "b", "window": "b", "trip": T}):
        assert ctl.halved_before(row, True) is False
    assert ctl.small and ctl.halved_rounds["a"] == ctl.halved_rounds["b"] == T
    await finish(ctl)


# --- ...one first quoted while its card was on half, its ladder changed since, the line raised and reached again: on half already, not once more -----------
async def quoted_on_half_and_kept() -> None:
    for another_start in (False, True):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
            ctl, api, clock, notes = controller(markets(NIGHT), **HALF, **db)
            api.unlisted = {slug("btc", NIGHT[1])}  # (23:45 is listed once the card is on half)
            await quote_all(ctl)
            lose(ctl, clock)
            await loop_until(ctl, lambda: len(api.removed) >= 4)
            await read_back(ctl, clock)
            api.unlisted, ctl.full_scan_ms = set(), 0
            await quote_all(ctl)
            assert [rests(ctl, api, at) for at in NIGHT[:2]] == ["49¢×10、47¢×20、45¢×20"] * 2
            await finish(ctl)
            ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40", **KEEP)
            old, late = slug("btc", NIGHT[0]), slug("btc", NIGHT[1])
            first = ids(ctl, rounds("btc", NIGHT[1:2], KEPT))
            for line, lost in ((60, "s2"), (70, "s3")):
                # raised: the first round whole again, by its own ladder; the other as it is — nothing says what else its ladder had
                set_lines(ctl, line)
                ctl.check_card_stops(clock.ms)
                await quote_all(ctl)
                assert [rests(ctl, api, at) for at in NIGHT[:2]] == ["49¢×10、48¢×10、47¢×20、46¢×20、45¢×20", "49¢×10、47¢×20、45¢×20"] and ctl.due(clock.ms) == []
                if another_start:
                    await finish(ctl)
                    ctl, api, clock, notes = next_start(api, clock, db, PREOPEN_LEVELS="48x30,44x40", **KEEP, PREOPEN_CARD_MAX_DAILY_LOSS_USD=str(line))
                    ctl.check_card_stops(clock.ms)
                    assert ctl.frozen_window(old) and ctl.frozen_window(late)
                # reached again: the first round is halved, the same two gone; the other is the half it was
                before = len(api.removed)
                lose(ctl, clock, -10.0, lost)
                assert ctl.cards_halved() == ["BTC 15 分钟"] and [p["slug"] for p in ctl.due(clock.ms)] == rounds("btc", NIGHT[:1], GONE), [p["slug"] for p in ctl.due(clock.ms)]
                await loop_until(ctl, lambda: len(api.removed) >= before + 4)
                await read_back(ctl, clock)
                assert await quote_all(ctl) == ([], []) and [rests(ctl, api, at) for at in NIGHT[:2]] == ["49¢×10、47¢×20、45¢×20"] * 2
                assert ids(ctl, rounds("btc", NIGHT[1:2], KEPT)) == first, "the very orders it was first quoted with"
            await finish(ctl)
    # ...and one whose first level was there before the card came to its line, its deeper ones (quoted near the start alone) since
    with tempfile.TemporaryDirectory() as folder:
        db, deep = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_DEEP_AHEAD_MINUTES": "30"}
        ctl, api, clock, notes = controller(markets(EVENING), now=E, **HALF, **deep, **db)
        await quote_all(ctl)
        lose(ctl, clock)
        assert rests(ctl, api, EVENING[2]) == "49¢×10"
        await minutes(ctl, clock, 13)
        assert rests(ctl, api, EVENING[2]) == "49¢×10、47¢×20、45¢×20" and rests(ctl, api, EVENING[3]) == "49¢×10"
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, rows=markets(EVENING), PREOPEN_LEVELS="48x30,44x40", **KEEP, **deep)
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        assert ctl.frozen_window(slug("btc", EVENING[2])) and ctl.due(clock.ms) == []
        lose(ctl, clock, -10.0, "s2")
        assert ctl.cards_halved() == ["BTC 15 分钟"] and ctl.due(clock.ms) == [], [p["slug"] for p in ctl.due(clock.ms)]
        await finish(ctl)


    # 1.155.57 (the outside audit of 12-30, P1-06): ...one quoted while its card was on half that is no other ladder's — all it has is in the new one — goes
    # by the new one's half, with PREOPEN_KEEP_PLACED as without: the mark of its halving, read off its records, kept its 30 shares where that half has 15
    for keep in ("on", "off"):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
            own = {"PREOPEN_SHARES": "30", "PREOPEN_DEEP_AHEAD_MINUTES": "30", "PREOPEN_KEEP_PLACED": keep}
            ctl, api, clock, notes = controller(markets(EVENING), now=E, **{**HALF, **own, "PREOPEN_LEVELS": "46x120,45x20,43x120,38x40"}, **db)
            api.unlisted = {slug("btc", at) for at in EVENING[2:]}
            await quote_all(ctl)
            lose(ctl, clock)
            await minutes(ctl, clock, 3)
            api.unlisted, ctl.full_scan_ms = set(), 0
            await minutes(ctl, clock, 1)
            assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×30、45¢×20、43¢×120", "49¢×30", "49¢×30"], [rests(ctl, api, at) for at in EVENING[1:]]
            assert ctl.ledger.rows[slug("btc", EVENING[3])]["trip"] == ctl.card_half["BTC-15M"][2]
            await finish(ctl)
            ctl, api, clock, notes = next_start(api, clock, db, rows=markets(EVENING), **own, PREOPEN_LEVELS="46x40,45x20,43x120")
            ctl.check_card_stops(clock.ms)
            assert P.ladder_words(ctl.half_levels("BTC-15M")) == "49¢×15、46¢×20、45¢×10、43¢×60" and not ctl.frozen_window(slug("btc", EVENING[3]))
            await minutes(ctl, clock, 3)
            assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×15"] * 2, (keep, [rests(ctl, api, at) for at in EVENING[1:]])
            assert ctl.due(clock.ms) == [] and ctl.unplaced()[1] == 0
            await finish(ctl)


# --- ...some of what a halved round kept taken off by another hand: the round stays its own ladder's while anything of it stands ------------------------
async def kept_in_part() -> None:
    evening = markets(EVENING)
    for how, lifted_first in (("website", False), ("website", True), ("pause", False), ("pause", True)):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
            ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
            await quote_all(ctl)
            await finish(ctl)
            ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
            lose(ctl, clock)
            await minutes(ctl, clock, 3)
            window = slug("btc", EVENING[2])
            assert rests(ctl, api, EVENING[2]) == "49¢×10、47¢×20、45¢×20" and ctl.kept_how(ctl.ledger.rows[window]) == "", "its first level is the settings' as well"
            gone = [key_of(window, 2), key_of(window, 4)]
            if how == "website":
                await taken_elsewhere(ctl, api, clock, *gone)
            else:  # (a pause let go of before it had got to the first level)
                ctl.manual_pause = "test"
                await ctl.cancel_many([ctl.ledger.rows[s] for s in gone], "到时撤单或真实交易暂停", free=True)
                ctl.manual_pause = ""
            assert [ctl.ledger.rows[s]["phase"] for s in gone] == ["closed"] * 2 and not any("halved" in ctl.ledger.rows[s] or ctl.ledger.rows[s].get("accounted") for s in gone)
            # the first level stands alone, the settings' own too: the round is still the old ladder's, nothing of the settings' is put beside it
            assert ctl.frozen_window(window) and ctl.own_left(window) == (True, {}) and ctl.round_levels(window, "BTC-15M", EVENING[2]) == {}
            if lifted_first:  # ...its line raised: nothing of it is quoted yet, those two not read to their end
                set_lines(ctl, 60)
                ctl.check_card_stops(clock.ms)
                assert ctl.own_left(window) == (True, {})
                await read_back(ctl, clock)
            else:
                await read_back(ctl, clock)
                assert btc_quoted(await minutes(ctl, clock, 2)) == [] and rests(ctl, api, EVENING[2]) == "49¢×10", how
                for _ in range(2):  # (two starts on, too: the records say whose round it is)
                    await finish(ctl)
                    ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
                    ctl.check_card_stops(clock.ms)
                    assert ctl.frozen_window(window) and btc_quoted(await minutes(ctl, clock)) == [] and rests(ctl, api, EVENING[2]) == "49¢×10", how
                set_lines(ctl, 60)
                ctl.check_card_stops(clock.ms)
            # what the halving took comes back, what the other hand took does not
            assert ctl.own_left(window) == (True, {1: (P.D("0.48"), P.D(10)), 3: (P.D("0.46"), P.D(20))}), (how, ctl.own_left(window))
            await minutes(ctl, clock, 2)
            assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×10、48¢×10、46¢×20", "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"], how
            await finish(ctl)
    # two of its levels taken off by the owner before its card comes to its line: half of the three it has — each at half its shares, no half of them being whole
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        await minutes(ctl, clock)
        await taken_elsewhere(ctl, api, clock, *(key_of(slug("btc", EVENING[2]), level) for level in (2, 4)))
        assert btc_quoted(await minutes(ctl, clock, 2)) == [] and rests(ctl, api, EVENING[2]) == "49¢×10、48¢×10、46¢×20"
        lose(ctl, clock)
        assert ctl.half_window(slug("btc", EVENING[2])) == {0.49: 5, 0.48: 5, 0.46: 10} and ctl.half_window(slug("btc", EVENING[3])) == {0.49: 10, 0.47: 20, 0.45: 20}
        await finish(ctl)
    # a level's place taken since by another of the round, moved up the ladder with a change of it: what comes back takes the next free ones, each its own
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="47x20,45x20,43x60", **KEEP)
        ctl.check_card_stops(clock.ms)
        window = slug("btc", EVENING[2])
        assert {p["level"]: P.pair_quote(p)[0] for p in ctl.ledger.window_rows(window) if p["phase"] == "active"} == {0: 0.49, 1: 0.47, 2: 0.45}
        assert ctl.frozen_window(window) and btc_quoted(await minutes(ctl, clock)) == [] and rests(ctl, api, EVENING[2]) == "49¢×10、47¢×20、45¢×20"
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        assert ctl.own_left(window) == (True, {3: (P.D("0.48"), P.D(10)), 4: (P.D("0.46"), P.D(20))}), ctl.own_left(window)
        await minutes(ctl, clock, 2)
        assert rests(ctl, api, EVENING[2]) == "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"
        await finish(ctl)
    # what comes back goes by its place, as the levels of any round do: the deeper ones once it is near (PREOPEN_DEEP_AHEAD_MINUTES)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", PREOPEN_DEEP_AHEAD_MINUTES="30", **KEEP)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        window, half = slug("btc", EVENING[3]), "49¢×10、47¢×20、45¢×20"
        assert rests(ctl, api, EVENING[3]) == half
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        assert ctl.own_left(window) == (True, {1: (P.D("0.48"), P.D(10)), 3: (P.D("0.46"), P.D(20))}), ctl.own_left(window)
        while clock.ms < EVENING[3] - 32 * 60_000:
            await minutes(ctl, clock)
            assert rests(ctl, api, EVENING[3]) == half, (EVENING[3] - clock.ms) / 60_000
        await minutes(ctl, clock, 4)
        assert rests(ctl, api, EVENING[3]) == "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"
        await finish(ctl)
    # one emptied by a pause, the settings' again, beside one that is not: half of the settings' size, and the whole of it later — not the size it had
    with tempfile.TemporaryDirectory() as folder:
        db, one = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **one}, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, **{**one, "PREOPEN_SHARES": "20"}, **KEEP)
        window = slug("btc", EVENING[2])
        await ctl.cancel_many([ctl.ledger.rows[window]], "到时撤单或真实交易暂停", free=True)
        await read_back(ctl, clock)
        lose(ctl, clock)
        assert "。其中 3 场是按旧设置挂的，照它们自己的档位减半。" in notes[-1], notes  # (the four but the one emptied)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15", "49¢×10", "49¢×15"]
        assert [(ctl.ledger.rows[slug("btc", at)]["half"], ctl.frozen_window(slug("btc", at))) for at in EVENING[1:]] == [("30", True), ("20", False), ("30", True)]
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×20", "49¢×30"]
        await finish(ctl)


# --- ...a round as placed goes back to the settings once something else has emptied it: a pause, a stop --------------------------------------------------
async def kept_no_longer() -> None:
    evening = markets(EVENING)
    for how in ("pause", "stopped"):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
            ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
            await quote_all(ctl)
            await finish(ctl)
            ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
            lose(ctl, clock)
            await minutes(ctl, clock, 3)
            assert rests(ctl, api, EVENING[2]) == "49¢×10、47¢×20、45¢×20" and ctl.frozen_window(slug("btc", EVENING[2]))
            if how == "pause":
                ctl.manual_pause = "test"
            else:
                set_halves(ctl)
                ctl.check_card_stops(clock.ms)
            assert {p["slug"] for p in ctl.due(clock.ms) if p["slug"].startswith("btc")} >= set(rounds("btc", EVENING[2:], KEPT))
            await loop_until(ctl, lambda: not ctl.due(clock.ms) and not ctl.settling)
            assert not any("halved" in ctl.ledger.rows[s] for s in rounds("btc", EVENING[2:], KEPT)), "no mark of the halving on what a pause or a stop withdraws"
            clock.ms += 60_000
            await loop_until(ctl, lambda: not ctl.due(clock.ms) and not ctl.settling)
            assert not ctl.frozen_window(slug("btc", EVENING[2])) and rests(ctl, api, EVENING[2]) == ""
            if how == "pause":
                ctl.manual_pause = ""
                assert ctl.card_half and set(await minutes(ctl, clock)) >= set(rounds("btc", EVENING[2:], (0, 2)))
            else:
                set_halves(ctl, "BTC-15M")
                ctl.check_card_stops(clock.ms)
                assert set(await minutes(ctl, clock)) >= set(rounds("btc", EVENING[2:], (0, 2)))
            assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×10、44¢×40"] * 2, how  # (the settings' half)
            await finish(ctl)


    # its line raised, what comes back waiting its turn as a pause takes the rest of the round: it is the settings' then, and what waited is not sent
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        ctl.full_scan_ms = 0
        await ctl.discover()
        window = slug("btc", EVENING[2])
        assert sorted((c["slug"], c["own"]) for _, _, c in ctl.queue._queue if c["window"] == window) == [(key_of(window, 1), True), (key_of(window, 3), True)]
        ctl.manual_pause = "test"
        await ctl.cancel_many([ctl.ledger.rows[key_of(window, level)] for level in KEPT], "到时撤单或真实交易暂停", free=True)
        ctl.manual_pause = ""
        await read_back(ctl, clock)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×10、48¢×30、44¢×40", "49¢×10、48¢×10、47¢×20、46¢×20、45¢×20"], rests(ctl, api, EVENING[2])
        await finish(ctl)
    # ...as one of them is on its way out already, past that look: it is its own ladder's round still, and nothing of the settings' is put beside it
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        ctl.full_scan_ms = 0
        await ctl.discover()
        window, signed_in = slug("btc", EVENING[2]), api.ensure_auth
        item = next(c for _, _, c in ctl.queue._queue if c["slug"] == key_of(window, 1))

        async def meanwhile():
            ctl.frozen.pop(window)
            await signed_in()

        api.ensure_auth = meanwhile
        ctl.account_at = clock.ms
        assert await ctl.place_pair(item) == "" and window in ctl.frozen, "the round's again, by the pair just sent"
        api.ensure_auth = signed_in
        assert ctl.frozen_window(window) and P.pair_quote(ctl.ledger.rows[key_of(window, 1)]) == (0.48, 10.0)
        await finish(ctl)
    # the setting switched off and on again: its rounds are the settings' from then on — the records say so in the file as well
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
        await quote_all(ctl)
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **KEEP)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        assert sum(bool((p.get("halved") or {}).get("own")) for p in ctl.ledger.rows.values()) == 8
        await finish(ctl)
        for keeps in ({}, KEEP):
            ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x30,44x40", **keeps)
            assert not any((p.get("halved") or {}).get("own") for p in ctl.ledger.rows.values()) and not ctl.frozen_window(slug("btc", EVENING[2])), keeps
            await finish(ctl) if not keeps else None
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×10、44¢×40"] * 2, rests(ctl, api, EVENING[2])
        await finish(ctl)


# --- the ladder changed the same day, nothing kept as placed: what stays of the half are the very orders; none is bid beside its own fill ---------------
async def changed_the_same_day() -> None:
    evening, half = markets(EVENING), "49¢×10、47¢×20、45¢×20"
    btc = lambda names: sorted(s for s in names if s.startswith("btc"))  # (the other card, not on half, is quoted at the new ladder whole)
    for ladder in ("48x10,47x20,46x20,45x20,44x20", "48x12,47x20,46x20,45x20", "48x10,47x20,46x20,45x20,44x20,43x30"):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
            ctl, api, clock, notes = controller(evening, now=E, **HALF, **db)
            await quote_all(ctl)
            lose(ctl, clock)
            await minutes(ctl, clock, 3)
            kept = {p["orders"]["up"]["id"] for s, p in ctl.ledger.rows.items() if s.startswith("btc") and p["phase"] == "active"}
            await finish(ctl)
            ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS=ladder)
            ctl.check_card_stops(clock.ms)
            assert btc(await minutes(ctl, clock, 3)) == [] and all(rests(ctl, api, at) == half for at in EVENING[1:]), (ladder, rests(ctl, api, EVENING[2]))
            assert rests(ctl, api, EVENING[2], "eth") == "49¢×10、" + ladder.replace("x", "¢×").replace(",", "、"), rests(ctl, api, EVENING[2], "eth")
            assert {p["orders"]["up"]["id"] for s, p in ctl.ledger.rows.items() if s.startswith("btc") and p["phase"] == "active"} <= kept, ladder
            await finish(ctl)
    # a level put in above them: they move down the ladder with their orders, and none that was withdrawn comes back in their stead
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, "PREOPEN_LEVELS": "47x10,46x20,45x20,44x20"}, **db)
        await quote_all(ctl)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        assert rests(ctl, api, EVENING[2]) == "49¢×10、46¢×20、44¢×20"
        kept = ids(ctl, btc(active(ctl)))
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_LEVELS="48x10,47x10,46x20,45x20,44x20")
        ctl.check_card_stops(clock.ms)
        assert list(ctl.half_levels("BTC-15M")) == [0, 3, 5] == sorted({int(ctl.ledger.rows[s]["level"]) for s in btc(active(ctl))})
        assert btc(await minutes(ctl, clock, 2)) == [] and rests(ctl, api, EVENING[2]) == "49¢×10、46¢×20、44¢×20"
        assert set(ids(ctl, btc(active(ctl)))) <= set(kept)
        await finish(ctl)
    # 1.155.57 (the outside audit of 12-30, P2-03): ...put in on top of them all, the deeper levels quoted near the start alone: the first of the half is the
    # one a round farther off rests with. None is, it had no order at all until it came near
    with tempfile.TemporaryDirectory() as folder:
        db, deep = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_DEEP_AHEAD_MINUTES": "30"}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **deep, "PREOPEN_PRICE_CENTS": "48", "PREOPEN_LEVELS": "47x10,46x10,45x10"}, **db)
        await quote_all(ctl)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["48¢×10、46¢×10", "48¢×10", "48¢×10"], [rests(ctl, api, at) for at in EVENING[1:]]
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, **deep, PREOPEN_PRICE_CENTS="49", PREOPEN_LEVELS="48x10,47x10,46x10,45x10")
        ctl.check_card_stops(clock.ms)
        assert P.ladder_words(ctl.half_levels("BTC-15M")) == "48¢×10、46¢×10" and list(ctl.half_levels("BTC-15M")) == [1, 3]
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["48¢×10"] * 2 and ctl.unplaced()[1] == 0, [rests(ctl, api, at) for at in EVENING[1:]]
        assert rests(ctl, api, EVENING[2], "eth") == "49¢×10", "the first of a whole ladder, as ever"
        while EVENING[2] - clock.ms > 20 * 60_000:
            await minutes(ctl, clock, 1)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["48¢×10、46¢×10", "48¢×10"], [rests(ctl, api, at) for at in EVENING[2:]]
        # let back: the ladder's first in both, the deeper ones where the start is near
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 2)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×10、48¢×10、47¢×10、46¢×10、45¢×10", "49¢×10、48¢×10"], [rests(ctl, api, at) for at in EVENING[2:]]
        await finish(ctl)
    # every level at half its shares, and one put in: the others rest on, the new one is quoted at half as well — and none beside its own fill,
    # filled at half of its level's shares or before its card went on half
    with tempfile.TemporaryDirectory() as folder:
        db, two = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}, {"PREOPEN_SHARES": "30", "PREOPEN_LEVELS": "47x200"}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **two}, **db)
        await quote_all(ctl)
        fill(ctl, api, key_of(slug("btc", EVENING[3]), 1), "up", 20.0)  # (before: at 200)
        lose(ctl, clock)
        assert ctl.card_stops["BTC-15M"]["keep"] == []
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15、47¢×100", "49¢×15、47¢×100", "49¢×15、47¢×200"]
        fill(ctl, api, key_of(slug("btc", EVENING[2]), 1), "down", 7.0)  # (since: at 100)
        kept = ids(ctl, btc(active(ctl)))
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_SHARES="30", PREOPEN_LEVELS="48x40,47x200")
        ctl.check_card_stops(clock.ms)
        assert P.ladder_words(ctl.half_levels("BTC-15M")) == "49¢×15、48¢×20、47¢×100"
        await minutes(ctl, clock, 4)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15、48¢×20、47¢×100"] * 2 + ["49¢×15、48¢×20、47¢×200"], [rests(ctl, api, at) for at in EVENING[1:]]
        assert set(ids(ctl, [s for s in btc(active(ctl)) if P.pair_quote(ctl.ledger.rows[s])[0] != 0.48])) <= set(kept), "each 47¢ the order it was: moved down, not bid again"
        await finish(ctl)
    # ...one whose other side the owner has taken off the book: 47¢ is not bid again under its new place either, on half or let back. 1.155.56: that
    # record holds its price, no longer the place 48¢ was put in at — quoted in those rounds as in the others
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = controller(evening, now=E, **{**HALF, **two}, **db)
        await quote_all(ctl)
        fill(ctl, api, key_of(slug("btc", EVENING[3]), 1), "up", 20.0)
        lose(ctl, clock)
        await minutes(ctl, clock, 3)
        fill(ctl, api, key_of(slug("btc", EVENING[2]), 1), "down", 7.0)
        await taken_elsewhere(ctl, api, clock, *(key_of(slug("btc", at), 1) for at in EVENING[2:]))
        await minutes(ctl, clock, 2)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15、47¢×100", "49¢×15", "49¢×15"]
        await finish(ctl)
        ctl, api, clock, notes = next_start(api, clock, db, evening, PREOPEN_SHARES="30", PREOPEN_LEVELS="48x40,47x200")
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[1:]] == ["49¢×15、48¢×20、47¢×100", "49¢×15、48¢×20", "49¢×15、48¢×20"], [rests(ctl, api, at) for at in EVENING[1:]]
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        await minutes(ctl, clock, 3)
        assert [rests(ctl, api, at) for at in EVENING[2:]] == ["49¢×30、48¢×40"] * 2, [rests(ctl, api, at) for at in EVENING[2:]]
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
    # (its round as placed under another ladder: neither, on half or not — the owner's own withdrawal there is not made good)
    ctl.frozen_window = lambda window: ctl.frozen.get(window) is not None
    ctl.frozen[slug("btc", NIGHT[1])] = {"x"}
    assert [fate(NIGHT[1], level) for level in range(5)] == ["kept"] * 5 and fate(NIGHT[2], 1) == "soon"
    await finish(ctl)


# --- the whole mode stopped as a card comes to its line, or is let back: nothing is quoted now, and it is not said to be -------------------------------
async def the_whole_stopped() -> None:
    each = {**HALF, "PREOPEN_LEVELS": "", "PREOPEN_SHARES": "30"}
    tail = "。明天（北京时间 0 点以后）开场的场次照原份数"
    for env, words, back in ((HALF, "它今天剩下的场次，每边从 80 份减到 50 份：按 49¢×10、47¢×20、45¢×20 挂", "恢复原来的份数，撤掉的档，场次还没到“距开场不足几秒不再新挂”的会重新挂"),
                             (each, "它今天剩下的场次，每边从 30 份减到 15 份：按 49¢×15 挂", None)):
        ctl, api, clock, notes = controller(markets(NIGHT), **env, PREOPEN_MAX_DAILY_LOSS_USD="50")
        await quote_all(ctl)
        lose(ctl, clock)  # (the mode's own line with the card's)
        ctl.check_loss_stop(clock.ms)
        assert ctl.withdrawing() and notes[0] == half_note("BTC 15 分钟", "−$55.00", "$50", "不单独停它；不过预挂现在整个停着，什么都不挂，恢复以后，" + words + tail,
                                                           how_all("BTC 15 分钟", "$55")), notes[0]
        set_lines(ctl, 60)
        ctl.check_card_stops(clock.ms)
        near = -(-(ctl.settings.timing("BTC-15M").entry_cutoff * 1000 + P.HALF_AGAIN_MS) // 60_000)
        assert notes[-1] == ("▶️ 开盘前预挂：BTC 15 分钟的止损已解除——这张卡的当日止损线现在是 $60，它今天预挂已结算 −$55.00；"
                             + (back or f"恢复原来的份数：今天按一半挂着的，撤掉后按原来的份数重新挂（要两三分钟，重新排队；{near} 分钟内开场的、已有成交的不动）")
                             + "——不过预挂现在整个停着，恢复以后才挂。这张卡今天再亏到 −$60.00 会再减半"), notes[-1]
        # picked with it stopped: the same words, for the card that was to stop till tomorrow
        set_halves(ctl)
        lose(ctl, clock, -10.0, "s2")
        set_halves(ctl, "BTC-15M")
        ctl.check_card_stops(clock.ms)
        assert notes[-1].endswith("本来停到明天；现在不单独停它；不过预挂现在整个停着，什么都不挂，恢复以后，" + words + tail + "。"), notes[-1]
        await finish(ctl)
    # at the smallest order, and the whole stopped
    ctl, api, clock, notes = controller(markets(NIGHT), **{**each, "PREOPEN_SHARES": "3"}, PREOPEN_MAX_DAILY_LOSS_USD="50")
    lose(ctl, clock)
    assert "没法再减，今天照原样挂——不过预挂现在整个停着，恢复以后才挂；别的卡照常。" in notes[0], notes[0]
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    assert "；它本来就没减（每档已经是最小份数），照原样挂——不过预挂现在整个停着，恢复以后才挂。这张卡今天" in notes[-1], notes[-1]
    await finish(ctl)
    # (a card that stops says what it always did, the mode stopped or not)
    ctl, api, clock, notes = controller(markets(NIGHT), **{**HALF, "PREOPEN_HALVE_MARKETS": "none"}, PREOPEN_MAX_DAILY_LOSS_USD="50")
    lose(ctl, clock)
    assert notes == [stop_note("BTC 15 分钟", "−$55.00", "$50", how_all("BTC 15 分钟", "$55"))], notes
    set_lines(ctl, 60)
    ctl.check_card_stops(clock.ms)
    assert notes[1:] == [lift_note("BTC 15 分钟", "$60", "−$55.00", again="−$60.00")], notes[1:]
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
    # (the page's figures: to the cent)
    ctl, api, clock, notes = controller(markets(NIGHT), **HALF)
    ctl.ledger.save(settled("a", "BTC-15M", clock.ms, -60.126))
    ctl.check_card_stops(clock.ms)
    assert ctl.card_day() == {"pnl": {"BTC-15M": -60.13}, "stops": {"BTC-15M": {"at": clock.ms, "pnl": -60.13, "line": 50.0, "half": True}}}, ctl.card_day()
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
    # ...the mode's own line reached as well: nothing of them is quoted till that is lifted, and it is said so
    was, r.config = r.config, dataclasses.replace(r.config, preopen_max_daily_loss_usd=100.0)
    ctl.check_loss_stop(now)
    assert ctl.withdrawing()
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert "；开盘前预挂的 BTC 15 分钟、ETH 5 分钟 等预挂恢复以后，今天按约一半份数挂（到了这张卡的当日止损线：把它的线改大就恢复原份数，不改的话北京时间 0 点恢复）。" in reply, reply
    r.config = was
    ctl.check_loss_stop(now)
    assert ctl.withdrawing() == ""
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
  for (const stem of ['BTC15', 'ETH5', 'BNB15', 'BTC5', 'ETH15', 'BNB5'])
    r.table[stem] = await page.$eval('#cardlines .cl-row[data-key="PREOPEN_' + stem + '_MAX_DAILY_LOSS_USD"]', e => [e.className, e.querySelector('.cl-now').textContent, getComputedStyle(e).backgroundColor]);
  await page.click('#cardlines .cl-row[data-key="PREOPEN_BTC15_MAX_DAILY_LOSS_USD"] .badge.tip');
  r.tip = await page.$eval('#toast', e => e.textContent);
  await page.click('#cardlines .cl-row[data-key="PREOPEN_BNB5_MAX_DAILY_LOSS_USD"] .badge.tip');
  r.least = await page.$eval('#toast', e => e.textContent);
  const card = '#cards .set[data-key="PREOPEN_HALVE_MARKETS"]';
  const lit = () => page.$$eval(card + ' button.opt.sel', bs => bs.map(b => b.textContent));
  r.chips = await lit();
  r.title = await page.$eval(card + ' .ttl', e => e.textContent);
  r.below = await page.evaluate(sel => document.querySelector(sel).getBoundingClientRect().top - document.querySelector('#cardlines').getBoundingClientRect().bottom, card);
  r.over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  if (wide === '1280') {  // a chip pressed: saved at once (the card stopped today goes on with half from the server's next look)
    await page.click(card + ' button.opt[data-v="bnb"]');
    await page.waitForFunction(sel => document.querySelectorAll(sel).length === 5, card + ' button.opt.sel', { timeout: 15000 });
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
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50", PREOPEN_MARKETS="btc,eth,bnb,btc5,eth5,bnb5",
                 PREOPEN_LEVELS=LADDER, PREOPEN_HALVE_MARKETS="btc,eth5,btc5,bnb5", WEB_CONTROL_KEY=key,
                 PREOPEN_OWN_MARKETS="bnb5", PREOPEN_BNB5_SHARES="3", PREOPEN_BNB5_DEEP_LEVELS="none")  # (BNB 5 分钟: Predict's smallest order, nothing to halve)
    await r.live_prepare()
    ctl = r.preopen = P.Controller(r)
    now = r.market.now_ms()
    for card, pnl in (("BTC-15M", -55.0), ("ETH-5M", -30.0), ("BNB-15M", -51.0), ("BNB-5M", -52.0)):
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
        assert today.endswith("；每张卡各自的当日止损线 $50（今天已停 BNB 15 分钟：只停这几张，改大它的线就恢复）（今天减半 BTC 15 分钟：预挂现在停着，恢复以后按约一半份数挂）"), today
        assert ("\n\n开盘前预挂的 BNB 15 分钟 也不会因此恢复——" in page["ask"]
                and "\n\n开盘前预挂的 BTC 15 分钟 今天到了自己的当日止损线，仍按约一半份数挂：把它的线改大就恢复原份数，不改的话北京时间 0 点恢复。" in page["ask"]), page["ask"]
        assert page["head"] == "按市场设置6 张在挂 · 今天已停 1 张 · 今天减半 1 张", page["head"]
        assert {stem: (kind, now) for stem, (kind, now, _) in page["table"].items()} == {
            "BTC15": ("cl-row half tick", "线 $50跟所有卡已减半 10:00（线 $50） ⓘ"), "BNB15": ("cl-row stop tick", "线 $50跟所有卡已停 10:00（线 $50） ⓘ"),
            "ETH5": ("cl-row tick", "线 $50跟所有卡再亏 $20 减半"), "BTC5": ("cl-row tick", "线 $50跟所有卡到线减半"), "ETH15": ("cl-row tick", "线 $50跟所有卡"),
            "BNB5": ("cl-row half tick", "线 $50跟所有卡到线了 10:00（线 $50） ⓘ")}, page["table"]
        colours = {stem: colour for stem, (_, _, colour) in page["table"].items()}
        assert len({colours["BTC15"], colours["BNB15"], colours["ETH5"]}) == 3 and colours["ETH5"] == colours["ETH15"], colours
        assert page["tip"].removesuffix("×") == ("今天亏到这张卡的当日止损线，今天剩下的场次按约一半份数挂。要今天恢复原份数：把它的线调大（大过今天已亏的 −$55.00），"
                                                 "或选“不停这张卡”；想让它今天停：在下面“到线后减半继续的卡”里点灭它"), page["tip"]
        assert page["least"].removesuffix("×") == ("今天亏到这张卡的当日止损线：它每档已经是 Predict 收的最小份数，没法再减，今天照原样挂。想让它今天停：在下面“到线后减半继续的卡”里点灭它"), page["least"]
        assert page["chips"] == ["BTC", "BTC 5分", "ETH 5分", "BNB 5分"] and page["title"].startswith("到线后减半继续的卡当前 btc,btc5,eth5,bnb5"), (page["chips"], page["title"])
        assert page["below"] >= 0 and page["over"] <= 0, (page["below"], page["over"])
    assert seen["after"] == ["BTC", "BNB", "BTC 5分", "ETH 5分", "BNB 5分"], seen["after"]
    assert picked == ({"BTC-15M", "BNB-15M", "BTC-5M", "ETH-5M", "BNB-5M"}, True, ["BNB 15 分钟", "BTC 15 分钟"], []), picked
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
    await lifted_on_its_way()
    await changed_while_it_is_read()
    await a_round_at_once()
    await a_fill_stays()
    await a_single_level()
    await across_a_restart()
    await picked_and_let_go()
    await lifted()
    await the_next_day()
    await kept_as_placed()
    await kept_and_changed_since()
    await record_by_record()
    await quoted_on_half_and_kept()
    await kept_in_part()
    await kept_no_longer()
    await changed_the_same_day()
    await taken_off_meanwhile()
    await the_whole_stopped()
    await the_line()
    await the_bot()
    await browser_check()


asyncio.run(main())
print("PREOPEN_HALVE_OK")
