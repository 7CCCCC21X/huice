"""1.155.58 — the review's tables from sums that are kept (the owner, 12-31: "打开复盘页面 感觉不流畅").

The pre-open mode's tables were added up from every record at every build, 3.4 s of them at 47,000 working records where measured. They are
added up from sums by eight hours and card now (preopen.Sheet), and those of the hours nothing changed in are kept with the ledger from one build
to the next (Ledger.sheet, touch). A figure kept a moment too long would be a wrong one on the page, so:

  * random ledgers, changed between two builds in every way a controller changes them (saved, saved together, held, filled before a save, dropped,
    renamed, archived): every table of the kept sums is the one of the records summed from nothing, to the last digit;
  * each way of changing a record, by itself, makes its eight hours be summed anew — and only those;
  * a build made in slices stands for the records as they were listed, and one that ends late does not put its sums over a newer build's;
  * records that are no ledger's (a test's, an export's) are summed for the call.

Offline. Run: python tests/test_review_sums.py
"""
import copy
import datetime as dt
import json
import os
import pathlib
import random
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as core  # noqa: E402
import preopen as P  # noqa: E402

H = 3_600_000
NOW = 1_798_646_400_000  # 2026-12-31 00:00 in Beijing
CARDS = core.preopen_cards()
SOME = CARDS[:6] + CARDS[-2:]


def day_of(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, core.BEIJING).date().isoformat()


# --- random records, and what a controller does to them ------------------------------------------------------------------------------
STATES = ["open", "final", "final", "final", "final", "final", "removed", "rejected", "not_sent", "not_found", "placing", "unknown"]


class Changes:
    """A ledger and the ways its records change."""
    def __init__(self, path: str, seed: int) -> None:
        self.rnd, self.ledger, self.starts, self.moved = random.Random(seed), P.Ledger(path), {}, 0
        self.now = NOW + self.rnd.randrange(0, 20 * 24) * H

    def fill(self, row: dict, order: dict) -> None:
        rnd = self.rnd
        if rnd.random() < .45:
            size = float(row.get("shares") or 10)
            order["filled"] = rnd.choice([size, size, size / 3, size - .01])
            if rnd.random() < .8 and row.get("start_ms"):
                at = row["start_ms"] - rnd.choice([500, 4000, 45_000, 200_000, 3 * H, 9 * H, -20_000])
                order["fill_ms"] = at
                if rnd.random() < .4:
                    order["fill_seen"] = [[at, order["filled"] / 2], [at + 2500, order["filled"]]]
            if rnd.random() < .2:
                order["fill_price"] = 0.46

    def settle(self, row: dict) -> None:
        rnd = self.rnd
        if rnd.random() < .5:
            start = row.get("start_ms") or 0
            row.update(accounted=True, placed_ms=start - H, cancel_done_ms=start - 2500)
            if rnd.random() < .9:
                row["result"] = rnd.choice(["up", "down", "up", "down", "split"])
            got = sum(float(o.get("filled") or 0) for o in row["orders"].values())
            if got and row.get("result"):
                price = float(row.get("price") or .49)
                row["pnl"] = round(sum(float(o.get("filled") or 0) * ((1.0 if side == row["result"] else .5 if row["result"] == "split" else 0.0) - price)
                                       for side, o in row["orders"].items()), 6)

    def record(self) -> dict:
        rnd = self.rnd
        card = rnd.choice(SOME)
        start = card.first_start(self.now - rnd.randrange(-20, 24 * 9) * H)
        start = self.starts.setdefault(card.window_spec(start).slug, start)  # (one start a window, as Predict's)
        window, k = card.window_spec(start), rnd.choice([0, 0, 1, 2])
        row = {"slug": window.slug + (f"#{k}" if k else "") + rnd.choice(["", "", "", "@1", "@2"]), "key": card.key if rnd.random() < .95 else "", "name": card.key,
               "start_ms": start, "market_id": rnd.choice([None, start % 997, str(start % 991)]), "price": rnd.choice([0.49, 0.48, 0.47, 0.3]), "shares": rnd.choice([10.0, 10.0, 30.0, 120.0]),
               "phase": rnd.choice(["active", "active", "closed", "closed", "closing"]), "expires": start // 1000 - 1, "cancel_ms": start - rnd.choice([3000, 60_000]), "orders": {}}
        if rnd.random() < .05:
            row.pop("price")
        if sum(map(ord, window.slug)) % 41 == 7:
            row.pop("start_ms")  # (a window's records all have it, or none)
        for side in ("up", "down"):
            if rnd.random() < .06:
                continue
            row["orders"][side] = order = {"id": f"{rnd.randrange(1 << 40):x}", "hash": f"0x{rnd.randrange(1 << 60):x}", "filled": 0.0,
                                           "state": rnd.choice(STATES)}
            self.fill(row, order)
        self.settle(row)
        if rnd.random() < .5:  # (a quote withdrawn as ever, nothing filled: what the archive takes)
            row.update(phase="closed", accounted=True)
            for k in ("pnl", "result"):
                row.pop(k, None)
            for side in row["orders"]:
                row["orders"][side] = {**{k: row["orders"][side][k] for k in ("id", "hash")}, "filled": 0.0, "state": rnd.choice(["final", "final", "final", "rejected", "not_sent"])}
        return row

    def change(self) -> None:
        rnd, ledger, act = self.rnd, self.ledger, self.rnd.random()
        keys = list(ledger.rows)
        if act < .6 or not keys:
            row = self.record()
            if row["slug"] not in ledger.rows:
                rnd.choice([ledger.save, ledger.save, lambda r: ledger.save_many([r])])(row)
            return
        row = ledger.rows[rnd.choice(keys)]
        if act < .8:
            for order in row["orders"].values():
                self.fill(row, order)
            if act < .7:
                for order in row["orders"].values():
                    order["state"] = rnd.choice(["final", "final", "removed", "open"])
                self.settle(row)
                ledger.save(row)
            else:
                ledger.note_filled(row)
        elif act < .87:
            self.settle(row)
            row["phase"] = "closed"
            ledger.save_many([row, *([ledger.rows[rnd.choice(keys)]] if rnd.random() < .5 else [])])
        elif act < .92:
            (ledger.drop if rnd.random() < .5 else ledger.delete)(row["slug"])
        elif act < .95 and "@" not in row["slug"]:
            ledger.rename(row["slug"], row["slug"] + "@9")
        else:
            self.moved += ledger.archive_old(self.now)


def tables(rows, now: int, old, span: tuple, since: int, week: str, scope: str, pick: tuple) -> dict:
    """Every table of the review that is added up from the mode's records."""
    a, b = span
    by = lambda bets: sorted(bets, key=lambda x: json.dumps(x, default=repr))  # (a sheet has a shift's together: their order is nobody's figure)
    return {"review": P.review(rows, now, old), "cards": P.cards_between(rows, a, b, old, since, week, scope), "levels": P.levels_between(rows, a, b, old, since, week, scope, pick=pick),
            "hours": P.hours_between(rows, a, b, since, week, scope), "weekend": P.weekend_review(rows, a, b, old, since, scope), "today": P.cards_today(rows, now),
            "bets": by(P.ev_bets(rows)), "waits": by(P.ev_pending(rows))}


def random_ledgers(seeds: range, budget: float) -> None:
    began, n, kept_shifts, moved, shares = time.monotonic(), 0, 0, 0, 0
    with tempfile.TemporaryDirectory() as tmp:
        for seed in seeds:
            c = Changes(str(pathlib.Path(tmp) / f"{seed}.sqlite3"), seed)
            for turn in range(c.rnd.randrange(3, 6)):
                for _ in range(c.rnd.choice([3, 25, 120])):
                    c.change()
                assert c.ledger.in_step(), (seed, turn)
                rows = list(c.ledger.rows.values())
                days = sorted({day_of(int(r.get("start_ms") or 0)) for r in rows}) or ["2026-12-31"]
                a, b = sorted(c.rnd.choice(days) for _ in range(2))
                old = P.archive_share(c.ledger, rows, None, whole=True) if c.ledger.archived_count and c.rnd.random() < .8 else None
                asked = (c.now, old, c.rnd.choice([(a, b), ("", "9999-12-31")]), c.rnd.choice([0, 0, c.rnd.choice([int(r.get("start_ms") or 0) for r in rows] or [0])]),
                         c.rnd.choice(["", "weekend", "weekday"]), c.rnd.choice(["", "crypto"]), c.rnd.choice([(), (CARDS[0].key, CARDS[2].key)]))
                shares += old is not None
                stood = {k: v[1] for k, v in c.ledger.shifts.items()}
                got = tables(c.ledger.sheet(), *asked)
                kept_shifts += sum(c.ledger.shifts[k][1] is v for k, v in stood.items() if k in c.ledger.shifts)
                want = tables(copy.deepcopy(rows), *asked)
                for name in want:
                    assert json.dumps(got[name], default=repr) == json.dumps(want[name], default=repr), (seed, turn, name, asked[2:])
                    n += 1
            moved += c.moved
            c.ledger.close()
            if time.monotonic() - began > budget:
                break
        assert n >= 100 and kept_shifts >= 100 and moved >= 20 and shares >= 5, ("the sums did stand from one build to the next, with an archive beside them", n, kept_shifts, moved, shares)
    print(f"random ledgers ok ({n} tables, {kept_shifts} shifts' sums kept, {moved} records archived)")


# --- each way of changing a record ---------------------------------------------------------------------------------------------------
def every_change() -> None:
    """After each, by itself: its shift alone is summed anew, and the tables are right."""
    summed: list = []
    plain, P.card_shifts = P.card_shifts, lambda rows: summed.append({int(r.get("start_ms") or 0) // P.SHIFT_MS for r in rows}) or plain(rows)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            c = Changes(str(pathlib.Path(tmp) / "x.sqlite3"), 5)
            ledger, card = c.ledger, SOME[0]

            def row(hours: int, tail: str = "") -> dict:
                start = card.first_start(NOW - hours * H)
                return {"slug": card.window_spec(start).slug + tail, "key": card.key, "name": card.key, "start_ms": start, "market_id": "1", "price": 0.49, "shares": 10.0, "phase": "active",
                        "expires": start // 1000 - 1, "cancel_ms": start - 3000, "orders": {s: {"id": f"{hours}{s}{tail}", "hash": f"0x{hours}{s}{tail}", "state": "open", "filled": 0.0} for s in ("up", "down")}}
            for hours in range(1, 240, 5):
                ledger.save(row(hours))

            def look() -> dict:
                return {"cards": P.cards_between(ledger.sheet(), "", "9999-12-31"), "review": P.review(ledger.sheet(), NOW)}

            def fresh() -> dict:
                rows = copy.deepcopy(list(ledger.rows.values()))
                return {"cards": P.cards_between(rows, "", "9999-12-31"), "review": P.review(rows, NOW)}
            text = lambda x: json.dumps(x, default=repr)
            assert text(look()) == text(fresh())
            of = lambda r: int(r["start_ms"]) // P.SHIFT_MS
            some = lambda hours: ledger.rows[row(hours)["slug"]]

            def done(name: str, *shifts: int) -> None:
                want = text(fresh())
                summed.clear()
                got = text(look())
                assert got == want, name
                assert sorted(n for s in summed for n in s) == sorted(set(shifts) & {of(r) for r in ledger.rows.values()}), (name, summed, shifts)  # (one emptied: nothing to sum)
                summed.clear()
                assert text(look()) == want and not summed, (name, "summed again for nothing")
            done("nothing")
            r = row(3)
            ledger.save(r)
            done("a record came", of(r))
            r = some(41)
            r["orders"]["up"].update(filled=10.0, state="final", fill_ms=r["start_ms"] - 5000)
            ledger.save(r)
            done("one saved again", of(r))
            many = [some(81), some(121)]
            for r in many:
                r.update(accounted=True, result="up", pnl=5.1, phase="closed")
                r["orders"]["up"].update(filled=10.0, state="final")
            ledger.save_many(many)
            done("several together", *map(of, many))
            r = some(51)
            r["orders"]["down"].update(filled=4.0)
            ledger.note_filled(r)
            done("filled, not saved yet", of(r))
            r = row(4, "#1")
            ledger.hold(r)
            ledger.save(r)
            done("held, then saved", of(r))
            r = some(61)
            ledger.delete(r["slug"])
            done("deleted", of(r))
            r = some(71)
            ledger.drop(r["slug"])
            done("dropped", of(r))
            r = some(91)
            ledger.rename(r["slug"], r["slug"] + "@1")
            done("renamed", of(r))
            many = [some(101), some(111)]
            ledger.rename_many([(r["slug"], r["slug"] + "@2") for r in many])
            done("several renamed", *map(of, many))
            many = [some(131), some(141)]
            ledger.move([(r["slug"], r["slug"] + "@3") for r in many])
            done("several moved", *map(of, many))
            gone = [some(h) for h in (221, 226)]
            for r in gone:
                r.update(accounted=True, phase="closed", closed_ms=r["start_ms"])
                for o in r["orders"].values():
                    o["state"] = "final"
            ledger.save_many(gone)
            look()
            before = len(ledger.rows)
            ledger.archive_old(NOW)
            assert len(ledger.rows) == before - 2, (before, len(ledger.rows))
            done("archived", *map(of, gone))
            # a record put in by hand (a test's way): seen at the next look, everything summed anew
            r = row(6, "#2")
            ledger.rows[r["slug"]] = r
            want = text(fresh())
            assert text(look()) == want and ledger.in_step()
            ledger.close()
    finally:
        P.card_shifts = plain
    print("every change ok")


# --- a build made in slices ----------------------------------------------------------------------------------------------------------
def in_slices() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        c = Changes(str(pathlib.Path(tmp) / "x.sqlite3"), 11)
        while len(c.ledger.rows) < 150:
            c.change()
        ledger, text = c.ledger, lambda rows: json.dumps(P.cards_between(rows, "", "9999-12-31"), default=repr)
        text(ledger.sheet())
        newest = max((r for r in ledger.rows.values() if r.get("start_ms")), key=lambda r: r["start_ms"])
        number = newest["start_ms"] // P.SHIFT_MS

        def another(tail: str) -> dict:
            return {**copy.deepcopy(newest), "slug": newest["slug"] + tail, "orders": {"up": {"id": tail, "hash": "0x" + tail, "state": "open", "filled": 0.0}}}
        # what is made in steps gives what it gives in one piece, whatever comes meanwhile: the records as they were listed
        ledger.save(another("%1"))
        listed = ledger.sheet()
        want, count = text(copy.deepcopy(listed.rows)), len(listed)
        work = P.core.Steps(lambda: text(listed)) if hasattr(P.core, "Steps") else None
        assert work is not None, "Steps"
        n = 0
        while not work.step(0.0):
            n += 1
            if n == 3:
                ledger.save(another("%2"))
        assert n > 3 and work.result() == want and len(listed) == count == len(ledger.rows) - 1, (n, count, len(ledger.rows))
        assert ledger.sheet().stale(number), "the shift changed under it: its sums do not stand for the next one"
        # an older build that ends after a newer one: its sums do not go over the newer one's
        older = ledger.sheet()
        ledger.save(another("%3"))
        newer = ledger.sheet()
        right = text(copy.deepcopy(newer.rows))
        assert text(newer) == right
        kept = ledger.shifts[number]
        assert text(older) != right and ledger.shifts[number] is kept
        assert text(ledger.sheet()) == right
        # ...and what a sheet was asked once it answers again, though its shift has moved on since
        ledger.save(another("%4"))
        assert text(newer) == right != text(ledger.sheet())
        ledger.close()
    print("in slices ok")


def any_records() -> None:
    """Records that are no ledger's: summed for the call; a sheet passes for the list it was made of."""
    with tempfile.TemporaryDirectory() as tmp:
        c = Changes(str(pathlib.Path(tmp) / "x.sqlite3"), 23)
        while len(c.ledger.rows) < 60:
            c.change()
        rows, sheet = list(c.ledger.rows.values()), c.ledger.sheet()
        assert len(sheet) == len(rows) and [r is q for r, q in zip(sheet, rows)] == [True] * len(rows) and P.sheet_of(sheet) is sheet
        lone = P.sheet_of(iter(rows))
        assert len(lone) == len(rows) and lone.ledger is None and not lone.made
        text = lambda x: json.dumps(P.review(x, c.now), default=repr)
        assert text(lone) == text(sheet) == text(iter(rows)) and lone.made
        assert P.cards_between([], "", "9999-12-31") == [] and P.sheet_of([]).shifts() == [] and P.review([], c.now)
        c.ledger.close()
    # the hours a shift is: eight, the first of a Beijing day the third of a UTC one — a weekend's are whole ones
    for start, day, weekend in ((dt.datetime(2026, 12, 26, 0, 0), "2026-12-26", True), (dt.datetime(2026, 12, 28, 7, 59), "2026-12-28", True), (dt.datetime(2026, 12, 28, 8, 0), "2026-12-28", False),
                                (dt.datetime(2026, 12, 25, 23, 59), "2026-12-25", False)):
        ms = int(start.replace(tzinfo=core.BEIJING).timestamp() * 1000)
        shift = P.shift_of(ms // P.SHIFT_MS)
        assert (shift.date, shift.weekend) == (day, weekend) and shift.start_ms <= ms < shift.start_ms + P.SHIFT_MS, (start, shift)
    print("any records ok")


def run() -> None:
    random_ledgers(range(int(os.environ.get("SEED", 1)), 10_000), float(os.environ.get("SECONDS", 6)))
    every_change()
    in_slices()
    any_records()
    print("REVIEW_SUMS_OK")


if __name__ == "__main__":
    run()
