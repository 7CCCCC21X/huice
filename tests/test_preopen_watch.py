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
import inspect
import json
import os
import pathlib
import re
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
OWN = "0x" + "11" * 20  # the account's own, as the test wallet has it
ON = {"PREOPEN_BTC5_WATCH": "on", "PREOPEN_BTC5_WATCH_ADDRESSES": WHO}
# ...with the stop reaching ten minutes ahead, as most groups look at it: the rounds farther off resting on. Left as it comes it reaches
# every round (1440 — the owner's choice of 01-01, 全部撤掉): every_round_by_default, the_page
TEN = {**ON, "PREOPEN_BTC5_WATCH_MINUTES": "10"}
BASE = {"PREOPEN_MARKETS": "btc5", "PREOPEN_LEVELS": "48x20,47x30", "PREOPEN_SHARES": "10", "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "1"}
wei = lambda n: str(L.to_wei(n))
bound = lambda ms: ms - ms % 1000 - 1  # what a poll asks for as executedAfter: a millisecond before the second its floor falls in (Watch.read)
one = lambda a: (a, "v1")              # an address's feed: its list on Predict's own protocol
new = lambda a: (a, "v2")              # ...and on the new one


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
        self.slow, self.down_new = 0.0, None  # seconds an answer takes; what the new protocol's list alone raises
        self.down_for: dict = {}              # an address -> what its requests alone raise
        self.oldest = False                   # the list the oldest first (an order Predict's own does not have; the new protocol's does not say)

    def add(self, taker: str, window: str, executed: int, shares: float | None = None, listed: int | None = None, market: int = 301, makers: tuple = (ALSO,),
            took: tuple = ()) -> dict:
        """``took``: the orders of this account's it took, each (hash, shares) — the match's makers then, and what it filled their sum unless
        ``shares`` says another (a match whose entries do not add up)."""
        n = len(self.rows) + len(self.new) + 1
        shares = (sum(q for _, q in took) if took else 100) if shares is None else shares
        row = {"market": {"id": market, "categorySlug": window, "title": window}, "executedAt": iso(executed), "transactionHash": "0x" + f"{n:064x}",
               "amountFilled": wei(shares), "priceExecuted": wei(0.48),
               "taker": {"quoteType": "Bid", "amount": wei(shares), "price": wei(0.48), "signer": taker, "hash": "0x" + f"{n:02x}" * 32, "outcome": {"indexSet": 1}},
               "makers": [{"quoteType": "Bid", "amount": wei(q), "price": wei(0.52), "signer": OWN, "hash": str(digest).upper().replace("0X", "0x")} for digest, q in took]
               or [{"quoteType": "Ask", "amount": wei(shares), "price": wei(0.48), "signer": who, "hash": "0x" + "ee" * 32} for who in makers]}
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
        if "executedBefore" in q:
            rows = [r for r in rows if p.iso_ms(r["executedAt"]) < int(q["executedBefore"])]
        rows.sort(key=lambda r: p.iso_ms(r["executedAt"]) * (1 if self.oldest else -1))
        first, at = int(q.get("first", 50)), int(q.get("after") or 0)
        return {"success": True, "cursor": str(at + first) if at + first < len(rows) else None, "data": rows[at:at + first]}

    def queries(self, since: int = 0, older: bool = False) -> list[dict]:
        """The polls' requests (not the look-up of an address: ``first`` 1), each as its parameters and its path's head — those for a
        poll's own span; ``older``: those for what is older than it (Watch.read_older: executedBefore)."""
        out = []
        for path in self.asked[since:]:
            head, _, query = path.partition("?")
            q = dict(urllib.parse.parse_qsl(query))
            if head.endswith("/orders/matches") and q.get("first") != "1" and ("executedBefore" in q) == older:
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
            if feed.slow:
                await asyncio.sleep(feed.slow)
            if feed.down is not None:
                raise feed.down
            if feed.down_new is not None and head.startswith("/v2"):
                raise feed.down_new
            who = dict(urllib.parse.parse_qsl(path.partition("?")[2])).get("signerAddress", "").lower()
            if who in feed.down_for:
                raise feed.down_for[who]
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
    ctl.account_at = ctl.now()  # (the account's snapshot, read meanwhile as its own loop reads it)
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


async def read_back(ctl, clock) -> None:
    """The withdrawn levels' last read, a minute after they left the book (LATE_FILL_MS): accounted — free to be quoted again."""
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    waiting = [x["slug"] for x in ctl.ledger.rows.values() if not x.get("accounted") and x["phase"] != "active"]
    clock.ms = max(clock.ms, *(int(ctl.ledger.rows[s].get("retry_ms") or 0) for s in waiting))
    for s in waiting:
        ctl.bookkeep(ctl.ledger.rows[s])
        ctl.launch_reconcile(ctl.ledger.rows[s])
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert waiting and all(ctl.ledger.rows[s].get("accounted") for s in waiting), "the withdrawn levels cleared"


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
    assert (off.watch, off.watch_addresses, off.watch_minutes) == (False, (), 1440) == (False, (), m.PREOPEN_WATCH_MIN), "off, nobody, every round"
    assert m.PREOPEN_WATCH_MIN == m.PREOPEN_WATCH_MIN_MAX, "the default is the most there are: 全部撤掉 (the owner's choice of 01-01)"
    assert m.PREOPEN_WATCH_CARD == "BTC-5M" and m.PREOPEN_WATCH_MAX == 3
    s = env(PREOPEN_BTC5_WATCH="ON", PREOPEN_BTC5_WATCH_ADDRESSES=f" {WHO.upper().replace('0X', '0x')}，{ALSO}\n{WHO} ; ", PREOPEN_BTC5_WATCH_MINUTES=" 30 ")
    assert (s.watch, s.watch_addresses, s.watch_minutes) == (True, (WHO, ALSO), 30), "lower case, each once, in the order typed; a comma of either kind, a space, a line"
    assert env(PREOPEN_BTC5_WATCH="on", PREOPEN_BTC5_WATCH_ADDRESSES=f"{WHO}、{ALSO};{THIRD}").watch_addresses == (WHO, ALSO, THIRD)
    assert env(PREOPEN_BTC5_WATCH="on").watch_addresses == (), "on with nobody to watch is a setting that stands (said where it is shown)"
    assert [env(PREOPEN_BTC5_WATCH_MINUTES=v).watch_minutes for v in ("1", "10", "1440", "")] == [1, 10, 1440, 1440]
    # ...and that is every round there is: none is quoted farther ahead than a day, whichever setting says how far (Controller.watch_stops)
    for name in ("PREOPEN_AHEAD_MINUTES", "PREOPEN_DEEP_AHEAD_MINUTES", "PREOPEN_BTC5_AHEAD_MINUTES"):
        assert env(**{name: str(m.PREOPEN_WATCH_MIN_MAX)}).timing("BTC-5M").ahead_minutes == m.PREOPEN_WATCH_MIN_MAX, name
        try:
            env(**{name: str(m.PREOPEN_WATCH_MIN_MAX + 1)})
        except ValueError:
            pass
        else:
            raise AssertionError(f"{name}: a round quoted farther ahead than the widest stop reaches")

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
    assert (s.watch, s.watch_addresses, s.watch_minutes) == (False, (), 1440)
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
    # what a stop withdraws as it comes — everything — and how to keep the places in the queue of the rounds farther off
    assert "停的时候：BTC 5 分钟的单全部撤掉、不再挂，临近开场的先撤（下面第三项可以改成只撤开场前若干分钟以内的场次" in hint["PREOPEN_BTC5_WATCH"], hint["PREOPEN_BTC5_WATCH"]
    assert "默认 1440 = 全部撤掉：停着时 BTC 5 分钟一张单都不留，恢复以后要全部重挂、重新排队" in hint["PREOPEN_BTC5_WATCH_MINUTES"], hint["PREOPEN_BTC5_WATCH_MINUTES"]
    assert "想留着排队位置就填小一些，例如 10" in hint["PREOPEN_BTC5_WATCH_MINUTES"] and "1～1440。改了马上生效" in hint["PREOPEN_BTC5_WATCH_MINUTES"]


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
    assert ctl.watch.state() == {"on": True, "minutes": 1440, "addresses": 0, "trouble": "还没填要盯的地址，现在谁也没盯"}  # (the minutes as they come: every round)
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
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    assert ctl.watch_client() is api, "the tests' client stands for the watch's own"
    await step(ctl)
    first = f"/orders/matches?signerAddress={WHO}&isSignerMaker=false&executedAfter={bound(t0)}&first=100"
    assert bound(t0) == t0 - 1 and p.WATCH_PAGE == 100, "a millisecond before its second: a match is dated by its second, and the bound leaves out what is not after it"
    assert feed.asked == [first, f"/orders/matches?signerAddress={WHO}&first=1"], feed.asked
    assert ctl.ledger.kept(p.WATCH_KEY) == {"hit": None, "since": {WHO: t0}, "lags": []}, "watched from the moment it was set"
    # Predict lists no match of it at all: told once, said on /preopen — and asked about again only WATCH_KNOWN_S on
    assert notes(ctl, "unknown") == [f"⚠️ BTC 5 分钟“指定地址出现就停”盯的 {WHO} 在 Predict 上查不到任何成交。多半是地址抄错了——要填它的 Predict 账户地址"
                                     "（个人主页、成交记录里显示的那个），不是它登录用的钱包。它要是真的还没成交过，成交以后这里会自己认出来。"], ctl.told
    assert f"{WHO}（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）" in ctl.watch.line() and "多半是抄错了" in ctl.watch.state()["trouble"]
    # (beside the address itself in /preopen's line, and not a second time after it: the offline demonstration, 01-01 — with two such
    # addresses the line said of each twice. The page and the check-up, which list no addresses, are told by name)
    assert ctl.watch.line().count("查不到") == 1 and "多半是抄错了" not in ctl.watch.line() and "多半是抄错了" in ctl.watch.trouble()
    for k in (1, 2, 3):
        clock.ms = t0 + k * S
        await step(ctl)
    assert [q["executedAfter"] for q in feed.queries()] == [str(bound(t0))] * 4, "never before the second its takes began to count in"
    assert len(feed.asked) == 5 and len(notes(ctl, "unknown")) == 1, feed.asked
    ctl.watch.known_at[WHO] -= p.WATCH_KNOWN_S
    await step(ctl)
    assert feed.asked[-1].endswith("&first=1") and len(notes(ctl, "unknown")) == 1, "asked again; not told again"
    # a second's pace: a turn inside the second asks nothing; one address, one poll out at a time
    asked = len(feed.asked)
    await step(ctl, due=False)
    assert len(feed.asked) == asked and 0.8 < ctl.watch.next_at[one(WHO)] - time.monotonic() <= p.WATCH_EVERY_S == 1.0
    assert list(ctl.watch.began) == [one(WHO)] and "每个每秒查一次它吃的单" in ctl.watch.line(), "one list an address while the new protocol is not read"
    ctl.watch.next_at.clear()
    ctl.watch.turn()
    out = ctl.watch.asking[one(WHO)]
    ctl.watch.next_at.clear()
    ctl.watch.turn()
    assert ctl.watch.asking[one(WHO)] is out, "not a second one beside it"
    await out
    # later on: from a quarter of a minute before the last answered poll began (a match is listed late, and not in order)
    clock.ms = t0 + 60 * S
    await step(ctl)
    clock.ms = t0 + 61 * S
    await step(ctl)
    assert feed.queries()[-1]["executedAfter"] == str(bound(t0 + 60 * S - p.WATCH_OVERLAP_MS)) == str(t0 + 45 * S - 1)
    # a match of it seen: Predict knows the address, and the line says when it last took
    feed.add(WHO, "eth-updown-5m-1", clock.ms - 2 * S)
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.asked) == asked + 1 and ctl.watch.known[WHO] == clock.ms - 2 * S and "查不到" not in ctl.watch.line() and ctl.watch.hit is None
    assert f"{WHO}（它最近一笔成交 {p.hms(clock.ms - 2 * S)}）" in ctl.watch.line(), ctl.watch.line()
    await finish(ctl)
    # three addresses: a poll each a turn, each its own
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO},{THIRD}"})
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
    assert ctl.watch.since == {ALSO: START - 600 * S, WHO: clock.ms} and feed.queries()[-1]["executedAfter"] == str(bound(clock.ms))
    assert set(ctl.watch.began) == {one(ALSO), one(WHO)} == set(ctl.watch.from_), "a feed each, and nothing held of the one let go"
    await finish(ctl)


async def the_pages() -> None:
    """A hundred matches a request, and every page of the span read back — six at the most: more than that is said, not passed over."""
    ctl, api, clock, feed = await book(rounds=0, **TEN)
    t0 = clock.ms
    await step(ctl)
    for k in range(250):
        feed.add(WHO, "eth-updown-5m-9", t0 + (k % 25 + 1) * S, listed=t0 + 30 * S)
    clock.ms = t0 + 30 * S
    asked = len(feed.asked)
    await step(ctl)
    got = feed.queries(asked)
    assert [(q.get("after"), q["first"]) for q in got] == [(None, "100"), ("100", "100"), ("200", "100")] and len(ctl.watch.seen) == 250, got
    assert not ctl.watch.over and not notes(ctl, "over")
    # the next poll reads the same seconds again (the overlap) — all of them: what is new in them is not at the top (see late_behind_newer)
    clock.ms += S
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.queries(asked)) == 3 and len(ctl.watch.seen) == 250
    # ...and the order Predict lists them in is nothing it goes by: the oldest first, the same ones
    feed.oldest, ctl.watch.seen = True, {}
    clock.ms += S
    await step(ctl)
    assert len(ctl.watch.seen) == 250
    feed.oldest = False
    # more than six pages in the span: six requests, and that some were left is said — on /preopen, on the page, and told once
    for k in range(400):
        feed.add(WHO, "eth-updown-5m-9", clock.ms + S, listed=clock.ms + 2 * S)
    clock.ms += 2 * S
    asked = len(feed.asked)
    await step(ctl)
    assert len(feed.queries(asked)) == 6 == p.WATCH_PAGES and ctl.watch.over == {one(WHO): 600} and len(ctl.watch.seen) > 400
    said = "一次往回读超过 600 笔，没读完的那些里要是有 BTC 5 分钟的吃单就没算"
    assert said in ctl.watch.line() and said in ctl.watch.state()["trouble"], ctl.watch.line()
    assert notes(ctl, "over") == [f"⚠️ BTC 5 分钟“指定地址出现就停”：{p.short_address(WHO)} 的成交记录一次往回读超过 600 笔，没读完的那些里要是有它在 BTC 5 分钟的吃单，"
                                  "这一轮没有算。它吃单太密，或者刚有一段时间没查到；接着每秒照查。"], ctl.told
    clock.ms += S
    await step(ctl)
    assert len(notes(ctl, "over")) == 1, "once, while it lasts"
    # ...till a poll reads its span whole again
    clock.ms += 60 * S  # (past the overlap: nothing of before is read again)
    await step(ctl)
    assert not ctl.watch.over and not ctl.watch.over_told and "往回读超过" not in ctl.watch.line()
    # what is remembered is bounded (each poll reads only the last seconds again)
    ctl.watch.seen = {f"k{n}": n for n in range(p.WATCH_SEEN + 50)}
    last = feed.add(WHO, "eth-updown-5m-9", clock.ms)
    clock.ms += S
    await step(ctl)
    assert len(ctl.watch.seen) == p.WATCH_SEEN and "k50" not in ctl.watch.seen and "k51" in ctl.watch.seen, "the oldest given up for the new one"
    assert list(ctl.watch.seen)[-1] == f"{last['transactionHash']}|{last['taker']['hash']}|{last['taker']['amount']}", "a match's key: the transaction, the order, how much of it"
    await finish(ctl)


async def late_behind_newer() -> None:
    """A match listed late behind newer ones of the same address is read, however many they are: every page of the span, not the newest
    alone (the independent review, 01-01: with ten newer ones — all of them seen at the poll before — the first page was full of known
    ones and the reading ended there; its take in BTC 5-minute behind them was never seen, and the card never stopped)."""
    for newer in (9, 10, 14, 120):
        ctl, api, clock, feed = await book(**TEN)
        t0 = clock.ms
        await step(ctl)
        for _ in range(newer):
            feed.add(WHO, "eth-updown-5m-9", t0 + 2 * S)          # what it took elsewhere a second later, listed at once
        feed.add(WHO, slug(0), t0 + S, listed=t0 + 4 * S)         # ...and its take here, listed three seconds late
        clock.ms = t0 + 3 * S
        await step(ctl)
        assert ctl.watch.hit is None and len(ctl.watch.seen) == newer
        clock.ms = t0 + 4 * S
        await step(ctl)
        assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + S and resting(ctl, 0) == 0, f"behind {newer} newer"
        await finish(ctl)
    # ...and after a stretch without answers: what it took in it, behind hundreds newer (there thirty were enough: three pages of ten)
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    feed.down = m.RemoteError("HTTP 500: x")
    clock.ms = t0 + 40 * S
    await step(ctl)
    feed.add(WHO, slug(0), t0 + 5 * S)
    for k in range(450):
        feed.add(WHO, "eth-updown-5m-9", t0 + (6 + k % 30) * S)
    feed.down = None
    clock.ms = t0 + 41 * S
    asked = len(feed.asked)
    await step(ctl)
    assert [q.get("after") for q in feed.queries(asked)] == [None, "100", "200", "300", "400"] and not ctl.watch.over
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + 5 * S and len(ctl.watch.seen) == 451
    await finish(ctl)


async def older_than_the_span() -> None:
    """One poll in ten of a list reads what is older than its own span too, two minutes back: a match listed later than the span reaches
    — fifteen seconds, until a slower one has been seen — is seen so, and is the span's measure from then on. Without it such a one was
    never read, and the span never grew: blind for good to an address whose matches Predict lists that late, with no word."""
    assert p.WATCH_DEEP_POLLS == 10 and p.WATCH_OVERLAP_MAX_MS == 120_000
    ctl, api, clock, feed = await book(rounds=6, **TEN)
    t0 = clock.ms

    def gone(seconds: float = 1.0) -> None:  # (that long since the older ones were last asked for: the suite's turns take no time)
        ctl.watch.deep_at = {f: at - seconds for f, at in ctl.watch.deep_at.items()}
    if True:
        await step(ctl)
        assert feed.queries(older=True) == [] and one(WHO) not in ctl.watch.deep_at, "the first poll: all of it is its own span"
        feed.add(WHO, slug(0), t0 + 40 * S, listed=t0 + 65 * S)  # listed twenty-five seconds late
        seen_at = None
        for k in range(1, 91):
            clock.ms = t0 + k * S
            gone()
            await step(ctl)
            if seen_at is None and ctl.watch.hit is not None:
                seen_at = k
        older = feed.queries(older=True)
        # ...every tenth poll, once there is something older than the span to ask for (the first fifteen seconds: nothing)
        assert [int(q["executedBefore"]) - int(q["executedAfter"]) for q in older[:3]] == [5 * S + 1, 15 * S + 1, 25 * S + 1], older[:3]
        assert all(int(q["executedAfter"]) == bound(t0) and q["first"] == "100" and q["isSignerMaker"] == "false" for q in older[:6])
        assert 6 <= len(older) <= 9 and len(feed.queries()) == 91, (len(older), len(feed.queries()))
        # ...what one asks for ends where its poll's own span begins: nothing is read twice
        spans = {q["executedAfter"] for q in feed.queries()}
        assert all(str(int(q["executedBefore"]) - 1) in spans for q in older)
        # seen by the first of them after it was listed — within ten seconds of that — and the card stopped
        assert seen_at is not None and 65 <= seen_at <= 75 and ctl.watch.hit["executed"] == t0 + 40 * S, seen_at
        assert resting(ctl, 0) == 0
        lag = list(ctl.watch.lags)[-1]
        assert lag == (seen_at - 40) * 1000 - 500 and ctl.watch.overlap_ms() == min(120_000, 3 * lag + 2000) > 75_000, (lag, ctl.watch.overlap_ms())
        # ...and the next one that late is read by the polls of every second themselves
        assert ctl.watch_resume()
        clock.ms = t0 + 100 * S
        await read_back(ctl, clock)
        base = clock.ms
        await place(ctl)
        await step(ctl)
        ctl.watch.deep_at[one(WHO)] = time.monotonic()  # (none of the older ones for the next ten seconds)
        feed.add(WHO, slug(1), base - 24 * S, listed=base + 1 * S)
        clock.ms = base + 1 * S
        asked = len(feed.asked)
        await step(ctl)
        assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == base - 24 * S and feed.queries(asked, older=True) == []
        # a failure of it is the poll's: asked again at the next one's time without it, and in its turn ten polls on
        ctl.watch.lags.clear()  # (the span fifteen seconds again: there is something older than it since the resume)
        clock.ms = ctl.watch.floor[WHO] + 60 * S
        await step(ctl)
        ctl.watch.deep_at.pop(one(WHO))
        inner, failed = api.call, []

        async def call(method, path, **kw):
            if "executedBefore" in path:
                failed.append(path)
                raise m.RemoteError("HTTP 500: x")
            return await inner(method, path, **kw)
        api.call = call
        clock.ms += S
        polls = ctl.watch.polls
        await step(ctl)
        assert len(failed) == 1 and ctl.watch.polls == polls and ctl.watch.errors == {one(WHO): "HTTP 500: x"}
        for _ in range(4):
            clock.ms += S
            gone()
            await step(ctl)
        assert len(failed) == 1 and ctl.watch.polls > polls and ctl.watch.errors == {}, "not at every poll"
        api.call = inner
        # six full pages of it and more left: not said (the span of every second is read whole by its own poll) — nor does it take back
        # what that one said
        for k in range(700):
            feed.add(WHO, "eth-updown-5m-9", ctl.watch.floor[WHO] + (2 + k % 10) * S)
        ctl.watch.deep_at.pop(one(WHO))
        clock.ms += S
        asked, seen = len(feed.asked), len(ctl.watch.seen)
        await step(ctl)
        assert [q.get("after") for q in feed.queries(asked, older=True)] == [None, "100", "200", "300", "400", "500"]
        # (six hundred read of the 701 there: the take seen before, the newest of them, and 599 more)
        assert len(feed.queries(asked)) == 1 and len(ctl.watch.seen) == seen + 599, "the span's own poll: a page, none of them in it"
        assert ctl.watch.over == {} and notes(ctl, "over") == [] and "往回读超过" not in ctl.watch.line()
    await finish(ctl)
    # a list asked less often (a small pace) asks for the older ones as much less often: one poll in ten still
    ctl, api, clock, feed = await book(**TEN)
    ctl.watch_pace = lambda: 220.0
    await step(ctl)
    every = ctl.watch.every
    assert abs(every - 66 / 33) < 1e-9, every
    t0 = clock.ms
    for k in range(1, 60):
        clock.ms = t0 + int(k * every * 1000)
        ctl.watch.deep_at = {f: at - every for f, at in ctl.watch.deep_at.items()}
        await step(ctl)
    assert len(feed.queries()) == 60 and len(feed.queries(older=True)) == 5, (len(feed.queries()), len(feed.queries(older=True)))
    await finish(ctl)


async def as_far_back_as_it_is_late() -> None:
    """A poll reads back a quarter of a minute before the last one — or three times the slowest a match was seen after it executed and two
    seconds, up to two minutes (the independent review, 01-01: a quarter of a minute was a hard limit — a match listed sixteen seconds
    after it executed was never read)."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    assert ctl.watch.overlap_ms() == 15_000 == p.WATCH_OVERLAP_MS
    ctl.watch.lags.extend((2200, 3600))
    assert ctl.watch.overlap_ms() == 15_000, "as measured on the testnet: 3 × 3.6 + 2 = 12.8 s, under the least"
    ctl.watch.lags.append(7000)
    assert ctl.watch.overlap_ms() == 23_000
    for k in (100, 101):
        clock.ms = t0 + k * S
        await step(ctl)
    assert feed.queries()[-1]["executedAfter"] == str(bound(t0 + 100 * S - 23_000))
    # ...a match listed twenty seconds late is read — a quarter of a minute back it was not
    feed.add(WHO, slug(0), t0 + 102 * S, listed=t0 + 122 * S)
    for k in range(102, 122):
        clock.ms = t0 + k * S
        await step(ctl)
    assert ctl.watch.hit is None
    clock.ms = t0 + 122 * S
    await step(ctl)
    assert ctl.watch.hit is not None and (ctl.watch.hit["executed"], ctl.watch.hit["lag"]) == (t0 + 102 * S, 19_500), ctl.watch.hit
    assert list(ctl.watch.lags)[-1] == 19_500 and ctl.watch.overlap_ms() == 60_500
    # two minutes at the most — and where matches were seen later than half of that, said
    ctl.watch.lags.append(50_000)
    assert ctl.watch.overlap_ms() == 120_000 == p.WATCH_OVERLAP_MAX_MS and "往回读" not in ctl.watch.trouble()
    ctl.watch.lags.append(61_000)
    assert ctl.watch.overlap_ms() == 120_000 and "它的成交最慢约 61 秒才查得到，每次最多往回读 120 秒，比这再慢的会漏" in ctl.watch.trouble(), ctl.watch.trouble()
    await finish(ctl)


async def the_pace() -> None:
    """All its polls a minute are 15% at the most of the pace they draw from: where that is small, each list is asked less often than a
    second apart — and /preopen says how often, and why (the independent review, 01-01: on a key paced at 220 a minute three addresses'
    polls left the mode's backlog of placements none, and on one of 1,408 an eighth less)."""
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO},{THIRD}"})
    assert p.WATCH_SHARE == 0.15 and ctl.watch.pace_every(6) == 1.0, "no pace known (a client put in from outside): a second"
    # (66 a minute a list: its poll of every second, and the one in ten that asks for the older ones too — read_older)
    for pace, feeds, every in ((1600, 1, 1.0), (1600, 3, 1.0), (1600, 4, 264 / 240), (1600, 6, 396 / 240), (1360, 3, 1.0), (1360, 6, 396 / 204),
                               (1408, 3, 1.0), (220, 1, 66 / 33), (220, 3, 198 / 33), (220, 6, 396 / 33), (30, 6, 60.0), (0, 6, 1.0)):
        ctl.watch_pace = lambda pace=pace: float(pace)
        assert abs(ctl.watch.pace_every(feeds) - every) < 1e-9, (pace, feeds, ctl.watch.pace_every(feeds))
        assert pace == 0 or feeds * 66 / ctl.watch.pace_every(feeds) <= max(0.15 * pace, feeds * 1.1) + 1e-9, "within its share (or once a minute a list)"
    # the production's: the order reads at 1,600 a minute of their own — three addresses a second apart
    ctl.watch_pace = lambda: 1600.0
    feed.add(THIRD, "another-market", clock.ms - 60 * S, makers=(WHO, ALSO))
    await step(ctl)
    assert ctl.watch.every == 1.0 and "；每个每秒查一次它吃的单" in ctl.watch.line()
    assert all(0.8 < ctl.watch.next_at[one(a)] - time.monotonic() <= 1.0 for a in (WHO, ALSO, THIRD))
    # a key with a small pace: 198 a minute wanted, 33 to be had — each address every 6 seconds, and said so
    ctl.watch_pace = lambda: 220.0
    await step(ctl)
    assert abs(ctl.watch.every - 198 / 33) < 1e-9 and all(5.7 < ctl.watch.next_at[one(a)] - time.monotonic() <= 6.0 for a in (WHO, ALSO, THIRD))
    assert "；每个每 6.0 秒查一次它吃的单（这把 Key 读订单的节拍每分钟 220 次，查询最多占 15%，所以比每秒一次慢）" in ctl.watch.line(), ctl.watch.line()
    # ...how late a match is seen is measured at that pace: a poll 6 seconds after the last is one at the usual pace
    ctl.watch.answered = {feed_: at - 6.0 for feed_, at in ctl.watch.answered.items()}
    feed.add(WHO, "another-market", clock.ms + S)
    clock.ms += 4 * S
    await step(ctl)
    assert list(ctl.watch.lags) == [2500]
    ctl.watch.answered = {feed_: at - 20.0 for feed_, at in ctl.watch.answered.items()}
    feed.add(WHO, "another-market", clock.ms + S)
    clock.ms += 30 * S
    await step(ctl)
    assert list(ctl.watch.lags) == [2500], "...and one after a gap is not"
    await finish(ctl)
    # the pace it asks of is the order reads' (core.predict_pacer_for: their own where they have one, else the orders' and cancels')
    ctl, api, clock, feed = await book(**TEN)
    fake, ctl.api, pacing = ctl.api, ctl.api_made, m.PREDICT_PACING
    try:
        assert ctl.watch_pace() == 0.0, "nothing is paced (the offline tests): no pace to keep a share of"
        m.PREDICT_PACING = True
        assert ctl.watch_pace() == m.predict_pacer_for(ctl.watch_api.api_key, "GET", "/orders/matches").per_min > 0
        assert ctl.watch_pace() == m.predict_pacer_for(ctl.watch_api.api_key, "GET", "/orders?status=OPEN").per_min, "the order reads' own"
    finally:
        ctl.api, m.PREDICT_PACING = fake, pacing
    await finish(ctl)


# --- what counts --------------------------------------------------------------------------------------------------------------------
async def what_counts() -> None:
    """An order the address takes in a BTC 5-minute round, from the moment it is watched: whoever made it. Nothing else."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    feed.add(WHO, slug(0), t0 - 5 * S)                            # before it was watched
    feed.add(WHO, slug(0), t0 - 1)                                # ...the millisecond before its second
    await step(ctl)
    clock.ms = t0 + 4 * S
    feed.add(ALSO, slug(0), t0 + 2 * S, makers=(WHO,))            # it made this one: another took
    feed.add(THIRD, slug(0), t0 + 2 * S)                          # nobody watched
    feed.add(WHO, slug(0, "eth-updown-5m"), t0 + 2 * S)           # another card's round
    feed.add(WHO, slug(0, "btc-updown-15m", 900), t0 + 2 * S)     # BTC's quarter hour
    feed.add(WHO, "btc-price-2027", t0 + 2 * S)                   # no round at all
    feed.add(WHO, "btc-updown-5m-abc", t0 + 2 * S)                # a slug that is none of the card's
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
    # in the very second it began to be watched: counts. Predict dates a match by its second; one taken in that second just after the
    # address was set is not told apart from one just before, and a stop too many is the side to err on (the independent review, 01-01:
    # one taken in the second of a resume, after it, was passed by)
    ctl, api, clock, feed = await book(**TEN)
    clock.ms += 400                                               # (watched from the middle of a second)
    t0 = clock.ms
    await step(ctl)
    assert ctl.watch.floor[WHO] == t0 and t0 % 1000 == 400
    feed.add(WHO, slug(0), t0 - 400)                              # (its stamp: the second, whenever in it)
    clock.ms = t0 + 3 * S
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 - 400, ctl.watch.hit
    await finish(ctl)
    # a round a year ahead (a slug so dated: none is listed that far) is no range to walk: the farthest counts as a day off at the most —
    # at the stop, and while stopped (the independent review, 01-01: the withdrawal walked every five minutes up to it, at each turn)
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    feed.add(WHO, slug(365 * 288), t0 + 3 * S)
    await step(ctl)
    assert ctl.watch.hit["matches"] == 2 and ctl.watch.hit["far"] == clock.ms + p.WATCH_FAR_MS == clock.ms + 86_400_000 + 600_000, ctl.watch.hit
    clock.ms = t0 + 8 * S
    feed.add(WHO, slug(2 * 365 * 288), t0 + 6 * S)
    await step(ctl)
    assert ctl.watch.hit["again"] == 1 and ctl.watch.hit["far"] == clock.ms + p.WATCH_FAR_MS == ctl.ledger.kept(p.WATCH_KEY)["hit"]["far"]
    began = time.monotonic()
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert time.monotonic() - began < 1.0 and [resting(ctl, k) for k in range(4)] == [0, 0, 0, 0], "every round listed: within the day"
    ctl.ledger.put(p.WATCH_KEY, {"hit": {**ctl.watch.hit, "far": clock.ms + 400 * 86_400_000}, "since": {}, "lags": []})
    assert p.Watch(ctl).hit["far"] == clock.ms + p.WATCH_FAR_MS, "...and one kept so, as a start finds it"
    await finish(ctl)
    # several at once: the first names the stop, all of them are counted
    ctl, api, clock, feed = await book(**TEN)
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
    ctl, api, clock, feed = await book(**TEN)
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
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    mark = ctl.stops_mark()
    assert ctl.watch.line() == (f"BTC 5 分钟指定地址出现就停：开着，盯 1 个地址：{WHO}（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）；每个每秒查一次它吃的单；"
                                "出现后停到手动恢复，撤开场前 10 分钟以内的场次\n"), ctl.watch.line()
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S, shares=150)
    first, second = ids(ctl, 0), ids(ctl, 1)
    await step(ctl)
    assert api.batches == [(t0 + 5 * S, first)], "the round ten minutes off and no other, at the moment it was seen, in one request"
    assert [(x["phase"], x["reason"], x.get("free")) for x in pairs(ctl, 0)] == [("closed", "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到手动恢复", True)] * 3, pairs(ctl, 0)
    assert [resting(ctl, k) for k in range(4)] == [0, 3, 3, 3] and not any(p.counts_against(x) for x in pairs(ctl, 0)), "no strike against the round"
    stop = ("⛔ 盯的地址出现了：0xabababababababababababababababababababab\n23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份，成交后约 2.5 秒看到。\n"
            "BTC 5 分钟预挂已停，停到你手动恢复：开场前 10 分钟以内的场次现在撤掉、不再挂（已经看到有一边全部成交的档，另一边留着）；"
            "更远的场次留着排队位置，进到 10 分钟以内再撤。别的卡不受影响。\n恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume。")
    assert ctl.told[-1] == (f"preopen:watch:stop:{t0 + 5 * S}", stop), ctl.told[-1]
    assert L.LiveBot.live_note_must(types.SimpleNamespace(LIVE_NOTE_MUST=L.LiveBot.LIVE_NOTE_MUST, LIVE_NOTE_MUST_AS=L.LiveBot.LIVE_NOTE_MUST_AS), ctl.told[-1][0]), "said whatever LIVE_NOTIFY says"
    kept = ctl.ledger.kept(p.WATCH_KEY)
    assert kept["hit"] == ctl.watch.hit and kept["hit"]["told"] is True and kept["hit"]["lag"] == 2500 and kept["since"] == {WHO: t0}, kept
    assert ctl.stops_mark() != mark and ctl.watch.mark() == (True, t0 + 5 * S)
    assert ctl.watch_stops("BTC-5M", START) and not ctl.watch_stops("BTC-5M", START + 300 * S) and not ctl.watch_stops("ETH-5M", START) and not ctl.watch_stops("BTC-15M", START)
    assert ctl.watch_held() == "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到手动恢复（恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume）"
    line = ctl.watch.line()
    assert line.endswith("\n⛔ BTC 5 分钟现在停着：0xabababababababababababababababababababab 23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份（23:20:05 看到，已停 0.0 秒）；"
                         "开场前 10 分钟以内的场次不挂，更远的留着、进到 10 分钟以内再撤；之后没有再看到它在 BTC 5 分钟吃单。"
                         "恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume\n"), line
    assert "它成交后中位约 2.5 秒、最慢约 2.5 秒被看到（最近 1 笔）" in line and line in ctl.status() and line.strip() in ctl.check(), line
    assert ctl.watch.state() == {"on": True, "minutes": 10, "addresses": 1, "stopped": {
        "at": t0 + 5 * S, "address": WHO, "words": "23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份", "since": "之后没有再看到它在 BTC 5 分钟吃单",
        "range": "开场前 10 分钟以内的场次", "held": "开场前 10 分钟以内的场次不挂，更远的留着、进到 10 分钟以内再撤"}}, ctl.watch.state()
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
    assert ctl.watch.state()["stopped"]["held"] == ctl.watch.held_words() == ctl.watch.range_words() + "不挂，更远的留着、进到 10 分钟以内再撤" and not ctl.watch.every_round()
    await finish(ctl)


async def every_round_by_default() -> None:
    """The minutes as they come — 1440, every round (the owner's choice of 01-01, both shown: 全部撤掉): a stop takes all that rests of the
    card off the book, the soonest round first and a batch a turn, the round a day ahead with the rest; none is quoted while it holds, a
    new listing neither; a level one side of which has filled whole keeps its other side all the same. The words say 全部 where they would
    say 1440 minutes. Whatever rests of the card counts as near. The resume has every round placed again."""
    ctl, api, clock, feed = await book(**ON)
    t0 = clock.ms
    assert ctl.settings.watch_minutes == 1440 == m.PREOPEN_WATCH_MIN and ctl.watch.every_round() and ctl.watch.near_ms() == 86_400_000
    await step(ctl)
    assert ctl.watch.line() == (f"BTC 5 分钟指定地址出现就停：开着，盯 1 个地址：{WHO}（⚠️ Predict 上查不到它的任何成交，核对有没有抄错）；每个每秒查一次它吃的单；"
                                "出现后停到手动恢复，BTC 5 分钟的单全部撤掉\n"), ctl.watch.line()
    assert {k: v for k, v in ctl.watch.state().items() if k != "trouble"} == {"on": True, "minutes": 1440, "addresses": 1}
    whole = pairs(ctl, 1)[0]
    whole["orders"]["up"]["filled"] = float(p.pair_quote(whole)[1])  # a side filled whole: what rests of it is that fill's other side
    start_of = {o["id"]: START + k * 300 * S for k in range(4) for x in pairs(ctl, k) for o in x["orders"].values()}
    ctl.card_stop_batch = lambda: 4
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S, shares=150)
    await step(ctl)
    assert len(api.batches) == 1 and api.batches[0][0] == t0 + 5 * S and len(api.batches[0][1]) == 8 and set(ids(ctl, 0)) < set(api.batches[0][1]), api.batches
    assert [resting(ctl, k) for k in range(4)] == [0, 2, 3, 3], "the soonest first: the next round's whole, and the first of the one after (its filled level left)"
    stop = ("⛔ 盯的地址出现了：0xabababababababababababababababababababab\n23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份，成交后约 2.5 秒看到。\n"
            "BTC 5 分钟预挂已停，停到你手动恢复：全部场次现在撤掉、不再挂，临近开场的先撤（已经看到有一边全部成交的档，另一边留着）。别的卡不受影响。\n"
            "恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume。")
    assert ctl.told[-1] == (f"preopen:watch:stop:{t0 + 5 * S}", stop), ctl.told[-1]
    day = t0 + 5 * S + 1440 * 60 * S
    assert all(ctl.watch_stops("BTC-5M", at) for at in (START, START + 900 * S, day)), "every round of the card, to the one a day ahead (none is quoted farther: the_settings)"
    assert not ctl.watch_stops("ETH-5M", START) and not ctl.watch_stops("BTC-15M", START), "no other card's"
    for _ in range(2):
        ctl.check_watch(clock.ms)
        await aside(ctl)
    took = [x for _, batch in api.batches for x in batch]
    assert [len(batch) for _, batch in api.batches] == [8, 8, 6], "a batch a turn"
    assert [start_of[x] for x in took] == sorted(start_of[x] for x in took) and set(took[-6:]) == set(ids(ctl, 3)), "the soonest round first, the farthest last"
    assert sorted(took, key=int) == sorted((x for x in start_of if x not in {o["id"] for o in whole["orders"].values()}), key=int), "all of them but the filled level's"
    assert [resting(ctl, k) for k in range(4)] == [0, 1, 0, 0] and whole["phase"] == "active", "nothing of the card rests but the other side of what has filled whole"
    ctl.check_watch(clock.ms)
    assert not ctl.asides, "nothing left: nothing begun"
    line = ctl.watch.line()
    assert line.endswith("\n⛔ BTC 5 分钟现在停着：0xabababababababababababababababababababab 23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份（23:20:05 看到，已停 0.0 秒）；"
                         "全部场次不挂；之后没有再看到它在 BTC 5 分钟吃单。恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume\n"), line
    assert "1440 分钟" not in line and "1440 分钟" not in stop, "every round, said as that"
    assert ctl.watch.state() == {"on": True, "minutes": 1440, "addresses": 1, "stopped": {
        "at": t0 + 5 * S, "address": WHO, "words": "23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 150 份", "since": "之后没有再看到它在 BTC 5 分钟吃单",
        "range": "全部场次", "held": "全部场次不挂"}}, ctl.watch.state()
    # nothing of the card is placed while it holds: not a round withdrawn, not one listed meanwhile
    api.markets["310"] = TP.market(at=START + 4 * 300 * S, mid=310, minutes=5)
    sent = len(api.sent)
    assert await place(ctl) == 0 and len(api.sent) == sent and resting(ctl, 4) == 0, "a new listing is not quoted"
    assert ctl.line_holds({"key": "BTC-5M", "start_ms": day}) == ctl.watch.stop_words() == ctl.line_holds({"key": "BTC-5M", "start_ms": START + 4 * 300 * S})
    # the minutes set to ten meanwhile (the control page: at once): the rounds farther off are quoted again, and rest
    env_of(ctl, PREOPEN_BTC5_WATCH_MINUTES="10")
    assert not ctl.watch.every_round() and ctl.watch.held_words() == "开场前 10 分钟以内的场次不挂，更远的留着、进到 10 分钟以内再撤"
    assert ctl.watch_stops("BTC-5M", START) and not ctl.watch_stops("BTC-5M", START + 300 * S)
    env_of(ctl, PREOPEN_BTC5_WATCH_MINUTES="1440")
    assert ctl.watch.every_round() and ctl.watch_stops("BTC-5M", START + 300 * S)
    # the resume: said as it is — every order placed anew —, and every round comes back once its last read is in
    clock.ms = t0 + 65 * S
    cutoff = int(ctl.settings.timing("BTC-5M").entry_cutoff)
    said = ctl.watch_resume()
    assert said == ("▶️ BTC 5 分钟“指定地址出现就停”已恢复（23:20:05 停的，停了 1 分；之后没有再看到它在 BTC 5 分钟吃单）。"
                    f"BTC 5 分钟按设置重新挂：撤掉的场次里，离开场还有 {cutoff} 秒以上的全部重新挂上（重新排队；最近的场次先挂，单多的时候全部挂完要几分钟到十几分钟，"
                    f"正赶上新场次发布的那一阵还要等它过去），等到不足 {cutoff} 秒的那一场不挂了。盯的地址从现在起再吃单，会再停"), said
    assert ctl.watch.hit is None and not ctl.watch_stops("BTC-5M", START)
    await read_back(ctl, clock)
    assert await place(ctl) == 22 + 6 and [resting(ctl, k) for k in range(5)] == [3] * 5, "every round back on the book, the one listed meanwhile with them"
    await finish(ctl)
    # a whole day of rounds, quoted a day ahead as the owner has it (one level each): the last of them starts a day on to the second — and
    # goes with the rest, a batch a turn, the sooner rounds first; the one listed five minutes later is not quoted. With ten minutes set the
    # same take withdraws the next round alone
    for env, left in ((ON, 0), (TEN, 286)):
        ctl, api, clock, feed = await book(rounds=287, PREOPEN_AHEAD_MINUTES="1440", PREOPEN_LEVELS="", **env)
        t0 = clock.ms
        assert START + 286 * 300 * S - t0 == 1440 * 60 * S and [resting(ctl, k) for k in (0, 1, 285, 286)] == [1] * 4 and len(ctl.ledger.rows) == 287
        start_of = {o["id"]: x["start_ms"] for x in ctl.ledger.rows.values() for o in x["orders"].values()}
        await step(ctl)
        clock.ms = t0 + 5 * S
        feed.add(WHO, slug(0), t0 + 2 * S)
        await step(ctl)
        turns = [len(api.batches)]
        for _ in range(12):
            ctl.check_watch(clock.ms)
            await aside(ctl)
            if len(api.batches) > turns[-1]:
                turns.append(len(api.batches))
        assert sum(x["phase"] == "active" for x in ctl.ledger.rows.values()) == left, (env, turns)
        took = [[start_of[x] for _, batch in api.batches[a:b] for x in batch] for a, b in zip([0, *turns], turns)]
        if env is ON:
            assert len(turns) > 1 and sorted(x for turn in took for x in turn) == sorted(start_of.values()), "every order of the day, in more turns than one"
            assert all(max(a) <= min(b) for a, b in zip(took, took[1:])) and START in took[0] and START + 286 * 300 * S in took[-1], "the sooner rounds in the earlier turns"
            api.markets["900"] = TP.market(at=START + 287 * 300 * S, mid=900, minutes=5)
            clock.ms = t0 + 300 * S
            assert ctl.watch_stops("BTC-5M", START + 287 * 300 * S) and await place(ctl) == 0 and resting(ctl, 287) == 0, "the round listed meanwhile: within the day now, and not quoted"
        else:
            assert took == [[START, START]] and resting(ctl, 0) == 0 and resting(ctl, 1) == 1, "ten minutes: the next round, and no other"
        await finish(ctl)
    # whatever rests of the card is near: orders twenty minutes off and a take in a round this account has nothing in — stopped, all of it
    # goes (with ten minutes set that take stops nothing: not_with_nothing_near)
    ctl, api, clock, feed = await book(before_s=1200, **ON)
    t0 = clock.ms
    await step(ctl)
    assert ctl.watch_armed(t0, ())
    clock.ms = t0 + 4 * S
    feed.add(WHO, slug(-3), t0 + 2 * S)  # a round that starts in five minutes
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.spared == [0, 0] and [resting(ctl, k) for k in range(4)] == [0, 0, 0, 0], ctl.watch.hit
    assert sorted((x for _, batch in api.batches for x in batch), key=int) == sorted((x for k in range(4) for x in ids(ctl, k)), key=int)
    await finish(ctl)
    # ...and with nothing of the card on the book or on its way there (the weekend's pause, a stop), a take stops nothing: counted, and said
    ctl, api, clock, feed = await book(rounds=0, **ON)
    t0 = clock.ms
    await step(ctl)
    assert not ctl.watch_armed(t0, ()) and not ctl.watch_armed(t0, {START})
    clock.ms = t0 + 4 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    feed.add(WHO, slug(1), t0 + 3 * S)
    await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.spared == [2, t0 + 3 * S] and notes(ctl, "stop") == []
    assert ctl.watch.line().endswith("；出现后停到手动恢复，BTC 5 分钟的单全部撤掉；BTC 5 分钟没有你的单挂着的时候（周末不挂、暂停、止损停着）它吃单 2 笔，"
                                     "没有因此停（最近一笔 23:20:03）\n"), ctl.watch.line()
    await finish(ctl)


async def which_orders_go() -> None:
    """Not a level one side of which has filled whole (its other side is that fill's), nor one at its cancel time or being placed (the
    loop's, the placement's own); a stopped card's batch a turn, the soonest round first; another card's rounds not at all."""
    quarter = TP.market(at=START, mid=400, minutes=15)
    ctl, api, clock, feed = await book(extra=(quarter,), PREOPEN_MARKETS="btc5,btc", **TEN)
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
    # ...nor one the address itself has just filled so: its own matches name the orders it took and the shares of each, seconds before
    # this account's reads show the fill (the demonstration of 01-01: the other side of the very fill that stopped the card went with the rest)
    ctl, api, clock, feed = await book(rounds=2, **TEN)
    await step(ctl)
    whole, part, twice = pairs(ctl, 0)
    size = lambda x: float(p.pair_quote(x)[1])
    assert not any(float(o["filled"] or 0) for x in (whole, part, twice) for o in x["orders"].values()), "nothing of it read by the account yet"
    clock.ms += 4 * S
    feed.add(WHO, slug(0), clock.ms - 2 * S, took=((whole["orders"]["up"]["hash"], size(whole)), (part["orders"]["up"]["hash"], size(part) - 1.0),
                                                 (twice["orders"]["down"]["hash"], 4.0)))
    feed.add(WHO, slug(0), clock.ms - 2 * S, took=((twice["orders"]["down"]["hash"], size(twice) - 4.0),))  # ...the rest of that one in a match of its own
    await step(ctl)
    assert ctl.watch.hit and ctl.watch.hit["matches"] == 2 and ctl.watch.took_whole(whole) and ctl.watch.took_whole(twice) and not ctl.watch.took_whole(part)
    gone = sorted((o["id"] for o in part["orders"].values()), key=int)
    assert [sorted(b, key=int) for _, b in api.batches] == [gone], "the levels it filled whole — in one match, or in two — keep their other side; the one it took a share short of goes"
    assert whole["phase"] == twice["phase"] == "active" and part["phase"] != "active" and resting(ctl, 1) == 3, "the next round is not within ten minutes: it rests"
    assert ctl.line_holds(whole, resting=True) == ctl.line_holds(twice, resting=True) == "" and ctl.line_holds(whole) == ctl.watch.stop_words() == ctl.line_holds(part, resting=True)
    ctl.check_watch(clock.ms)
    assert not ctl.asides and len(api.batches) == 1, "nothing more of it at the turns after"
    # ...the account's own read of that fill, when it comes, changes nothing of it (the same fill is not counted beside itself)
    whole["orders"]["up"]["filled"] = size(whole)
    assert p.whole_side_filled(whole) and ctl.watch.took_whole(whole)
    ctl.check_watch(clock.ms)
    assert not ctl.asides and len(api.batches) == 1
    await finish(ctl)
    # ...a match whose entries do not add up to what it filled is not read that way (were an entry its order's size, a level part filled would
    # be kept resting): every level goes. Nor is one match counted twice for being listed twice (the new protocol's list beside the old)
    ctl, api, clock, feed = await book(**TEN)
    await step(ctl)
    first, second, third = pairs(ctl, 0)
    clock.ms += 4 * S
    feed.add(WHO, slug(0), clock.ms - 2 * S, shares=4.0, took=((first["orders"]["up"]["hash"], size(first)),))          # its size named, 4 shares filled
    row = feed.add(WHO, slug(0), clock.ms - 2 * S, took=((second["orders"]["up"]["hash"], size(second) / 2),))           # half of it...
    ctl.watch.take(WHO, [{**p.watch_event(row, WHO), "key": "v2|" + p.watch_event(row, WHO)["key"]}], steady=False)      # ...listed once more
    await step(ctl)
    assert ctl.watch.hit and not any(ctl.watch.took_whole(x) for x in (first, second, third)) and resting(ctl, 0) == 0
    assert sorted(x for _, b in api.batches for x in b) == sorted(ids(ctl, 0)), api.batches
    await finish(ctl)
    # ...and an order known by the hash Predict gives it (api_hash) where that is not the signed one
    ctl, api, clock, feed = await book(**TEN)
    await step(ctl)
    named = pairs(ctl, 0)[0]
    named["orders"]["down"]["api_hash"] = "0x" + "9c" * 32
    clock.ms += 4 * S
    feed.add(WHO, slug(0), clock.ms - 2 * S, took=(("0x" + "9c" * 32, size(named)),))
    await step(ctl)
    assert ctl.watch.took_whole(named) and named["phase"] == "active" and resting(ctl, 0) == 1
    await finish(ctl)
    # the whole mode withdrawing (a pause, a loss line): its own pass takes every pair — no second request beside it
    ctl, api, clock, feed = await book(**TEN)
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
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_MINUTES": "30"})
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
    ctl, api, clock, feed = await book(**TEN)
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


async def its_refusals_are_its_own() -> None:
    """A 429 answered to the watch's own client is the watch's alone. Noted against the key's pace, as any other client's is, one would cut
    the mode's orders' pace by a fifth until a restart (fast_watch; the offline demonstration of 01-01: 1,360 a minute to 1,088 after three)
    and, where the order reads have a pace of their own, take that from them for an hour (core.preopen_orders_pace). Nor does it begin a
    cooldown for any client of the mode's."""
    ctl, api, clock, feed = await book(**TEN)
    own = ctl.watch_api
    assert own.counts_refusals is False and L.PredictApi.counts_refusals is True and own is not ctl.api
    # ...and the new protocol's list on one more: a 429 of that list cools its own client alone (the independent review, 01-01: on the one
    # client it cooled Predict's own list with it — asked ten times in three minutes, not a hundred and eighty)
    other = ctl.watch_api2
    assert other.counts_refusals is False and other is not own and other is not ctl.api and other.api_key == own.api_key
    fake, ctl.api = ctl.api, ctl.api_made
    try:
        assert ctl.watch_client() is own and ctl.watch_client("v1") is own and ctl.watch_client("v2") is other
    finally:
        ctl.api = fake
    assert ctl.watch_client("v2") is fake and ctl.watch_pace() == 0.0, "the tests' client stands for both; no pace known of it"
    key = own.api_key
    sent, real = [], m._http_get

    def refused(url, payload=None, timeout=15, headers=None):
        sent.append(url)
        raise m.RemoteError("HTTP 429: Too Many Requests")

    m._http_get = refused
    try:
        path = "/orders/matches?signerAddress=" + WHO
        pacers = [m.predict_pacer_for(key, "GET", path), m.predict_pacer(key, True), m.predict_pacer(key)]
        for n in range(3):
            own.blocked_until = 0.0
            own.__dict__.pop("orders_until", None)
            try:
                await own.call("GET", path)
                raise AssertionError("no 429")
            except m.RemoteError as error:
                assert str(error).startswith("HTTP 429"), error
        assert len(sent) == 3 and len(own.limited) == 3 and not any(x.limits for x in pacers), "answered three times; nothing noted against the key"
        assert own.cooling("GET", path) > 15, "its own cooldown: it asks nothing meanwhile"
        sibling = p.safe_api(own.base, key, None)  # (a client of the mode's on the same key, as its snapshot's or its placements')
        assert sibling.cooling("GET", "/orders") <= 0 and sibling.cooling("POST", "/orders") <= 0 and sibling.cooling("POST", "/orders/remove") <= 0, \
            "no read, order or cancel of the mode's is held by it"
        assert sibling.counts_refusals is True, "the mode's other clients (safe_api) count theirs"
        # ...where any other client's refusal is noted, as it always was
        try:
            await sibling.call("GET", path)
            raise AssertionError("no 429")
        except m.RemoteError:
            pass
        assert len(pacers[0].limits) == 1, "a client that counts its refusals: noted"
    finally:
        m._http_get = real
        for x in pacers:
            x.limits.clear()
    await finish(ctl)


def the_event() -> None:
    """A row of Predict's as the watch goes by it; one that does not read, or that the address did not take, is none."""
    row = {"market": {"id": 301, "categorySlug": slug(0)}, "executedAt": "2026-11-09T15:20:02.000Z", "transactionHash": "0xABC", "amountFilled": wei(7),
           "taker": {"signer": WHO.upper().replace("0X", "0x"), "hash": "0xDEF", "amount": wei(150)}, "makers": [{"signer": ALSO}]}
    assert p.watch_event(row, WHO) == {"key": f"0xabc|0xdef|{wei(150)}", "executed": START - 598 * S, "window": slug(0), "market": "301", "tx": "0xabc", "shares": 150.0,
                                       "makers": ()}, "a maker entry that names no order: none of them gone by"
    # the maker orders it took from, each the shares of this match — gone by where they add up to what the match filled, and there alone
    two = [{"signer": OWN, "hash": "0xAA", "amount": wei(3)}, {"signer": ALSO, "hash": "0xbb", "amount": wei(4)}]
    assert p.watch_event({**row, "makers": two}, WHO)["makers"] == (("0xaa", 3.0), ("0xbb", 4.0)), "3 + 4 shares of the 7 filled"
    for makers, filled in ((two, wei(8)), (two, wei(6.999)), (two, "0"), (two[:1], wei(7)), ([*two, {"signer": ALSO}], wei(7)), ([*two, "x"], wei(7)), ("x", wei(7)), (None, wei(7)),
                           ([{**two[0], "amount": wei(30)}, two[1]], wei(7)), ([{**two[0], "amount": None}, two[1]], wei(7))):
        assert p.watch_event({**row, "makers": makers, "amountFilled": filled}, WHO)["makers"] == (), (makers, filled)
    assert p.watch_event({**row, "makers": two, "amountFilled": None, "taker": {**row["taker"], "amount": wei(7)}}, WHO)["makers"] == (("0xaa", 3.0), ("0xbb", 4.0)), \
        "no amountFilled: by the taker's own amount"
    assert p.watch_event({**row, "makers": [{"signer": OWN, "hash": "0xAA", "amount": wei(4.9)}, {"signer": OWN, "hash": "0xcc", "amount": wei(0.1)}], "amountFilled": wei(5)},
                         WHO)["makers"] == (("0xaa", 4.9), ("0xcc", 0.1)), "amounts that are no round binary numbers add up all the same"
    assert p.watch_event({**row, "taker": {**row["taker"], "amount": None}}, WHO)["shares"] == 7.0, "the order's own amount, else what filled"
    for bad in (None, "x", [], {}, {**row, "taker": None}, {**row, "taker": "x"}, {**row, "executedAt": "soon"}, {**row, "executedAt": None},
                {**row, "taker": {**row["taker"], "signer": ALSO}}, {**row, "taker": {**row["taker"], "signer": None}}):
        assert p.watch_event(bad, WHO) is None, bad
    assert p.watch_event(row, ALSO) is None, "the one that made it took nothing"
    assert p.watch_event({**row, "market": None}, WHO)["window"] == "" and p.watch_event({**row, "market": "x"}, WHO)["market"] == ""
    # the new protocol's: its market by id alone
    new = {"marketId": 77, "executedAt": "2026-11-09T15:20:02.000Z", "transactionHash": "0xABC", "taker": {"signer": WHO, "hash": "0xDEF", "amount": wei(3)}}
    assert p.watch_event(new, WHO, {"77": slug(1)}) == {"key": f"v2|0xabc|0xdef|{wei(3)}", "executed": START - 598 * S, "window": slug(1), "market": "77", "tx": "0xabc", "shares": 3.0,
                                                        "makers": ()}
    assert p.watch_event({**new, "amountFilled": wei(3), "makers": [{"signer": OWN, "hash": "0xAA", "amount": wei(3), "side": "BID", "positionId": "256"}]}, WHO, {"77": slug(1)})["makers"] \
        == (("0xaa", 3.0),), "the new protocol's entries likewise"
    assert p.watch_event(new, WHO, {})["window"] is None, "not known yet: looked up"
    assert p.short_address(WHO) == "0xabab…abab" and p.short_address("0x12") == "0x12"


async def not_with_nothing_near() -> None:
    """A take with no order of the card's near it — none resting or on its way in the rounds that start within the minutes set (ten at the
    least), nor in the round it took in — stops nothing: counted, and said on /preopen. (The weekend's pause, the mode paused or at a loss
    line: a stop only the owner lifts would outlast those for no reason.)"""
    ctl, api, clock, feed = await book(rounds=0, **TEN)
    t0 = clock.ms
    await step(ctl)
    assert not ctl.watch_armed(t0, ()) and not ctl.watch_armed(t0, {START})
    clock.ms = t0 + 4 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    feed.add(WHO, slug(1), t0 + 3 * S)
    await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.spared == [2, t0 + 3 * S] and notes(ctl, "stop") == [] and ctl.ledger.kept(p.WATCH_KEY)["hit"] is None
    assert ctl.watch.line().endswith("；出现后停到手动恢复，撤开场前 10 分钟以内的场次；临近的场次里没有你的单的时候（周末不挂、暂停、止损停着）它吃单 2 笔，"
                                     "没有因此停（最近一笔 23:20:03）\n"), ctl.watch.line()
    assert "stopped" not in ctl.watch.state() and not ctl.watch_stops("BTC-5M", START)
    # an order of the card's on its way to the book is as one resting: the next round's, or the one it took in
    ctl.queued.add(f"{slug(0)}#2")
    assert ctl.watch_armed(clock.ms, ())
    ctl.queued.clear()
    ctl.placing.add(f"{slug(1)}@1")
    assert not ctl.watch_armed(clock.ms, ()) and ctl.watch_armed(clock.ms, {START + 300 * S}), "a quarter of an hour off: its own round alone"
    ctl.placing.clear()
    await finish(ctl)
    # orders resting, none of them near: twenty minutes before the first round
    ctl, api, clock, feed = await book(before_s=1200, **TEN)
    t0 = clock.ms
    await step(ctl)
    assert not ctl.watch_armed(t0, ())
    env_of(ctl, PREOPEN_BTC5_WATCH_MINUTES="1440")
    assert ctl.watch_armed(t0, ()), "everything withdrawn at a stop: whatever rests within the day"
    env_of(ctl, PREOPEN_BTC5_WATCH_MINUTES="10")
    clock.ms = t0 + 4 * S
    feed.add(WHO, slug(-3), t0 + 2 * S)  # a round that starts in five minutes, nothing of this account's in it
    await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.spared == [1, t0 + 2 * S] and not api.batches
    # ...and a round it takes in that has this account's orders: stopped, and all that starts no later than it goes
    clock.ms = t0 + 8 * S
    feed.add(WHO, slug(2), t0 + 6 * S)
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.hit["far"] == START + 600 * S and [resting(ctl, k) for k in range(4)] == [0, 0, 0, 3], ctl.watch.hit
    assert ctl.watch_stops("BTC-5M", START + 600 * S) and not ctl.watch_stops("BTC-5M", START + 900 * S)
    assert ("BTC 5 分钟预挂已停，停到你手动恢复：开场前 10 分钟以内的场次、和到它吃单的那一场（23:40 开场）为止的场次现在撤掉、不再挂"
            in notes(ctl, "stop")[0]), notes(ctl, "stop")
    assert "；开场前 10 分钟以内的场次、和到它吃单的那一场（23:40 开场）为止的场次不挂，更远的留着、进到 10 分钟以内再撤；" in ctl.watch.line()
    assert await place(ctl) == 0 and resting(ctl, 2) == 0, "none of those is quoted again"
    await finish(ctl)
    # a level at its cancel time is the loop's already: nothing to stop for
    ctl, api, clock, feed = await book(rounds=1, **TEN)
    clock.ms = START - 3 * S - 1
    assert ctl.watch_armed(clock.ms, ())
    clock.ms = START - 3 * S
    assert not ctl.watch_armed(clock.ms, ()) and not ctl.watch_armed(clock.ms, {START})
    await finish(ctl)
    # withdrawn, and about to be quoted again (a pause just over, a stop just lifted): as on its way — a take then stops the card
    ctl, api, clock, feed = await book(rounds=1, **TEN)
    t0 = clock.ms
    await step(ctl)
    ctl.manual_pause = True
    await ctl.cancel_many(ctl.due(t0), "管理员暂停开盘前模式", free=True, patient=False)
    assert resting(ctl, 0) == 0 and ctl.withdrawing() and not ctl.watch_armed(t0, ()), "paused: nothing comes back"
    clock.ms = t0 + 3 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.spared[0] == 1
    ctl.manual_pause = False
    assert ctl.watch_armed(clock.ms, ()), "its last read still to come: quoted again after it"
    await read_back(ctl, clock)
    assert ctl.watch_armed(clock.ms, ()), "...and read: quoted again at the next pass"
    ctl.card_stop_until["BTC-5M"] = START + 1
    assert not ctl.watch_armed(clock.ms, ()), "not a round its card's own loss line holds"
    ctl.card_stop_until.clear()
    feed.add(WHO, slug(0), clock.ms - S)
    clock.ms += S
    await step(ctl)
    assert ctl.watch.hit is not None and await place(ctl) == 0, "stopped before the round came back"
    await finish(ctl)
    ctl, api, clock, feed = await book(rounds=1, **TEN)
    await ctl.cancel_many(ctl.due(clock.ms) or pairs(ctl, 0), "x", free=True, patient=False)
    await read_back(ctl, clock)
    cutoff = int(ctl.settings.timing("BTC-5M").entry_cutoff)
    clock.ms = START - cutoff * S
    assert ctl.watch_armed(clock.ms, ())
    clock.ms += 1
    assert not ctl.watch_armed(clock.ms, ()), "past the entry cut-off: not quoted again"
    await finish(ctl)


async def the_resume() -> None:
    """Lifted by the owner: the rounds withdrawn are quoted again (those still before the entry cut-off), what the address took up to then
    stops nothing, what it takes from then on stops the card again. The switch turned off lifts a stop too."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    cutoff = int(ctl.settings.timing("BTC-5M").entry_cutoff)
    again = f"BTC 5 分钟按设置重新挂：撤掉的场次里，离开场还有 {cutoff} 秒以上的重新挂上（重新排队；一般几秒到一分钟，正赶上新场次发布的那一阵要等它过去，最多两三分钟），等到不足 {cutoff} 秒的那一场不挂了"
    await step(ctl)
    assert ctl.watch_resume() == "" == ctl.watch_held(), "nothing to lift"
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    await step(ctl)
    assert [resting(ctl, k) for k in range(4)] == [0, 3, 3, 3] and await place(ctl) == 0
    clock.ms = t0 + 65 * S
    feed.add(WHO, slug(1), t0 + 60 * S, listed=t0 + 68 * S)  # taken before the resume, listed after it
    said = ctl.watch_resume()
    assert said == ("▶️ BTC 5 分钟“指定地址出现就停”已恢复（23:20:05 停的，停了 1 分；之后没有再看到它在 BTC 5 分钟吃单）。"
                    f"{again}。盯的地址从现在起再吃单，会再停"), said
    assert ctl.watch.hit is None and ctl.ledger.kept(p.WATCH_KEY) == {"hit": None, "since": {WHO: t0 + 65 * S}, "lags": [2500]}
    assert not ctl.watch_stops("BTC-5M", START) and ctl.watch_resume() == "" and ctl.watch.mark() == (True, 0) and ctl.watch_held() == ""
    assert await place(ctl) == 0, "a level withdrawn waits for its last read, a minute after it left the book..."
    await read_back(ctl, clock)
    assert clock.ms == t0 + 65 * S and await place(ctl) == 6 and [resting(ctl, k) for k in range(4)] == [3, 3, 3, 3], "...and is quoted again"
    clock.ms = t0 + 70 * S
    await step(ctl)
    assert ctl.watch.hit is None and len(notes(ctl, "stop")) == 1, "what it took before the resume is nothing, however late it is listed"
    clock.ms = t0 + 80 * S
    feed.add(WHO, slug(1), t0 + 78 * S)
    await step(ctl)
    assert ctl.watch.hit["at"] == t0 + 80 * S and len(notes(ctl, "stop")) == 2 and ctl.told[-1][0] == f"preopen:watch:stop:{t0 + 80 * S}", "a stop of its own: told again"
    assert [resting(ctl, k) for k in range(4)] == [0, 0, 3, 3] and list(ctl.watch.lags) == [2500, 1500]
    # what it took while stopped is said with the resume
    clock.ms = t0 + 85 * S
    feed.add(WHO, slug(0), t0 + 83 * S)
    await step(ctl)
    assert ctl.watch_resume().startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（23:21:20 停的，停了 5.0 秒；之后又看到它在 BTC 5 分钟吃单 1 笔，最近一笔 23:21:23）。")
    # ...and a take before the rounds are back on the book (their last read still to come) stops the card again: none of them comes back
    clock.ms = t0 + 90 * S
    feed.add(WHO, slug(1), t0 + 88 * S)
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.hit["at"] == t0 + 90 * S and ctl.watch.spared == [0, 0]
    await read_back(ctl, clock)
    assert await place(ctl) == 0 and [resting(ctl, k) for k in range(4)] == [0, 0, 3, 3]
    # the switch off: nobody is watched, a stop in force is lifted with it, and that is said
    env_of(ctl, PREOPEN_BTC5_WATCH="off")
    clock.ms = at = t0 + 145 * S
    await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.since == {} and ctl.watch.line() == "" and ctl.watch.state() == {}
    assert ctl.told[-1] == (f"preopen:watch:off:{at}", f"▶️ BTC 5 分钟“指定地址出现就停”关掉了：23:21:30 起的停也一起解除，{again}。"), ctl.told[-1]
    assert ctl.ledger.kept(p.WATCH_KEY)["hit"] is None and ctl.ledger.kept(p.WATCH_KEY)["since"] == {}
    told, asked = len(ctl.told), len(feed.asked)
    await step(ctl)
    assert len(ctl.told) == told and len(feed.asked) == asked, "off: nothing more said or asked"
    assert await place(ctl) == 12 and [resting(ctl, k) for k in range(4)] == [3, 3, 3, 3]
    # on again: watched from then — what it took while off is nothing
    feed.add(WHO, slug(2), at + 2 * S)
    clock.ms = at + 5 * S
    env_of(ctl, PREOPEN_BTC5_WATCH="on")
    await step(ctl)
    assert ctl.watch.since == {WHO: at + 5 * S} and ctl.watch.hit is None
    clock.ms = at + 6 * S
    await step(ctl)
    assert ctl.watch.hit is None
    await finish(ctl)
    # in the very second of the resume: a take not seen by then stops the card again — Predict dates a match by its second, one taken
    # just after the resume is not told apart from one just before it, and a stop too many is the side to err on (the independent
    # review, 01-01: the one taken in that second after it was passed by; nor was it asked for — the bound leaves the second out)
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    clock.ms = t1 = t0 + 20 * S + 300  # (the middle of a second)
    tripped(ctl, clock.ms, 2)
    feed.add(WHO, slug(2), t1 - 300 - S, listed=t1 + 2 * S)  # the second before: gone by with the resume, however late it is listed
    feed.add(WHO, slug(2), t1 - 300, listed=t1 + 3 * S)      # ...and the resume's own second, not seen by then
    assert ctl.watch_resume() and ctl.watch.floor == {WHO: t1} == ctl.watch.since
    clock.ms = t1 + 2 * S
    await step(ctl)
    assert ctl.watch.hit is None and feed.queries()[-1]["executedAfter"] == str(bound(t1)) == str(t1 - 300 - 1)
    clock.ms = t1 + 3 * S
    await step(ctl)
    assert ctl.watch.hit is not None and (ctl.watch.hit["executed"], ctl.watch.hit["matches"]) == (t1 - 300, 1), ctl.watch.hit
    # ...one of that second seen before the resume is gone by with it, and its second with it: from the next one on
    clock.ms = t2 = t1 + 10 * S
    feed.add(WHO, slug(3), t2 - 300)
    await step(ctl)
    assert ctl.watch.hit["again"] == 1 and ctl.watch.hit["last"] == t2 - 300
    assert ctl.watch_resume() and ctl.watch.floor == {WHO: t2 - 300 + S}, "what is kept of it is its second: the one after"
    assert ctl.watch_resume() == ""
    await finish(ctl)


def restarted(db: str, now: int, api, feed, **env):
    """The next controller on the same file (a restart, a setting saved), the clock at ``now`` as it is made; the same Predict."""
    kept, TP.NOW = TP.NOW, now
    try:
        ctl, _, clock = TP.controller(**{**BASE, "STATE_DB": db, **env})
    finally:
        TP.NOW = kept
    ctl.told = []
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    ctl.api = ctl.cancel_api = api
    api.ctl, feed.clock = ctl, clock
    ctl.account_at = clock.ms
    return ctl, clock


async def across_a_restart() -> None:
    """The stop, the moment each address is watched from and how late its matches were seen are kept with the ledger: the next controller
    goes on where this one was — nothing told twice, nothing counted twice."""
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        clock.ms = t0 + 5 * S
        feed.add(WHO, slug(0), t0 + 2 * S)
        await step(ctl)
        hit = dict(ctl.watch.hit)
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, clock2 = restarted(db, t0 + 40 * S, api, feed, **TEN)
        assert again.watch.hit == hit and again.watch.since == {WHO: t0} and list(again.watch.lags) == [2500], (again.watch.since, list(again.watch.lags))
        # (the second after the last one counted: one of that very second is dated the same, and gone by as counted)
        assert again.watch.floor == {WHO: t0 + 3 * S} and again.watch_stops("BTC-5M", START) and again.watch.mark() == (True, t0 + 5 * S)
        again.adopt()
        sent = len(api.sent)
        assert await place(again) == 0 and len(api.sent) == sent and [resting(again, k) for k in range(4)] == [0, 3, 3, 3], "not quoted again after the start"
        await step(again)
        assert again.watch.hit["again"] == 0 and again.told == [] and feed.queries()[-1]["executedAfter"] == str(bound(t0 + 3 * S))
        feed.add(WHO, slug(1), t0 + 41 * S)
        clock2.ms = t0 + 44 * S
        await step(again)
        assert again.watch.hit["again"] == 1 and list(again.watch.lags) == [2500, 2500] and again.told == []
        assert again.watch_resume().startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（23:20:05 停的，停了 39.0 秒；之后又看到它在 BTC 5 分钟吃单 1 笔，最近一笔 23:20:41）。")
        await finish(again)
    # not stopped: what an address took while the process was down stops the card at the start — up to five minutes back
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        feed.add(WHO, slug(1), t0 + 20 * S, shares=40)
        feed.add(WHO, slug(0), t0 + 30 * S, shares=60)
        again, clock2 = restarted(db, t0 + 60 * S, api, feed, **TEN)
        assert again.watch.hit is None and again.watch.floor == {WHO: t0}
        again.adopt()
        await step(again)
        hit = again.watch.hit
        assert (hit["window"], hit["matches"], hit["shares"], hit["far"], hit["lag"]) == (slug(1), 2, 100.0, START + 300 * S, 39500), hit
        assert [resting(again, k) for k in range(4)] == [0, 0, 3, 3] and not again.watch.lags, "how late: not measured across a start"
        assert "成交后约 39.5 秒看到" in notes(again, "stop")[0]
        await finish(again)
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        feed.add(WHO, slug(0), t0 + 30 * S)
        again, clock2 = restarted(db, t0 + 400 * S, api, feed, **TEN)
        assert again.watch.floor == {WHO: t0 + 100 * S} == {WHO: clock2.ms - p.WATCH_RESTART_BACK_MS}
        again.adopt()
        await step(again)
        assert again.watch.hit is None and feed.queries()[-1]["executedAfter"] == str(bound(t0 + 100 * S)), "longer ago than that: not looked at"
        await finish(again)
    # a take passed by (nothing of the card's near) is passed by for good: its address's time moves past it, kept at once. The next
    # controller — a setting saved makes one — reads the last five minutes again, and the orders may be back by then (the independent
    # review, 01-01: it stopped the card for a take three minutes old that had been passed by, and said so)
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(before_s=1200, db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        clock.ms = t0 + 4 * S
        feed.add(WHO, slug(-3), t0 + 2 * S)  # a round that starts in five minutes, nothing of this account's in it
        await step(ctl)
        assert ctl.watch.hit is None and ctl.watch.spared == [1, t0 + 2 * S]
        assert ctl.watch.since == {WHO: t0 + 3 * S} == ctl.watch.floor and ctl.ledger.kept(p.WATCH_KEY)["since"] == {WHO: t0 + 3 * S}, "kept at once"
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, clock2 = restarted(db, t0 + 60 * S, api, feed, **{**TEN, "PREOPEN_BTC5_WATCH_MINUTES": "1440"})
        again.adopt()
        assert again.watch_armed(clock2.ms, ()) and again.watch.floor == {WHO: t0 + 3 * S}, "the orders within the day: a take now would stop the card"
        await step(again)
        assert again.watch.hit is None and again.told == [] and all(resting(again, k) == 3 for k in range(4)), "not for the one passed by"
        feed.add(WHO, slug(-3), t0 + 61 * S)
        clock2.ms = t0 + 63 * S
        await step(again)
        assert again.watch.hit is not None and again.watch.hit["executed"] == t0 + 61 * S, "...what it takes from then on does"
        await finish(again)
    # while stopped, a round it takes in farther off than any before goes too — kept at once: a controller made anew before the next
    # write (half a minute) quoted it again (the independent review, 01-01)
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(before_s=1200, db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        clock.ms = t0 + 5 * S
        feed.add(WHO, slug(0), t0 + 2 * S)
        await step(ctl)
        assert ctl.ledger.kept(p.WATCH_KEY)["hit"]["far"] == START and [resting(ctl, k) for k in range(4)] == [0, 3, 3, 3]
        clock.ms = t0 + 8 * S
        feed.add(WHO, slug(2), t0 + 6 * S)
        await step(ctl)
        kept = ctl.ledger.kept(p.WATCH_KEY)["hit"]
        assert (kept["far"], kept["again"], kept["last"]) == (START + 600 * S, 1, t0 + 6 * S), kept
        ctl.check_watch(clock.ms)  # (the cancellation loop's next turn)
        await aside(ctl)
        assert [resting(ctl, k) for k in range(4)] == [0, 0, 0, 3]
        clock.ms = t0 + 9 * S
        feed.add(WHO, slug(1), t0 + 7 * S)  # (one no farther: counted, and written with the next save — nothing hangs on it)
        await step(ctl)
        assert ctl.watch.hit["again"] == 2 and ctl.ledger.kept(p.WATCH_KEY)["hit"]["again"] == 1 and ctl.watch.dirty
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, clock2 = restarted(db, t0 + 10 * S, api, feed, **TEN)
        assert again.watch_stops("BTC-5M", START + 600 * S) and not again.watch_stops("BTC-5M", START + 900 * S)
        again.adopt()
        await read_back(again, clock2)
        assert await place(again) == 0 and [resting(again, k) for k in range(4)] == [0, 0, 0, 3], "none of them quoted again"
        await finish(again)
    # a stop kept from a run whose switch was turned off while no controller ran (the variable changed, a redeploy): it holds nothing —
    # no round kept back, no order withdrawn for it — and the watch's first turn lifts it and says so (the independent review, 01-01:
    # orders went with the stop's reason before that notice)
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock, feed = await book(db=db, **TEN)
        t0 = clock.ms
        await step(ctl)
        tripped(ctl, t0, 3)
        ctl.watch.save()
        assert ctl.watch_stops("BTC-5M", START) and ctl.watch.holding()
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, clock2 = restarted(db, t0 + 10 * S, api, feed, **{**TEN, "PREOPEN_BTC5_WATCH": "off"})
        assert again.watch.hit is not None and not again.watch.holding() and not again.watch_stops("BTC-5M", START)
        assert again.watch.stop_words() == "" == again.watch_held() and again.watch.line() == "" and again.watch.state() == {}
        again.adopt()
        batches = len(api.batches)
        again.check_watch(clock2.ms)
        await aside(again)
        assert len(api.batches) == batches and all(resting(again, k) == 3 for k in range(4)), "nothing withdrawn for it"
        asked = len(feed.asked)
        await step(again)
        assert again.watch.hit is None and len(feed.asked) == asked and again.ledger.kept(p.WATCH_KEY)["hit"] is None
        assert [key.rsplit(":", 1)[0] for key, _ in again.told] == ["preopen:watch:off"] and "关掉了" in again.told[0][1], again.told
        await finish(again)
    # a value kept that does not read is as none
    ctl, api, clock, feed = await book(rounds=0)
    for bad in (["nonsense"], "x", 7, {"hit": {"at": 0}, "since": {"0xAB": "x"}, "lags": ["y"]}, {"hit": "x", "since": [1], "lags": 3}):
        ctl.ledger.put(p.WATCH_KEY, bad)
        w = p.Watch(ctl)
        assert w.hit is None and w.since == {} and not w.lags, bad
    ctl.ledger.put(p.WATCH_KEY, {"hit": None, "since": {WHO.upper(): clock.ms + 999_999}, "lags": [1200]})
    w = p.Watch(ctl)
    assert w.since == {WHO.upper().lower(): clock.ms} and list(w.lags) == [1200], "a time ahead of the clock: from now"
    await finish(ctl)


async def in_the_dark() -> None:
    """The polls not answered: everything rests and is placed as ever, nothing is stopped; said on /preopen after ten seconds, told once
    after a minute, and once more when they are answered again — what the address took meanwhile is seen then."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    feed.add(WHO, "another-market", t0 - 60 * S)  # (Predict knows the address)
    await step(ctl)
    assert ctl.watch.trouble() == "" and not ctl.watch.errors and ctl.watch.fault == ""
    feed.down = m.RemoteError("HTTP 503: upstream")
    feed.add(WHO, slug(0), t0 + S)  # ...what it takes while nothing is answered
    waits = []
    for k in range(1, 7):
        clock.ms = t0 + k * S
        await step(ctl)
        waits.append(ctl.watch.wait[one(WHO)])
    assert waits == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0] and 29.0 < ctl.watch.next_at[one(WHO)] - time.monotonic() <= 30.0, waits
    assert ctl.watch.errors == {one(WHO): "HTTP 503: upstream"} and ctl.watch.hit is None and not api.batches and ctl.told == []
    api.markets["310"] = TP.market(at=START + 4 * 300 * S, mid=310, minutes=5)
    assert await place(ctl) == 6 and all(resting(ctl, k) == 3 for k in range(5)), "placed as ever"
    assert ctl.watch.trouble() == "" and "⚠️" not in ctl.watch.line(), "a few seconds: nothing to say"
    ctl.watch.answered[one(WHO)] -= 11
    assert re.fullmatch(r"已经 1\d\.\d 秒查不到 Predict 的成交记录（HTTP 503: upstream），这段时间照常挂", ctl.watch.trouble()), ctl.watch.trouble()
    assert "；⚠️ 已经 1" in ctl.watch.line() and ctl.watch.state()["trouble"] == ctl.watch.trouble()
    await step(ctl)
    assert ctl.told == [], "not a minute yet"
    ctl.watch.answered[one(WHO)] -= 50
    await step(ctl)
    assert [key for key, _ in ctl.told] == [f"preopen:watch:dark:{WHO[-6:]}"] and re.fullmatch(
        r"⚠️ BTC 5 分钟“指定地址出现就停”开着，但已经 1 分 \d+ 秒查不到 Predict 的成交记录（HTTP 503: upstream）。"
        r"查不到的时候照常挂单，这段时间里地址出现了也不会停；查得到以后自动接着盯。", ctl.told[0][1]), ctl.told
    await step(ctl)
    assert len(ctl.told) == 1, "told once"
    feed.down = None
    clock.ms = t0 + 9 * S
    await step(ctl)
    # (said before the stop the same answer brings: "接着盯" after the stop's notice read as the stop lifted. Its key by the moment: a notice
    # of one key is given once in ten minutes — LiveBot.live_notify — and the second "back" of an evening was not given)
    assert ctl.told[1] == (f"preopen:watch:back:{clock.ms}", "✅ Predict 的成交记录又查得到了，BTC 5 分钟“指定地址出现就停”接着盯。"), ctl.told[1:]
    assert ctl.told[2][0] == f"preopen:watch:stop:{clock.ms}" and not ctl.watch.errors and not ctl.watch.wait and not ctl.watch.dark_told
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + S and resting(ctl, 0) == 0, "read back to the last answered poll: what it took meanwhile"
    assert feed.queries()[-1]["executedAfter"] == str(bound(t0)), "...from where that one began (less the overlap, and never before it was watched)"
    await finish(ctl)
    # nobody to tell: asked of the chats again a minute later, not at every turn
    ctl, api, clock, feed = await book(**TEN)
    await step(ctl)
    tries: list = []
    ctl.owner.live_notify = lambda text, key="", **kw: bool(tries.append(key))
    feed.down = m.RemoteError("HTTP 500: x")
    await step(ctl)
    ctl.watch.answered[one(WHO)] -= 61
    await step(ctl)
    await step(ctl)
    assert tries == [f"preopen:watch:dark:{WHO[-6:]}"] and not ctl.watch.dark_told
    ctl.watch.fail_tried -= p.WATCH_FAIL_TELL_S
    await step(ctl)
    assert tries == [f"preopen:watch:dark:{WHO[-6:]}"] * 2
    # an answer that is no list, and one that does not come
    feed.down = None
    feed.answers.append({"success": True, "data": None})
    await step(ctl)
    assert ctl.watch.errors == {one(WHO): "Predict 的 /orders/matches 没有返回列表"}, ctl.watch.errors
    kept, p.WATCH_POLL_S, feed.slow = p.WATCH_POLL_S, 0.05, 5.0
    try:
        await step(ctl)
    finally:
        p.WATCH_POLL_S, feed.slow = kept, 0.0
    assert ctl.watch.errors == {one(WHO): "超时没有应答"} and not ctl.watch.asking
    await finish(ctl)
    # one address's list not answered while another's is: said by name — the one answered does not stand for it (the independent review,
    # 01-01: with two addresses set, the first's polls failing for a quarter of an hour were no trouble on /preopen and no notice)
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO}"})
    t0 = clock.ms
    feed.add(WHO, "another-market", t0 - 60 * S)  # (Predict knows them both: ALSO made it)
    await step(ctl)
    feed.down_for[WHO] = m.RemoteError("HTTP 500: Internal Server Error")
    feed.add(WHO, slug(0), t0 + S)
    for k in (1, 2, 3):
        clock.ms = t0 + k * S
        await step(ctl)
    assert ctl.watch.errors == {one(WHO): "HTTP 500: Internal Server Error"} and ctl.watch.hit is None and one(ALSO) in ctl.watch.answered
    who = p.short_address(WHO)
    assert ctl.watch.trouble() == "" and "⚠️" not in ctl.watch.line()
    ctl.watch.answered[one(WHO)] -= 11
    assert re.fullmatch(rf"已经 1\d\.\d 秒查不到 {who} 的成交记录（HTTP 500: Internal Server Error），这段时间照常挂", ctl.watch.trouble()), ctl.watch.trouble()
    assert ctl.watch.state()["trouble"] == ctl.watch.trouble() and "；⚠️ 已经 1" in ctl.watch.line()
    ctl.watch.answered[one(WHO)] -= 50
    await step(ctl)
    assert [key for key, _ in ctl.told] == [f"preopen:watch:dark:{WHO[-6:]}"] and re.fullmatch(
        rf"⚠️ BTC 5 分钟“指定地址出现就停”开着，但已经 1 分 \d+ 秒查不到 {who} 的成交记录（HTTP 500: Internal Server Error）。"
        r"查不到的时候照常挂单，这部分里的吃单这段时间看不到、也不会因此停；查得到以后自动接着盯。", ctl.told[0][1]), ctl.told
    # ...then the other's too: every list there is — said so, and told of the one not told of yet
    feed.down_for[ALSO] = m.RemoteError("HTTP 502: Bad Gateway")
    await step(ctl)
    ctl.watch.answered[one(ALSO)] -= 61
    ctl.watch.fail_tried -= p.WATCH_FAIL_TELL_S
    await step(ctl)
    assert [key for key, _ in ctl.told][1:] == [f"preopen:watch:dark:{ALSO[-6:]}"] and "查不到 " + p.short_address(ALSO) + " 的成交记录（HTTP 502: Bad Gateway）" in ctl.told[1][1]
    assert re.fullmatch(r"已经 .+查不到 Predict 的成交记录（HTTP 500: Internal Server Error；HTTP 502: Bad Gateway），这段时间照常挂", ctl.watch.trouble()), ctl.watch.trouble()
    # one of them answered again is no "back" while the other is not; both: one word for both — and what it took meanwhile is seen
    del feed.down_for[ALSO]
    clock.ms = t0 + 4 * S
    await step(ctl)
    assert not notes(ctl, "back") and ctl.watch.dark_told == {one(WHO), one(ALSO)} and ctl.watch.hit is None
    del feed.down_for[WHO]
    clock.ms = t0 + 5 * S
    await step(ctl)
    assert notes(ctl, "back") == ["✅ Predict 的成交记录又查得到了，BTC 5 分钟“指定地址出现就停”接着盯。"] and not ctl.watch.dark_told
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + S and ctl.watch.trouble() == ""
    await finish(ctl)
    # every list not answered, the addresses asked for a fraction of a second apart as they are: one notice, of every list — not of the
    # one that came to its minute first, as if the others were answered (the offline demonstration, 01-01: three addresses, all of them
    # refused; the notice, and the word that it was over, named the first alone)
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO},{THIRD}"})
    t0 = clock.ms
    for a in (WHO, ALSO, THIRD):
        feed.add(a, "another-market", t0 - 60 * S)
    await step(ctl)
    for a in (WHO, ALSO, THIRD):
        feed.down_for[a] = m.RemoteError("HTTP 429: Too Many Requests")
    clock.ms = t0 + S
    await step(ctl)
    assert set(ctl.watch.errors) == {one(WHO), one(ALSO), one(THIRD)} and not ctl.told
    for a, gone in ((WHO, 60.2), (ALSO, 59.9), (THIRD, 59.6)):
        ctl.watch.answered[one(a)] -= gone
    ctl.watch.tell_dark(time.monotonic())
    assert [key for key, _ in ctl.told] == ["preopen:watch:dark:" + "+".join(sorted(a[-6:] for a in (WHO, ALSO, THIRD)))], ctl.told
    assert re.fullmatch(r"⚠️ BTC 5 分钟“指定地址出现就停”开着，但已经 1 分(?: \d+ 秒)?查不到 Predict 的成交记录（HTTP 429: Too Many Requests）。"
                        r"查不到的时候照常挂单，这段时间里地址出现了也不会停；查得到以后自动接着盯。", ctl.told[0][1]), ctl.told
    assert ctl.watch.dark_told == {one(WHO), one(ALSO), one(THIRD)}
    for a in (WHO, ALSO, THIRD):
        del feed.down_for[a]
    for feed_ in list(ctl.watch.next_at):
        ctl.watch.next_at[feed_] = 0.0
    clock.ms = t0 + 2 * S
    await step(ctl)
    assert notes(ctl, "back") == ["✅ Predict 的成交记录又查得到了，BTC 5 分钟“指定地址出现就停”接着盯。"] and not ctl.watch.dark_told, ctl.told
    await finish(ctl)
    # ...one not answered for far less than the others is not named with them: it is answered, for all that is known, till its own minute
    ctl, api, clock, feed = await book(**{**TEN, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO}"})
    t0 = clock.ms
    for a in (WHO, ALSO):
        feed.add(a, "another-market", t0 - 60 * S)
    await step(ctl)
    for a in (WHO, ALSO):
        feed.down_for[a] = m.RemoteError("HTTP 500: Internal Server Error")
    clock.ms = t0 + S
    await step(ctl)
    ctl.watch.answered[one(WHO)] -= 60.2
    ctl.watch.answered[one(ALSO)] -= p.WATCH_FAIL_TELL_S - p.WATCH_FAIL_NEAR_S - 2
    ctl.watch.tell_dark(time.monotonic())
    assert [key for key, _ in ctl.told] == [f"preopen:watch:dark:{WHO[-6:]}"] and "查不到 " + p.short_address(WHO) + " 的成交记录" in ctl.told[0][1], ctl.told
    assert "这部分里的吃单这段时间看不到" in ctl.told[0][1] and ctl.watch.dark_told == {one(WHO)}
    # (and none is told of before one of them has its whole minute)
    ctl.told.clear(); ctl.watch.dark_told.clear(); ctl.watch.fail_tried = -1e9
    ctl.watch.answered[one(WHO)] += 1.0
    ctl.watch.tell_dark(time.monotonic())
    assert not ctl.told and not ctl.watch.dark_told
    await finish(ctl)
    # a fault in taking an answer in is a poll failed: nothing of it is marked as seen, the next poll reads it again, and it is said (the
    # independent review, 01-01: the matches were marked first — a fault after that left them seen and never judged, and no word of it)
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    feed.add(WHO, "another-market", t0 - 60 * S)
    await step(ctl)
    real, faults = ctl.watch_armed, []

    def broken(now, starts):
        faults.append(now)
        raise RuntimeError("boom")
    ctl.watch_armed = broken
    clock.ms = t0 + 3 * S
    take = feed.add(WHO, slug(0), t0 + S)
    await step(ctl)
    key = f"{take['transactionHash']}|{take['taker']['hash']}|{take['taker']['amount']}"
    assert faults and ctl.watch.hit is None and key not in ctl.watch.seen and not ctl.watch.lags, "nothing of it taken as seen"
    assert ctl.watch.errors == {one(WHO): "处理它的成交时出错（boom），下一轮重读"} and ctl.watch.wait[one(WHO)] == 2.0, ctl.watch.errors
    assert ctl.watch.polled[one(WHO)] == t0, "...and the next poll reads from where the last answered one began"
    ctl.watch_armed = real
    clock.ms = t0 + 4 * S
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.watch.hit["executed"] == t0 + S and key in ctl.watch.seen and not ctl.watch.errors
    await finish(ctl)
    # ...and a fault in beginning the stop's withdrawal undoes no stop: kept, told, and the cancellation loop's next turn withdraws
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    real = ctl.check_watch
    ctl.check_watch = lambda now: (_ for _ in ()).throw(RuntimeError("boom"))
    clock.ms = t0 + 3 * S
    feed.add(WHO, slug(0), t0 + S)
    await step(ctl)
    assert ctl.watch.hit is not None and ctl.ledger.kept(p.WATCH_KEY)["hit"]["at"] == clock.ms and len(notes(ctl, "stop")) == 1 and not ctl.watch.errors
    assert resting(ctl, 0) == 3 and not api.batches
    ctl.check_watch = real
    ctl.check_watch(clock.ms)
    await aside(ctl)
    assert resting(ctl, 0) == 0 and len(api.batches) == 1
    await finish(ctl)


async def cooling_and_refused() -> None:
    """Nothing is asked into the key's cooldown, and at once when it is over; a 429 of a poll itself is asked again after twenty seconds,
    then forty, up to ten minutes; this client's own cooldown is waited out and is no new failure."""
    ctl, api, clock, feed = await book(**TEN)
    feed.add(WHO, "another-market", clock.ms - 60 * S)
    await step(ctl)
    asked = len(feed.asked)
    api.blocked_until = time.monotonic() + 5.0
    assert 4.0 < ctl.watch_cooling() <= 5.0
    await step(ctl)
    assert len(feed.asked) == asked and ctl.watch.errors == {one(WHO): "这把 Key 在限流冷却中，冷却完接着查"} and not ctl.watch.next_at and not ctl.watch.wait
    api.blocked_until = 0.0
    await step(ctl, due=False)
    assert len(feed.asked) == asked + 1 and not ctl.watch.errors, "at once"
    seen = []
    api.cooling = lambda method, path: seen.append((method, path)) or 3.0  # (the real client's: by the request — a read of the orders' kind)
    assert ctl.watch_cooling() == 3.0 and seen == [("GET", "/orders/matches")]
    del api.cooling
    feed.down = m.RemoteError("HTTP 429: Too Many Requests")
    waits = []
    for _ in range(7):
        await step(ctl)
        waits.append(ctl.watch.wait[one(WHO)])
    assert waits == [20.0, 40.0, 80.0, 160.0, 320.0, 600.0, 600.0] and 599.0 < ctl.watch.next_at[one(WHO)] - time.monotonic() <= 600.0, waits
    feed.down = m.RemoteError("HTTP 429: Too Many Requests", 900)
    await step(ctl)
    assert 899.0 < ctl.watch.next_at[one(WHO)] - time.monotonic() <= 900.0, "Predict's own word for how long: no sooner"
    feed.down = None
    await step(ctl)
    assert not ctl.watch.wait and not ctl.watch.errors
    feed.down = m.RemoteError("Predict 接口限流冷却中（7 秒后重试）", 8)
    await step(ctl)
    assert not ctl.watch.wait and 7.0 < ctl.watch.next_at[one(WHO)] - time.monotonic() <= 8.0, "waited out; no pause of its own on top"
    assert not api.batches and ctl.watch.hit is None and all(resting(ctl, k) == 3 for k in range(4))
    await finish(ctl)


async def told_till_a_chat_takes_it() -> None:
    """The stop's notice with no chat to take it: said again every half minute till one does. The withdrawal waits for nobody."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    await step(ctl)
    tries: list = []
    ctl.owner.live_notify = lambda text, key="", **kw: bool(tries.append(key))
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 2 * S)
    await step(ctl)
    assert tries == [f"preopen:watch:stop:{t0 + 5 * S}"] and ctl.watch.hit["told"] is False and ctl.ledger.kept(p.WATCH_KEY)["hit"]["told"] is False
    assert resting(ctl, 0) == 0
    await step(ctl)
    assert len(tries) == 1, "not at every turn"
    ctl.watch.tell_tried -= p.WATCH_TELL_AGAIN_S
    await step(ctl)
    assert tries == [tries[0]] * 2 and ctl.watch.hit["told"] is False
    ctl.owner.live_notify = lambda text, key="", **kw: tries.append(key) or True
    ctl.watch.tell_tried -= p.WATCH_TELL_AGAIN_S
    await step(ctl)
    assert len(tries) == 3 and ctl.watch.hit["told"] is True
    ctl.watch.tell_tried -= p.WATCH_TELL_AGAIN_S
    await step(ctl)
    assert len(tries) == 3, "taken: no more"
    # ...and kept at once (the independent review, 01-01: written up to half a minute later — a controller made anew meanwhile said it again)
    assert ctl.ledger.kept(p.WATCH_KEY)["hit"]["told"] is True
    await finish(ctl)


async def new_protocol() -> None:
    """While the mode reads Predict's new protocol: its matches too — a list of their own an address, asked, answered and found unanswered
    by itself; a market there is named by its id alone."""
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    who = p.short_address(WHO)
    feed.add(WHO, "another-market", t0 - 60 * S)  # (Predict knows the address)
    await step(ctl)
    assert {q["path"] for q in feed.queries()} == {"/orders/matches"} and list(ctl.watch.began) == [one(WHO)], "not asked while the mode reads nothing of it"
    ctl.settings = dataclasses.replace(ctl.settings, predict_protocol=True)
    assert ctl.v2_reads()
    clock.ms = t0 + S
    await step(ctl)
    assert [q["path"] for q in feed.queries()][-2:] == ["/orders/matches", "/v2/orders/matches"] and list(ctl.watch.began) == [one(WHO), new(WHO)]
    assert feed.queries()[-1] == {"path": "/v2/orders/matches", "signerAddress": WHO, "isSignerMaker": "false", "executedAfter": str(bound(t0)), "first": "100"}
    assert "；每个每秒查一次它吃的单（老协议、新协议两份成交记录都查）" in ctl.watch.line(), ctl.watch.line()
    # a market that is none of this mode's: its details read once — another card's round
    feed.markets["77"] = {"id": 77, "categorySlug": slug(0, "eth-updown-5m")}
    feed.add_new(WHO, "77", t0 + 2 * S)
    for k in (4, 5):
        clock.ms = t0 + k * S
        await step(ctl)
    assert ctl.watch.hit is None and ctl.watch.windows["77"] == slug(0, "eth-updown-5m") and sum(a == "/markets/77" for a in feed.asked) == 1
    assert not ctl.watch.owing[new(WHO)] and not ctl.watch.errors
    # ...one whose details could not be read: kept, and asked for again at every poll — whatever the span read back has moved on to (the
    # independent review, 01-01: the look-up's failure was no failure of the poll; fifteen seconds on the match was out of the span, and
    # no word of it anywhere)
    feed.markets["88"] = m.RemoteError("HTTP 500: x")
    take = feed.add_new(WHO, "88", t0 + 5 * S)
    clock.ms = t0 + 7 * S
    await step(ctl)
    key = f"v2|{take['transactionHash']}|{take['taker']['hash']}|{take['taker']['amount']}"
    assert ctl.watch.hit is None and "88" not in ctl.watch.windows and list(ctl.watch.owing[new(WHO)]) == [key] and ctl.watch.lookup_error == "HTTP 500: x"
    assert ctl.watch.trouble() == "" and not ctl.watch.errors, "a few seconds: nothing to say — and no failure of the list's own"
    for k in (60, 61):
        clock.ms = t0 + k * S
        await step(ctl)
    assert feed.queries()[-1]["executedAfter"] == str(bound(t0 + 60 * S - p.WATCH_OVERLAP_MS)), "the list no longer gives it"
    assert list(ctl.watch.owing[new(WHO)]) == [key] and ctl.watch.hit is None and sum(a == "/markets/88" for a in feed.asked) == 3
    ctl.watch.owing[new(WHO)][key][1] -= 11
    assert ctl.watch.trouble() == "新协议有 1 笔成交还查不到是哪个市场的（HTTP 500: x），查到以前不算" and "；⚠️ 新协议有 1 笔" in ctl.watch.line()
    feed.markets["88"] = {"id": 88, "categorySlug": slug(2)}
    clock.ms = t0 + 62 * S
    await step(ctl)
    hit = ctl.watch.hit
    assert hit is not None and (hit["window"], hit["executed"], hit["far"]) == (slug(2), t0 + 5 * S, START + 600 * S), hit
    assert [resting(ctl, k) for k in range(4)] == [0, 0, 0, 3] and not ctl.watch.owing[new(WHO)] and ctl.watch.lookup_error == ""
    assert ctl.watch_resume()
    await read_back(ctl, clock)
    assert await place(ctl) == 18
    # ...and one that never can: given up after two minutes — said for ten, and not taken up again by the poll that reads it once more
    feed.markets["99"] = m.RemoteError("HTTP 404: Not Found")
    feed.add_new(WHO, "99", clock.ms + S)
    clock.ms += 3 * S
    await step(ctl)
    (lost, held), = ctl.watch.owing[new(WHO)].items()
    held[1] -= p.WATCH_OWING_S
    clock.ms += S
    await step(ctl)
    assert not ctl.watch.owing[new(WHO)] and ctl.watch.lost[new(WHO)][0] == 1 and lost in ctl.watch.seen and ctl.watch.hit is None
    assert ctl.watch.trouble() == "新协议有 1 笔成交一直查不到是哪个市场的，没有算进去", ctl.watch.trouble()
    clock.ms += S
    await step(ctl)
    assert not ctl.watch.owing[new(WHO)] and ctl.watch.lost[new(WHO)][0] == 1, "once"
    ctl.watch.lost[new(WHO)] = (1, ctl.watch.lost[new(WHO)][1] - p.WATCH_LOST_SAID_S - 1)
    assert ctl.watch.trouble() == ""
    # the new protocol's list not answered: a trouble of its own — its own pause, said by name on /preopen after ten seconds, told after a
    # minute; Predict's own list is asked a second later as ever (the review, 01-01: two minutes of HTTP 500 there were no notice and no
    # line, and what the address took on it in them was passed by when it answered again)
    feed.down_new = m.RemoteError("HTTP 500: Internal Server Error")
    clock.ms += S
    await step(ctl)
    assert ctl.watch.errors == {new(WHO): "HTTP 500: Internal Server Error"} and ctl.watch.wait == {new(WHO): 2.0}
    assert 1.0 < ctl.watch.next_at[new(WHO)] - time.monotonic() <= 2.0 and ctl.watch.next_at[one(WHO)] - time.monotonic() <= 1.0
    dark_from = clock.ms
    feed.add_new(WHO, "301", clock.ms + S)  # ...what it takes there meanwhile — a round of the card's this mode has a record of
    ctl.watch.windows_at = -1e9
    ctl.watch.next_at[one(WHO)] = 0.0
    clock.ms += 3 * S
    asked = len(feed.queries())
    await step(ctl, due=False)
    assert [q["path"] for q in feed.queries()[asked:]] == ["/orders/matches"] and one(WHO) not in ctl.watch.errors, "the other list: as ever"
    assert ctl.watch.trouble() == "" and ctl.watch.hit is None
    ctl.watch.answered[new(WHO)] -= 11
    assert re.fullmatch(rf"已经 1\d\.\d 秒查不到 {who} 的新协议成交记录（HTTP 500: Internal Server Error），这段时间照常挂", ctl.watch.trouble()), ctl.watch.trouble()
    ctl.watch.answered[new(WHO)] -= 50
    clock.ms += 120 * S
    await step(ctl)
    assert [key for key, _ in ctl.told if ":dark:" in key] == [f"preopen:watch:dark:{WHO[-6:]}n"] and re.fullmatch(
        rf"⚠️ BTC 5 分钟“指定地址出现就停”开着，但已经 1 分 \d+ 秒查不到 {who} 的新协议成交记录（HTTP 500: Internal Server Error）。"
        r"查不到的时候照常挂单，这部分里的吃单这段时间看不到、也不会因此停；查得到以后自动接着盯。", notes(ctl, "dark")[0]), notes(ctl, "dark")
    assert ctl.watch.hit is None
    # ...answered again: said, and read back to where its last answered poll began — what it took there meanwhile stops the card
    feed.down_new = None
    clock.ms += S
    asked = len(feed.asked)
    await step(ctl)
    assert notes(ctl, "back") == [f"✅ {who} 的新协议成交记录又查得到了，BTC 5 分钟“指定地址出现就停”接着盯。"], notes(ctl, "back")
    assert feed.queries()[-1]["path"] == "/v2/orders/matches" and int(feed.queries()[-1]["executedAfter"]) < dark_from
    assert ctl.watch.hit is not None and ctl.watch.hit["window"] == slug(1) and not any(a.startswith("/markets/") for a in feed.asked[asked:]), "known without a look-up"
    await finish(ctl)
    # whether Predict knows the address at all is asked of both lists: one that has taken on the new protocol alone is no address typed wrong
    ctl, api, clock, feed = await book(**TEN)
    ctl.settings = dataclasses.replace(ctl.settings, predict_protocol=True)
    feed.markets["77"] = {"id": 77, "categorySlug": slug(0, "eth-updown-5m")}
    feed.add_new(WHO, "77", clock.ms - 90 * S)
    await step(ctl)
    assert ctl.watch.known == {WHO: clock.ms - 90 * S} and not notes(ctl, "unknown") and "查不到" not in ctl.watch.line()
    assert [a for a in feed.asked if a.endswith("&first=1")] == [f"/orders/matches?signerAddress={WHO}&first=1", f"/v2/orders/matches?signerAddress={WHO}&first=1"]
    await finish(ctl)
    # ...and that list not answering is no "no match at all": left unsaid, and asked again ten seconds on
    ctl, api, clock, feed = await book(**TEN)
    ctl.settings = dataclasses.replace(ctl.settings, predict_protocol=True)
    feed.down_new = m.RemoteError("HTTP 500: Internal Server Error")
    await step(ctl)
    assert WHO not in ctl.watch.known and not notes(ctl, "unknown") and "（还没查到结果）" in ctl.watch.line()
    assert one(WHO) not in ctl.watch.errors, "no failure of Predict's own list"
    feed.down_new = None
    clock.ms += S
    asked = len(feed.asked)
    await step(ctl)
    assert not [a for a in feed.asked[asked:] if a.endswith("&first=1")], "not at every poll"
    ctl.watch.known_at[WHO] -= p.WATCH_KNOWN_RETRY_S
    clock.ms += S
    await step(ctl)
    assert ctl.watch.known == {WHO: None} and len(notes(ctl, "unknown")) == 1
    await finish(ctl)


async def the_loop() -> None:
    """The watch's own job of the mode: a turn every tenth of a second, an address once a second; a fault of a turn is said and ends nothing;
    its polls end with it."""
    assert "self.watch_loop()" in inspect.getsource(p.Controller.run) and '"preopen-watch"' in inspect.getsource(p.Controller.run)
    assert "self.watch_client()" in inspect.getsource(p.Controller.cancellation_turns), "its polls are in /preopen's requests a second"
    ctl, api, clock, feed = await book(**TEN)
    t0 = clock.ms
    task = asyncio.create_task(ctl.watch_loop())

    async def until(test, seconds: float = 10.0) -> None:
        end = time.monotonic() + seconds
        while not test():
            assert time.monotonic() < end and not task.done(), "waited"
            await asyncio.sleep(0.01)
    await until(lambda: len(feed.queries()) >= 1 and not ctl.watch.asking)
    began = time.monotonic()
    await until(lambda: len(feed.queries()) >= 3)
    assert 1.5 < time.monotonic() - began < 4.0, "once a second"
    real, calls = ctl.watch.turn, []

    def broken() -> None:
        calls.append(1)
        raise RuntimeError("boom")
    ctl.watch.turn = broken
    await until(lambda: len(calls) >= 2)
    assert ctl.watch.fault == "boom" and not task.done() and "盯的这一步自己出错了（boom），下一步接着来" in ctl.watch.trouble()
    ctl.watch.turn = real
    clock.ms = t0 + 5 * S
    feed.add(WHO, slug(0), t0 + 3 * S)
    await until(lambda: ctl.watch.hit is not None and resting(ctl, 0) == 0)
    assert len(api.batches) == 1 and ctl.watch.fault == "" and not ctl.watch.errors
    # the end of the mode: the loop ends, a poll still out with it
    feed.slow = 30.0
    await until(lambda: bool(ctl.watch.asking))
    out = list(ctl.watch.asking.values())
    ctl.watch.lags.append(4321)
    ctl.watch.dirty = True
    ctl.stop.set()
    await asyncio.wait_for(task, 5)
    assert all(t.cancelled() for t in out)
    # ...and what it had not written yet is, for the controller that follows (the independent review, 01-01: up to half a minute of it
    # was lost with a setting saved — what the address took since the stop, a notice taken)
    assert 4321 in ctl.ledger.kept(p.WATCH_KEY)["lags"] and not ctl.watch.dirty
    feed.slow = 0.0
    await aside(ctl)
    await finish(ctl)


async def applied() -> None:
    """What a save has the bot do about the mode, done (LiveBot.apply_config)."""
    while tasks := [t for t in asyncio.all_tasks() if t.get_name() == "preopen-apply"]:
        await asyncio.gather(*tasks)


def tripped(ctl, now: int, rounds_off: int = 3) -> dict:
    """The card stopped as a poll would stop it: the address seen to take 150 shares in the round ``rounds_off`` five minutes on."""
    rolling = ctl.watch.card()
    start = now - now % rolling.window_ms + rounds_off * rolling.window_ms
    ctl.watch.trip(WHO, [({"key": f"k{now}", "executed": now - 2000, "window": rolling.slug_of(start), "market": "1", "tx": "0x1", "shares": 150.0}, start)], now)
    return ctl.watch.hit


async def the_bot() -> None:
    """The bot: the page's block, 恢复 BTC 5 分钟 (the page's action, /preopen resume), what /live resume says, a save that restarts nothing."""
    assert "watch_resume" in m.WebServer.CONTROL_LOGGED and m.WebServer.CONTROL_TOLD["watch_resume"] == "恢复 BTC 5 分钟（盯的地址）"
    assert 'watch_resume:"恢复 BTC 5 分钟"' in m.CONTROL_PAGE and "preopen:watch:" in L.LiveBot.LIVE_NOTE_MUST_AS
    r = TR["make_bot"](PREOPEN_15M="on", PREOPEN_DB=":memory:", PREOPEN_MARKETS="btc,btc5", **TEN)
    await r.live_prepare()
    ctl = r.preopen = p.Controller(r)
    now = r.market.now_ms()

    def page() -> dict:
        r.__dict__.pop("preopen_page_held", None)  # (the page's copy, past its PREOPEN_PAGE_SECONDS)
        return r.preopen_page()
    assert page()["watch"] == {"on": True, "minutes": 10, "addresses": 1}
    assert await r.control_action({"action": "watch_resume"}) == {"ok": True, "message": "BTC 5 分钟现在没有因为盯的地址停着，不用恢复。"}
    held = r.preopen_page()
    hit = tripped(ctl, now)
    block = r.preopen_page()  # (not the copy of a moment ago: a stop tripped or lifted makes it anew — stops_mark)
    assert block is not held and block["watch"]["stopped"] == ctl.watch.state()["stopped"] and block["watch"]["stopped"]["address"] == WHO
    assert block["watch"]["stopped"]["at"] == now == hit["at"] and block["watch"]["stopped"]["range"].startswith("开场前 10 分钟以内的场次、和到它吃单的那一场（")
    json.dumps(r.control_payload()["preopen"]["watch"])
    # /live resume lifts the pause and the stops of real trading — not this one: said
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert reply == (f"▶️ 真实交易已恢复：满足条件的建议会重新下单；开盘前预挂的 BTC 5 分钟仍停着：盯的地址 0xabab…abab {p.hms(now)} 出现，BTC 5 分钟停到手动恢复"
                     "（恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume）。"), reply
    assert ctl.watch.hit is not None
    ctl.alive = False  # (a mode that is not running holds nothing back: not named)
    assert await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1)) == "▶️ 真实交易已恢复：满足条件的建议会重新下单。"
    ctl.alive = True
    # the page's button
    got = await r.control_action({"action": "watch_resume"})
    assert got["ok"] and got["message"].startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（") and got["message"].endswith("盯的地址从现在起再吃单，会再停"), got
    assert ctl.watch.hit is None and "stopped" not in r.preopen_page()["watch"], "...and the page's copy is made anew at once"
    # /preopen resume: the reply's first line; /preopen: its line
    tripped(ctl, now)
    reply = await r.cmd_preopen(m.Request("/preopen", ["resume"], 1, 0, 1))
    assert reply.startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（") and ctl.watch.hit is None, reply[:200]
    assert "\nBTC 5 分钟指定地址出现就停：开着，盯 1 个地址：" in reply, reply
    reply = await r.cmd_preopen(m.Request("/preopen", ["resume"], 1, 0, 1))
    assert "已恢复（" not in reply, "nothing of it to lift: not a word"
    # the safe mode (a variable that does not read): nothing is lifted from the page either — as /preopen resume (the independent review,
    # 01-01: the page's button asked nothing, and lifted it)
    tripped(ctl, now)
    config, r.config = r.config, dataclasses.replace(r.config, safe="POLL_SECONDS：x")
    try:
        got = await r.control_action({"action": "watch_resume"})
        assert got == {"ok": False, "message": "❌ 现在是安全模式，BTC 5 分钟恢复不了，之前的停也没有解除。变量改对、重新部署后再点恢复"}, got
        reply = await r.cmd_preopen(m.Request("/preopen", ["resume"], 1, 0, 1))
        assert reply.startswith("❌ 现在是安全模式，预挂恢复不了") and ctl.watch.hit is not None, reply[:120]
    finally:
        r.config = config
    # the card taken out of those quoted while stopped: nothing of it is held — the page shows none of it, and /live resume names none
    # (the independent review, 01-01: it went on saying BTC 5 分钟仍停着, with a button the page did not have)
    kept = ctl.settings
    ctl.settings = dataclasses.replace(kept, markets=type(kept.markets)(k for k in kept.markets if k != "BTC-5M"))
    assert not ctl.watch.quoted() and ctl.watch_held() == "" and "watch" not in page()
    assert await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1)) == "▶️ 真实交易已恢复：满足条件的建议会重新下单。"
    ctl.settings = kept
    assert ctl.watch_held() and (await r.control_action({"action": "watch_resume"}))["ok"] and ctl.watch.hit is None
    # saved on the page: taken over at once, the mode as it is
    got = r.control_set({"PREOPEN_BTC5_WATCH_MINUTES": "30"})
    assert got == {"ok": True, "message": "已保存并生效：PREOPEN_BTC5_WATCH_MINUTES=30（原 10）"}, got
    await applied()
    assert r.preopen is ctl and ctl.watch.near_ms() == 30 * 60_000 and page()["watch"]["minutes"] == 30
    assert r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": f" {WHO.upper().replace('0X', '0x')} ，{ALSO}"})["ok"] and ctl.watch.watched() == [WHO, ALSO]
    got = r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": "0x1234"})
    assert not got["ok"] and "0x1234" in got["message"] and ctl.watch.watched() == [WHO, ALSO], got
    assert not r.control_set({"PREOPEN_BTC5_WATCH_MINUTES": "0"})["ok"] and not r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": ",".join([WHO, ALSO, THIRD, "0x" + "12" * 20])})["ok"]
    # emptied over the environment's: nobody is watched (saved as itself — CONTROL_CLEARABLE)
    assert r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": ""})["ok"] and r.store.get("control:env")["PREOPEN_BTC5_WATCH_ADDRESSES"] == "" and ctl.watch.watched() == []
    assert page()["watch"] == {"on": True, "minutes": 30, "addresses": 0, "trouble": "还没填要盯的地址，现在谁也没盯"}
    shown = {x["key"]: x for x in r.control_payload()["settings"]}
    assert (shown["PREOPEN_BTC5_WATCH"]["value"], shown["PREOPEN_BTC5_WATCH_ADDRESSES"]["value"], shown["PREOPEN_BTC5_WATCH_MINUTES"]["value"]) == ("on", "", "30")
    assert r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": None})["ok"] and ctl.watch.watched() == [WHO], "the environment's again"
    tripped(ctl, now)
    assert r.control_set({"PREOPEN_BTC5_WATCH": "off"})["ok"]
    await applied()
    assert r.preopen is ctl and "watch" not in page() and ctl.watch.hit is not None, "lifted at the watch's next turn"
    ctl.watch.turn()
    assert ctl.watch.hit is None and ctl.watch_held() == ""
    # no mode running: nothing to lift, and no success
    r.preopen = None
    assert await r.control_action({"action": "watch_resume"}) == {"ok": False, "message": "❌ 开盘前预挂现在没在运行，没有可以恢复的。"}
    ctl.ledger.close()
    r.store.close()


PAGE = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key, phase] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForSelector('#livelines .k', { timeout: 15000 });
  const r = { errors };
  const items = () => page.$$eval('#exlist .ex', ds => ds.map(d => [d.className, d.textContent]));
  r.items = await items();
  r.rows = await page.$$eval('#livelines .k', ks => ks.map(k => [k.textContent, k.nextElementSibling.textContent]));
  if (phase === 'stopped') {
    const item = '#exlist .ex.bad:has-text("BTC 5 分钟预挂停着")';
    r.parts = await page.$eval(item, d => [d.querySelector('b').textContent, d.querySelector('.why').textContent, d.querySelector('button').textContent, d.querySelector('button').disabled]);
    r.fits = await page.$eval(item, d => d.getBoundingClientRect().right <= innerWidth + 1 && d.scrollWidth <= d.clientWidth + 1);
    await page.click(item + ' button');
    await page.waitForSelector('#dlgtext', { timeout: 8000 });
    r.ask = await page.$eval('#dlgtext', e => e.textContent);
    r.buttons = await page.$$eval('.dbtns button', bs => bs.map(b => b.textContent));
    await page.click('.dbtns button:has-text("取消")');
    r.kept = (await items()).length;
    await page.click(item + ' button');
    await page.waitForSelector('#dlgtext', { timeout: 8000 });
    await page.click('.dbtns button:has-text("恢复 BTC 5 分钟")');
    await page.waitForFunction(() => { const t = document.getElementById('toast'); return t && !t.hidden && t.textContent.includes('已恢复'); }, null, { timeout: 15000 });
    r.toast = await page.$eval('#toast', e => e.textContent);
    await page.waitForFunction(() => !document.querySelector('#exlist .ex.bad button'), null, { timeout: 15000 });
    r.after = await items();
  }
  console.log(JSON.stringify(r));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def the_page() -> None:
    """The control page on a phone: the stop among what waits for the owner, with the button that lifts it — asked about first. The
    minutes as they come: every round, and the page says so."""
    node = shutil.which("node")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    r = TR["make_bot"](PREOPEN_15M="on", PREOPEN_DB=":memory:", PREOPEN_MARKETS="btc,btc5", WEB_CONTROL_KEY=key, **ON)
    await r.live_prepare()
    ctl = r.preopen = p.Controller(r)
    now = r.market.now_ms()
    hit = tripped(ctl, now)
    web = m.WebServer(r, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(PAGE, encoding="utf-8")

            async def look(phase: str) -> dict:
                r.__dict__.pop("preopen_page_held", None)
                proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{token}/control", key, phase,
                                                            stdout=asyncio.subprocess.PIPE, env={**os.environ})
                out, _ = await asyncio.wait_for(proc.communicate(), 150)
                seen = json.loads(out.decode().strip().splitlines()[-1])
                assert "failed" not in seen and not seen["errors"], (phase, seen)
                return seen
            words = ctl.watch.took_words(hit, now)
            stopped = await look("stopped")
            assert ctl.watch.hit is None, "lifted by the page's button"
            assert r.control_set({"PREOPEN_BTC5_WATCH_ADDRESSES": ""})["ok"]
            nobody = await look("running")
            assert r.control_set({"PREOPEN_BTC5_WATCH": "off"})["ok"]
            off = await look("running")
    finally:
        await web.stop()
        ctl.ledger.close()
        r.store.close()
    head, why, button, disabled = stopped["parts"]
    assert (head, button, disabled) == ("BTC 5 分钟预挂停着：盯的地址出现了", "恢复 BTC 5 分钟", False) and stopped["fits"], stopped["parts"]
    assert why == f"{WHO}｜{words}｜之后没有再看到它在 BTC 5 分钟吃单｜全部场次不挂｜停到你点恢复（别的卡不受影响）", why
    assert stopped["ask"] == (f"恢复 BTC 5 分钟预挂？\n\n{WHO}\n{words}；之后没有再看到它在 BTC 5 分钟吃单。\n\n恢复后按设置重新挂；这个地址之后再在 BTC 5 分钟吃单，会再停。"), stopped["ask"]
    assert stopped["buttons"] == ["取消", "恢复 BTC 5 分钟"] and stopped["kept"] == len(stopped["items"]), "取消 lifts nothing"
    assert "BTC 5 分钟“指定地址出现就停”已恢复" in stopped["toast"], stopped["toast"]
    assert not any("预挂停着" in text for _, text in stopped["after"]), stopped["after"]
    assert "；BTC 5 分钟因盯的地址出现停着（见“待处理”）" in dict(stopped["rows"])["预挂"], dict(stopped["rows"])["预挂"]
    assert ["ex warn", "BTC 5 分钟“指定地址出现就停”：还没填要盯的地址，现在谁也没盯"] in nobody["items"], nobody["items"]
    assert "盯的地址" not in dict(nobody["rows"])["预挂"] and not any("指定地址" in text for _, text in off["items"]), (nobody["rows"], off["items"])
    print("browser ok")


async def main() -> None:
    the_settings()
    the_event()
    for case in (off_asks_nothing, what_is_asked, the_pages, late_behind_newer, older_than_the_span, as_far_back_as_it_is_late, the_pace,
                 what_counts, not_with_nothing_near, the_stop, every_round_by_default, which_orders_go, the_resume, across_a_restart, its_refusals_are_its_own,
                 in_the_dark, cooling_and_refused, told_till_a_chat_takes_it, new_protocol, the_loop, the_bot, the_page):
        await case()
    print("PREOPEN_WATCH_OK")


if __name__ == "__main__":
    asyncio.run(main())
