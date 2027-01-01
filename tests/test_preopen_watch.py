"""1.155.60 — 指定地址出现就停 (PREOPEN_BTC5_WATCH; the owner, 2027-01-01: "预挂加个 哪个地址出现，然后BTC 5分钟的预挂就停止"). The addresses of
PREOPEN_BTC5_WATCH_ADDRESSES are asked for once a second (GET /v1/orders/matches: what each took); the first order one of them takes in a
BTC 5-minute round stops that card until the owner lifts the stop: its rounds within PREOPEN_BTC5_WATCH_MINUTES of their start, and those
up to the one it took in, are withdrawn and not quoted; the later ones rest on. Off unless switched on: nothing is asked of Predict then,
and nothing is placed or withdrawn differently.

The addresses here are made up (nobody's): no account of the owner's, nor one the owner watches, is in this file.

Run: python tests/test_preopen_watch.py
"""
import asyncio
import dataclasses
import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import types
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as p
import test_preopen as TP

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
TR = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), TR)  # (its make_bot; it runs a loop of its own as it is read)

S = 1000
START = int(dt.datetime(2026, 11, 9, 23, 30, tzinfo=m.BEIJING).timestamp() * 1000)  # a Monday night's round, the first of those looked at
WHO, ALSO, THIRD = ("0x" + pair * 20 for pair in ("ab", "cd", "ef"))  # made up
ON = {"PREOPEN_BTC5_WATCH": "on", "PREOPEN_BTC5_WATCH_ADDRESSES": WHO}
BASE = {"PREOPEN_MARKETS": "btc5", "PREOPEN_LEVELS": "48x20,47x30", "PREOPEN_SHARES": "10", "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "1"}
wei = lambda n: str(L.to_wei(n))


def slug(k: int = 0, stem: str = "btc-updown-5m", step: int = 300) -> str:
    return f"{stem}-{START // 1000 + step * k}"


def iso(ms: int) -> str:
    """A time as Predict gives a match's: to the second."""
    return dt.datetime.fromtimestamp(ms // 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Feed:
    """Predict's match events as GET /v1/orders/matches lists them (and /v2's, ``new``): the newest first, by signerAddress — with
    isSignerMaker=false those the address took —, executed after executedAfter, ``first`` a page and a cursor for the next. A match is
    listed from ``listed`` on (seconds after it executed). ``down``: what every request raises; ``deaf``: the filter isSignerMaker left out
    of account (an answer Predict did not filter); ``answers``: an answer in the place of the next ones."""

    def __init__(self, clock) -> None:
        self.clock, self.rows, self.new, self.asked, self.down, self.deaf, self.answers, self.markets = clock, [], [], [], None, False, [], {}

    def add(self, taker: str, window: str, executed: int, shares: float = 100, listed: int | None = None, market: int = 301, makers: tuple = (ALSO,)) -> dict:
        n = len(self.rows) + len(self.new) + 1
        row = {"market": {"id": market, "categorySlug": window, "title": window}, "executedAt": iso(executed), "transactionHash": "0x" + f"{n:064x}",
               "amountFilled": wei(shares), "priceExecuted": wei(0.48),
               "taker": {"quoteType": "Bid", "amount": wei(shares), "price": wei(0.48), "signer": taker, "hash": "0x" + f"{n:02x}" * 32, "outcome": {"indexSet": 1}},
               "makers": [{"quoteType": "Ask", "amount": wei(shares), "price": wei(0.48), "signer": who, "hash": "0x" + "ee" * 32} for who in makers]}
        self.rows.append({"listed": self.clock.ms if listed is None else listed, "row": row})
        return row

    def add_new(self, taker: str, market: str, executed: int, shares: float = 100, listed: int | None = None) -> dict:
        """One of Predict's new protocol (GET /v2/orders/matches): its market by id alone."""
        n = len(self.rows) + len(self.new) + 1
        row = {"marketId": market, "executedAt": iso(executed), "transactionHash": "0x" + f"{n:064x}",
               "taker": {"side": "BID", "amount": wei(shares), "price": wei(0.48), "signer": taker, "hash": "0x" + f"{n:02x}" * 32, "positionId": "256"},
               "makers": [{"side": "ASK", "amount": wei(shares), "price": wei(0.48), "signer": ALSO, "hash": "0x" + "ee" * 32, "positionId": "256"}]}
        self.new.append({"listed": self.clock.ms if listed is None else listed, "row": row})
        return row

    def answer(self, path: str) -> dict:
        if self.answers:
            return self.answers.pop(0)
        head, _, query = path.partition("?")
        q = dict(urllib.parse.parse_qsl(query))
        who = q["signerAddress"].lower()
        rows = [r["row"] for r in (self.new if head.startswith("/v2") else self.rows) if r["listed"] <= self.clock.ms]
        took = lambda r: r["taker"]["signer"].lower() == who
        made = lambda r: who in {x["signer"].lower() for x in r["makers"]}
        if q.get("isSignerMaker") == "false" and not self.deaf:
            rows = [r for r in rows if took(r)]
        elif q.get("isSignerMaker") == "true" and not self.deaf:
            rows = [r for r in rows if made(r)]
        else:
            rows = [r for r in rows if took(r) or made(r)]
        if "executedAfter" in q:
            rows = [r for r in rows if p.iso_ms(r["executedAt"]) > int(q["executedAfter"])]
        rows.sort(key=lambda r: -p.iso_ms(r["executedAt"]))
        first, at = int(q.get("first", 10)), int(q.get("after") or 0)
        return {"success": True, "cursor": str(at + first) if at + first < len(rows) else None, "data": rows[at:at + first]}

    def queries(self, since: int = 0) -> list[dict]:
        """The polls' requests (not the look-up of an address: ``first`` 1), each as its parameters and its path's head."""
        out = []
        for path in self.asked[since:]:
            head, _, query = path.partition("?")
            q = dict(urllib.parse.parse_qsl(query))
            if q.get("first") != "1":
                out.append({"path": head, **q})
        return out


async def book(rounds: int = 4, db: str = "", before_s: int = 600, extra: tuple = (), **env):
    """The mode with ``rounds`` BTC 5-minute rounds resting from START on, three levels a side each, the clock ``before_s`` before START;
    Predict's matches a Feed (api.feed). ``extra``: other markets listed beside them."""
    ctl, api, clock = TP.controller([TP.market(at=START + k * 300 * S, mid=300 + k, minutes=5) for k in range(rounds)] + list(extra),
                                    **{**BASE, "STATE_DB": db or ":memory:", **env})
    clock.ms = START - before_s * S
    ctl.account_at = clock.ms
    ctl.told = []
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    if rounds or extra:
        await place(ctl)
    api.batches = []
    removing = api.remove_orders

    async def remove_orders(ids):  # (each request, and the moment it went out; one off the book already is nothing to remove: "noop", in Predict's own words)
        api.batches.append((clock.ms, list(ids)))
        gone = {r["id"] for r in api.rows.values() if r["status"] != "OPEN"}
        said = await removing([i for i in ids if i not in gone])
        return {"removed": said["removed"], "noop": [*said["noop"], *(i for i in ids if i in gone)]}
    api.remove_orders = remove_orders
    api.feed = feed = Feed(clock)
    inner = api.call

    async def call(method, path, **kwargs):
        head = path.split("?", 1)[0]
        if head in ("/orders/matches", "/v2/orders/matches"):
            assert method == "GET" and kwargs.get("timeout") == p.WATCH_TIMEOUT_S, (method, kwargs)
            feed.asked.append(path)
            if feed.down is not None:
                raise feed.down
            return feed.answer(path)
        if head.startswith("/markets/") and head.removeprefix("/markets/") in feed.markets:
            feed.asked.append(path)
            found = feed.markets[head.removeprefix("/markets/")]
            if isinstance(found, Exception):
                raise found
            return {"success": True, "data": found}
        return await inner(method, path, **kwargs)
    api.call = call
    return ctl, api, clock, feed


async def place(ctl) -> int:
    """One discovery pass, every level queued put on the book as the placement workers would: how many orders went out."""
    sent = len(ctl.api.sent)
    await ctl.discover()
    for name, (_, c) in list(ctl.parked.items()):  # (a listing's deeper levels, their wait over)
        del ctl.parked[name]
        ctl.queue.put_nowait((p.queue_rank(c), name, c))
    while not ctl.queue.empty():
        c = ctl.queue.get_nowait()[2]
        c.pop("deep_wait", None)
        assert await ctl.place_pair(c) == "", c["slug"]
        ctl.queued.discard(c["slug"])
    return len(ctl.api.sent) - sent


async def aside(ctl) -> None:
    """What was begun beside the loop (a stop's withdrawal) ended, and the tasks of its records with it, as at the end of the loop's turn."""
    tasks = list(ctl.asides)
    await asyncio.gather(*tasks, return_exceptions=True)
    for t in tasks:
        assert t.cancelled() or t.exception() is None, t.exception()
    ctl.asides_done()
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    for t in ctl.settling.values():
        assert t.cancelled() or t.exception() is None, t.exception()
    ctl.settling.clear()


async def step(ctl, due: bool = True) -> None:
    """One turn of the watch as its loop makes it — every address due (``due``: whatever the second's pace says) —, its polls answered and
    what a stop began ended."""
    if due:
        ctl.watch.next_at.clear()
    ctl.watch.turn()
    await asyncio.gather(*list(ctl.watch.asking.values()))
    assert not ctl.watch.asking, "a poll ended is no longer out"
    await aside(ctl)


def ids(ctl, k: int = 0) -> list[str]:
    """The orders of the round ``k`` after START, both sides of every level."""
    return sorted((o["id"] for pair in ctl.ledger.window_rows(slug(k)) for o in pair["orders"].values()), key=int)


def pairs(ctl, k: int = 0) -> list[dict]:
    return sorted(ctl.ledger.window_rows(slug(k)), key=lambda x: x["level"])


def resting(ctl, k: int = 0) -> int:
    """How many levels of a round rest."""
    return sum(pair["phase"] == "active" for pair in pairs(ctl, k))


def notes(ctl, kind: str = "") -> list[str]:
    """The notices given, those of the watch (their keys begin preopen:watch:<kind>)."""
    return [text for key, text in ctl.told if key.startswith(f"preopen:watch:{kind}")]


def env_of(ctl, **more) -> None:
    """The settings as saved on the control page meanwhile: the bot's configuration made anew (the controller as it is)."""
    ctl.owner.config = m.Config.from_env({**ctl.owner.config.env, **more})


async def finish(ctl) -> None:
    for task in list(ctl.watch.asking.values()):
        task.cancel()
    await TP.PreopenTests.finish(None, ctl)


# --- the settings -------------------------------------------------------------------------------------------------------------------
def the_settings() -> None:
    env = lambda **kw: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on", **kw}).preopen
    off = env()
    assert (off.watch, off.watch_addresses, off.watch_minutes) == (False, (), 10) == (False, (), m.PREOPEN_WATCH_MIN), "off, nobody, ten minutes"
    assert m.PREOPEN_WATCH_CARD == "BTC-5M" and m.PREOPEN_WATCH_MAX == 3
    s = env(PREOPEN_BTC5_WATCH="ON", PREOPEN_BTC5_WATCH_ADDRESSES=f" {WHO.upper().replace('0X', '0x')}，{ALSO}\n{WHO} ; ", PREOPEN_BTC5_WATCH_MINUTES=" 30 ")
    assert (s.watch, s.watch_addresses, s.watch_minutes) == (True, (WHO, ALSO), 30), "lower case, each once, in the order typed; a comma of either kind, a space, a line"
    assert env(PREOPEN_BTC5_WATCH="on", PREOPEN_BTC5_WATCH_ADDRESSES=f"{WHO}、{ALSO};{THIRD}").watch_addresses == (WHO, ALSO, THIRD)
    assert env(PREOPEN_BTC5_WATCH="on").watch_addresses == (), "on with nobody to watch is a setting that stands (said where it is shown)"
    assert [env(PREOPEN_BTC5_WATCH_MINUTES=v).watch_minutes for v in ("1", "1440", "")] == [1, 1440, 10]

    def refused(words: str, **kw) -> None:
        try:
            env(**kw)
        except ValueError as error:
            assert words in str(error) and "BTC 5 分钟“指定地址出现就停”" in str(error), (kw, str(error))
        else:
            raise AssertionError(f"not refused: {kw}")
    for bad, n in (("0x1234", 6), (WHO + "ab", 44), (WHO[2:], 40), ("0x" + "zz" * 20, 42), ("someone.eth", 11)):
        refused(f"不是（{n} 个字符）", PREOPEN_BTC5_WATCH_ADDRESSES=bad)
    refused("最多盯 3 个地址（每个地址每秒查一次），现在填了 4 个", PREOPEN_BTC5_WATCH_ADDRESSES=",".join("0x" + f"{k:02x}" * 20 for k in range(4)))
    for bad in ("0", "1441", "-5", "2.5", "x"):
        refused("1～1440", PREOPEN_BTC5_WATCH_MINUTES=bad)
    # a setting of the card's own: unread while the card has none (PREOPEN_OWN_MARKETS), as its others are
    s = env(PREOPEN_OWN_MARKETS="btc", PREOPEN_BTC5_WATCH="on", PREOPEN_BTC5_WATCH_ADDRESSES="nonsense", PREOPEN_BTC5_WATCH_MINUTES="0")
    assert (s.watch, s.watch_addresses, s.watch_minutes) == (False, (), 10)
    # ...and none of the three makes the mode another: a save of them starts nothing again (Settings' comparison)
    assert env(**ON, PREOPEN_BTC5_WATCH_MINUTES="60") == env() and hash(env(**ON)) == hash(env())
    # the control page: after the card's surge in its own group, the addresses a text that can be emptied, the minutes with "all"
    listed = [k for k, _, _ in m.CONTROL_KEYS]
    mine = ["PREOPEN_BTC5_WATCH", "PREOPEN_BTC5_WATCH_ADDRESSES", "PREOPEN_BTC5_WATCH_MINUTES"]
    assert [listed.index(k) - listed.index("PREOPEN_BTC5_SURGE_SECONDS") for k in mine] == [1, 2, 3]
    assert {m.CONTROL_FORMS[k]["group"] for k in mine} == {"预挂5"} and all(m.preopen_own_setting_cards()[k] == "BTC-5M" for k in mine)
    assert "PREOPEN_BTC5_WATCH_ADDRESSES" in m.CONTROL_CLEARABLE and m.CONTROL_FORMS["PREOPEN_BTC5_WATCH_MINUTES"]["captions"] == {"1440": "全部撤掉"}
    for value in m.CONTROL_FORMS["PREOPEN_BTC5_WATCH_MINUTES"]["presets"]:
        assert env(**ON, PREOPEN_BTC5_WATCH_MINUTES=value).watch_minutes == int(value)
    hint = dict((k, h) for k, _, h in m.CONTROL_KEYS)
    assert "默认关" in hint["PREOPEN_BTC5_WATCH"] and "一直停到你点“恢复 BTC 5 分钟”或发 /preopen resume" in hint["PREOPEN_BTC5_WATCH"], hint["PREOPEN_BTC5_WATCH"]
    assert "“BTC 5 分钟指定地址出现就停”那一行" in hint["PREOPEN_BTC5_WATCH_ADDRESSES"], "the line as /preopen heads it"
    assert "0x" in hint["PREOPEN_BTC5_WATCH_ADDRESSES"] and "最多 3 个" in hint["PREOPEN_BTC5_WATCH_ADDRESSES"], hint["PREOPEN_BTC5_WATCH_ADDRESSES"]


# --- off --------------------------------------------------------------------------------------------------------------------------------
async def off_asks_nothing() -> None:
    """Switched off (as it comes): not a request, not a word, not a write; nothing withdrawn or held back, whatever the address does."""
    ctl, api, clock, feed = await book()
    feed.add(WHO, slug(0), clock.ms)
    for _ in range(3):
        clock.ms += S
        await step(ctl)
        ctl.check_watch(clock.ms)
        await aside(ctl)
    assert feed.asked == [] and not api.batches and ctl.told == [] and ctl.watch.hit is None
    assert ctl.watch.line() == "" and ctl.watch.state() == {} and "指定地址" not in ctl.status() and "指定地址" not in ctl.check()
    assert ctl.ledger.kept(p.WATCH_KEY) is None and not ctl.watch_stops("BTC-5M", START) and ctl.watch_held() == "" and ctl.watch_resume() == ""
    assert ctl.watch.mark() == (False, 0) and ctl.stops_mark()[-1] == (False, 0)
    assert all(resting(ctl, k) == 3 for k in range(4)) and await place(ctl) == 0
    await finish(ctl)
    # on, and nobody to watch: said, and nothing asked; the account's own address is not one to watch
    ctl, api, clock, feed = await book(PREOPEN_BTC5_WATCH="on")
    await step(ctl)
    assert feed.asked == [] and ctl.watch.line() == "BTC 5 分钟指定地址出现就停：开着；⚠️ 还没填要盯的地址，现在谁也没盯\n", ctl.watch.line()
    assert ctl.watch.state() == {"on": True, "minutes": 10, "addresses": 0, "trouble": "还没填要盯的地址，现在谁也没盯"}
    own = ctl.owner.live.wallet.maker
    env_of(ctl, PREOPEN_BTC5_WATCH_ADDRESSES=f"{own},{WHO}")
    feed.add(own, slug(0), clock.ms)
    clock.ms += S
    await step(ctl)
    assert {q["signerAddress"] for q in feed.queries()} == {WHO} and ctl.watch.hit is None and "0x1111…1111 是这个账户自己的地址，不盯" in ctl.watch.line()
    # the card not one of those the mode quotes: nothing asked either, and that is said
    ctl.settings = dataclasses.replace(ctl.settings, markets=frozenset({"ETH-5M"}))
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.asked) == asked and ctl.watch.state() == {}
    assert ctl.watch.line() == "BTC 5 分钟指定地址出现就停：开着，但 BTC 5 分钟不在现在挂的卡里，没有在盯\n"
    await finish(ctl)


# --- what is asked ------------------------------------------------------------------------------------------------------------------
async def what_is_asked() -> None:
    """Each address once a second: what it took since the last poll began, less a quarter of a minute; once, whether Predict knows it."""
    ctl, api, clock, feed = await book(**ON)
    t0 = clock.ms
    assert ctl.watch_client() is api, "the tests' client stands for the watch's own"
    await step(ctl)
    first = f"/orders/matches?signerAddress={WHO}&isSignerMaker=false&executedAfter={t0}&first=10"
    assert feed.asked == [first, f"/orders/matches?signerAddress={WHO}&first=1"], feed.asked
    assert ctl.ledger.kept(p.WATCH_KEY) == {"hit": None, "since": {WHO: t0}, "lags": []}, "watched from the moment it was set"
    # Predict lists no match of it at all: told once, said on /preopen — and asked about again only WATCH_KNOWN_S on
    assert notes(ctl, "unknown") == [f"⚠️ BTC 5 分钟“指定地址出现就停”盯的 {WHO} 在 Predict 上查不到任何成交。多半是地址抄错了——要填它的 Predict 账户地址"
                                     "（个人主页、成交记录里显示的那个），不是它登录用的钱包。它要是真的还没成交过，成交以后这里会自己认出来。"], ctl.told
    assert f"{WHO}（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）" in ctl.watch.line() and "多半是抄错了" in ctl.watch.state()["trouble"]
    for k in (1, 2, 3):
        clock.ms = t0 + k * S
        await step(ctl)
    assert [q["executedAfter"] for q in feed.queries()] == [str(t0)] * 4, "never before the moment its takes began to count"
    assert len(feed.asked) == 5 and len(notes(ctl, "unknown")) == 1, feed.asked
    ctl.watch.known_at[WHO] -= p.WATCH_KNOWN_S
    await step(ctl)
    assert feed.asked[-1].endswith("&first=1") and len(notes(ctl, "unknown")) == 1, "asked again; not told again"
    # a second's pace: a turn inside the second asks nothing; one address, one poll out at a time
    asked = len(feed.asked)
    await step(ctl, due=False)
    assert len(feed.asked) == asked and 0.8 < ctl.watch.next_at[WHO] - time.monotonic() <= p.WATCH_EVERY_S == 1.0
    ctl.watch.next_at.clear()
    ctl.watch.turn()
    out = ctl.watch.asking[WHO]
    ctl.watch.next_at.clear()
    ctl.watch.turn()
    assert ctl.watch.asking[WHO] is out, "not a second one beside it"
    await out
    # later on: from a quarter of a minute before the last answered poll began (a match is listed late, and not in order)
    clock.ms = t0 + 60 * S
    await step(ctl)
    clock.ms = t0 + 61 * S
    await step(ctl)
    assert feed.queries()[-1]["executedAfter"] == str(t0 + 60 * S - p.WATCH_OVERLAP_MS) == str(t0 + 45 * S)
    # a match of it seen: Predict knows the address, and the line says when it last took
    feed.add(WHO, "eth-updown-5m-1", clock.ms - 2 * S)
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.asked) == asked + 1 and ctl.watch.known[WHO] == clock.ms - 2 * S and "查不到" not in ctl.watch.line() and ctl.watch.hit is None
    assert f"{WHO}（它最近一笔成交 {p.hms(clock.ms - 2 * S)}）" in ctl.watch.line(), ctl.watch.line()
    await finish(ctl)
    # three addresses: a poll each a turn, each its own
    ctl, api, clock, feed = await book(**{**ON, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO},{THIRD}"})
    feed.add(THIRD, "x", clock.ms - 9 * S)  # (known to Predict: no look-up's second answer to count)
    await step(ctl)
    assert [q["signerAddress"] for q in feed.queries()] == [WHO, ALSO, THIRD] and set(ctl.watch.since) == {WHO, ALSO, THIRD}
    assert ctl.watch.known == {WHO: None, ALSO: clock.ms - 9 * S, THIRD: clock.ms - 9 * S}, "the one that took it and the one that made it are known to Predict"
    assert len(notes(ctl, "unknown")) == 1 and WHO in notes(ctl, "unknown")[0]
    # one taken off the list is forgotten (its poll, its times); one put on is watched from then
    env_of(ctl, PREOPEN_BTC5_WATCH_ADDRESSES=f"{ALSO}")
    clock.ms += 5 * S
    await step(ctl)
    assert set(ctl.watch.since) == {ALSO} == set(ctl.watch.floor) and set(ctl.ledger.kept(p.WATCH_KEY)["since"]) == {ALSO}
    env_of(ctl, PREOPEN_BTC5_WATCH_ADDRESSES=f"{ALSO},{WHO}")
    clock.ms += 5 * S
    await step(ctl)
    assert ctl.watch.since == {ALSO: START - 600 * S, WHO: clock.ms} and feed.queries()[-1]["executedAfter"] == str(clock.ms)
    await finish(ctl)


async def the_pages() -> None:
    """Ten matches a request; the next page only while a page is full of ones not seen before, three at the most."""
    ctl, api, clock, feed = await book(rounds=0, **ON)
    t0 = clock.ms
    await step(ctl)
    for k in range(25):
        feed.add(WHO, "eth-updown-5m-9", t0 + (k + 1) * S, listed=t0 + 30 * S)
    clock.ms = t0 + 30 * S
    asked = len(feed.asked)
    await step(ctl)
    got = feed.queries(asked)
    assert [(q.get("after"), q["first"]) for q in got] == [(None, "10"), ("10", "10"), ("20", "10")] and len(ctl.watch.seen) == 25, got
    # the next poll reads the same seconds again (the overlap): a page of known ones, and no second request
    clock.ms += S
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.queries(asked)) == 1 and len(ctl.watch.seen) == 25
    # more than thirty new in a second: three requests, the newest thirty looked at
    for k in range(45):
        feed.add(WHO, "eth-updown-5m-9", clock.ms + S, listed=clock.ms + 2 * S)
    clock.ms += 2 * S
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.queries(asked)) == 3 == p.WATCH_PAGES and len(ctl.watch.seen) == 55
    # what is remembered is bounded (each poll reads only the last seconds again)
    clock.ms += 60 * S  # (past the overlap: nothing of before is read again)
    await step(ctl)
    ctl.watch.seen = {f"k{n}": n for n in range(p.WATCH_SEEN + 50)}
    last = feed.add(WHO, "eth-updown-5m-9", clock.ms)
    clock.ms += S
    await step(ctl)
    assert len(ctl.watch.seen) == p.WATCH_SEEN and "k50" not in ctl.watch.seen and "k51" in ctl.watch.seen, "the oldest given up for the new one"
    assert list(ctl.watch.seen)[-1] == f"{last['transactionHash']}|{last['taker']['hash']}|{last['taker']['amount']}", "a match's key: the transaction, the order, how much of it"
    await finish(ctl)


# --- what counts --------------------------------------------------------------------------------------------------------------------
async def what_counts() -> None:
    """An order the address takes in a BTC 5-minute round, from the moment it is watched: whoever made it. Nothing else."""
    ctl, api, clock, feed = await book(**ON)
    t0 = clock.ms
    feed.add(WHO, slug(0), t0 - 5 * S)                            # before it was watched
    feed.add(WHO, slug(0), t0)                                    # ...and in the very second (a take of the second before, by Predict's stamp)
    await step(ctl)
    clock.ms = t0 + 4 * S
    feed.add(ALSO, slug(0), t0 + 2 * S, makers=(WHO,))            # it made this one: another took
    feed.add(THIRD, slug(0), t0 + 2 * S)                          # nobody watched
    feed.add(WHO, slug(0, "eth-updown-5m"), t0 + 2 * S)           # another card's round
    feed.add(WHO, slug(0, "btc-updown-15m", 900), t0 + 2 * S)     # BTC's quarter hour
    feed.add(WHO, "btc-price-2027", t0 + 2 * S)                   # no round at all
    feed.add(WHO, "btc-updown-5m-abc", t0 + 2 * S)                # a slug that is none of the card's
    feed.rows.append({"listed": clock.ms, "row": {**feed.add(WHO, slug(0), t0 + 2 * S), "executedAt": "soon"}})  # no time to go by
    feed.rows.pop(-2)
    feed.rows.append({"listed": clock.ms, "row": "nonsense"}) if False else None
    feed.deaf = True                                              # ...the answer not filtered by Predict: what it made comes too
    await step(ctl)
    assert ctl.watch.hit is None and not api.batches and notes(ctl, "stop") == [], (ctl.watch.hit, ctl.told)
    assert all(resting(ctl, k) == 3 for k in range(4))
    feed.deaf = False
    # ...and the one that does: taken from somebody else, in a round of the card's
    clock.ms = t0 + 8 * S
    feed.add(WHO.upper().replace("0X", "0x"), slug(0), t0 + 6 * S, shares=150, makers=(THIRD,))  # (as Predict spells it: compared without case)
    await step(ctl)
    hit = ctl.watch.hit
    assert hit is not None and (hit["at"], hit["address"], hit["window"], hit["start"], hit["executed"], hit["matches"], hit["shares"]) == (
        t0 + 8 * S, WHO, slug(0), START, t0 + 6 * S, 1, 150.0), hit
    assert len(api.batches) == 1 and resting(ctl, 0) == 0
    # the same match read again a second later (the overlap) is the same match: not counted among what it took since
    clock.ms = t0 + 9 * S
    await step(ctl)
    assert ctl.watch.hit["again"] == 0 and ctl.watch.hit["matches"] == 1
    await finish(ctl)
    # several at once: the first names the stop, all of them are counted
    ctl, api, clock, feed = await book(**ON)
    await step(ctl)
    clock.ms += 6 * S
    for k, shares in ((1, 40), (0, 60), (0, 25.5)):
        feed.add(WHO, slug(k), clock.ms - (3 - k) * S, shares=shares)
    await step(ctl)
    hit = ctl.watch.hit
    assert (hit["matches"], hit["shares"], hit["window"], hit["far"]) == (3, 125.5, slug(0), START + 300 * S), hit
    assert ctl.watch.took_words(hit, clock.ms) == f"{p.hms(clock.ms - 3 * S)} 在 BTC 5 分钟 23:30 开场的那一场吃单 3 笔、共 125.5 份"
    await finish(ctl)
    # listed late and out of order: a match listed four seconds after a newer one was read is still seen (the overlap)
    ctl, api, clock, feed = await book(**ON)
    t0 = clock.ms
    await step(ctl)
    feed.add(WHO, "eth-updown-5m-9", t0 + 5 * S, listed=t0 + 6 * S)
    feed.add(WHO, slug(0), t0 + 3 * S, listed=t0 + 9 * S)
    for k in range(6, 9):
        clock.ms = t0 + k * S
        await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.newest[WHO] == t0 + 5 * S
    clock.ms = t0 + 9 * S
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + 3 * S
    await finish(ctl)


# --- the stop -----------------------------------------------------------------------------------------------------------------------
async def the_stop() -> None:
    """The rounds that start within the minutes set go at once, in one request, and are not quoted; the later ones rest on, each going as
    it comes that near. The owner is told, the stop is written down, /preopen and the page say it."""
    ctl, api, clock, feed = await book(**ON)
    t0 = clock.ms
    await step(ctl)
    mark = ctl.stops_mark()
    assert ctl.watch.line() == (f"BTC 5 分钟指定地址出现就停：开着，盯 1 个地址：{WHO}（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）；每个每秒查一次它吃的单；"
                                "⚠️ 0xabab…abab 在 Predict 上查不到任何成交，多半是抄错了；出现后停到手动恢复，撤开场前 10 分钟以内的场次\n"), ctl.watch.line()
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S, shares=150)
    first, second = ids(ctl, 0), ids(ctl, 1)
    await step(ctl)
    assert api.batches == [(t0 + 5 * S, first)], "the round ten minutes off and no other, at the moment it was seen, in one request"
    assert [(x["phase"], x["reason"], x.get("free")) for x in pairs(ctl, 0)] == [("closed", "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到手动恢复", True)] * 3, pairs(ctl, 0)
    assert [resting(ctl, k) for k in range(4)] == [0, 3, 3, 3] and not any(p.counts_against(x) for x in pairs(ctl, 0)), "no strike against the round"
    stop = ("⛔ 盯的地址出现了：0xabababababababababababababababababababab\n23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份，成交后约 2.5 秒看到。\n"
            "BTC 5 分钟预挂已停，停到你手动恢复：开场前 10 分钟以内的场次现在撤掉、不再挂（已经有一边全部成交的档，另一边留着）；"
            "更远的场次留着排队位置，进到 10 分钟以内再撤。别的卡不受影响。\n恢复：控制台“真实交易”那一栏点“恢复 BTC 5 分钟”，或发 /preopen resume。")
    assert ctl.told[-1] == (f"preopen:watch:stop:{t0 + 5 * S}", stop), ctl.told[-1]
    assert L.LiveBot.live_note_must(types.SimpleNamespace(LIVE_NOTE_MUST=L.LiveBot.LIVE_NOTE_MUST, LIVE_NOTE_MUST_AS=L.LiveBot.LIVE_NOTE_MUST_AS), ctl.told[-1][0]), "said whatever LIVE_NOTIFY says"
    kept = ctl.ledger.kept(p.WATCH_KEY)
    assert kept["hit"] == ctl.watch.hit and kept["hit"]["told"] is True and kept["hit"]["lag"] == 2500 and kept["since"] == {WHO: t0}, kept
    assert ctl.stops_mark() != mark and ctl.watch.mark() == (True, t0 + 5 * S)
    assert ctl.watch_stops("BTC-5M", START) and not ctl.watch_stops("BTC-5M", START + 300 * S) and not ctl.watch_stops("ETH-5M", START) and not ctl.watch_stops("BTC-15M", START)
    assert ctl.watch_held() == "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到手动恢复（恢复：控制台“真实交易”那一栏点“恢复 BTC 5 分钟”，或发 /preopen resume）"
    line = ctl.watch.line()
    assert line.endswith("\n⛔ BTC 5 分钟现在停着：0xabababababababababababababababababababab 23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份（23:20:05 看到，已停 0.0 秒）；"
                         "开场前 10 分钟以内的场次不挂，更远的留着、进到 10 分钟以内再撤；之后没有再看到它在 BTC 5 分钟吃单。"
                         "恢复：控制台“真实交易”那一栏点“恢复 BTC 5 分钟”，或发 /preopen resume\n"), line
    assert "它成交后中位约 2.5 秒、最慢约 2.5 秒被看到（最近 1 笔）" in line and line in ctl.status() and line.strip() in ctl.check(), line
    assert ctl.watch.state() == {"on": True, "minutes": 10, "addresses": 1, "stopped": {
        "at": t0 + 5 * S, "address": WHO, "words": "23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份", "since": "之后没有再看到它在 BTC 5 分钟吃单",
        "range": "开场前 10 分钟以内的场次"}}, ctl.watch.state()
    # nothing is placed there again while it holds; the later rounds are (a new listing's levels rest with the others)
    api.markets["310"] = TP.market(at=START + 4 * 300 * S, mid=310, minutes=5)
    sent = len(api.sent)
    assert await place(ctl) == 6 and resting(ctl, 4) == 3 and resting(ctl, 0) == 0
    assert all(p.signed_of(body).get("hash") for body in api.sent[sent:])
    # ...nor one that waited in the queue for its turn, nor one whose bytes are about to leave (before_send)
    held = dict(pairs(ctl, 0)[0])
    assert ctl.line_holds({"key": "BTC-5M", "start_ms": START}) == ctl.watch.stop_words() and ctl.line_holds({"key": "BTC-5M", "start_ms": START + 300 * S}) == ""
    assert await ctl.place_pair({"slug": "never-" + slug(0), "key": "BTC-5M", "start_ms": START, "window": slug(0)}) == "" and len(api.sent) == sent + 6
    del held
    # each later round goes as it comes within the ten minutes — at the loop's turn, not before
    clock.ms = START - 300 * S - 1
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert len(api.batches) == 1
    clock.ms = START - 300 * S
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert api.batches[1:] == [(START - 300 * S, second)] and [resting(ctl, k) for k in range(5)] == [0, 0, 3, 3, 3], api.batches
    # what it takes meanwhile is counted and said (and is no second stop: one notice)
    feed.add(WHO, slug(2), clock.ms - S, shares=10)
    feed.add(WHO, slug(2), clock.ms - S, shares=20)
    clock.ms += 2 * S
    await step(ctl)
    assert (ctl.watch.hit["again"], ctl.watch.hit["last"], len(notes(ctl, "stop"))) == (2, START - 300 * S - S, 1), ctl.watch.hit
    assert f"之后又看到它在 BTC 5 分钟吃单 2 笔，最近一笔 {p.hms(START - 301 * S)}" in ctl.watch.line()
    # ...and the round it took in then, farther off than the ten minutes, goes with all that starts sooner
    assert ctl.watch.hit["far"] == START + 600 * S and api.batches[2:] == [], "asked for at the loop's next turn"
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert api.batches[2:] == [(clock.ms, ids(ctl, 2))] and [resting(ctl, k) for k in range(5)] == [0, 0, 0, 3, 3], api.batches[2:]
    assert ctl.watch.range_words() == "开场前 10 分钟以内的场次、和到它吃单的那一场（23:40 开场）为止的场次" and ctl.watch.state()["stopped"]["range"] == ctl.watch.range_words()
    await finish(ctl)


async def which_orders_go() -> None:
    """Not a level one side of which has filled whole (its other side is that fill's), nor one at its cancel time or being placed (the
    loop's, the placement's own); a stopped card's batch a turn, the soonest round first; another card's rounds not at all."""
    quarter = TP.market(at=START, mid=400, minutes=15)
    ctl, api, clock, feed = await book(extra=(quarter,), PREOPEN_MARKETS="btc5,btc", **ON)
    other = sorted((o["id"] for x in ctl.ledger.window_rows(slug(0, "btc-updown-15m", 900)) for o in x["orders"].values()), key=int)
    assert len(other) == 6 and len(ctl.ledger.rows) == 15
    await step(ctl)
    whole, part, untouched = pairs(ctl, 0)
    whole["orders"]["up"]["filled"] = float(p.pair_quote(whole)[1])             # a side filled whole
    part["orders"]["down"]["filled"] = float(p.pair_quote(part)[1]) - 1.0       # ...and one short of it by a share
    assert p.whole_side_filled(whole) and not p.whole_side_filled(part) and not p.whole_side_filled(untouched) and not p.whole_side_filled({})
    clock.ms += 4 * S
    feed.add(WHO, slug(0), clock.ms - 2 * S)
    await step(ctl)
    gone = sorted((o["id"] for x in (part, untouched) for o in x["orders"].values()), key=int)
    assert api.batches == [(clock.ms, gone)] and whole["phase"] == "active", "the hedge of a whole fill rests on; nothing of BTC 15-minute's is asked for"
    assert ctl.line_holds(whole, resting=True) == "" and ctl.line_holds(whole) == ctl.watch.stop_words() == ctl.line_holds(part, resting=True)
    assert all(x["phase"] == "active" for x in ctl.ledger.window_rows(slug(0, "btc-updown-15m", 900))) and not set(other) & set(api.batches[0][1])
    await finish(ctl)
    # the whole mode withdrawing (a pause, a loss line): its own pass takes every pair — no second request beside it
    ctl, api, clock, feed = await book(**ON)
    await step(ctl)
    ctl.watch.hit = {"at": clock.ms, "address": WHO, "far": 0}
    ctl.manual_pause = True
    assert ctl.withdrawing()
    ctl.check_watch(clock.ms)
    assert not ctl.asides and not api.batches
    ctl.manual_pause = False
    # ...a pair at its cancel time is the loop's, one being placed the placement's own
    due = pairs(ctl, 0)
    due[0]["cancel_ms"] = clock.ms
    ctl.placing.add(due[1]["slug"])
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert [sorted(b, key=int) for _, b in api.batches] == [sorted((o["id"] for o in due[2]["orders"].values()), key=int)], api.batches
    ctl.placing.clear()
    # ...and while one withdrawal of it is out, no second is begun
    ctl.check_watch(clock.ms)
    out = ctl.watch.pulling
    ctl.check_watch(clock.ms)
    assert ctl.watch.pulling is out and len(ctl.asides) == 1
    await aside(ctl)
    await finish(ctl)
    # more than a turn's batch: the soonest round first, the rest at the turns after
    ctl, api, clock, feed = await book(**{**ON, "PREOPEN_BTC5_WATCH_MINUTES": "30"})
    await step(ctl)
    ctl.card_stop_batch = lambda: 4
    clock.ms += 4 * S
    feed.add(WHO, slug(3), clock.ms - 2 * S)
    await step(ctl)
    took = [x for _, batch in api.batches for x in batch]
    assert len(took) == 8 and set(ids(ctl, 0)) < set(took) and [resting(ctl, k) for k in range(4)] == [0, 2, 3, 3], api.batches
    for _ in range(3):
        ctl.check_watch(clock.ms)
        await aside(ctl)
    assert [resting(ctl, k) for k in range(4)] == [0, 0, 0, 0] and sum(len(b) for _, b in api.batches) == 24
    ctl.check_watch(clock.ms)
    assert not ctl.asides, "nothing left: nothing begun"
    await finish(ctl)
    # a withdrawal that fails is said and ends nothing: the loop's next turn asks again
    ctl, api, clock, feed = await book(**ON)
    await step(ctl)
    fine = api.remove_orders

    async def broken(ids_):
        raise RuntimeError("no such thing")
    ctl.cancel_many = lambda *a, **kw: broken(a)
    clock.ms += 4 * S
    feed.add(WHO, slug(0), clock.ms - 2 * S)
    await step(ctl)
    assert ctl.watch.hit is not None and "指定地址出现就停：撤单出错（no such thing），下一轮接着撤" == ctl.error and resting(ctl, 0) == 3
    del ctl.cancel_many
    api.remove_orders = fine
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert resting(ctl, 0) == 0
    await finish(ctl)


async def main() -> None:
    the_settings()
    for case in (off_asks_nothing, what_is_asked, the_pages, what_counts, the_stop, which_orders_go):
        await case()
    print("PREOPEN_WATCH_OK")


if __name__ == "__main__":
    asyncio.run(main())
