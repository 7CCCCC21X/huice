"""1.155.5 — the owner: "BNB 5分钟 和BNB 15分钟 BTC15分钟也加个单独的 / 跟ETH一样". BTC 15-minute's and BNB 5- and 15-minute's own pre-open
settings (PREOPEN_BTC15_*, PREOPEN_BNB5_*, PREOPEN_BNB15_*): the seven ETH 5- and 15-minute's have had since 1.154.75 — the first
level's price and shares, the deeper levels, the cancel time, the signed expiry, the entry cut-off, the horizon; each 0 / empty =
every card's.

- the table (PREOPEN_OWN) and the control page: each card's seven in a group of its own, named and hinted as ETH's are, the groups
  in the page's order (a coin's five minutes, then its fifteen);
- read and checked as ETH's: a card's own stand for that card alone; what does not fit is refused in that card's words;
- a window is timed, signed and quoted by its card's own; the status says them;
- a change of one card's own withdraws that card's resting pairs alone — and none of them with PREOPEN_KEEP_PLACED on (1.155.4);
- in a browser (skipped without Node's Playwright): the tabs, each new group's seven cards, a phone's width, one saved from the page.

Run: python tests/test_preopen_own_more.py
"""
import asyncio
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

D = m.D
NOW = tp.NOW
START = NOW + 900_000
WB, WE = f"btc-updown-15m-{START // 1000}", f"eth-updown-15m-{START // 1000}"
PARTS = ("PRICE_CENTS", "SHARES", "DEEP_LEVELS", "CANCEL_SECONDS", "EXPIRY_SECONDS", "ENTRY_SECONDS", "AHEAD_MINUTES")
NEW = (("BTC-15M", "BTC15", "BTC 15 分钟", "预挂15"), ("BNB-5M", "BNB5", "BNB 5 分钟", "预挂B5"), ("BNB-15M", "BNB15", "BNB 15 分钟", "预挂B15"))
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
OWN = {"PREOPEN_MARKETS": "btc,btc5,eth,eth5,bnb,bnb5", "PREOPEN_AHEAD_MINUTES": "120", "PREOPEN_PRICE_CENTS": "47", "PREOPEN_SHARES": "30", "PREOPEN_LEVELS": "43x40",
       "PREOPEN_BTC15_CANCEL_SECONDS": "45", "PREOPEN_BTC15_EXPIRY_SECONDS": "40", "PREOPEN_BTC15_SHARES": "5",
       "PREOPEN_BNB5_CANCEL_SECONDS": "120", "PREOPEN_BNB5_ENTRY_SECONDS": "240", "PREOPEN_BNB5_DEEP_LEVELS": "none", "PREOPEN_BNB5_AHEAD_MINUTES": "30",
       "PREOPEN_BNB15_PRICE_CENTS": "45", "PREOPEN_BNB15_DEEP_LEVELS": "42x20,40x30"}
WITHDRAWN = ("closing", True, "设置不同，撤掉后重新报价")
end = lambda row: (row["phase"], row.get("free"), row.get("reason"))


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def bad(**env) -> str:
    try:
        m.Config.from_env({**BASE, **env})
    except ValueError as error:
        return str(error)
    raise AssertionError(env)


def the_table_and_the_page() -> None:
    assert m.PREOPEN_OWN == (("BTC-5M", "BTC5", "BTC 5 分钟", "预挂5"), ("BTC-15M", "BTC15", "BTC 15 分钟", "预挂15"),
                             ("ETH-5M", "ETH5", "ETH 5 分钟", "预挂E5"), ("ETH-15M", "ETH15", "ETH 15 分钟", "预挂E15"),
                             ("BNB-5M", "BNB5", "BNB 5 分钟", "预挂B5"), ("BNB-15M", "BNB15", "BNB 15 分钟", "预挂B15")), m.PREOPEN_OWN
    cards = {r.key for r in m.preopen_cards()}
    assert all(key in cards for key, *_ in m.PREOPEN_OWN), "every card of the table is one the mode quotes"
    said = {k: (label, hint) for k, label, hint in m.CONTROL_KEYS}
    eth_keys = [f"PREOPEN_ETH15_{part}" for part in PARTS]
    for key, stem, name, group in NEW:
        keys = [k for k, _, _ in m.CONTROL_KEYS if m.CONTROL_FORMS.get(k, {}).get("group") == group]
        # (1.155.24 put the card's own daily loss line last in its group; 1.155.25: a row of the table under every card's — tests/test_card_lines.py)
        assert keys == [f"PREOPEN_{stem}_{part}" for part in PARTS] and set(keys) <= m.CONTROL_KEY_SET, (group, keys)
        for mine, eth in zip(keys, eth_keys):  # 跟ETH一样: ETH 15-minute's label, hint and form, the card's name (and the version) in them
            assert said[mine][0] == said[eth][0].replace("ETH 15 分钟", name) and said[mine][0].startswith(name + "："), said[mine][0]
            assert said[mine][1] == said[eth][1].replace("ETH 15 分钟", name).replace("（1.154.75）", "（1.155.5）"), (mine, said[mine][1])
            assert said[mine][1].startswith(f"只管 {name}卡（1.155.5）"), said[mine][1]
            assert m.CONTROL_FORMS[mine] == {**m.CONTROL_FORMS[eth], "group": group}, mine
    assert said["PREOPEN_ETH5_SHARES"][1].startswith("只管 ETH 5 分钟卡（1.154.75）"), "ETH's as they were"
    # the page: every group the settings name, in its order, each with a tab — a card's own right after the general group, the coins in turn
    # (1.155.17: a card's own group comes from the server — own_groups, the cards picked, the six by default — right after the page's 预挂)
    page = m.CONTROL_PAGE
    static = json.loads(re.search(r"const GROUPS=(\[\[.*?\]\]);", page).group(1))
    tabs = json.loads(re.search(r"const TAB_NAMES=(\{.*?\});", page).group(1))
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE}),
                m.Store(":memory:"), FM(NOW), None)
    own = bot.control_payload()["own_groups"]
    bot.store.close()
    assert [g for g, _ in static] == ["策略", "风控", "预挂", "规则", "高级"], static
    groups = [*static[:3], *([g, title] for g, title, _ in own), *static[3:]]
    tabs.update({g: name for g, _, name in own})
    assert [g for g, _ in groups] == ["策略", "风控", "预挂", "预挂5", "预挂15", "预挂E5", "预挂E15", "预挂B5", "预挂B15", "规则", "高级"], groups
    assert {f["group"] for f in m.CONTROL_FORMS.values() if not f["group"].startswith("预挂·")} == set(tabs) == {g for g, _ in groups}
    titles = dict(groups)
    for key, stem, name, group in m.PREOPEN_OWN:
        assert titles[group] == f"开盘前预挂 · {name}单独设置（留 0 / 留空 = 跟上面所有卡一样）" and tabs[group] == name.replace(" 分钟", "分"), (group, titles[group], tabs[group])
    assert "这张卡的撤单时间可以在控制台单独设：“预挂”里“单独设置哪几张卡”点亮它，就多出它自己的一组" in m.JOURNAL_PAGE  # (1.155.17)


def read_and_checked() -> None:
    assert m.Config.from_env(BASE).preopen.own == (), "nothing set: nothing of its own"
    s = m.Config.from_env({**BASE, **OWN}).preopen
    assert [k for k, _ in s.own] == ["BTC-15M", "BNB-5M", "BNB-15M"], s.own
    timing = lambda key: (s.timing(key).cancel_seconds, s.timing(key).expiry_seconds, s.timing(key).entry_seconds, s.timing(key).ahead_minutes)
    assert timing("BTC-15M") == (45, 40, 180, 120) and timing("BNB-5M") == (120, 10, 240, 30), (timing("BTC-15M"), timing("BNB-5M"))
    assert all(s.timing(key) is s for key in ("BNB-15M", "BTC-5M", "ETH-5M", "ETH-15M", "BTC-1H")), "a card without timing of its own: the general one"
    general = ((D("0.47"), D("30")), (D("0.43"), D("40")))
    assert s.levels_for("BTC-15M") == ((D("0.47"), D("5")), general[1]), "its first level's shares alone: the price and the deeper levels every card's"
    assert s.levels_for("BNB-5M") == general[:1], "none = its first level alone"
    assert s.levels_for("BNB-15M") == ((D("0.45"), D("30")), (D("0.42"), D("20")), (D("0.40"), D("30")))
    assert all(s.levels_for(key) == general for key in ("BTC-5M", "ETH-5M", "ETH-15M", "BTC-1H")), "every other card: the general ladder"
    # one card's own is that card's alone: BTC 15-minute's is not BTC 5-minute's, nor the other way
    both = m.Config.from_env({**BASE, "PREOPEN_BTC5_CANCEL_SECONDS": "15", "PREOPEN_BTC15_CANCEL_SECONDS": "60", "PREOPEN_BNB15_SHARES": "3"}).preopen
    assert (both.timing("BTC-5M").cancel_seconds, both.timing("BTC-15M").cancel_seconds, both.timing("BNB-15M").cancel_seconds, both.timing("BNB-5M").cancel_seconds) == (15, 60, 20, 20)
    assert both.levels_for("BNB-15M") == ((D("0.49"), D("3")),) and both.levels_for("BNB-5M") == both.levels == ((D("0.49"), D("10")),)
    # checked together with the general ones, refused in the card's own words
    said = bad(PREOPEN_BTC15_CANCEL_SECONDS="150")
    assert "BTC 15 分钟自己的预挂时间（PREOPEN_BTC15_*" in said and "现在是撤单 150、到期 10、新挂截止 180 秒" in said, said
    assert m.Config.from_env({**BASE, "PREOPEN_BTC15_CANCEL_SECONDS": "150", "PREOPEN_BTC15_ENTRY_SECONDS": "210"}).preopen.timing("BTC-15M").cancel_seconds == 150
    assert "BNB 5 分钟自己的预挂时间（PREOPEN_BNB5_*" in bad(PREOPEN_BNB5_EXPIRY_SECONDS="30"), "its expiry over the general cancel time"
    assert "BNB 15 分钟自己的预挂时间（PREOPEN_BNB15_*" in bad(PREOPEN_BNB15_AHEAD_MINUTES="2")
    assert "BNB 15 分钟的价格档位合起来是 1x10" in bad(PREOPEN_BNB15_PRICE_CENTS="1", PREOPEN_BNB15_SHARES="10"), "a side under Predict's dollar"
    assert "BTC 15 分钟的价格档位合起来是 49x10,49x10" in bad(PREOPEN_BTC15_DEEP_LEVELS="49x10"), "a deeper level no lower than the first"
    assert "PREOPEN_BNB5_DEEP_LEVELS 的格式是 价格x份数" in bad(PREOPEN_BNB5_DEEP_LEVELS="43")
    # (the mode off: read leniently, as every pre-open setting is)
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_BTC15_CANCEL_SECONDS": "150"}).preopen.enabled is False
    # what is in force goes back to the page as typed; a save from the page is read the same way
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE, **OWN}),
                m.Store(":memory:"), FM(NOW), None)
    shown = {k: bot.control_value(k) for _, stem, _, _ in NEW for k in (f"PREOPEN_{stem}_{part}" for part in PARTS)}
    assert shown == {"PREOPEN_BTC15_PRICE_CENTS": "0", "PREOPEN_BTC15_SHARES": "5", "PREOPEN_BTC15_DEEP_LEVELS": "", "PREOPEN_BTC15_CANCEL_SECONDS": "45",
                     "PREOPEN_BTC15_EXPIRY_SECONDS": "40", "PREOPEN_BTC15_ENTRY_SECONDS": "0", "PREOPEN_BTC15_AHEAD_MINUTES": "0",
                     "PREOPEN_BNB5_PRICE_CENTS": "0", "PREOPEN_BNB5_SHARES": "0", "PREOPEN_BNB5_DEEP_LEVELS": "none", "PREOPEN_BNB5_CANCEL_SECONDS": "120",
                     "PREOPEN_BNB5_EXPIRY_SECONDS": "0", "PREOPEN_BNB5_ENTRY_SECONDS": "240", "PREOPEN_BNB5_AHEAD_MINUTES": "30",
                     "PREOPEN_BNB15_PRICE_CENTS": "45", "PREOPEN_BNB15_SHARES": "0", "PREOPEN_BNB15_DEEP_LEVELS": "42x20,40x30", "PREOPEN_BNB15_CANCEL_SECONDS": "0",
                     "PREOPEN_BNB15_EXPIRY_SECONDS": "0", "PREOPEN_BNB15_ENTRY_SECONDS": "0", "PREOPEN_BNB15_AHEAD_MINUTES": "0"}, shown
    assert bot.control_set({"PREOPEN_BNB15_CANCEL_SECONDS": "60"})["ok"] and bot.config.preopen.timing("BNB-15M").cancel_seconds == 60
    refused = bot.control_set({"PREOPEN_BTC15_CANCEL_SECONDS": "150"})
    assert not refused["ok"] and "BTC 15 分钟自己的预挂时间" in refused["message"] and bot.config.preopen.timing("BTC-15M").cancel_seconds == 45, refused
    assert bot.control_set({"PREOPEN_BTC15_CANCEL_SECONDS": None})["ok"] and bot.control_value("PREOPEN_BTC15_CANCEL_SECONDS") == "45", "back to the environment's"
    bot.store.close()


async def timed_signed_and_quoted() -> None:
    markets = {"btc15": tp.market(at=NOW + 15 * 60_000, mid=8), "bnb5": tp.market(stem="bnb", at=NOW + 10 * 60_000, mid=7, minutes=5),
               "bnb15": tp.market(stem="bnb", at=NOW + 15 * 60_000, mid=9), "eth15": tp.market(stem="eth", at=NOW + 15 * 60_000, mid=10),
               "btc5": tp.market(at=NOW + 10 * 60_000, mid=11, minutes=5)}
    ctl, api, clock = tp.controller(list(markets.values()), **OWN)
    s, cfg = ctl.settings, ctl.owner.config
    c = {name: P.candidate(mk, NOW, cfg, s) for name, mk in markets.items()}
    assert {name: (x["key"], x["start_ms"] - x["cancel_ms"], x["start_ms"] // 1000 - x["expires"]) for name, x in c.items()} == {
        "btc15": ("BTC-15M", 45_000, 40), "bnb5": ("BNB-5M", 120_000, 10), "bnb15": ("BNB-15M", 20_000, 10), "eth15": ("ETH-15M", 20_000, 10),
        "btc5": ("BTC-5M", 20_000, 10)}, c
    # the entry cut-off and the horizon: BNB 5-minute's own, every other card's the general ones
    near = lambda stem: tp.market(stem=stem, at=NOW + 5 * 60_000, mid=20, minutes=5)
    assert P.candidate_problem(near("bnb"), NOW + 90_000, cfg, s) == "已开始或不足 240 秒", "210 s out — BNB 5-minute: its own 240 s"
    assert P.candidate_problem(near("eth"), NOW + 90_000, cfg, s) == "", "ETH 5-minute: the general 180 s"
    far = lambda stem: tp.market(stem=stem, at=NOW + 40 * 60_000, mid=21, minutes=5)
    assert P.candidate_problem(far("bnb"), NOW, cfg, s) == "开始还在 30 分钟之外（之后再扫）" and P.candidate_problem(far("eth"), NOW, cfg, s) == ""
    # the status says each quoted card's own
    status = ctl.status()
    for line in ("BTC 15 分钟自己的时间：开场前 45 秒撤单、40 秒签名到期，不足 180 秒不再新挂，只挂 120 分钟内开始的场次",
                 "BTC 15 分钟自己的档位：两边各 47.0¢×5 份、43.0¢×40 份",
                 "BNB 5 分钟自己的时间：开场前 120 秒撤单、10 秒签名到期，不足 240 秒不再新挂，只挂 30 分钟内开始的场次",
                 "BNB 5 分钟自己的档位：两边各 47.0¢×30 份\n",
                 "BNB 15 分钟自己的档位：两边各 45.0¢×30 份、42.0¢×20 份、40.0¢×30 份"):
        assert line in status, (line, status)
    assert not any(x in status for x in ("BNB 15 分钟自己的时间", "ETH 15 分钟自己的", "ETH 5 分钟自己的", "BTC 5 分钟自己的")), status
    assert status.index("BTC 15 分钟自己的时间") < status.index("BNB 5 分钟自己的时间") < status.index("BNB 15 分钟自己的档位"), "in the table's order"
    # placed: each window by its own card's ladder and signed expiry
    wanted = lambda name: [(lv, str(pr), str(n)) for _, lv, pr, n in ctl.wanted_levels(c[name]["slug"], c[name]["start_ms"], ctl.ledger.strikes(), dict(pending=0), c[name]["key"])]
    assert wanted("btc15") == [(0, "0.47", "5"), (1, "0.43", "40")] and wanted("bnb5") == [(0, "0.47", "30")], (wanted("btc15"), wanted("bnb5"))
    assert wanted("bnb15") == [(0, "0.45", "30"), (1, "0.42", "20"), (2, "0.4", "30")] and wanted("eth15") == [(0, "0.47", "30"), (1, "0.43", "40")], (wanted("bnb15"), wanted("eth15"))
    for name in ("btc15", "bnb5", "bnb15"):
        assert await ctl.place_pair(c[name]) == "", name
    rows = ctl.ledger.rows
    got = {k: (r["price"], r["shares"], r["start_ms"] // 1000 - r["expires"], (r["start_ms"] - r["cancel_ms"]) // 1000) for k, r in rows.items()}
    assert got == {c["btc15"]["slug"]: ("0.47", "5", 40, 45), c["bnb5"]["slug"]: ("0.47", "30", 10, 120), c["bnb15"]["slug"]: ("0.45", "30", 10, 20)}, got
    assert all(o["state"] == "open" for r in rows.values() for o in r["orders"].values())
    # ...and each is withdrawn at its own cancel time
    due = lambda t: sorted(r["key"] for r in ctl.due(t))
    assert due(c["bnb5"]["start_ms"] - 120_000) == ["BNB-5M"] and due(c["btc15"]["start_ms"] - 45_000) == ["BNB-5M", "BTC-15M"]
    assert due(c["btc15"]["start_ms"] - 20_000) == ["BNB-15M", "BNB-5M", "BTC-15M"]
    await tp.PreopenTests.finish(None, ctl)


GEN = {"PREOPEN_MARKETS": "btc,eth", "PREOPEN_LEVELS": "48x20", "PREOPEN_DEEP_AHEAD_MINUTES": "0"}
two = lambda: [tp.market(at=START, mid=123), tp.market(stem="eth", at=START, mid=456)]


async def placed(db: dict, **env) -> dict:
    """BTC's and ETH's 15-minute window of one start, placed under the general settings (49¢ × 50, 48¢ × 20): the records as they rest."""
    ctl, api, clock = tp.controller(two(), **GEN, **env, **db)
    for _ in range(3):
        await ctl.discover()
    clock.ms += P.FRESH_DEEP_WAIT_MS
    ctl.unpark()
    ctl.account_at = clock.ms
    for c in [ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())]:
        assert await ctl.place_pair(c) == "", c["slug"]
    rows = {k: dict(v) for k, v in ctl.ledger.rows.items()}
    assert sorted(rows) == [WB, WB + "#1", WE, WE + "#1"] and all(r["phase"] == "active" for r in rows.values()), sorted(rows)
    await tp.PreopenTests.finish(None, ctl)
    return rows


def restarted(db: dict, **env):
    """The mode started again with a card's own changed (a setting saved on the control page): adopt run."""
    ctl, api, clock = tp.controller(two(), **GEN, **env, **db)
    ctl.adopt()
    return ctl


async def a_change_is_its_cards_alone() -> None:
    phases = lambda ctl: {k: r["phase"] for k, r in sorted(ctl.ledger.rows.items())}
    cancel = lambda ctl: {k: (START - r["cancel_ms"]) // 1000 for k, r in sorted(ctl.ledger.rows.items())}
    # BTC 15-minute's first level at another size: its first level withdrawn to be quoted again, its deeper one and ETH's two as they rest
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db)
        ctl = restarted(db, PREOPEN_BTC15_SHARES="5")
        assert end(ctl.ledger.rows[WB]) == WITHDRAWN and phases(ctl) == {WB: "closing", WB + "#1": "active", WE: "active", WE + "#1": "active"}, phases(ctl)
        assert ctl.resumed == 3 and ctl.differs(ctl.ledger.rows[WE]) == "" and "BTC 15 分钟自己的档位：两边各 49.0¢×5 份、48.0¢×20 份" in ctl.status()
        await tp.PreopenTests.finish(None, ctl)
    # ...PREOPEN_KEEP_PLACED on (1.155.4): it rests on as placed, its window held as it is; ETH's window is not
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        before = await placed(db)
        ctl = restarted(db, PREOPEN_BTC15_SHARES="5", PREOPEN_KEEP_PLACED="on")
        assert set(phases(ctl).values()) == {"active"} and {k: v[0] for k, v in ctl.kept.items()} == {WB: "ladder"} and ctl.frozen == {WB: {WB}}, (phases(ctl), ctl.kept)
        assert ctl.ledger.rows[WB]["shares"] == before[WB]["shares"] == "50" and ctl.frozen_window(WB) and not ctl.frozen_window(WE)
        await tp.PreopenTests.finish(None, ctl)
    # its cancel time alone: nothing withdrawn, BTC 15-minute's pairs leave at the new time, ETH's at the general one
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db)
        ctl = restarted(db, PREOPEN_BTC15_CANCEL_SECONDS="45")
        assert set(phases(ctl).values()) == {"active"} and cancel(ctl) == {WB: 45, WB + "#1": 45, WE: 20, WE + "#1": 20} and ctl.resumed == 4, cancel(ctl)
        await tp.PreopenTests.finish(None, ctl)
    # its signed expiry moved away from the start: BTC 15-minute's two withdrawn to be signed again, ETH's as they rest
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db)
        ctl = restarted(db, PREOPEN_BTC15_CANCEL_SECONDS="45", PREOPEN_BTC15_EXPIRY_SECONDS="40")
        assert phases(ctl) == {WB: "closing", WB + "#1": "closing", WE: "active", WE + "#1": "active"} and end(ctl.ledger.rows[WB + "#1"]) == WITHDRAWN, phases(ctl)
        await tp.PreopenTests.finish(None, ctl)
    # ...PREOPEN_KEEP_PLACED on: they rest on, signed as they were, withdrawn at the new cancel time; nothing held back
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
        await placed(db)
        ctl = restarted(db, PREOPEN_BTC15_CANCEL_SECONDS="45", PREOPEN_BTC15_EXPIRY_SECONDS="40", PREOPEN_KEEP_PLACED="on")
        assert set(phases(ctl).values()) == {"active"} and {k: v[0] for k, v in ctl.kept.items()} == {WB: "expiry", WB + "#1": "expiry"} and ctl.frozen == {}, ctl.kept
        assert cancel(ctl) == {WB: 45, WB + "#1": 45, WE: 20, WE + "#1": 20} and ctl.ledger.rows[WB]["expires"] == START // 1000 - 10, cancel(ctl)
        await tp.PreopenTests.finish(None, ctl)


CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const out = {};
  for (const [name, w] of [['phone', 390], ['desk', 1280]]) {
    const page = await browser.newPage({ viewport: { width: w, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('dialog', d => d.accept());
    await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
    await page.goto(url);
    await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
    const r = { errors, groups: {} };
    r.tabs = await page.$$eval('#gtabs .gtab', els => els.map(e => [e.dataset.tab, e.textContent]));
    for (const tab of ['预挂15', '预挂B5', '预挂B15']) {
      await page.click(`#gtabs .gtab[data-tab="${tab}"]`);
      r.groups[tab] = { title: await page.$$eval('#cards .grp', els => els.map(e => e.textContent)),
                        labels: await page.$$eval('#cards .set:not(.lad) > .ttl > b', els => els.map(e => e.textContent)),
                        now: await page.$$eval('#cards .set:not(.lad) > .ttl .now > b', els => els.map(e => e.textContent)),
                        wide: await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth) };
    }
    if (name === 'phone') {  // one saved from the page: BNB 5-minute's cancel time, its 60 s
      await page.click('#gtabs .gtab[data-tab="预挂B5"]');
      const card = '#cards .set[data-key="PREOPEN_BNB5_CANCEL_SECONDS"]';
      await page.click(card + ' .opts button.opt[data-v="60"]');
      await page.waitForSelector(card + '.changed', { timeout: 8000 });
      r.saved = [await page.textContent(card + ' .ttl .now > b'), await page.$eval('#gtabs .gtab[data-tab="预挂B5"]', e => e.textContent)];
    }
    out[name] = r;
    await page.close();
  }
  console.log(JSON.stringify(out));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": key,
                             "PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc,bnb,bnb5", "PREOPEN_BTC15_SHARES": "5", "PREOPEN_BNB15_DEEP_LEVELS": "none"})
    bot = m.Bot(cfg, m.Store(":memory:"), FM(1_795_000_000_000), None)
    web = m.WebServer(bot, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{token}/control", key,
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 150)
        saved = bot.config.preopen.timing("BNB-5M").cancel_seconds
    finally:
        await web.stop()
        bot.store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    said = {k: label for k, label, _ in m.CONTROL_KEYS}
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])
        tabs = [t for t, _ in r["tabs"]]
        assert tabs[2:9] == ["预挂", "预挂5", "预挂15", "预挂E5", "预挂E15", "预挂B5", "预挂B15"], (name, tabs)
        text = dict(r["tabs"])
        assert text["预挂15"].startswith("BTC 15分7") and text["预挂B5"].startswith("BNB 5分7") and text["预挂B15"].startswith("BNB 15分7"), text  # (1.155.24's eighth, the daily loss line: 1.155.25, in the table)
        for (_, stem, card, group) in NEW:
            g = r["groups"][group]
            assert g["title"] == [f"开盘前预挂 · {card}单独设置（留 0 / 留空 = 跟上面所有卡一样）"] and g["wide"], (name, group, g["title"], g["wide"])
            assert g["labels"] == [said[f"PREOPEN_{stem}_{part}"] for part in PARTS], (name, group, g["labels"])  # (1.155.24's eighth: 1.155.25, in the table)
        # (what is in force, as the page writes it: BTC 15-minute's 5 shares, BNB 15-minute's first level alone, nothing of BNB 5-minute's own —
        # 1.155.6: where a card has none of its own, what holds for it, every card's: 49¢ × 10, no deeper level, 20 / 10 / 180 s, a day;
        # these read 0¢, 0 份, nothing, 0 秒, 0 分钟 — tests/test_preopen_own_now.py; 1.155.10: one wording for a card's own value and an
        # inherited one — the preset's name on a day (1440 分钟（挂满）), the form's words for none (只挂第一档: it read "none"))
        # (1.155.24 put each card's own daily loss line last here; 1.155.25: a row of the table under every card's line)
        assert r["groups"]["预挂15"]["now"] == ["49¢", "5 份", "只挂第一档", "20 秒", "10 秒", "180 秒", "1440 分钟（挂满）"], r["groups"]["预挂15"]["now"]
        assert r["groups"]["预挂B15"]["now"] == ["49¢", "10 份", "只挂第一档", "20 秒", "10 秒", "180 秒", "1440 分钟（挂满）"], r["groups"]["预挂B15"]["now"]
        # (the phone's pass saves BNB 5-minute's cancel time below; the desk's, after it, reads that)
        assert r["groups"]["预挂B5"]["now"] == ["49¢", "10 份", "只挂第一档", "20 秒" if name == "phone" else "60 秒", "10 秒", "180 秒", "1440 分钟（挂满）"], (name, r["groups"]["预挂B5"]["now"])
    assert result["phone"]["saved"][0] == "60 秒" and "改 1" in result["phone"]["saved"][1] and saved == 60, (result["phone"]["saved"], saved)
    print("browser ok")


async def main() -> None:
    the_table_and_the_page()
    read_and_checked()
    await timed_signed_and_quoted()
    await a_change_is_its_cards_alone()
    await browser_check()
    print("PREOPEN_OWN_MORE_OK")


asyncio.run(main())
