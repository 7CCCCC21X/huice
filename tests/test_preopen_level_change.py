"""1.155.56 — a level taken out of the ladder, or put back, where one side of it has filled (the owner, 12-30: "下一版修").

A pair one side of which has filled rests on with the other whatever the ladder says (1.155.10). With its level taken out it kept the
place in the ladder as well (since 1.154.95, relevel): the level below belongs there now, was not moved, was pushed off its own place by
the next one and withdrawn — 47¢ taken out, and 46¢ was gone from every round with a fill at 47¢, until 47¢ was put back. And where 46¢ had
a fill too, it was quoted a second time beside it once 47¢ was back: the record that had stepped aside (key@attempt) was no hold on its
price. Now a fill holds its own price in its round, whatever name its record goes by, and no place of the ladder:

- the levels an edit leaves as they were keep their orders, the rounds with a fill included; the filled pair's other side rests on;
- a price that rests or has filled in a round is not bid there again — taken out and put back, with other shares, at another place;
- the level that belongs on a filled one's place is quoted there. But one: a level given a price the round never had, in the place of one
  that has filled, is not quoted in that round, as ever;
- a level withdrawn on a place it had moved to is quoted again once the ladder is put back: it was signed as the very order withdrawn
  before, taken for it and never sent (a slip as old as relevel);
- with PREOPEN_KEEP_PLACED on, a round where one side rests of a level the ladder has no more stays as placed like the others.

Nothing here is about a ladder left as it is. The last part draws edits, fills, withdrawals, pauses and restarts at random and checks the
rules after each step; more of them: python tests/test_preopen_level_change.py FIRSTSEED COUNT STEPS

Run: python tests/test_preopen_level_change.py
"""
import asyncio
import collections
import contextlib
import dataclasses
import json
import logging
import pathlib
import random
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)

# (the card stop's own rig: a crypto card, a Monday, the fake exchange — its helpers alone, none of its tests)
_src = (ROOT / "tests" / "test_preopen_card_stop.py").read_text(encoding="utf-8").split("\n# --- the settings")[0]
CS = {"__file__": str(ROOT / "tests" / "test_preopen_card_stop.py")}
exec(compile(_src, "test_preopen_card_stop_head", "exec"), CS)
P, L, tp, controller, slug, finish, quote_all, loop_until, bj = (CS[k] for k in ("P", "L", "tp", "controller", "slug", "finish", "quote_all", "loop_until", "bj"))
logging.disable(logging.CRITICAL)
P.CANCEL_TURN_S = 0.004  # (the cancellation loop's pause between two looks: nothing here is about its length)

NOW = bj(9, 12, 20)
STARTS = [NOW + 600_000 + k * 900_000 for k in range(16)]  # 12:30 to 16:15
ENV = {"PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "300", "PREOPEN_PRICE_CENTS": "49", "PREOPEN_SHARES": "10", "PREOPEN_DEEP_AHEAD_MINUTES": "0",
       "LIVE_MAX_ORDER_USD": "1000", "LIVE_MAX_OPEN_USD": "9000000"}


class Desk:
    """The mode on one file and one exchange, over any number of starts: a minute a turn, as its loops run it."""

    def __init__(self, folder: str, starts: list[int], rounds: list[int] | None = None, **env):
        self.rounds = starts if rounds is None else rounds  # (the ones a test is about; those before them are there as on any day)
        self.db, self.starts, self.env = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}, starts, {**ENV, **env}
        self.markets = [tp.market("btc", at, 100 + k) for k, at in enumerate(starts)]
        self.ctl = self.api = self.clock = None
        self.paused, self.asked = False, []

    async def start(self, **env) -> "P.Controller":
        """A setting saved (or nothing but a restart): the next controller on the same records, the same exchange; its adopt run."""
        now, rows, sent = (self.clock.ms, self.api.rows, self.api.sent) if self.ctl else (NOW, {}, [])
        if self.ctl:
            self.ctl.keep_on_stop = True
            await self.ctl.on_stop()
            await finish(self.ctl)
        self.env.update(env)
        self.ctl, self.api, self.clock, self.notes = controller(self.markets, now=now, **self.env, **self.db)
        self.ctl.balance, self.api.rows, self.api.sent = 1e9, rows, sent
        self.ctl.adopt()
        self.ctl.check_card_stops(self.clock.ms)
        return self.ctl

    def busy(self) -> list[str]:
        """What is under way but the waits for a round's result."""
        return [k for k in self.ctl.settling if not k.startswith("settle:")]

    async def minutes(self, n: int) -> list[str]:
        """The pairs looked at, what is due withdrawn, the last records read, the rounds quoted. What was quoted of ``rounds``, by record key."""
        ctl, api, clock, out = self.ctl, self.api, self.clock, []
        for _ in range(n):
            ctl.listed_ids, ctl.account_at = {r["id"] for r in api.rows.values() if r["status"] == "OPEN"}, clock.ms
            for pair in [p for p in ctl.ledger.rows.values() if p["phase"] == "active"]:
                await ctl.monitor_pair(pair)
            for _ in range(3):
                if ctl.due(clock.ms):
                    await loop_until(ctl, lambda: not ctl.due(clock.ms) and not self.busy())
            for p in list(ctl.ledger.rows.values()):
                if not p.get("accounted") and p["phase"] != "active" and int(p.get("retry_ms") or 0) <= clock.ms and p["start_ms"] > clock.ms + 60_000:
                    ctl.bookkeep(p)
                    ctl.launch_reconcile(p)
            await asyncio.gather(*[task for k, task in list(ctl.settling.items()) if not k.startswith("settle:")], return_exceptions=True)
            if not self.paused:
                out += (await quote_all(ctl))[0]
            clock.ms += 60_000
        return [name for name in out if name.partition("#")[0] in {slug("btc", at) for at in self.rounds}]

    def of(self, at: int) -> list[dict]:
        return [p for p in self.ctl.ledger.rows.values() if P.window_of(p) == slug("btc", at)]

    def open_ids(self, pair: dict) -> list[str]:
        book = {r["id"]: r["status"] for r in self.api.rows.values()}
        return [o["id"] for o in pair["orders"].values() if o.get("id") and book.get(o["id"]) == "OPEN"]

    def rests(self, at: int) -> dict[float, tuple[str, tuple[str, ...]]]:
        """What rests of a round: by price in cents, its record's place ("" the first, "#2", "#2@0") and its open orders' ids (not one filled on
        both sides: active still, nothing of it on the book)."""
        return {round(P.pair_quote(p)[0] * 100, 2): (p["slug"][len(slug("btc", at)):], ids) for p in self.of(at) if p["phase"] == "active" and (ids := tuple(self.open_ids(p)))}

    def places(self, at: int) -> dict[float, str]:
        return {cents: place for cents, (place, _) in self.rests(at).items()}

    def take(self, at: int, cents: float, *sides: str, part: bool = False, off: bool = False) -> None:
        """A level's bids taken on Predict, whole (``part``: a fifth, the rest left on the book; ``off``: a fifth, the rest withdrawn there)."""
        pair = next(p for p in self.of(at) if p["phase"] == "active" and round(P.pair_quote(p)[0] * 100, 2) == cents)
        for side in sides:
            row = self.api.rows[pair["orders"][side]["hash"]]
            whole = not part and not off
            row.update(amountFilled=row["amount"] if whole else str(int(row["amount"]) // 5), status="FILLED" if whole else "CANCELLED" if off else "OPEN")

    def bids(self, at: int) -> collections.Counter:
        """The round's bids that rest or have filled, by side and price in cents — on the exchange, whatever the records say."""
        out: collections.Counter = collections.Counter()
        for p in self.of(at):
            for side, o in p["orders"].items():
                row = self.api.rows.get(o["hash"])
                if row and (row["status"] == "OPEN" or int(row["amountFilled"]) > 0):
                    out[(side, round(P.pair_quote(p)[0] * 100, 2))] += 1
        return out

    def once(self) -> None:
        """Nothing bid twice, in any round; the exchange's book is the records'; memory and file hold the same."""
        for at in self.starts:
            assert all(n == 1 for n in self.bids(at).values()), (at, self.bids(at))
        live = {i for p in self.ctl.ledger.rows.values() if p["phase"] == "active" for i in self.open_ids(p)}
        assert live == {r["id"] for r in self.api.rows.values() if r["status"] == "OPEN"}, "every open order an active record's"
        on_disk = {name: json.loads(body) for name, body in self.ctl.ledger.conn.execute("SELECT slug, body FROM pairs")}
        assert {k: (r["phase"], r["level"], r["attempt"]) for k, r in on_disk.items()} == \
               {k: (r["phase"], r["level"], r["attempt"]) for k, r in self.ctl.ledger.rows.items()}


@contextlib.asynccontextmanager
async def desk(levels: str, rounds: int = 3, **env):
    """The mode with these deeper levels under 49¢, every round's of them resting."""
    with tempfile.TemporaryDirectory() as folder:
        d = Desk(folder, STARTS[:2 + rounds], STARTS[2:2 + rounds], PREOPEN_LEVELS=levels, **env)
        await d.start()
        await d.minutes(2)
        deep = [float(x.split("x")[0]) for x in levels.split(",")]
        assert all(list(d.places(at)) == [49, *deep] for at in d.rounds), [d.places(at) for at in d.rounds]
        yield d
        d.once()
        await finish(d.ctl)


LADDER = "48x20,47x30,46x40,45x50"
WIDE = "47x20,45x30,43x40,41x50"  # (room for a level between two)


# --- a level with one side filled taken out, and put back ------------------------------------------------------------------------------
async def one_side_filled() -> None:
    async with desk(LADDER) as d:
        filled, both, plain = d.rounds
        d.take(filled, 47, "down")                      # 47¢: one side
        d.take(both, 47, "up"); d.take(both, 46, "up")  # 47¢ and 46¢: one side of each
        assert await d.minutes(1) == []
        before = {at: d.rests(at) for at in d.rounds}
        assert before[filled][47][1] == (d.ctl.ledger.rows[slug("btc", filled) + "#2"]["orders"]["up"]["id"],), "its other side rests on"
        ctl = await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")  # 47¢ taken out
        assert (ctl.relevelled, ctl.ledger.levels_moved) == (10, 12), "46¢ and 45¢ of all five rounds moved up; two filled pairs out of their way"
        assert await d.minutes(4) == [], "nothing quoted"
        for at in (filled, both):
            now = d.rests(at)
            assert {c: ids for c, (_, ids) in now.items()} == {c: ids for c, (_, ids) in before[at].items()}, "every order where it was"
            assert d.places(at) == {49: "", 48: "#1", 47: "#2@0", 46: "#2", 45: "#3"}, d.places(at)
        assert d.places(plain) == {49: "", 48: "#1", 46: "#2", 45: "#3"} and d.bids(plain)[("up", 47)] == 0, "no fill: 47¢ withdrawn"
        assert d.rests(plain) == {c: (place, before[plain][c][1]) for c, place in d.places(plain).items()}
        assert ctl.unplaced() == (0, 0, 0.0) and ctl.due(d.clock.ms) == []
        ctl = await d.start(PREOPEN_LEVELS=LADDER)  # ...and put back
        assert await d.minutes(4) == [slug("btc", plain) + "#2"], "quoted again where it has no fill, and there alone"
        for at in (filled, both):
            assert {c: ids for c, (_, ids) in d.rests(at).items()} == {c: ids for c, (_, ids) in before[at].items()}, "still the same orders"
            assert d.places(at) == {49: "", 48: "#1", 47: "#2@0", 46: "#3", 45: "#4"}, d.places(at)
        assert ctl.unplaced() == (0, 0, 0.0)
        assert ctl.wanted_levels(slug("btc", both), both, ctl.ledger.strikes(), st := {"pending": 0}, "BTC-15M") == [] and st == {"pending": 0}
        # (the other side is withdrawn at the round's cancel time as ever, under whatever name)
        d.clock.ms = filled - ctl.settings.timing("BTC-15M", filled).cancel_seconds * 1000
        assert slug("btc", filled) + "#2@0" in {p["slug"] for p in ctl.due(d.clock.ms)}


async def taken_out_twice_over() -> None:
    """Out and back three times, another level each time: each fill stays the one of its price."""
    async with desk(LADDER) as d:
        at = d.rounds[0]
        d.take(at, 47, "down"); d.take(at, 46, "down"); d.take(at, 45, "up")
        await d.minutes(1)
        ids = {c: i for c, (_, i) in d.rests(at).items()}
        for out in ("48x20,46x40,45x50", "48x20,47x30,45x50", "48x20,47x30,46x40", "48x20,45x50", "48x20", "46x40"):
            await d.start(PREOPEN_LEVELS=out)
            await d.minutes(3)
            assert {c: i for c, (_, i) in d.rests(at).items() if c in (47, 46, 45)} == {c: ids[c] for c in (47, 46, 45)}, out
            await d.start(PREOPEN_LEVELS=LADDER)
            await d.minutes(3)
            assert {c: i for c, (_, i) in d.rests(at).items() if c in (47, 46, 45)} == {c: ids[c] for c in (47, 46, 45)}, out
            d.once()
            assert all(sorted(d.places(x)) == [45, 46, 47, 48, 49] for x in d.rounds), (out, [d.places(x) for x in d.rounds])


# --- a level both sides of which are over (filled whole; or a part, its rest withdrawn): off the book, its price taken all the same --------
async def both_sides_over() -> None:
    async with desk(LADDER) as d:
        whole, part, plain = d.rounds
        d.take(whole, 47, "up", "down"); d.take(whole, 46, "up", "down")
        d.take(part, 46, "up", off=True); d.take(part, 46, "down", off=True)
        await d.minutes(3)
        before = {at: d.rests(at) for at in d.rounds}
        assert list(before[whole]) == [49, 48, 45] and list(before[part]) == [49, 48, 47, 45], before
        await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")
        assert await d.minutes(4) == []
        assert d.places(whole) == {49: "", 48: "#1", 45: "#3"} and d.places(part) == {49: "", 48: "#1", 45: "#3"}
        ctl = await d.start(PREOPEN_LEVELS=LADDER)
        quoted = await d.minutes(4)
        assert quoted == [slug("btc", at) + "#2" for at in (part, plain)], "47¢ where it has not filled"
        assert d.places(whole) == {49: "", 48: "#1", 45: "#4"} and d.rests(whole)[45][1] == before[whole][45][1]
        assert d.places(part) == {49: "", 48: "#1", 47: "#2", 45: "#4"} and ctl.unplaced() == (0, 0, 0.0)


# --- put back with other shares, or at another place: the same price, the same level ------------------------------------------------------
async def put_back_otherwise() -> None:
    async with desk(WIDE) as d:
        at, over, plain = d.rounds
        d.take(at, 45, "down")
        d.take(over, 45, "down", "up")
        await d.minutes(2)
        await d.start(PREOPEN_LEVELS="47x20,43x40,41x50")
        await d.minutes(3)
        ctl = await d.start(PREOPEN_LEVELS="48x10,47x20,45x60,43x40,41x50")  # a level put in on top as well: 45¢ is the third now, and twice the size
        quoted = await d.minutes(4)
        assert sorted(q[-2:] for q in quoted) == ["#1", "#1", "#1", "#3"], quoted  # (48¢ in each round; 45¢×60 in the one without a fill)
        assert d.places(plain) == {49: "", 48: "#1", 47: "#2", 45: "#3", 43: "#4", 41: "#5"} and P.pair_quote(ctl.ledger.rows[slug("btc", plain) + "#3"])[1] == 60
        assert d.places(at) == {49: "", 48: "#1", 47: "#2", 45: "#2@0", 43: "#4", 41: "#5"}, d.places(at)
        assert d.places(over) == {49: "", 48: "#1", 47: "#2", 43: "#4", 41: "#5"} and ctl.unplaced() == (0, 0, 0.0)


# --- the first level: it never moves; one that has filled gives its place up as any other ---------------------------------------------------
async def the_first_level() -> None:
    async with desk(LADDER) as d:
        at, plain = d.rounds[0], d.rounds[2]
        d.take(at, 49, "up")
        await d.minutes(1)
        kept = d.rests(at)
        # 49¢ taken out: 48¢ is the first now — withdrawn and quoted again, in the round with the fill as in the others
        await d.start(PREOPEN_PRICE_CENTS="48", PREOPEN_SHARES="20", PREOPEN_LEVELS="47x30,46x40,45x50")
        quoted = await d.minutes(4)
        assert quoted == [slug("btc", x) for x in d.rounds], quoted
        assert d.places(at) == {48: "", 49: "@0", 47: "#1", 46: "#2", 45: "#3"} and d.places(plain) == {48: "", 47: "#1", 46: "#2", 45: "#3"}, d.places(at)
        assert all(d.rests(at)[c][1] == kept[c][1] for c in (49, 47, 46, 45)), "49¢'s other side and the deeper levels: the orders they were"
        # ...put back: 49¢ where it has no fill
        ctl = await d.start(PREOPEN_PRICE_CENTS="49", PREOPEN_SHARES="10", PREOPEN_LEVELS=LADDER)
        await d.minutes(4)
        assert sorted(d.places(at)) == [45, 46, 47, 48, 49] and d.rests(at)[49][1] == kept[49][1] and d.places(at)[48] == "#1"
        assert d.places(plain) == {49: "", 48: "#1", 47: "#2", 46: "#3", 45: "#4"} and ctl.unplaced() == (0, 0, 0.0)
    async with desk(LADDER) as d:  # a level put in on top of a first one that has filled
        at = d.rounds[0]
        d.take(at, 49, "up")
        await d.minutes(1)
        kept = d.rests(at)
        await d.start(PREOPEN_PRICE_CENTS="50", PREOPEN_SHARES="5", PREOPEN_LEVELS="49x10," + LADDER)
        await d.minutes(4)
        assert d.places(at) == {50: "", 49: "@0", 48: "#2", 47: "#3", 46: "#4", 45: "#5"} and d.rests(at)[49][1] == kept[49][1], d.places(at)
        assert d.places(d.rounds[1]) == {50: "", 49: "#1", 48: "#2", 47: "#3", 46: "#4", 45: "#5"}


# --- a level's price changed where it stands: not quoted in the round it has filled in, as ever ----------------------------------------------
async def a_new_price_in_place() -> None:
    async with desk("48x20,45x50") as d:
        half, over, plain = d.rounds
        d.take(half, 45, "up"); d.take(over, 45, "up", "down")
        await d.minutes(3)
        ctl = await d.start(PREOPEN_LEVELS="48x20,44x50")
        assert await d.minutes(4) == [slug("btc", plain) + "#2"]
        assert d.places(half) == {49: "", 48: "#1", 45: "#2"} and d.places(over) == {49: "", 48: "#1"} and ctl.unplaced() == (0, 0, 0.0)
        # ...and a price the round has had: that level again, quoted there
        d.take(plain, 44, "up")
        await d.minutes(1)
        await d.start(PREOPEN_LEVELS="48x20,45x50")
        assert await d.minutes(4) == [slug("btc", plain) + "#2"], "45¢ was in that round before 44¢ was"
        assert d.places(plain) == {49: "", 48: "#1", 44: "#2@1", 45: "#2"}, d.places(plain)


# --- a level Predict refused, its place in the ladder another one now: asked for again once its ten minutes are over, not before ---------------
async def refused_elsewhere() -> None:
    async with desk(LADDER) as d:
        at = d.rounds[-1]
        pair = d.ctl.ledger.rows[slug("btc", at) + "#3"]  # (46¢: it would have crossed)
        d.api.rows[pair["orders"]["up"]["hash"]]["status"] = "REJECTED"
        await d.minutes(3)
        assert P.refused_pair(pair) and pair.get("accounted") and d.places(at) == {49: "", 48: "#1", 47: "#2", 45: "#4"}, d.places(at)
        ctl = await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")  # 47¢ taken out: 46¢ belongs on #2 now
        due, early = int(pair["refused_ms"]) + P.REFUSED_RETRY_MS, 0
        while d.clock.ms < due:
            assert await d.minutes(1) == [], (d.clock.ms - due, d.places(at))
            early += 1
            windows, pairs, usd = ctl.unplaced()
            assert (windows, pairs, round(usd, 2)) == (1, 1, 36.8), "waiting for its time, and said to be"
        assert early >= 5 and await d.minutes(1) == [slug("btc", at) + "#2"] and d.places(at) == {49: "", 48: "#1", 46: "#2", 45: "#3"}, (early, d.places(at))


# --- everything withdrawn (a pause), the ladder edited meanwhile -------------------------------------------------------------------------------
async def edited_while_paused() -> None:
    async with desk(LADDER) as d:
        half, over, plain = d.rounds
        d.take(half, 47, "down"); d.take(over, 47, "up", "down")
        await d.minutes(2)
        await d.ctl.cancel_many([p for p in d.ctl.ledger.rows.values() if p["phase"] == "active"], "暂停", free=True)
        d.paused = True
        await d.minutes(3)
        assert not any(d.places(at) for at in d.rounds)
        ctl = await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")
        assert ctl.unplaced()[:2] == (5, 20), ("said to be waiting: four levels a round, those on a filled one's place with them", ctl.unplaced())
        d.paused = False
        await d.minutes(3)
        for at in d.rounds:  # 47¢'s record, with its fill, was on the place 46¢ has now
            assert d.places(at) == {49: "", 48: "#1", 46: "#2", 45: "#3"}, (at, d.places(at))
        assert ctl.unplaced() == (0, 0, 0.0)
        await d.start(PREOPEN_LEVELS=LADDER)
        assert await d.minutes(4) == [slug("btc", plain) + "#2"]


# --- a level withdrawn on a place it had moved to, the ladder put back: quoted again, by an order never signed before ----------------------------
async def never_the_same_order() -> None:
    async with desk(LADDER, rounds=1) as d:
        at, name = d.rounds[0], slug("btc", d.rounds[0]) + "#4"
        hashes = lambda: {o["hash"] for p in d.of(at) for o in p["orders"].values()}
        for again in range(1, 4):
            signed = hashes()
            await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")
            await d.minutes(3)
            assert d.places(at) == {49: "", 48: "#1", 46: "#2", 45: "#3"}
            await d.ctl.cancel_many([p for p in d.ctl.ledger.rows.values() if p["phase"] == "active"], "暂停", free=True)
            await d.start(PREOPEN_LEVELS=LADDER)
            assert len(await d.minutes(4)) == 5, "(45¢ was signed as the order withdrawn before: “没有发出：市场已进入撤单阶段”, at every pass)"
            assert d.places(at) == {49: "", 48: "#1", 47: "#2", 46: "#3", 45: "#4"}
            now = [d.ctl.ledger.rows[slug("btc", at) + place] for place in d.places(at).values()]
            assert not signed & {o["hash"] for p in now for o in p["orders"].values()}, "every one a new order"
            assert d.ctl.ledger.rows[name]["attempt"] == again and d.ctl.ledger.attempt_after(name) == again + 1, "the attempt it was signed as, on its record"


# --- PREOPEN_KEEP_PLACED: nothing withdrawn, nothing bid twice; and let go of it ----------------------------------------------------------------------
async def kept_as_placed() -> None:
    async with desk(LADDER, PREOPEN_KEEP_PLACED="on") as d:
        at, plain = d.rounds[0], d.rounds[2]
        d.take(at, 47, "down"); d.take(at, 46, "up")
        await d.minutes(1)
        ids = {x: {c: i for c, (_, i) in d.rests(x).items()} for x in d.rounds}
        for levels in ("48x20,46x40,45x50", LADDER, "48x20,45x50", LADDER):
            ctl = await d.start(PREOPEN_LEVELS=levels)
            assert await d.minutes(3) == [], levels
            assert {x: {c: i for c, (_, i) in d.rests(x).items()} for x in d.rounds} == ids, levels
            assert ctl.unplaced() == (0, 0, 0.0)
        # a level put in with the same edit is for the rounds to come: a round resting as placed gets none, the one with a fill at 47¢ neither —
        # its other levels all have their places in the new ladder, and it is 47¢'s other side that is of another
        for levels in ("48x20,46x40,45x50,44x60", "48x20,47x35,46x40,45x50,44x60", "46x40,45x50,44x60"):
            ctl = await d.start(PREOPEN_LEVELS=levels)
            assert [ctl.frozen_window(slug("btc", x)) for x in d.rounds] == [True] * 3, levels
            assert await d.minutes(3) == [] and ctl.unplaced() == (0, 0, 0.0), levels
            assert {x: {c: i for c, (_, i) in d.rests(x).items()} for x in d.rounds} == ids, levels
        await d.start(PREOPEN_LEVELS=LADDER + ",44x60")  # 47¢ is in it again: nothing rests of another ladder, 44¢ comes everywhere
        assert sorted(await d.minutes(3)) == sorted(slug("btc", x) + "#5" for x in d.rounds)
        assert all({c: i for c, (_, i) in d.rests(x).items() if c != 44} == ids[x] for x in d.rounds)
        await d.start(PREOPEN_LEVELS="48x20,46x40,45x50", PREOPEN_KEEP_PLACED="off")
        await d.minutes(4)
        assert d.places(plain) == {49: "", 48: "#1", 46: "#2", 45: "#3"}
        assert {c: i for c, (_, i) in d.rests(at).items()} == ids[at], "47¢'s other side with them: it has a fill"
        half = next(p for p in d.of(at) if p["price"] == "0.45") | {"shares": "25"}  # (quoted on half its size: its level's shares are what counts)
        assert not d.ctl.in_ladder(half) and d.ctl.in_ladder(half | {"half": "50"})
    for ladder, taken, edited in (
            ("48x20,47x30,46x40,45x30", 47, {"PREOPEN_LEVELS": "48x20,46x40,45x30,44x60"}),  # a level of as many shares stays in it
            (LADDER, 49, {"PREOPEN_PRICE_CENTS": "50", "PREOPEN_LEVELS": "49x10," + LADDER + ",44x60"})):  # the first, which is a deeper one now
        async with desk(ladder, PREOPEN_KEEP_PLACED="on") as d:
            d.take(d.rounds[0], taken, "down")
            await d.minutes(1)
            ids = {x: {c: i for c, (_, i) in d.rests(x).items()} for x in d.rounds}
            ctl = await d.start(**edited)
            assert [ctl.frozen_window(slug("btc", x)) for x in d.rounds] == [True] * 3 and await d.minutes(3) == [], taken
            assert {x: {c: i for c, (_, i) in d.rests(x).items()} for x in d.rounds} == ids, taken
    for how in ("filled", "withdrawn", "the website"):  # ...until 47¢'s other side is off the book: found filled by the next start, or withdrawn
        async with desk(LADDER, rounds=1, PREOPEN_KEEP_PLACED="on") as d:
            at, window = d.rounds[0], slug("btc", d.rounds[0])
            d.take(at, 47, "down")
            await d.minutes(1)
            ctl = await d.start(PREOPEN_LEVELS="48x20,46x40,45x50,44x60")
            assert await d.minutes(2) == [] and ctl.frozen_window(window)
            others = sum(p["phase"] == "active" and P.window_of(p) != window for p in ctl.ledger.rows.values() if ctl.kept_how(p))
            assert f"{others + 1} 条是价格、份数或档位不同（它们所在的 {len(d.starts)} 场保持原样、不补新档）" in ctl.status(), "47¢'s one side among them, and its round"
            if how == "filled":
                d.take(at, 47, "up")
                assert await d.minutes(3) == [] and ctl.frozen_window(window)
                ctl = await d.start()
                assert await d.minutes(3) == [window + "#4"], "nothing rests of another ladder now"
            elif how == "the website":
                d.api.rows[next(p for p in d.of(at) if p["price"] == "0.47")["orders"]["up"]["hash"]]["status"] = "CANCELLED"
                assert await d.minutes(3) == [window + "#4"]
            else:
                await ctl.cancel_many([p for p in ctl.ledger.rows.values() if p["phase"] == "active"], "暂停", free=True)
                assert sorted(await d.minutes(4)) == [window, *(f"{window}#{n}" for n in range(1, 5))], "quoted again as the settings say, 47¢ alone not"
            assert d.places(at) == {49: "", 48: "#1", 46: "#2", 45: "#3", 44: "#4"}, how
            assert not ctl.frozen_window(window) and ctl.unplaced() == (0, 0, 0.0)


# --- what the versions before left behind: two records of a price, both with orders -------------------------------------------------------------------------
async def left_by_the_versions_before() -> None:
    """46¢ half filled and aside, and quoted again beside it: neither is withdrawn while its price is in the ladder, and there is no third."""
    async with desk(LADDER, rounds=1) as d:
        at = d.rounds[0]
        window, market = slug("btc", at), d.markets[d.starts.index(at)]
        d.take(at, 46, "down")
        await d.minutes(1)
        ctl = d.ctl
        ctl.move([(window + "#3", window + "#3@0")])
        item = {**P.candidate(market, d.clock.ms, ctl.owner.config, ctl.settings), "slug": window + "#3", "window": window, "level": 3, "price": "0.46", "shares": "40",
                "attempt": 1, "market": market, "read_ms": d.clock.ms}
        ctl.account_at = d.clock.ms
        assert (why := await ctl.place_pair(item)) == "", why
        twice = {p["slug"][len(window):]: tuple(d.open_ids(p)) for p in d.of(at) if p["price"] == "0.46"}
        assert {k: len(ids) for k, ids in twice.items()} == {"#3@0": 1, "#3": 2} and d.bids(at)[("up", 46)] == 2
        for levels in ("48x20,46x40,45x50", LADDER, "48x20,47x30,46x40", LADDER):
            await d.start(PREOPEN_LEVELS=levels)
            assert await d.minutes(3) == [] or levels == LADDER and "45x50" in LADDER
            assert sorted(tuple(d.open_ids(p)) for p in d.of(at) if p["price"] == "0.46" and d.open_ids(p)) == sorted(twice.values()), levels
            assert d.bids(at)[("up", 46)] == 2 and d.bids(at)[("down", 46)] == 2, (levels, d.bids(at))
        for p in [p for p in d.of(at) if p["slug"].endswith("@0")]:  # (gone from the exchange, so that the end of this finds a bid a price)
            for o in p["orders"].values():
                d.api.rows[o["hash"]].update(status="CANCELLED", amountFilled="0")
        await d.minutes(2)


# --- what is said: the count of what waits to be placed, and what became of an order withdrawn on the website ----------------------------------------------
LEVELS_LOG = "开盘前预挂：{} 档换到档位表里的新位置（价格份数没变），挂单留着"


@contextlib.contextmanager
def logged():
    """What the mode logs meanwhile, at INFO and above."""
    heard: list[str] = []
    ear, level, off = logging.Handler(logging.INFO), P.LOG.level, logging.root.manager.disable
    ear.emit = lambda record: heard.append(record.getMessage())
    P.LOG.addHandler(ear)
    P.LOG.setLevel(logging.INFO)
    logging.disable(logging.NOTSET)
    try:
        yield heard
    finally:
        logging.disable(off)
        P.LOG.removeHandler(ear)
        P.LOG.setLevel(level)


async def what_is_said() -> None:
    async with desk(WIDE) as d:
        at, _, plain = d.rounds
        d.take(at, 45, "down")
        await d.minutes(1)
        with logged() as heard:
            ctl = await d.start(PREOPEN_LEVELS="48x5,47x20,43x40,41x50")  # 45¢ taken out, 48¢ put in above: of five rounds 47¢ alone moves
        assert [x for x in heard if "换到档位表里的新位置" in x] == [LEVELS_LOG.format(5) + "；另有 1 档一边已成交，让出位置、另一边照挂"], heard
        windows, pairs, usd = ctl.unplaced()
        assert (windows, pairs, round(usd, 2)) == (5, 5, round(5 * 2 * 0.48 * 5, 2)), (windows, pairs, usd)
        await d.minutes(4)
        assert ctl.unplaced() == (0, 0, 0.0) and all(d.places(x) == {49: "", 48: "#1", 47: "#2", 43: "#3", 41: "#4"} for x in d.rounds[1:]), d.places(plain)
        quoted, one = {("BTC-15M", x) for x in d.rounds}, lambda x, cents: next(p for p in d.of(x) if round(P.pair_quote(p)[0] * 100, 2) == cents)
        fate = lambda pair, **more: ctl.taken_fate({**pair, "phase": "closed", "accounted": True, **more}, {}, quoted)
        assert fate(one(at, 45)) == "filled" and fate(one(plain, 45)) == "off", "a price no longer in the ladder, whatever stands on its place"
        rec, aside = one(plain, 43), {"slug": slug("btc", plain) + "#2@7", "level": 2}  # (43¢ withdrawn on the website from the place 47¢ has now)
        assert fate(rec, **aside) == "back", "43¢ rests: on #3"
        rec["phase"] = "closed"
        assert fate(rec, **aside) == "soon", "47¢ on that place is not 43¢ back"
        rec["orders"]["up"]["filled"] = 40.0
        assert fate({**rec, "orders": {}}, **aside) == "back", "43¢ was quoted again, and has filled since"
        rec["orders"]["up"]["filled"] = 0.0
        rec["phase"] = "active"
    async with desk(LADDER) as d:  # 47¢ rests on under another name (#2@0): no hold on its old place, where 46¢ is waited for
        at = d.rounds[0]
        d.take(at, 47, "down")
        await d.minutes(1)
        for o in d.ctl.ledger.rows[slug("btc", at) + "#3"]["orders"].values():
            d.api.rows[o["hash"]]["status"] = "CANCELLED"  # (46¢ withdrawn on the website)
        ctl = await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")
        assert await d.minutes(1) == [] and d.places(at) == {49: "", 48: "#1", 47: "#2@0", 45: "#3"}, d.places(at)
        windows, pairs, usd = ctl.unplaced()
        assert (windows, pairs, round(usd, 2)) == (1, 1, 36.8), "46¢ of that round is waited for"
        assert await d.minutes(3) == [slug("btc", at) + "#2"] and ctl.unplaced() == (0, 0, 0.0) and d.places(at)[46] == "#2"
        said = {round(P.pair_quote(p)[0] * 100): P.level_said(p) for p in d.of(at) if p["phase"] == "active"}
        assert said == {49: "", 48: " 第 2 档", 46: " 第 3 档", 45: " 第 4 档", 47: " 47¢ 那一档"}, "two of them are not both the third"
    async with desk("48x20,47x30,46x40") as d:  # 46¢ withdrawn everywhere: nothing to move, 47¢ alone makes room
        d.take(d.rounds[0], 47, "down")
        for p in d.ctl.ledger.rows.values():
            if p["price"] == "0.46":
                d.api.rows[p["orders"]["up"]["hash"]]["status"] = d.api.rows[p["orders"]["down"]["hash"]]["status"] = "CANCELLED"
        await d.minutes(1)
        with logged() as heard:
            await d.start(PREOPEN_LEVELS="48x20,46x40")
        assert [x for x in heard if "让出位置" in x] == ["开盘前预挂：1 档一边已成交，让出位置、另一边照挂"], heard
        assert set(await d.minutes(4)) == {slug("btc", x) + "#2" for x in d.rounds} and d.places(d.rounds[0]) == {49: "", 48: "#1", 47: "#2@0", 46: "#2"}


# --- a file cut short in the middle of the moves: the next start does the rest ------------------------------------------------------------------------------------
async def cut_short() -> None:
    async with desk(LADDER) as d:
        for at in d.rounds:
            d.take(at, 47, "down")
        await d.minutes(1)
        before, chunk = {at: {c: i for c, (_, i) in d.rests(at).items()} for at in d.rounds}, P.RELEVEL_CHUNK
        d.ctl.keep_on_stop = True
        await d.ctl.on_stop()
        await finish(d.ctl)
        ctl, api, clock, _ = controller(d.markets, now=d.clock.ms, **{**d.env, "PREOPEN_LEVELS": "48x20,46x40,45x50"}, **d.db)
        P.RELEVEL_CHUNK = 1  # (a round a transaction)
        try:
            steps = ctl.relevel({})
            next(steps); next(steps)
            steps.close()
        finally:
            P.RELEVEL_CHUNK = chunk
        on_disk = {name for name, in ctl.ledger.conn.execute("SELECT slug FROM pairs")}
        assert (sum(name.endswith("#2@0") for name in on_disk), sum(name.endswith("#4") for name in on_disk)) == (2, 3), "two rounds done, three not: each whole"
        ctl.ledger.close()
        d.ctl = None
        now, rows, sent = d.clock.ms, d.api.rows, d.api.sent
        await d.start(PREOPEN_LEVELS="48x20,46x40,45x50")
        d.clock.ms, d.api.rows, d.api.sent = now, rows, sent
        assert d.ctl.relevelled == 6 and await d.minutes(4) == []
        for at in d.rounds:
            assert d.places(at) == {49: "", 48: "#1", 47: "#2@0", 46: "#2", 45: "#3"} and {c: i for c, (_, i) in d.rests(at).items()} == before[at]


# --- anything in any order: the rules, after every step -------------------------------------------------------------------------------------------------------------
class Dice(Desk):
    """Edits, fills, withdrawals, pauses, the halving and restarts drawn at random. The rules (``broken``: what each was found to be):

    one     no price of a round has two orders of a side that rest or have filled
    hedge   the open side of a pair the other of which has filled is not withdrawn by an edit
    place   a deeper level an edit leaves as it was (its price, its shares, deeper still) keeps the very same orders
    all     every level of the ladder rests in every round ahead — but one that has a fill there, or a price new to it in a filled one's place
    book    what rests on the exchange is what the records say rests
    kept    “改设置只对新挂的生效” on: a round where an order rests of a level the ladder has no more gets nothing new
    words   nothing is said to wait for its placement once everything is placed
    still   a start with nothing changed touches nothing"""
    SIZES = (20, 30, 40, 50, 60, 120)

    def __init__(self, seed: int, folder: str):
        self.dice = random.Random(seed)
        self.first, self.keep, self.line, self.pick = [49, 30], "off", 50.0, "btc"
        self.deep = [[c, self.dice.choice(self.SIZES)] for c in sorted(self.dice.sample(range(38, 49), self.dice.randint(2, 6)), reverse=True)]
        self.home = dict(self.deep)  # (what a level taken out is put back as)
        self.deep_ahead = self.dice.choice([0, 0, 0, 60, 120])
        self.broken: list[tuple[str, str]] = []
        self.log: list[str] = []
        self.done: collections.Counter = collections.Counter()
        super().__init__(folder, STARTS, PREOPEN_DEEP_AHEAD_MINUTES=str(self.deep_ahead))

    async def saved(self) -> None:
        env = {"PREOPEN_PRICE_CENTS": str(self.first[0]), "PREOPEN_SHARES": str(self.first[1]), "PREOPEN_KEEP_PLACED": self.keep,
               "PREOPEN_CARD_MAX_DAILY_LOSS_USD": f"{self.line:g}", "PREOPEN_HALVE_MARKETS": self.pick,
               "PREOPEN_LEVELS": ",".join(f"{c}x{q}" for c, q in self.deep)}
        if self.ctl and self.dice.random() < 0.25:  # (a crash as the levels were being moved: some rounds done, the others not)
            self.env.update(env)
            self.ctl.keep_on_stop = True
            await self.ctl.on_stop()
            await finish(self.ctl)
            now, rows, sent, chunk = self.clock.ms, self.api.rows, self.api.sent, P.RELEVEL_CHUNK
            ctl, _, _, _ = controller(self.markets, now=now, **self.env, **self.db)
            P.RELEVEL_CHUNK = 6
            try:
                steps = ctl.relevel({})
                for _ in range(self.dice.randint(0, 3)):
                    if next(steps, self) is self:
                        break
                else:
                    self.done["cut short"] += 1
                steps.close()
            finally:
                P.RELEVEL_CHUNK = chunk
            ctl.ledger.close()
            self.ctl = None
            await super().start()
            self.clock.ms, self.api.rows, self.api.sent = now, rows, sent
            self.ctl.owner.market.now_ms = lambda clock=self.clock: clock.ms
            return
        await self.start(**env)

    def ahead(self) -> list[int]:
        return [at for at in self.starts if at - self.clock.ms > 540_000]

    def levels(self) -> dict[int, dict[float, tuple[int, float]]]:
        """Each round's levels as the settings and the halving have them: place and shares, by price."""
        return {at: {float(p): (i, float(q)) for i, (p, q) in self.ctl.levels_now("BTC-15M", at).items()} for at in self.ahead()}

    def marks(self) -> tuple[dict, dict]:
        """Before an edit: the open side of each pair on one side; the orders of each deeper level resting whole, by round and price."""
        hedges, whole = {}, {}
        for at in self.ahead():
            for p in self.of(at):
                left = tuple(sorted(self.open_ids(p))) if p["phase"] == "active" else ()
                if len(left) == 1 and P.has_fill(p):
                    hedges[(at, p["orders"]["up"]["hash"])] = left
                elif len(left) == 2 and int(p.get("level") or 0) and "@" not in p["slug"]:
                    whole[(at, *P.whole_quote(p))] = left
        return hedges, whole

    def after_an_edit(self, hedges: dict, whole: dict, before: dict) -> None:
        now, ahead, book = self.levels(), set(self.ahead()), {r["id"]: r["status"] for r in self.api.rows.values()}
        for (at, _), left in hedges.items():
            if at in ahead and any(book[i] != "OPEN" for i in left):
                self.broken.append(("hedge", f"{at} a filled pair's other side withdrawn"))
        for (at, price, shares), left in whole.items():
            was, new = before.get(at, {}).get(price), now.get(at, {}).get(price)
            stays = bool(was and new and was[0] and new[0] and was[1] == new[1] == shares) or self.keep == "on" and not self.ctl.card_stops
            if at in ahead and stays and any(book[i] != "OPEN" for i in left):
                self.broken.append(("place", f"{at} {price:g}×{shares:g} withdrawn, {was} → {new}"))

    def of_another_ladder(self) -> set[str]:
        """The rounds ahead where an order rests of a level the ladder has no more (none marked by the card's halving: that one has rules of its own)."""
        first, deep = tuple(map(float, self.first)), {(float(c), float(q)) for c, q in self.deep}
        has = lambda p: (round(P.whole_quote(p)[0] * 100, 2), P.whole_quote(p)[1]) in (deep if int(p.get("level") or 0) else {first})
        return {slug("btc", at) for at in self.ahead() if any(p["phase"] == "active" and self.open_ids(p) and not has(p) for p in self.of(at))
                and not any(p.get("halved") or p.get("half") or p.get("trip") for p in self.of(at))}

    def just_gone(self, pair: dict) -> bool:
        """Withdrawn in the last two minutes and its last reads not in: quoted again after them."""
        gone = max((int(o.get("gone_ms") or 0) for o in pair["orders"].values()), default=0)
        return pair["phase"] != "active" and not pair.get("accounted") and not P.has_fill(pair) and self.clock.ms - gone < 120_000

    def check(self) -> None:
        ctl, strikes, going = self.ctl, self.ctl.ledger.strikes(), 0
        for at in self.ahead():
            pairs, window = self.of(at), slug("btc", at)
            self.broken += [("one", f"{at} {side} {cents:g}¢ ×{n}") for (side, cents), n in self.bids(at).items() if n > 1]
            live, known = {i for p in pairs if p["phase"] == "active" for i in self.open_ids(p)}, {i for p in pairs for i in self.open_ids(p)}
            if live != known:
                self.broken.append(("book", f"{at} {sorted(known - live)}"))
            if ctl.card_stopped("BTC-15M", at):
                continue  # (the card at its line: nothing quoted today)
            stand = {P.whole_quote(p)[0] for p in pairs if p["phase"] == "active" or P.has_fill(p)}
            for i, (price, shares) in ctl.round_levels(window, "BTC-15M", at).items():
                price = float(price)
                if price in stand or i and self.deep_ahead and at - self.clock.ms > self.deep_ahead * 60_000:
                    continue
                key = window + (f"#{i}" if i else "")
                held, ladder = ctl.ledger.rows.get(key), {float(p) for p, _ in ctl.settings.levels_for("BTC-15M")}
                if held is not None and self.just_gone(held):
                    going += 1
                elif held is not None and P.has_fill(held) and P.whole_quote(held)[0] not in ladder and not any(P.whole_quote(p)[0] == price for p in pairs):
                    self.done["a new price in a filled one's place"] += 1
                elif strikes.get(key, 0) < P.MAX_ATTEMPTS:
                    self.broken.append(("all", f"{at} {price:g}×{shares} at #{i}: {held and (held['price'], held['phase'], P.has_fill(held))}"))
        if ctl.unplaced()[1] != going:
            self.broken.append(("words", f"{ctl.unplaced()}, {going} just withdrawn"))

    def edit(self) -> str:
        dice, deep = self.dice, self.deep
        how = dice.choice(["out", "out", "out", "back", "back", "back", "in", "size", "price", "first", "end", "two"])
        free = [c for c in range(36, self.first[0]) if c not in {x[0] for x in deep}]
        away = [c for c in self.home if c in free]
        if how == "out" and len(deep) > 1 or how == "two" and len(deep) > 2:
            said = f"taken out: {[deep.pop(dice.randrange(len(deep))) for _ in range(1 + (how == 'two'))]}"
        elif how == "back" and away:
            c = dice.choice(away)
            deep.append([c, self.home[c] if dice.random() < 0.8 else dice.choice(self.SIZES)])
            said = f"put back: {deep[-1]}"
        elif how == "in" and len(deep) < 8 and free or how == "end" and len(deep) < 8 and deep[-1][0] > 36:
            deep.append([dice.choice(free) if how == "in" else dice.randint(30, deep[-1][0] - 1), dice.choice(self.SIZES)])
            self.home.setdefault(*deep[-1])
            said = f"put in: {deep[-1]}"
        elif how == "size":
            x = dice.choice(deep)
            x[1] = dice.choice([q for q in self.SIZES if q != x[1]])
            said = f"its shares: {x}"
        elif how == "price" and free:
            x = dice.choice(deep)
            said = f"its price: {x} → {(x.__setitem__(0, dice.choice(free)), x[0])[1]}"
        elif how == "first" and len(deep) > 1 and dice.random() < 0.5:
            self.first = deep.pop(0)
            said = f"the first taken out, now {self.first}"
        elif how == "first" and (top := [c for c in range(deep[0][0] + 1, 51) if c != self.first[0]]):
            self.first = [dice.choice(top), dice.choice(self.SIZES)]
            said = f"the first now {self.first}"
        else:
            return ""
        deep.sort(reverse=True)
        return said

    def fills(self) -> str:
        n = 0
        for at in self.ahead():
            for p in self.of(at):
                sides = [s for s in ("up", "down") if self.api.rows[p["orders"][s]["hash"]]["status"] == "OPEN"] if p["phase"] == "active" else []
                if sides and self.dice.random() < 0.16:
                    kind, n = self.dice.choice(["one", "one", "one", "both", "part", "off"]), n + 1
                    for s in sides if kind == "both" else [self.dice.choice(sides)]:
                        row = self.api.rows[p["orders"][s]["hash"]]
                        whole = kind in ("one", "both")
                        row.update(amountFilled=row["amount"] if whole else str(int(row["amount"]) // 5), status="FILLED" if whole else "CANCELLED" if kind == "off" else "OPEN")
        return f"{n} filled"

    def website(self) -> str:
        """The owner takes some off on the website, both sides or one."""
        n = 0
        for p in [p for at in self.ahead() for p in self.of(at) if p["phase"] == "active"]:
            if self.dice.random() < 0.05:
                n += 1
                for i, o in enumerate(p["orders"].values()):
                    if self.api.rows[o["hash"]]["status"] == "OPEN" and (i == 0 or self.dice.random() < 0.6):
                        self.api.rows[o["hash"]]["status"] = "CANCELLED"
        return f"{n} withdrawn on the website"

    async def step(self) -> None:
        dice = self.dice
        act, said = dice.choice(["edit"] * 8 + ["fill"] * 5 + ["website", "pause", "keep", "same", "line"]), ""
        if act in ("edit", "same", "keep"):
            before, marks, sent = self.levels(), self.marks(), len(self.api.sent)
            near = {slug("btc", at) for at in self.ahead()}
            rests = lambda: sorted(i for p in self.ctl.ledger.rows.values() if p["phase"] == "active" and P.window_of(p) in near for i in self.open_ids(p))
            was = rests()
            if act == "edit":
                said = self.edit() + (self.edit() if dice.random() < 0.25 else "")
            elif act == "keep":
                self.keep = said = {"off": "on", "on": "off"}[self.keep]
            await self.saved()
            if act == "same" and (rests() != was or len(self.api.sent) != sent):
                self.broken.append(("still", f"{len(was)} → {len(rests())}"))
            other = self.of_another_ladder() if self.keep == "on" and not self.ctl.card_stops else set()
            new = {name.partition("#")[0] for name in await self.minutes(4)}
            self.done["a round as placed"] += len(other)
            if other & new:
                self.broken.append(("kept", f"{sorted(other & new)}"))
            if act != "keep":
                self.after_an_edit(*marks, before)
        elif act == "fill":
            said = self.fills()
            await self.minutes(3)
        elif act == "website":
            said = self.website()
            await self.minutes(4)
        elif act == "pause":  # everything withdrawn; the ladder perhaps edited meanwhile; and quoted again
            await self.ctl.cancel_many([p for p in self.ctl.ledger.rows.values() if p["phase"] == "active"], "暂停", free=True)
            self.paused = True
            await self.minutes(2)
            self.paused = False
            if dice.random() < 0.6:
                said = self.edit()
                await self.saved()
            await self.minutes(4)
        else:  # the card's day at its own line — on half its size, or stopped, as it is picked — or that line raised past it, saved: all of it back
            if self.ctl.card_stops:
                self.line *= 3
            else:
                self.pick = dice.choice(["btc", "btc", "none"])
                self.ctl.ledger.save(CS["settled"](f"lost{self.clock.ms}", "BTC-15M", self.clock.ms, -self.line))
            self.ctl.owner.config = dataclasses.replace(self.ctl.owner.config, preopen_card_max_daily_loss_usd=self.line,
                                                        preopen_card_halves=frozenset({"BTC-15M"} if self.pick == "btc" else ()))
            self.ctl.check_card_stops(self.clock.ms)
            said = ("half" if self.ctl.card_half else "stopped") if self.ctl.card_stops else "lifted"
            self.done[said] += 1
            await self.minutes(4)
        self.log.append(f"{act}: {said} | {self.first} {self.deep} keep {self.keep}")
        self.done[act] += 1
        await quote_all(self.ctl)  # (a round that came within the deeper levels' minutes with the last one passed)
        self.check()


async def anything(first: int, count: int, steps: int) -> collections.Counter:
    done: collections.Counter = collections.Counter()
    for seed in range(first, first + count):
        with tempfile.TemporaryDirectory() as folder:
            run = Dice(seed, folder)
            await run.saved()
            await run.minutes(2)
            run.check()
            for n in range(steps):
                await run.step()
                assert not run.broken, (seed, n, run.broken[:4], run.log[-4:])
                if len(run.ahead()) < 3:
                    break
            done += run.done
            await finish(run.ctl)
    return done


async def main() -> None:
    if len(sys.argv) == 4:
        print(dict(await anything(*map(int, sys.argv[1:]))))
        return
    for part in (one_side_filled, taken_out_twice_over, both_sides_over, put_back_otherwise, the_first_level, a_new_price_in_place, refused_elsewhere,
                 edited_while_paused, never_the_same_order, kept_as_placed, left_by_the_versions_before, what_is_said, cut_short):
        await part()
    done = await anything(14, 12, 12)
    assert all(done[act] for act in ("edit", "fill", "website", "pause", "keep", "same", "half", "stopped", "lifted", "cut short", "a round as placed")), done


asyncio.run(main())
print("PREOPEN_LEVEL_CHANGE_OK")
