"""1.154.95 — a level put into the ladder keeps the others resting (the owner, a level added to BTC 5-minute's deeper ones: "比如里面
我只新添加了一个 其它的不应该取消 直接加上一个新的"): adopt judged a resting deeper level by its place in the ladder, so a level put in
above it (or one taken out) moved every level after it, and each was withdrawn and quoted again. relevel moves such a level's record to
its place now (window#<index>, its level and attempt with it) before adopt judges it; a record on that key steps aside first; a level
not in the ladder now, or another size, is withdrawn as before; the first level never moves.

Run: python tests/test_preopen_relevel.py
"""
import asyncio
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW
START = NOW + 900_000
W = f"btc-updown-15m-{START // 1000}"


async def placed(db: dict, levels: str, **env) -> dict:
    """A window's levels placed under ``levels`` (the first 49¢ × 50): its records as they rest, by key."""
    ctl, api, clock = tp.controller([tp.market(at=START)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS=levels, PREOPEN_DEEP_AHEAD_MINUTES="0", **db, **env)
    await ctl.discover()
    clock.ms += P.FRESH_DEEP_WAIT_MS
    ctl.unpark()
    ctl.account_at = clock.ms
    for c in [ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())]:
        assert await ctl.place_pair(c) == "", c["slug"]
    rows = {k: dict(v) for k, v in ctl.ledger.rows.items()}
    assert all(r["phase"] == "active" for r in rows.values()), rows
    await tp.PreopenTests.finish(None, ctl)
    return rows


def restarted(db: dict, levels: str, **env):
    """The mode started again under ``levels`` (a setting saved on the control page): adopt run."""
    ctl, api, clock = tp.controller([tp.market(at=START)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS=levels, PREOPEN_DEEP_AHEAD_MINUTES="0", **db, **env)
    ctl.adopt()
    return ctl


hashes = lambda row: sorted(o["hash"] for o in row["orders"].values())
wanted = lambda ctl: [(k, lv, str(p), str(q)) for k, lv, p, q in ctl.wanted_levels(W, START, ctl.ledger.strikes(), dict(pending=0), "BTC-15M")]


async def main() -> None:
    # a level put in between: the one after it keeps resting at its new place; only the new one is wanted
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,46x40")
        assert sorted(before) == [W, W + "#1", W + "#2"]
        ctl = restarted(db, "48x20,47x30,46x40")
        rows = ctl.ledger.rows
        assert sorted(rows) == [W, W + "#1", W + "#3"], sorted(rows)
        moved = rows[W + "#3"]
        assert (moved["phase"], moved["level"], moved["price"], moved["shares"], moved["attempt"]) == ("active", 3, "0.46", "40", 0), moved
        assert hashes(moved) == hashes(before[W + "#2"]) and hashes(rows[W + "#1"]) == hashes(before[W + "#1"]), "the same orders, resting on"
        assert (ctl.relevelled, ctl.resumed) == (1, 3) and wanted(ctl) == [(W + "#2", 2, "0.47", "30")], (ctl.relevelled, ctl.resumed, wanted(ctl))
        assert "（其中 1 档在档位表里换了位置、价格份数没变：挂单留着，排队位置不丢）" in ctl.status()
        on_disk = {slug: json.loads(body) for slug, body in ctl.ledger.conn.execute("SELECT slug, body FROM pairs")}
        assert sorted(on_disk) == [W, W + "#1", W + "#3"] and on_disk[W + "#3"]["level"] == 3 and on_disk[W + "#3"]["slug"] == W + "#3", sorted(on_disk)
        assert P.record_key(moved) == W + "#3" and P.window_of(moved) == W
        await tp.PreopenTests.finish(None, ctl)

    # a level taken out between: it is withdrawn (stepping aside), the one after it moves down into its place
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,47x30,46x40")
        ctl = restarted(db, "48x20,46x40")
        rows = ctl.ledger.rows
        assert sorted(rows) == [W, W + "#1", W + "#2", W + "#2@0"], sorted(rows)
        gone, down = rows[W + "#2@0"], rows[W + "#2"]
        assert (gone["phase"], gone["price"], gone.get("free"), gone.get("reason")) == ("closing", "0.47", True, "设置不同，撤掉后重新报价"), gone
        assert hashes(gone) == hashes(before[W + "#2"]) and hashes(down) == hashes(before[W + "#3"])
        assert (down["phase"], down["level"], down["price"], down["attempt"]) == ("active", 2, "0.46", 1), down  # (the attempt after #2's last)
        assert ctl.relevelled == 1 and wanted(ctl) == [], wanted(ctl)
        await tp.PreopenTests.finish(None, ctl)

    # another size at a level: withdrawn and quoted again as before, nothing moves; a level added at the end: the others as they were
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x50")
        assert ctl.relevelled == 0 and ctl.ledger.rows[W + "#2"]["phase"] == "closing" and ctl.ledger.rows[W + "#1"]["phase"] == "active"
        await tp.PreopenTests.finish(None, ctl)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20")
        ctl = restarted(db, "48x20,46x40")
        assert ctl.relevelled == 0 and ctl.resumed == 2 and wanted(ctl) == [(W + "#2", 2, "0.46", "40")]
        await tp.PreopenTests.finish(None, ctl)

    # the first level never moves: its size changed, it is withdrawn; the deeper ones rest on
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x40", PREOPEN_SHARES="60")
        assert ctl.relevelled == 0 and ctl.ledger.rows[W]["phase"] == "closing"
        assert all(ctl.ledger.rows[k]["phase"] == "active" for k in (W + "#1", W + "#2"))
        await tp.PreopenTests.finish(None, ctl)

    # a record waiting on the new place (withdrawn, its final reads to come) steps aside; nothing is written over
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40,45x40")
        ctl = restarted(db, "48x20,46x40,45x40")
        ctl.ledger.rows[W + "#3"].update(phase="closing")  # 45¢ withdrawn a moment ago (as by a stop): its record still on #3
        ctl.ledger.save(ctl.ledger.rows[W + "#3"])
        waiting = hashes(ctl.ledger.rows[W + "#3"])
        await tp.PreopenTests.finish(None, ctl)
        ctl = restarted(db, "48x20,47x30,46x40")  # 47¢ put in: 46¢ moves from #2 to #3
        rows = ctl.ledger.rows
        assert sorted(rows) == [W, W + "#1", W + "#3", W + "#3@0"], sorted(rows)
        assert hashes(rows[W + "#3@0"]) == waiting and rows[W + "#3@0"]["phase"] == "closing", "stepped aside, kept"
        assert (rows[W + "#3"]["price"], rows[W + "#3"]["level"], rows[W + "#3"]["attempt"], rows[W + "#3"]["phase"]) == ("0.46", 3, 1, "active")
        assert wanted(ctl) == [(W + "#2", 2, "0.47", "30")]
        await tp.PreopenTests.finish(None, ctl)


asyncio.run(main())
print("PREOPEN_RELEVEL_OK")
