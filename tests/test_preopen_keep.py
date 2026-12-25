"""1.155.4 — PREOPEN_KEEP_PLACED (the owner, with BTC 5-minute's cancel time, signed expiry and entry cut-off on the control page:
"比如改完这个设置 可以选择新的市场才生效，旧的保持原样的 这样就不用全部重新挂了"). A changed level, or an expiry moved away from the start,
withdrew every resting pair it touched to sign it again. With the switch on:

- a resting pair that differs from the settings only in what is signed into its orders — its price, its size, its place in the ladder,
  an expiry later than they say — rests on as placed (differs: "ladder" / "expiry"), withdrawn at the cancel time the settings say;
- a window holding a pair kept at another price, size or level gets nothing added (frozen_window), until those pairs are gone;
- a level only added (the others as they were) is placed in the resting windows as with the switch off (1.154.95);
- what is not to rest at all — the card off, an order not open — is withdrawn as ever;
- the switch off again, or the settings back as they were placed: judged as ever.
Off (the default): everything as before.

Run: python tests/test_preopen_keep.py
"""
import asyncio
import dataclasses
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW
START = NOW + 900_000
W = f"btc-updown-15m-{START // 1000}"
ON = {"PREOPEN_KEEP_PLACED": "on"}
WITHDRAWN = ("closing", True, "设置不同，撤掉后重新报价")


def env_of(levels: str, env: dict) -> dict:
    return {"PREOPEN_MARKETS": "btc", "PREOPEN_LEVELS": levels, "PREOPEN_DEEP_AHEAD_MINUTES": "0", **env}


async def placed(db: dict, levels: str, **env) -> dict:
    """A window's levels placed under ``levels`` (the first 49¢ × 50): its records as they rest, by key."""
    ctl, api, clock = tp.controller([tp.market(at=START)], **env_of(levels, env), **db)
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
    ctl, api, clock = tp.controller([tp.market(at=START)], **env_of(levels, env), **db)
    ctl.adopt()
    return ctl


hashes = lambda row: sorted(o["hash"] for o in row["orders"].values())
wanted = lambda ctl: [(k, lv, str(p), str(q)) for k, lv, p, q in ctl.wanted_levels(W, START, ctl.ledger.strikes(), dict(pending=0), "BTC-15M")]
phases = lambda ctl: {k: r["phase"] for k, r in sorted(ctl.ledger.rows.items())}
how = lambda ctl: {k: v[0] for k, v in sorted(ctl.kept.items())}
end = lambda row: (row["phase"], row.get("free"), row.get("reason"))


def the_setting() -> None:
    base = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
    off, on = m.Config.from_env(base).preopen, m.Config.from_env({**base, **ON}).preopen
    assert (off.keep_placed, on.keep_placed, m.PreopenSettings().keep_placed) == (False, True, False), "off by default"
    assert off != on and dataclasses.replace(off, keep_placed=True) == on, "a change of it is a change of the settings: the mode starts again (LiveBot.preopen_apply)"
    # (1.155.10, B P3-02: on / 1 / true / yes — "yes" read off before)
    assert m.Config.from_env({**base, "PREOPEN_KEEP_PLACED": " ON "}).preopen.keep_placed and m.Config.from_env({**base, "PREOPEN_KEEP_PLACED": "yes"}).preopen.keep_placed
    assert not m.Config.from_env({**base, "PREOPEN_KEEP_PLACED": "no"}).preopen.keep_placed
    form = m.CONTROL_FORMS["PREOPEN_KEEP_PLACED"]
    assert (form["kind"], form["group"], [o[0] for o in form["options"]]) == ("choice", "预挂", ["off", "on"]) and "PREOPEN_KEEP_PLACED" in m.CONTROL_KEY_SET
    name, hint = next((label, text) for key, label, text in m.CONTROL_KEYS if key == "PREOPEN_KEEP_PLACED")
    assert name == "改设置只对新挂的生效"
    for said in ("关（默认）", "已挂的单一张都不撤", "不往里补新档", "“开场前几秒撤单”不受这项影响", "多加一档", "照样撤", "把这项从开改回关", "/preopen"):
        assert said in hint, said
    hints = {key: text for key, _, text in m.CONTROL_KEYS}
    for key in ("PREOPEN_EXPIRY_SECONDS", "PREOPEN_BTC5_EXPIRY_SECONDS", "PREOPEN_ETH5_EXPIRY_SECONDS", "PREOPEN_ETH15_EXPIRY_SECONDS"):
        assert "“改设置只对新挂的生效”开着时不撤，已挂的按原来签的时间到期" in hints[key], key
    for key in ("PREOPEN_CANCEL_SECONDS", "PREOPEN_BTC5_CANCEL_SECONDS", "PREOPEN_ETH5_CANCEL_SECONDS", "PREOPEN_ETH15_CANCEL_SECONDS"):
        assert "改了不撤已挂的单" in hints[key], key

    class FM:
        def __init__(self, now): self.now, self.config = now, None
        def now_ms(self): return self.now
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREOPEN_15M": "on",
                                   "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}), m.Store(":memory:"), FM(NOW), None)
    assert bot.control_value("PREOPEN_KEEP_PLACED") == "off"
    assert bot.control_set({"PREOPEN_KEEP_PLACED": "on"})["ok"]
    assert (bot.config.preopen.keep_placed, bot.control_value("PREOPEN_KEEP_PLACED")) == (True, "on")
    assert bot.control_set({"PREOPEN_KEEP_PLACED": "off"})["ok"] and bot.config.preopen.keep_placed is False


async def main() -> None:
    the_setting()

    # --- another size at a deeper level ---------------------------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,46x40")
        assert sorted(before) == [W, W + "#1", W + "#2"]
        # off (the default): withdrawn to be quoted again, as before — and what it differs in is said
        ctl = restarted(db, "48x20,46x50")
        assert ctl.differs(before[W + "#2"]) == "ladder" and ctl.differs(before[W + "#1"]) == "" and not ctl.resumable(before[W + "#2"])
        assert end(ctl.ledger.rows[W + "#2"]) == WITHDRAWN and (ctl.resumed, ctl.kept, ctl.frozen) == (2, {}, {})
        assert "按挂出去时的样子留着" not in ctl.status()
        await tp.PreopenTests.finish(None, ctl)

    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x50", **ON)
        rows = ctl.ledger.rows
        assert phases(ctl) == {W: "active", W + "#1": "active", W + "#2": "active"}, phases(ctl)
        assert all(hashes(rows[k]) == hashes(before[k]) for k in before), "the same orders, resting on"
        kept = rows[W + "#2"]
        assert (kept["price"], kept["shares"], kept["level"], kept.get("free"), kept.get("reason")) == ("0.46", "40", 2, None, None), kept
        assert (ctl.resumed, how(ctl), ctl.frozen) == (3, {W + "#2": "ladder"}, {W: {W + "#2"}}), (ctl.resumed, ctl.kept, ctl.frozen)
        assert ctl.kept_how(kept) == "ladder" and ctl.kept_how(rows[W + "#1"]) == "" and not ctl.resumable(kept)
        assert kept["cancel_ms"] == START - 20_000 and kept["expires"] == START // 1000 - 10
        # the window as it is: nothing wanted in it, nothing counted as waiting to be placed
        assert ctl.frozen_window(W) and wanted(ctl) == [] and ctl.unplaced() == (0, 0, 0.0), (wanted(ctl), ctl.unplaced())
        status = ctl.status()
        assert ("挂着的里面 1 条跟现在的设置不一样、按挂出去时的样子留着（“改设置只对新挂的生效”开着）：1 条是价格、份数或档位不同（它们所在的 1 场保持原样、不补新档）"
                f"；都按现在的撤单时间撤，最晚的一场 {P.when(START, NOW)} 开场，之后挂着的就都是现在的设置；想让它们马上按现在的设置重挂，把那一项关掉") in status, status
        assert "本次启动接管 1 场 3 档" in status and "已发布未挂" not in status  # (1.155.50: one round's three levels — "3 场" it said)
        # it is withdrawn at its cancel time as any resting pair (the cancellation loop's due)
        assert kept not in ctl.due(START - 21_000) and kept in ctl.due(START - 20_000)
        # those pairs gone (withdrawn and verified): the window is quoted as the settings say
        kept.update(phase="closing")
        assert ctl.frozen_window(W) and wanted(ctl) == [], "withdrawn, its final reads to come: still as it is"
        kept.update(phase="closed", accounted=True)
        assert not ctl.frozen_window(W) and ctl.frozen == {} and wanted(ctl) == [(W + "#2", 2, "0.46", "50")], wanted(ctl)
        await tp.PreopenTests.finish(None, ctl)

        # the switch on, the settings back as they were placed: as the settings say again — nothing kept, nothing frozen
        ctl = restarted(db, "48x20,46x40", **ON)
        assert (ctl.resumed, ctl.kept, ctl.frozen, wanted(ctl)) == (3, {}, {}, []) and "按挂出去时的样子留着" not in ctl.status()
        await tp.PreopenTests.finish(None, ctl)
        # ...changed again, kept; then the switch off: withdrawn to be quoted again, as ever
        ctl = restarted(db, "48x20,46x50", **ON)
        assert how(ctl) == {W + "#2": "ladder"}
        await tp.PreopenTests.finish(None, ctl)
        ctl = restarted(db, "48x20,46x50")
        assert end(ctl.ledger.rows[W + "#2"]) == WITHDRAWN and (ctl.resumed, ctl.kept, ctl.frozen) == (2, {}, {})
        assert [r["phase"] for k, r in sorted(ctl.ledger.rows.items()) if k != W + "#2"] == ["active", "active"]
        await tp.PreopenTests.finish(None, ctl)

    # --- the first level's size; a level dropped; a level added to a window kept as it is ---------------------------------------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x40", PREOPEN_SHARES="60", **ON)
        assert phases(ctl) == {W: "active", W + "#1": "active", W + "#2": "active"} and how(ctl) == {W: "ladder"} and wanted(ctl) == []
        await tp.PreopenTests.finish(None, ctl)
        ctl = restarted(db, "48x20", **ON)  # 46¢ taken out: it rests on to its window
        assert phases(ctl)[W + "#2"] == "active" and how(ctl) == {W + "#2": "ladder"} and wanted(ctl) == [] and ctl.relevelled == 0
        await tp.PreopenTests.finish(None, ctl)
        # 48¢ × 20 -> × 40, and two levels more: the old 48¢ kept, and neither new level put beside it
        ctl = restarted(db, "48x40,46x40,45x40,44x40", **ON)
        assert how(ctl) == {W + "#1": "ladder"} and phases(ctl) == {W: "active", W + "#1": "active", W + "#2": "active"}
        assert wanted(ctl) == [] and ctl.unplaced() == (0, 0, 0.0), "nothing added to a window holding another ladder's level"
        await tp.PreopenTests.finish(None, ctl)

    # --- a level only added: placed in the resting windows, the switch on or off (1.154.95) ---------------------------------------
    for switch in ({}, ON):
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
            before = await placed(db, "48x20,46x40")
            ctl = restarted(db, "48x20,46x40,45x40", **switch)  # at the end
            assert (ctl.resumed, ctl.kept, ctl.frozen) == (3, {}, {}) and wanted(ctl) == [(W + "#3", 3, "0.45", "40")], (switch, wanted(ctl))
            assert ctl.unplaced() == (1, 1, 2 * 0.45 * 40)
            await tp.PreopenTests.finish(None, ctl)
            ctl = restarted(db, "48x20,47x30,46x40", **switch)  # in between: 46¢ moves to its new place (relevel), 47¢ is wanted
            assert sorted(ctl.ledger.rows) == [W, W + "#1", W + "#3"] and hashes(ctl.ledger.rows[W + "#3"]) == hashes(before[W + "#2"])
            assert (ctl.relevelled, ctl.resumed, ctl.kept) == (1, 3, {}) and wanted(ctl) == [(W + "#2", 2, "0.47", "30")], (switch, wanted(ctl))
            await tp.PreopenTests.finish(None, ctl)

    # --- a level taken out between: nothing steps aside — the one taken out rests on where it is, and so does the one after it ------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,47x30,46x40")
        ctl = restarted(db, "48x20,46x40", **ON)
        rows = ctl.ledger.rows
        assert sorted(rows) == [W, W + "#1", W + "#2", W + "#3"], sorted(rows)  # (no record under a superseded one's name)
        assert all(r["phase"] == "active" for r in rows.values()) and all(hashes(rows[k]) == hashes(before[k]) for k in before)
        assert (ctl.relevelled, ctl.resumed, how(ctl)) == (0, 4, {W + "#2": "ladder", W + "#3": "ladder"}), (ctl.relevelled, how(ctl))
        assert (rows[W + "#2"]["price"], rows[W + "#2"]["level"], rows[W + "#3"]["price"], rows[W + "#3"]["level"]) == ("0.47", 2, "0.46", 3)
        assert wanted(ctl) == [] and "2 条是价格、份数或档位不同（它们所在的 1 场保持原样、不补新档）" in ctl.status()
        await tp.PreopenTests.finish(None, ctl)
    # ...the first of the deeper ones taken out: none of those after it moves (each would take the place of one that stays)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,47x30,46x40,45x40")
        ctl = restarted(db, "47x30,46x40,45x40", **ON)
        assert sorted(ctl.ledger.rows) == [W, W + "#1", W + "#2", W + "#3", W + "#4"] and ctl.relevelled == 0
        assert how(ctl) == {W + f"#{i}": "ladder" for i in (1, 2, 3, 4)} and set(phases(ctl).values()) == {"active"} and wanted(ctl) == []
        await tp.PreopenTests.finish(None, ctl)
    # ...a level kept beside levels that move to places left free: those move as ever, and the window is as it is
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20,46x40,44x40")
        ctl = restarted(db, "48x30,47x30,46x40,44x40", **ON)
        rows = ctl.ledger.rows
        assert sorted(rows) == [W, W + "#1", W + "#3", W + "#4"] and ctl.relevelled == 2 and how(ctl) == {W + "#1": "ladder"}, (sorted(rows), how(ctl))
        assert hashes(rows[W + "#3"]) == hashes(before[W + "#2"]) and hashes(rows[W + "#4"]) == hashes(before[W + "#3"])
        assert wanted(ctl) == [], "47¢ is not put into a window that holds the old 48¢ × 20"
        await tp.PreopenTests.finish(None, ctl)

    # --- the signed expiry moved away from the start -------------------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20")
        later = {"PREOPEN_EXPIRY_SECONDS": "20", "PREOPEN_CANCEL_SECONDS": "30"}
        ctl = restarted(db, "48x20", **later)  # off: withdrawn to be signed again, as before
        assert [end(r) for r in ctl.ledger.rows.values()] == [WITHDRAWN, WITHDRAWN] and ctl.resumed == 0
        assert ctl.differs(before[W]) == "expiry"
        await tp.PreopenTests.finish(None, ctl)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db, "48x20")
        ctl = restarted(db, "48x20,46x40", **later, **ON)  # (and a level added with it)
        rows = ctl.ledger.rows
        assert phases(ctl) == {W: "active", W + "#1": "active"} and how(ctl) == {W: "expiry", W + "#1": "expiry"} and ctl.frozen == {}
        # withdrawn at the cancel time the settings say now; its signature, the backstop, as it was signed
        assert all((r["cancel_ms"], r["expires"]) == (START - 30_000, START // 1000 - 10) for r in rows.values())
        assert all(hashes(rows[k]) == hashes(before[k]) for k in before)
        # its ladder is the settings': the level added is placed in it, signed as the settings say now
        assert wanted(ctl) == [(W + "#2", 2, "0.46", "40")]
        new = P.candidate(tp.market(at=START), NOW, ctl.owner.config, ctl.settings)
        assert (START - new["cancel_ms"], START // 1000 - new["expires"]) == (30_000, 20)
        assert ("挂着的里面 2 条跟现在的设置不一样、按挂出去时的样子留着（“改设置只对新挂的生效”开着）：2 条是到期时间签得比现在的设置晚；都按现在的撤单时间撤") in ctl.status()
        await tp.PreopenTests.finish(None, ctl)
        # ...the expiry moved towards the start: resting on as since 1.154.54, the switch on or off — not "kept"
        ctl = restarted(db, "48x20", PREOPEN_EXPIRY_SECONDS="5", PREOPEN_CANCEL_SECONDS="12", **ON)
        assert phases(ctl) == {W: "active", W + "#1": "active"} and ctl.kept == {} and ctl.ledger.rows[W]["cancel_ms"] == START - 12_000
        assert "是改设置前签的" in ctl.status() and "按挂出去时的样子留着" not in ctl.status()
        await tp.PreopenTests.finish(None, ctl)
        # ...another size and a later expiry together: one pair, counted once, by its ladder
        ctl = restarted(db, "48x30", **later, **ON)
        assert how(ctl) == {W: "expiry", W + "#1": "ladder"} and wanted(ctl) == []
        assert "：1 条是价格、份数或档位不同（它们所在的 1 场保持原样、不补新档），1 条是到期时间签得比现在的设置晚；" in ctl.status()
        await tp.PreopenTests.finish(None, ctl)

    # --- what is not to rest at all is withdrawn, the switch on --------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x50", **ON)
        ctl.ledger.rows[W + "#2"]["orders"]["up"].update(state="unknown")  # an order of the kept pair no longer known open
        ctl.ledger.rows[W + "#1"]["orders"]["down"].update(id="")          # ...and one of a pair as the settings say without its id
        ctl.ledger.save_many([ctl.ledger.rows[W + "#2"], ctl.ledger.rows[W + "#1"]])
        await tp.PreopenTests.finish(None, ctl)
        ctl = restarted(db, "48x20,46x50", **ON)
        assert ctl.differs(ctl.ledger.rows[W + "#2"]) is None and ctl.differs(ctl.ledger.rows[W + "#1"]) is None
        assert phases(ctl) == {W: "active", W + "#1": "closing", W + "#2": "closing"} and (ctl.resumed, ctl.kept) == (1, {})
        await tp.PreopenTests.finish(None, ctl)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x50", **{**ON, "PREOPEN_MARKETS": "eth"})  # the card switched off
        assert set(phases(ctl).values()) == {"closing"} and (ctl.resumed, ctl.kept, ctl.frozen) == (0, {}, {})
        await tp.PreopenTests.finish(None, ctl)
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db, "48x20,46x40")
        ctl = restarted(db, "48x20,46x50", **ON)
        # a record whose own figures are not its orders' (never this code's doing): nothing to keep it by
        odd = dict(ctl.ledger.rows[W + "#2"], shares="45")
        assert ctl.differs(odd) is None and ctl.differs(dict(odd, shares="0")) is None and ctl.differs(dict(odd, shares="40")) == "ladder"
        assert ctl.differs(dict(odd, shares="40", expires=0)) is None
        # a record another has taken the key of since (the level quoted again): the new one is not "kept"
        again = dict(ctl.ledger.rows[W + "#2"], created_ms=NOW + 5)
        assert ctl.kept_how(ctl.ledger.rows[W + "#2"]) == "ladder" and ctl.kept_how(again) == ""
        await tp.PreopenTests.finish(None, ctl)

    # --- the listed windows as they are; the one listed next as the settings say; the kept pairs withdrawn at their cancel time -------
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        first, second, third = (tp.market(at=NOW + n * 900_000, mid=200 + n) for n in (1, 2, 3))
        w1, w2, w3 = (f"btc-updown-15m-{(NOW + n * 900_000) // 1000}" for n in (1, 2, 3))
        drain = lambda c: [c.queue.get_nowait()[2] for _ in range(c.queue.qsize())]
        ctl, api, clock = tp.controller([first, second], **env_of("48x20,46x40", {}), **db)
        await ctl.discover()
        clock.ms += P.FRESH_DEEP_WAIT_MS
        ctl.unpark()
        ctl.account_at = clock.ms
        for c in drain(ctl):
            assert await ctl.place_pair(c) == "", c["slug"]
        assert sorted(ctl.ledger.rows) == sorted(w + tail for w in (w1, w2) for tail in ("", "#1", "#2")) and len(api.sent) == 12
        ctl.keep_on_stop = True  # (a setting saved on the control page: the orders stay on the book, the next controller takes them over)
        await ctl.on_stop()
        await tp.PreopenTests.finish(None, ctl)
        assert api.removed == []

        again, _, clock = tp.controller([first, second, third], **env_of("48x20,46x20", ON), **db)  # 46¢ × 40 -> × 20; the third window listed since
        again.api = again.cancel_api = api
        api.ctl = again
        api.markets[str(third["id"])] = third
        again.adopt()
        assert how(again) == {w1 + "#2": "ladder", w2 + "#2": "ladder"} and again.resumed == 6 and sorted(again.frozen) == [w1, w2]
        await again.discover()
        clock.ms += P.FRESH_DEEP_WAIT_MS
        again.unpark()
        again.account_at = clock.ms
        queued = drain(again)
        assert sorted(c["slug"] for c in queued) == [w3, w3 + "#1", w3 + "#2"], sorted(c["slug"] for c in queued)  # nothing of the old windows'
        for c in queued:
            assert await again.place_pair(c) == "", c["slug"]
        rows = again.ledger.rows
        assert [(rows[w + "#2"]["price"], rows[w + "#2"]["shares"], rows[w + "#2"]["phase"]) for w in (w1, w2, w3)] == [("0.46", "40", "active")] * 2 + [("0.46", "20", "active")]
        assert api.removed == [] and len(api.sent) == 18 and again.kept_how(rows[w3 + "#2"]) == "" and again.requoted == 0
        status = again.status()
        assert "2 条是价格、份数或档位不同（它们所在的 2 场保持原样、不补新档）" in status and f"最晚的一场 {P.when(NOW + 1_800_000, clock.ms)} 开场" in status, status
        assert "已发布未挂" not in status
        # the first window's cancel time: its three pairs, the kept one among them, are withdrawn together
        clock.ms = NOW + 900_000 - 20_000
        due = again.due(clock.ms)
        assert sorted(x["slug"] for x in due) == [w1, w1 + "#1", w1 + "#2"], sorted(x["slug"] for x in due)
        await again.cancel_many(due, "deadline")
        assert sorted(api.removed) == sorted(str(o["id"]) for k in (w1, w1 + "#1", w1 + "#2") for o in rows[k]["orders"].values()), api.removed
        assert rows[w1 + "#2"]["phase"] != "active" and again.frozen_window(w1), "withdrawn, its final reads to come"
        await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
        clock.ms = max(int(rows[k]["retry_ms"]) for k in (w1, w1 + "#1", w1 + "#2"))  # the final reads, LATE_FILL_MS on
        for pair in again.due(clock.ms):
            again.bookkeep(pair)
            again.launch_reconcile(pair)
        await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
        assert rows[w1 + "#2"].get("accounted") and not again.frozen_window(w1) and sorted(again.frozen) == [w2]
        assert "1 条是价格、份数或档位不同（它们所在的 1 场保持原样、不补新档）" in again.status()
        await tp.PreopenTests.finish(None, again)


asyncio.run(main())
print("PREOPEN_KEEP_OK")
