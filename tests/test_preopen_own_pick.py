"""1.155.17 — the owner: "预挂的市场可以自定义单独设置". Any pre-open card may have the seven settings of its own BTC's, ETH's and BNB's
5- and 15-minute cards have had (1.152.0, 1.154.75, 1.155.5): the first level's price and shares, the deeper levels, the cancel time,
the signed expiry, the entry cut-off, the horizon — each 0 / empty = every card's. Which cards have them is the owner's to pick on the
control page (PREOPEN_OWN_MARKETS, 单独设置哪几张卡; the six by default): each card picked has a tab of its own.

- the table (preopen_own_table): every card once, the six first as they were, the rest in the chips' order, each with its stem, name
  and group; each card's seven on the control page, labelled, hinted and preset as the six's are;
- read: a card's own only while it is picked — what is saved or set for one not picked stays, unread, and blocks nothing; refused in
  the card's words; a pick alone is no change of the settings (the mode is not started again), one that brings values is;
- the control page's data: a card's settings and its group (own_groups) while it is picked; the answer names the tab that came or
  went; a card picked again brings back what it was left with, and a value that no longer fits is dropped and named (the save goes
  on; one of the environment's is refused, in the card's words); at the start the pick is laid before the values it reads;
- quoted: a gold window timed, signed and quoted by gold's own; the status says them and counts none of them as signed early;
- in a browser (skipped without Node's Playwright): the picker, the new tab after BNB 15分, its seven, a save, the tab gone and back.

Run: python tests/test_preopen_own_pick.py
"""
import asyncio
import json
import os
import pathlib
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
PARTS = m.PREOPEN_OWN_PARTS
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
PAGE = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}
SIX = ["预挂5", "预挂15", "预挂E5", "预挂E15", "预挂B5", "预挂B15"]
SIX_TABS = ["BTC 5分", "BTC 15分", "ETH 5分", "ETH 15分", "BNB 5分", "BNB 15分"]
DEFAULT = "btc,eth,bnb,btc5,eth5,bnb5"  # (the six, as the page writes them: the chips' order)
WITH_GOLD = DEFAULT + ",xau"


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def bad(**env) -> str:
    try:
        m.Config.from_env({**BASE, **env})
    except ValueError as error:
        return str(error)
    raise AssertionError(env)


def bot_of(store=None, **env):
    return m.Bot(m.Config.from_env({**PAGE, **BASE, **env}), store or m.Store(":memory:"), FM(NOW), None)


def the_table() -> None:
    table = m.preopen_own_table()
    assert table[:6] == m.PREOPEN_OWN, "the six first, as they were"
    cards = {r.key: r for r in m.preopen_cards()}
    assert sorted(k for k, *_ in table) == sorted(cards) and len(table) == 29, "every card the mode quotes, once"
    chips = [short for short, _ in m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"]]
    assert [cards[k].short for k, *_ in table[6:]] == [c for c in chips if c not in DEFAULT.split(",")], "the rest in the chips' order"
    row = {k: (stem, name, group) for k, stem, name, group in table}
    assert row["XAU-15M"] == ("XAU15", "黄金 15 分钟", "预挂·XAU15") and row["BTC-1H"] == ("BTC1H", "BTC 小时", "预挂·BTC1H"), (row["XAU-15M"], row["BTC-1H"])
    assert row["ETH-1D"] == ("ETH1D", "ETH 日", "预挂·ETH1D") and row["SKHYNIX-15M"] == ("SKHYNIX15", "SK 海力士 15 分钟", "预挂·SKHYNIX15")
    assert row["QQQ-15M"] == ("QQQ15", "纳指ETF 15 分钟", "预挂·QQQ15") and row["UNITREE-15M"] == ("UNITREE15", "宇树 15 分钟", "预挂·UNITREE15")
    assert all(m.preopen_own_stem(k) == stem for k, stem, *_ in table), "the six named by the same rule"
    stems = [stem for _, stem, *_ in table]
    assert len(set(stems)) == len(stems) == len({g for *_, g in table}), "a stem and a group each"
    own = {f"PREOPEN_{s}_{p}" for s in stems for p in PARTS}
    # (1.155.24 made the card's own daily loss line an eighth; 1.155.25: read for any card, picked or not — none of a card's own any more)
    assert len(own) == 29 * 7 and own <= m.CONTROL_KEY_SET and set(m.preopen_own_setting_cards()) == own | {
        "PREOPEN_BTC5_LEVELS", "PREOPEN_BTC5_SURGE", "PREOPEN_BTC5_SURGE_PCT", "PREOPEN_BTC5_SURGE_SECONDS",  # (those three: 1.155.53)
        "PREOPEN_BTC5_WATCH", "PREOPEN_BTC5_WATCH_ADDRESSES", "PREOPEN_BTC5_WATCH_MINUTES",  # (1.155.60)
        "PREOPEN_BTC5_WATCH_RESUME_MINUTES"}  # (1.155.62)
    assert not own & {"PREOPEN_PRICE_CENTS", "PREOPEN_SHARES", "PREOPEN_LEVELS", "PREOPEN_CANCEL_SECONDS", "PREOPEN_EXPIRY_SECONDS",
                      "PREOPEN_ENTRY_SECONDS", "PREOPEN_AHEAD_MINUTES", "PREOPEN_DEEP_AHEAD_MINUTES", "PREOPEN_MARKETS"}
    # each card's seven on the control page: ETH 15-minute's label, hint and form, the card's name and the version in them
    said = {k: (label, hint) for k, label, hint in m.CONTROL_KEYS}
    eth = [f"PREOPEN_ETH15_{p}" for p in PARTS]
    for key, stem, name, group in table[6:]:
        keys = [k for k, _, _ in m.CONTROL_KEYS if m.CONTROL_FORMS[k]["group"] == group]
        assert keys == [f"PREOPEN_{stem}_{p}" for p in PARTS], (group, keys)
        for mine, theirs in zip(keys, eth):
            assert said[mine][0] == said[theirs][0].replace("ETH 15 分钟", name) and said[mine][0].startswith(name + "："), said[mine][0]
            # (1.155.24: the card's own daily loss line says one thing more on a daily card — a window a day: nothing left to stop)
            more = "。日卡一天只有一场：这条线基本停不到它" if mine.endswith("_MAX_DAILY_LOSS_USD") and stem.endswith("1D") else ""
            assert said[mine][1] == said[theirs][1].replace("ETH 15 分钟", name).replace("（1.154.75）", "（1.155.17）") + more, (mine, said[mine][1])
            assert m.CONTROL_FORMS[mine] == {**m.CONTROL_FORMS[theirs], "group": group}, mine
        assert f"PREOPEN_{stem}_DEEP_LEVELS" in m.CONTROL_CLEARABLE, "its 跟所有卡一样 saved as itself"
    assert said["PREOPEN_XAU15_SHARES"][1].startswith("只管 黄金 15 分钟卡（1.155.17）；0 = 跟所有卡一样"), said["PREOPEN_XAU15_SHARES"][1]
    # the picker: after the other 'which' settings (周末挂哪几张卡, 美股卡挂哪些时段 — the latter kept beside the former), the same chips
    keys = [k for k, _, _ in m.CONTROL_KEYS]
    assert (keys.index("PREOPEN_OWN_MARKETS") == keys.index("PREOPEN_US_PRE_CANCEL_SECONDS") + 1 == keys.index("PREOPEN_US_HOURS") + 2
            == keys.index("PREOPEN_WEEKEND_MARKETS") + 3)  # (1.155.40: the US stock cards' pre-market cancel time beside their hours)
    form = m.CONTROL_FORMS["PREOPEN_OWN_MARKETS"]
    assert (form["kind"], form["group"], form["none"], form["options"]) == ("multi", "预挂", "none", m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"]), form
    assert said["PREOPEN_OWN_MARKETS"][0] == "单独设置哪几张卡" and "默认点亮原来那六张：BTC、ETH、BNB 的 5 分和 15 分" in said["PREOPEN_OWN_MARKETS"][1]
    assert "再点亮就恢复" in said["PREOPEN_OWN_MARKETS"][1] and "再点亮那张卡就恢复" in form["offask"]
    # (the helper that makes a card's seven is not the pre-open mode's API keys' one of the same old name, defined further down)
    assert m.preopen_own_control_keys("XAU15", "黄金 15 分钟", "1.155.17")[0][0] == "PREOPEN_XAU15_PRICE_CENTS"


def read_and_checked() -> None:
    gold = {"PREOPEN_XAU15_PRICE_CENTS": "45", "PREOPEN_XAU15_CANCEL_SECONDS": "60", "PREOPEN_XAU15_ENTRY_SECONDS": "240"}
    s = m.Config.from_env({**BASE, **gold}).preopen
    assert s.own_picked == m.PREOPEN_OWN_DEFAULT == frozenset(k for k, *_ in m.PREOPEN_OWN) and s.own == (), "gold not picked: its own unread"
    assert s.levels_for("XAU-15M") == s.levels and s.timing("XAU-15M") is s
    # ...nor checked: a value that would be refused blocks nothing while its card is not picked
    assert m.Config.from_env({**BASE, "PREOPEN_XAU15_PRICE_CENTS": "55", "PREOPEN_BTC1H_CANCEL_SECONDS": "5000"}).preopen.own == ()
    s = m.Config.from_env({**BASE, **gold, "PREOPEN_OWN_MARKETS": "xau,btc1h", "PREOPEN_BTC1H_SHARES": "3", "PREOPEN_BTC5_CANCEL_SECONDS": "15"}).preopen
    assert s.own_picked == {"XAU-15M", "BTC-1H"} and [k for k, _ in s.own] == ["BTC-1H", "XAU-15M"], s.own
    assert s.levels_for("XAU-15M") == ((D("0.45"), D("10")),) and (s.timing("XAU-15M").cancel_seconds, s.timing("XAU-15M").entry_seconds) == (60, 240)
    assert s.levels_for("BTC-1H") == ((D("0.49"), D("3")),) and s.timing("BTC-1H") is s
    assert s.timing("BTC-5M") is s and s.timing("ETH-15M") is s, "BTC 5-minute not picked: its own cancel time unread"
    # all / none / a full-width comma and spaces; a name that is no card refused, naming the cards
    assert m.Config.from_env({**BASE, "PREOPEN_OWN_MARKETS": "all"}).preopen.own_picked == {k for k, *_ in m.preopen_own_table()}
    assert m.Config.from_env({**BASE, "PREOPEN_OWN_MARKETS": "none", "PREOPEN_BTC5_SHARES": "3"}).preopen.own == ()
    assert m.Config.from_env({**BASE, "PREOPEN_OWN_MARKETS": " XAU ，btc5 "}).preopen.own_picked == {"XAU-15M", "BTC-5M"}
    said = bad(PREOPEN_OWN_MARKETS="gold")
    assert said.startswith("PREOPEN_OWN_MARKETS（单独设置哪几张卡）只能是 ") and "、xau、" in said and said.endswith("all 或 none"), said
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_OWN_MARKETS": "gold"}).preopen.enabled is False, "the mode off: read leniently"
    # refused in the card's own words, as the six's are
    assert "黄金 15 分钟的价格档位合起来是 55x10" in bad(PREOPEN_OWN_MARKETS="xau", PREOPEN_XAU15_PRICE_CENTS="55")
    assert "BTC 小时自己的预挂时间（PREOPEN_BTC1H_*" in bad(PREOPEN_OWN_MARKETS="btc1h", PREOPEN_BTC1H_CANCEL_SECONDS="150")
    assert "PREOPEN_SKHYNIX15_DEEP_LEVELS 的格式是 价格x份数" in bad(PREOPEN_OWN_MARKETS="skhynix", PREOPEN_SKHYNIX15_DEEP_LEVELS="43")
    # every preset of every card's seven reads, the card picked and the mode on — a cancel time with an expiry under it and an
    # entry cut-off 60 seconds past it, as the page has one save them (the six's short presets are so: 3 seconds under the
    # expiry's 10 is refused, the way out said)
    for _, stem, _, _ in m.preopen_own_table():
        for part in PARTS:
            for value in m.CONTROL_FORMS[f"PREOPEN_{stem}_{part}"]["presets"]:
                n = int(value) if value.isdigit() else 0
                cancel = n if part == "CANCEL_SECONDS" and n else max(20, n + 1) if part == "EXPIRY_SECONDS" else 20
                pair = {} if part not in ("CANCEL_SECONDS", "EXPIRY_SECONDS") else {
                    f"PREOPEN_{stem}_CANCEL_SECONDS": str(cancel), f"PREOPEN_{stem}_EXPIRY_SECONDS": "1" if part == "CANCEL_SECONDS" else value,
                    f"PREOPEN_{stem}_ENTRY_SECONDS": str(max(180, cancel + 60))}
                m.Config.from_env({**BASE, "PREOPEN_OWN_MARKETS": "all", **pair, f"PREOPEN_{stem}_{part}": value})
    # a pick alone is no change of the settings — the mode is not started again for it (LiveBot.preopen_apply compares them); a pick
    # that brings a card's values in is
    plain = m.Config.from_env(BASE).preopen
    assert m.Config.from_env({**BASE, "PREOPEN_OWN_MARKETS": "all"}).preopen == plain
    assert m.Config.from_env({**BASE, **gold, "PREOPEN_OWN_MARKETS": WITH_GOLD}).preopen != m.Config.from_env({**BASE, **gold}).preopen


def the_page_data() -> None:
    bot = bot_of(WEB_CONTROL_KEY="k" * 16)
    data = bot.control_payload()
    own = data["own_groups"]
    assert [g for g, _, _ in own] == SIX and [t for *_, t in own] == SIX_TABS, own
    assert [title for _, title, _ in own] == [f"开盘前预挂 · {name}单独设置（留 0 / 留空 = 跟上面所有卡一样）" for _, _, name, _ in m.PREOPEN_OWN]
    keys = [s["key"] for s in data["settings"]]
    # (1.155.25: a card's own daily loss line is every card's row of the table under every card's line — gold's too, not picked)
    assert {"PREOPEN_OWN_MARKETS", "PREOPEN_ETH5_SHARES", "PREOPEN_BTC5_LEVELS", "PREOPEN_XAU15_MAX_DAILY_LOSS_USD"} <= set(keys)
    assert not any(k.startswith("PREOPEN_XAU15_") and k != "PREOPEN_XAU15_MAX_DAILY_LOSS_USD" for k in keys)
    assert len(keys) == len(m.CONTROL_KEYS) - 23 * 7, "every setting but the own seven of the 23 cards not picked"
    picker = next(s for s in data["settings"] if s["key"] == "PREOPEN_OWN_MARKETS")
    assert (picker["value"], picker["kind"], picker["saved"]) == (DEFAULT, "multi", ""), picker
    # picked on the page: its tab after BNB 15分, its seven with what holds for it (every card's), the answer naming the tab
    r = bot.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert r["ok"] and r["message"].endswith("；多出标签页：黄金 15分（在“预挂”后面）"), r
    data = bot.control_payload()
    assert [g for g, _, _ in data["own_groups"]] == [*SIX, "预挂·XAU15"] and data["own_groups"][-1][1:] == ["开盘前预挂 · 黄金 15 分钟单独设置（留 0 / 留空 = 跟上面所有卡一样）", "黄金 15分"]
    gold = [s for s in data["settings"] if s["group"] == "预挂·XAU15"]
    assert [s["key"] for s in gold] == [f"PREOPEN_XAU15_{p}" for p in PARTS]
    assert [(s["value"], s["inforce"]["value"], s["inforce"]["of"]) for s in gold] == [
        ("0", "49", "跟所有卡一样"), ("0", "10", "跟所有卡一样"), ("", "none", "跟所有卡一样"), ("0", "20", "跟所有卡一样"), ("0", "10", "跟所有卡一样"),
        ("0", "180", "跟所有卡一样"), ("0", "1440", "跟所有卡一样")], [(s["value"], s.get("inforce")) for s in gold]
    # (1.155.24 put gold's own daily loss line on its tab, the eighth; 1.155.25: its row of the table under every card's line, in 预挂)
    line = next(s for s in data["settings"] if s["key"] == "PREOPEN_XAU15_MAX_DAILY_LOSS_USD")
    assert (line["group"], line["kind"], line["value"], line["inforce"]) == ("预挂", "cardline", "0", {"value": "0", "of": "跟所有卡一样：不设"}), line
    assert bot.control_set({"PREOPEN_XAU15_PRICE_CENTS": "47", "PREOPEN_XAU15_ENTRY_SECONDS": "240"})["ok"]
    assert bot.config.preopen.levels_for("XAU-15M")[0] == (D("0.47"), D("10")) and bot.config.preopen.timing("XAU-15M").entry_seconds == 240
    # not picked: the tab goes, gold is every card's again, what was saved for it stays — unread
    r = bot.control_set({"PREOPEN_OWN_MARKETS": DEFAULT})
    assert r["ok"] and r["message"].endswith("；收起：黄金 15分（这几张卡全部跟所有卡一样；它们存的单独设置留着、不起作用，再点亮就恢复）"), r
    assert bot.config.preopen.levels_for("XAU-15M") == bot.config.preopen.levels and bot.config.preopen.timing("XAU-15M") is bot.config.preopen
    assert bot.store.get("control:env")["PREOPEN_XAU15_PRICE_CENTS"] == "47" and not any(s["group"] == "预挂·XAU15" for s in bot.control_payload()["settings"])
    # ...every card's cancel time raised meanwhile, past gold's own entry cut-off (240 < 200 + 60): picked again, that one no longer fits —
    # dropped and said, the save goes on, its price back in force
    assert bot.control_set({"PREOPEN_CANCEL_SECONDS": "200", "PREOPEN_ENTRY_SECONDS": "300"})["ok"]
    r = bot.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert r["ok"] and "PREOPEN_XAU15_ENTRY_SECONDS 保存的值已失效、已删除，现在 0（黄金 15 分钟自己的预挂时间" in r["message"] and "多出标签页：黄金 15分" in r["message"], r
    assert "PREOPEN_XAU15_ENTRY_SECONDS" not in bot.store.get("control:env") and bot.store.get("control:env")["PREOPEN_XAU15_PRICE_CENTS"] == "47"
    assert bot.config.preopen.levels_for("XAU-15M")[0] == (D("0.47"), D("10")) and bot.config.preopen.timing("XAU-15M").entry_seconds == 300
    # ...one the same save sends itself is never dropped: picked again with it, the save is refused in gold's words, nothing changes
    assert bot.control_set({"PREOPEN_OWN_MARKETS": DEFAULT})["ok"]
    r = bot.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD, "PREOPEN_XAU15_ENTRY_SECONDS": "240"})
    assert not r["ok"] and "黄金 15 分钟自己的预挂时间" in r["message"] and bot.config.preopen.own_picked == m.PREOPEN_OWN_DEFAULT, r
    assert "PREOPEN_XAU15_ENTRY_SECONDS" not in bot.store.get("control:env")
    bot.store.close()
    # ...a pair that reads only together kept, the one that no longer fits dropped: gold's cancel time of 3 under its own expiry of 2
    # (the cancel time saved first, at 15, as one comes to it), its price 47 under every card's deeper levels set to 48x20 meanwhile —
    # laid back one at a time, passes repeat while one keeps something more, as control_prune lays them at the start
    pair = bot_of()
    assert pair.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})["ok"]
    for part, value in (("CANCEL_SECONDS", "15"), ("EXPIRY_SECONDS", "2"), ("CANCEL_SECONDS", "3"), ("PRICE_CENTS", "47")):
        assert pair.control_set({f"PREOPEN_XAU15_{part}": value})["ok"], part
    assert [k for k in pair.store.get("control:env") if k.startswith("PREOPEN_XAU15_")][:2] == ["PREOPEN_XAU15_CANCEL_SECONDS", "PREOPEN_XAU15_EXPIRY_SECONDS"]
    assert pair.control_set({"PREOPEN_OWN_MARKETS": DEFAULT})["ok"] and pair.control_set({"PREOPEN_LEVELS": "48x20"})["ok"]
    r = pair.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert r["ok"] and r["message"].count("保存的值已失效") == 1 and "PREOPEN_XAU15_PRICE_CENTS 保存的值已失效、已删除" in r["message"], r
    t = pair.config.preopen.timing("XAU-15M")
    assert (t.cancel_seconds, t.expiry_seconds) == (3, 2) and pair.config.preopen.levels_for("XAU-15M")[0] == (D("0.49"), D("10")), (t, pair.config.preopen.own)
    # ...and all of them still fitting, none is dropped, whatever the order
    assert pair.control_set({"PREOPEN_OWN_MARKETS": DEFAULT})["ok"]
    r = pair.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert r["ok"] and "已失效" not in r["message"] and (pair.config.preopen.timing("XAU-15M").cancel_seconds, pair.config.preopen.timing("XAU-15M").expiry_seconds) == (3, 2), r
    pair.store.close()
    # ...the same with the mode off: checked all the same (1.155.10, B P3-02), the stale one dropped
    off = bot_of(PREOPEN_15M="off")
    assert off.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD, "PREOPEN_XAU15_ENTRY_SECONDS": "240"})["ok"]
    assert off.control_set({"PREOPEN_OWN_MARKETS": DEFAULT})["ok"] and off.control_set({"PREOPEN_CANCEL_SECONDS": "200", "PREOPEN_ENTRY_SECONDS": "300"})["ok"]
    r = off.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert r["ok"] and "PREOPEN_XAU15_ENTRY_SECONDS 保存的值已失效、已删除" in r["message"] and "PREOPEN_XAU15_ENTRY_SECONDS" not in off.store.get("control:env"), r
    off.store.close()
    # one of the environment's is never dropped: the pick is refused, in gold's words, and nothing changes
    envbot = bot_of(PREOPEN_XAU15_ENTRY_SECONDS="240", PREOPEN_CANCEL_SECONDS="200", PREOPEN_ENTRY_SECONDS="300")
    r = envbot.control_set({"PREOPEN_OWN_MARKETS": WITH_GOLD})
    assert not r["ok"] and "黄金 15 分钟自己的预挂时间" in r["message"] and envbot.config.preopen.own_picked == m.PREOPEN_OWN_DEFAULT, r
    envbot.store.close()
    # at the start, a saved pick is laid before the values it reads: an environment changed under a picked card's own drops that value,
    # never the pick (which else, saved after it, was the one dropped — and every card's own with it)
    store = m.Store(":memory:")
    store.put("control:env", {"PREOPEN_XAU15_ENTRY_SECONDS": "240", "PREOPEN_XAU15_PRICE_CENTS": "47", "PREOPEN_OWN_MARKETS": WITH_GOLD})
    config, dropped = m.Bot.control_config(m.Config.from_env({**PAGE, **BASE, "PREOPEN_CANCEL_SECONDS": "200", "PREOPEN_ENTRY_SECONDS": "300"}), store)
    assert config.preopen.own_picked == m.PREOPEN_OWN_DEFAULT | {"XAU-15M"} and config.preopen.levels_for("XAU-15M")[0] == (D("0.47"), D("10")), config.preopen.own
    assert len(dropped) == 1 and dropped[0].startswith("PREOPEN_XAU15_ENTRY_SECONDS=240：黄金 15 分钟自己的预挂时间"), dropped
    store.close()


async def quoted() -> None:
    gold = {"PREOPEN_MARKETS": "btc,xau", "PREOPEN_OWN_MARKETS": "xau", "PREOPEN_LEVELS": "48x20", "PREOPEN_XAU15_PRICE_CENTS": "47",
            "PREOPEN_XAU15_SHARES": "5", "PREOPEN_XAU15_DEEP_LEVELS": "44x20", "PREOPEN_XAU15_CANCEL_SECONDS": "45", "PREOPEN_XAU15_EXPIRY_SECONDS": "40"}
    markets = {"xau": tp.market(stem="xau", at=NOW + 15 * 60_000, mid=8), "btc": tp.market(at=NOW + 15 * 60_000, mid=9)}
    ctl, api, clock = tp.controller(list(markets.values()), **gold)
    s, cfg = ctl.settings, ctl.owner.config
    c = {name: P.candidate(mk, NOW, cfg, s) for name, mk in markets.items()}
    assert {name: (x["key"], x["start_ms"] - x["cancel_ms"], x["start_ms"] // 1000 - x["expires"]) for name, x in c.items()} == {
        "xau": ("XAU-15M", 45_000, 40), "btc": ("BTC-15M", 20_000, 10)}, c
    wanted = lambda name: [(lv, str(pr), str(n)) for _, lv, pr, n in ctl.wanted_levels(c[name]["slug"], c[name]["start_ms"], ctl.ledger.strikes(), dict(pending=0), c[name]["key"])]
    assert wanted("xau") == [(0, "0.47", "5"), (1, "0.44", "20")] and wanted("btc") == [(0, "0.49", "50"), (1, "0.48", "20")], (wanted("xau"), wanted("btc"))
    status = ctl.status()
    for line in ("黄金 15 分钟自己的时间：开场前 45 秒撤单、40 秒签名到期，不足 180 秒不再新挂，只挂 60 分钟内开始的场次",
                 "黄金 15 分钟自己的档位：两边各 47.0¢×5 份、44.0¢×20 份"):
        assert line in status, (line, status)
    assert "BTC 15 分钟自己的" not in status, status
    for name in ("xau", "btc"):
        assert await ctl.place_pair(c[name]) == "", name
    got = {k: (r["price"], r["shares"], r["start_ms"] // 1000 - r["expires"], (r["start_ms"] - r["cancel_ms"]) // 1000) for k, r in ctl.ledger.rows.items()}
    assert got == {c["xau"]["slug"]: ("0.47", "5", 40, 45), c["btc"]["slug"]: ("0.49", "50", 10, 20)}, got
    # gold's pair, signed to expire 40 s before its start as gold's own says, is not one signed before a change of the settings
    # (the status measured every card but the six by the general 10 s, and counted it as leaving early)
    assert "改设置前签的" not in ctl.status(), ctl.status()
    due = lambda t: sorted(r["key"] for r in ctl.due(t))
    assert due(c["xau"]["start_ms"] - 45_000) == ["XAU-15M"] and due(c["btc"]["start_ms"] - 20_000) == ["BTC-15M", "XAU-15M"]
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
    const tabs = () => page.$$eval('#gtabs .gtab', els => els.map(e => [e.dataset.tab, e.textContent]));
    const picker = '#cards .set[data-key="PREOPEN_OWN_MARKETS"]', tab = '#gtabs .gtab[data-tab="预挂·XAU15"]';
    const r = { errors, before: await tabs() };
    await page.click('#gtabs .gtab[data-tab="预挂"]');
    r.picker = { label: await page.textContent(picker + ' .ttl > b'),
                 lit: await page.$$eval(picker + ' .opts button.opt.sel', els => els.map(e => e.dataset.v)) };
    await page.click(picker + ' .opts button.opt[data-v="xau"]');
    await page.waitForSelector(tab, { timeout: 8000 });
    r.after = await tabs();
    r.toast = await page.textContent('#toast');
    await page.click(tab);
    r.gold = { title: await page.$$eval('#cards .grp', els => els.map(e => e.textContent)),
               labels: await page.$$eval('#cards .set:not(.lad) > .ttl > b', els => els.map(e => e.textContent)),
               now: await page.$$eval('#cards .set:not(.lad) > .ttl .now > b', els => els.map(e => e.textContent)),
               wide: await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth) };
    if (name === 'phone') {  // gold's cancel time saved from its tab; then gold not picked: its tab goes
      const card = '#cards .set[data-key="PREOPEN_XAU15_CANCEL_SECONDS"]';
      await page.click(card + ' .opts button.opt[data-v="60"]');
      await page.waitForSelector(card + '.changed', { timeout: 8000 });
      r.saved = [await page.textContent(card + ' .ttl .now > b'), await page.$eval(tab, e => e.textContent)];
      await page.click('#gtabs .gtab[data-tab="预挂"]');
      await page.click(picker + ' .opts button.opt[data-v="xau"]');
      await page.waitForSelector(tab, { state: 'detached', timeout: 8000 });
      r.gone = await tabs();
      r.goneToast = await page.textContent('#toast');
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
    cfg = m.Config.from_env({**PAGE, "WEB_CONTROL_KEY": key, "PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc,xau"})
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
        state = (bot.config.preopen.own_picked, bot.config.preopen.timing("XAU-15M").cancel_seconds, dict(bot.store.get("control:env") or {}))
    finally:
        await web.stop()
        bot.store.close()
    result = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in result, result
    said = {k: label for k, label, _ in m.CONTROL_KEYS}
    for name, r in result.items():
        assert not r["errors"], (name, r["errors"])
        before, after = [t for t, _ in r["before"]], [t for t, _ in r["after"]]
        assert before[2:9] == ["预挂", *SIX] and "预挂·XAU15" not in before, (name, before)
        assert after == before[:9] + ["预挂·XAU15"] + before[9:], (name, after)  # (right after BNB 15分, before 规则)
        assert r["picker"]["label"] == "单独设置哪几张卡" and sorted(r["picker"]["lit"]) == sorted(DEFAULT.split(",")), (name, r["picker"])
        assert "多出标签页：黄金 15分" in r["toast"], (name, r["toast"])
        assert r["gold"]["title"] == ["开盘前预挂 · 黄金 15 分钟单独设置（留 0 / 留空 = 跟上面所有卡一样）"] and r["gold"]["wide"], (name, r["gold"]["title"])
        assert r["gold"]["labels"] == [said[f"PREOPEN_XAU15_{p}"] for p in PARTS], (name, r["gold"]["labels"])
        # (what holds for gold: every card's — 1.155.6's 当前; the desk's pass comes after the phone's save of gold's cancel time: 60 s
        # again, gold picked once more brings it back)
        cancel = "20 秒" if name == "phone" else "60 秒"
        assert r["gold"]["now"] == ["49¢", "10 份", "只挂第一档", cancel, "10 秒", "180 秒", "1440 分钟（挂满）"], (name, r["gold"]["now"])  # (1.155.24's eighth: 1.155.25, in the table)
        assert dict(r["after"])["预挂·XAU15"] == ("黄金 15分7" if name == "phone" else "黄金 15分7改 1"), (name, r["after"])
    phone = result["phone"]
    assert phone["saved"][0] == "60 秒" and "改 1" in phone["saved"][1], phone["saved"]
    assert [t for t, _ in phone["gone"]] == [t for t, _ in phone["before"]] and "收起：黄金 15分" in phone["goneToast"], (phone["gone"], phone["goneToast"])
    picked, cancel, saved = state
    assert picked == m.PREOPEN_OWN_DEFAULT | {"XAU-15M"} and cancel == 60 and saved["PREOPEN_XAU15_CANCEL_SECONDS"] == "60", state
    print("browser ok")


async def main() -> None:
    the_table()
    read_and_checked()
    the_page_data()
    await quoted()
    await browser_check()
    print("PREOPEN_OWN_PICK_OK")


asyncio.run(main())
