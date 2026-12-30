"""1.155.21 — 对账: the pre-open mode's fills on Predict held against its records every hour, report only (the owner, 12-10, shown
what an automatic check would cost: "只提醒、不改账"). A check of /export 预挂 against the account's match events had found every
window the records list right — and 5 windows of 12-04 15:15–15:25 that Predict filled and the records lack.

- The account's fills (GET /v1/orders/matches, signerAddress, both roles, 50 a page) are read every hour on the mode's own key, a
  start reading back 32 hours; a read goes back 20 minutes past the last (a fill read twice is one) and stops 2 minutes short of now.
- Each window is judged 30 minutes after its start once every order of its records is at its final word (6 hours after it, as it
  stands, otherwise), and only when the reads cover it whole (from 25 hours before its start): an order's fills against its record
  by hash (its own or Predict's answer at the placement); a buy no record knows the hash of, at a level that holds none of
  Predict's fills, is that level's order ("twin" — the 12-04 kind); a fill of the model trader's or the rule taker's orders is left
  to them; anything else is "unknown"; a record's fill Predict does not show is "missing".
- What does not match is listed on /preopen and told once to the administrator (LIVE_NOTE_MUST: whatever LIVE_NOTIFY says) — again
  the next pass when no chat took it, never twice across a restart. Nothing is written into the records, the review or the stops.
- Predict's own maker rebates (GET /v1/maker-rebates, signed in) for the judged windows' fills, by transaction, beside the estimate
  (maker_rebate) — a rebate Predict lists late joins its window still.
- PREOPEN_RECONCILE=off: not read at all.

Run: python tests/test_reconcile.py
"""
import asyncio
import copy
import dataclasses
import datetime as dt
import pathlib
import sys
import tempfile
import types
import unittest.mock
import urllib.parse
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp  # (its controller over a fake owner)

NOW = tp.NOW
MIN, HOUR = 60_000, 3_600_000
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # (its bot: at import, outside any event loop)
make_bot = T["make_bot"]
ACCOUNT = "0x" + "1" * 40  # tp.controller's wallet.maker
OTHER = "0x" + "9" * 40
near = lambda a, b: abs(a - b) < 1e-9


def wei(x: float) -> str:
    return str(int(Decimal(str(x)) * 10 ** 18))


def iso(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def entry(digest: str, shares: float, price: float, index: int, signer: str = ACCOUNT, quote: str = "Bid") -> dict:
    return {"signer": signer, "hash": digest, "amount": wei(shares), "price": wei(price), "quoteType": quote,
            "outcome": {"name": "Up" if index == 1 else "Down", "indexSet": index}, "fee": {"amount": "0", "type": "SHARES"}}


def event(slug: str, market: int, tx: str, at: int, makers: list, taker: dict | None = None) -> dict:
    return {"market": {"id": market, "categorySlug": slug, "title": slug, "status": "REGISTERED"},
            "taker": taker or entry("0xtaker" + tx[2:], 30, 0.51, 2, OTHER), "makers": makers, "transactionHash": tx,
            "executedAt": iso(at), "amountFilled": wei(30), "priceExecuted": wei(0.5)}


def rebate(tx: str, at: int, amount: float, price: float, in_usdt: bool, market: int = 501) -> dict:
    return {"transactionHash": tx, "createdAt": iso(at), "takerFeeTokenId": "0" if in_usdt else "77", "amount": wei(amount),
            "price": wei(price), "marketId": market, "tokenId": "77", "_usdt": in_usdt}


class Api:
    """GET /orders/matches and /maker-rebates as Predict answers them: the bounds exclusive, newest first, a page of ``first``, the
    cursor the next page's offset; everything asked kept."""
    def __init__(self, events: list, rebates: list | None = None) -> None:
        self.events, self.rebates, self.asked, self.fail_rebates = events, rebates or [], [], None

    def answer(self, rows: list, at_key: str, query: dict, low: str, high: str) -> dict:
        lo, hi = int(query[low]), int(query[high])
        got = sorted((r for r in rows if lo < P.iso_ms(r[at_key]) < hi), key=lambda r: -P.iso_ms(r[at_key]))
        first, offset = int(query["first"]), int(query.get("after") or 0)
        page = got[offset:offset + first]
        return {"success": True, "data": copy.deepcopy(page), **({"cursor": str(offset + first)} if offset + first < len(got) else {})}

    async def call(self, method: str, path: str, payload=None, timeout=12, priority=False):
        base, _, q = path.partition("?")
        query = dict(urllib.parse.parse_qsl(q))
        self.asked.append((base, query))
        assert method == "GET" and base == "/orders/matches", path
        mine = [e for e in self.events if any(x["signer"].lower() == query["signerAddress"].lower() for x in [e["taker"], *e["makers"]])]
        return self.answer(mine, "executedAt", query, "executedAfter", "executedBefore")

    async def authed(self, method: str, path: str, payload=None, timeout=12, priority=False):
        base, _, q = path.partition("?")
        query = dict(urllib.parse.parse_qsl(q))
        self.asked.append((base, query))
        assert method == "GET" and base == "/maker-rebates", path
        if self.fail_rebates:
            raise m.RemoteError(self.fail_rebates)
        usdt = query["fee_in_collateral"] == "true"
        return self.answer([r for r in self.rebates if r["_usdt"] == usdt], "createdAt", query, "occurred_after", "occurred_before")


def order(digest: str, filled: float, index: int, state: str = "final", api_hash: str = "") -> dict:
    return {"hash": digest, **({"api_hash": api_hash} if api_hash else {}), "id": "", "state": state, "filled": float(filled), "index_set": index}


def record(window: str, start: int, level: int, price: float, up: dict, down: dict, name: str = "BTC 5分涨跌", attempt: int = 0,
           market: str = "501") -> dict:
    slug = window + (f"#{level}" if level else "") + (f"@{attempt}" if attempt else "")
    return {"slug": slug, "key": "BTC-5M", "level": level, "attempt": attempt, "price": str(price), "shares": "30", "phase": "closed",
            "accounted": True, "start_ms": start, "end_ms": start + 5 * MIN, "cancel_ms": start - 3000, "expiry_ms": start - 1000,
            "market_id": market, "name": name, "result": "", "pnl": 0.0, "orders": {"up": up, "down": down}}


def make(**env):
    """tp.controller's (its ledger in memory unless a file is given), the reconcile's API, the owner's notices kept."""
    ctl, _, clock = tp.controller(**env)
    notes, given = [], []
    ctl.owner.live_notify = lambda text, key="": notes.append((key, text)) or True
    ctl.owner.live_note_given_back = lambda key, undo: given.append((key, undo))
    ctl.owner.live_other_hashes = lambda: {"0xddd1"}
    return ctl, clock, notes, given


# --- the parts ------------------------------------------------------------------------------------------------------------------
def parsing() -> None:
    assert P.wei_units("30000000000000000000") == 30.0 and near(P.wei_units("470000000000000000"), 0.47)
    assert near(P.wei_units(470000000000000000), 0.47) and P.wei_units("0.47") == 0.47 and P.wei_units(None) == 0.0
    assert P.wei_units("abc") == 0.0 and P.wei_units("") == 0.0 and near(P.wei_units("5000000000000"), 0.000005), "a tiny wei amount stays tiny"
    assert P.iso_ms("2026-12-10T06:30:53.000Z") == int(dt.datetime(2026, 12, 10, 6, 30, 53, tzinfo=dt.timezone.utc).timestamp() * 1000)
    assert P.iso_ms("") == 0 and P.iso_ms(None) == 0
    ev = event("btc-updown-5m-1", 501, "0xAbC1", NOW - HOUR, [entry("0xAAA1", 30, 0.49, 1), entry("0xother", 12, 0.49, 1, OTHER)])
    fills = P.own_fills([ev, ev], ACCOUNT.upper().replace("0X", "0x"))
    assert len(fills) == 2 and fills[0] == fills[1], "the same fill read twice: one key (Reconcile.run keeps one)"
    two = P.own_fills([event("w", 501, "0x5", NOW, [entry("0xA", 10, 0.49, 1), entry("0xB", 10, 0.49, 1)])], ACCOUNT)
    assert len(two) == 2 and two[0]["key"] != two[1]["key"], "two of the account's orders in one trade: two fills"
    f = fills[0]
    assert (f["hash"], f["window"], f["market"], f["index"], f["buy"], f["shares"], f["tx"], f["at"]) == (
        "0xaaa1", "btc-updown-5m-1", "501", 1, True, 30.0, "0xabc1", NOW - HOUR), f
    assert near(f["price"], 0.49)
    # the account the taker: an order of ours that crossed (and a sell)
    took = event("w", 502, "0x2", NOW, [entry("0xm", 5, 0.4, 1, OTHER)], taker=entry("0xT9", 5, 0.6, 2, ACCOUNT, "Ask"))
    (t,) = P.own_fills([took], ACCOUNT)
    assert t["hash"] == "0xt9" and t["buy"] is False and t["index"] == 2
    assert P.own_fills([took], "") == [] and P.own_fills(["junk", None], ACCOUNT) == []
    rows = P.rebate_rows([rebate("0xT1", NOW, 0.05, 1.0, True)], True) + P.rebate_rows([rebate("0xT1", NOW, 0.1, 0.5, False)], False)
    assert [r["tx"] for r in rows] == ["0xt1", "0xt1"] and near(rows[0]["worth"], 0.05) and near(rows[1]["worth"], 0.05)
    assert rows[0]["key"] != rows[1]["key"], "a USDT row and a shares row of one transaction are two"
    print("PARSING_OK")


def judging() -> None:
    W, S = "btc-updown-5m-9", NOW - 40 * MIN
    fill = lambda digest, shares, price, index, tx="0xt", buy=True: {"hash": digest, "window": W, "market": "501", "index": index, "buy": buy,
                                                                     "shares": shares, "price": price, "tx": tx, "at": S - HOUR}
    a = record(W, S, 0, 0.49, order("0xAAA1", 30, 1), order("0xAAA2", 0, 2))
    b = record(W, S, 1, 0.48, order("0xBBB1", 0, 1, "not_found"), order("0xBBB2", 0, 2))
    # all as recorded: by the order's own hash, or by Predict's answer (api_hash)
    v = P.judge_window([fill("0xaaa1", 30, 0.49, 1, "0xt1")], [a, b], set())
    assert v == {"found": [], "ok": 1, "alone": 0, "txs": {"0xt1"}}, v
    c = record(W, S, 0, 0.49, order("0xlocal", 30, 1, api_hash="0xAPI"), order("0xAAA2", 0, 2))
    assert P.judge_window([fill("0xapi", 20, 0.49, 1), fill("0xapi", 10, 0.49, 1)], [c], set())["ok"] == 1, "two fills of one order: summed"
    # another figure
    (x,) = P.judge_window([fill("0xaaa1", 60, 0.49, 1)], [a], set())["found"]
    assert (x["kind"], x["predict"], x["recorded"], x["side"]) == ("shares", 60.0, 30.0, "up"), x
    assert P.mismatch_text(x) == "BTC 5分涨跌 涨 49.0¢：Predict 成交 60 份，记录 30 份", P.mismatch_text(x)
    # the 12-04 kind: Predict filled an order the records end as never placed, under a hash they never learned
    v = P.judge_window([fill("0xaaa1", 30, 0.49, 1), fill("0xccc9", 30, 0.48, 1, "0xt2")], [a, b], set())
    (x,) = v["found"]
    assert (x["kind"], x["predict"], x["recorded"], x["state"], v["ok"], v["txs"]) == ("twin", 30.0, 0.0, "not_found", 1, {"0xt"}), v
    assert P.mismatch_text(x) == "BTC 5分涨跌 涨 48.0¢：Predict 成交 30 份，单号和记录里这一档的对不上（记录记了 0 份，状态 not_found）"
    # a twin only among the orders no fill of Predict's is of — whatever order the fills come in
    v = P.judge_window([fill("0xzzz", 30, 0.49, 1), fill("0xaaa1", 30, 0.49, 1)], [a], set())
    assert [y["kind"] for y in v["found"]] == ["unknown"] and v["ok"] == 1, v
    # another strategy's order; an order no record knows; a sell no record knows
    v = P.judge_window([fill("0xddd1", 10, 0.3, 2), fill("0xeee", 5, 0.2, 2), fill("0xfff", 5, 0.6, 1, buy=False)], [a], {"0xddd1"})
    assert v["alone"] == 1 and [y["kind"] for y in v["found"]] == ["unknown", "unknown", "missing"], v
    texts = [P.mismatch_text(y) for y in v["found"]]
    assert texts[0] == "BTC 5分涨跌 跌 20.0¢：Predict 成交 5 份，这张单不在本程序的任何记录里（手动下的，或者记录丢了）", texts
    assert "Predict 卖出 成交 5 份" in texts[1] and texts[2] == "BTC 5分涨跌 涨 49.0¢：记录有成交 30 份，Predict 上这张单没有成交", texts
    # a sell is never a level's twin
    assert [y["kind"] for y in P.judge_window([fill("0xs", 30, 0.48, 1, buy=False)], [b], set())["found"]] == ["unknown"]
    # a hash two records hold (a cloned record): both its holders matched, the first one's figure compared — no "missing" for the other
    clone = copy.deepcopy(a)
    clone["slug"] = W + "@1"
    v = P.judge_window([fill("0xaaa1", 30, 0.49, 1)], [a, clone], set())
    assert v["found"] == [] and v["ok"] == 1, v
    print("JUDGING_OK")


# --- a day of passes ------------------------------------------------------------------------------------------------------------
W0, S0 = "btc-updown-5m-0", NOW - 8 * HOUR    # too old at the first read: its orders could have filled before the reads began
W1, S1 = "btc-updown-5m-1", NOW - 40 * MIN    # due: final, 30 minutes past its start
W2, S2 = "btc-updown-5m-2", NOW - 10 * MIN    # not yet: 10 minutes past its start
W3, S3 = "btc-updown-5m-3", NOW - 3 * HOUR    # an order not at its final word: waits until 6 hours past its start
W4 = "eth-updown-1h-4"                        # no record of the mode's: another strategy's window


def world() -> tuple[list, list, list]:
    rows = [record(W0, S0, 0, 0.49, order("0x0001", 30, 1), order("0x0002", 0, 2)),
            record(W1, S1, 0, 0.49, order("0xAAA1", 30, 1), order("0xAAA2", 0, 2)),
            record(W1, S1, 1, 0.48, order("0xBBB1", 0, 1, "not_found"), order("0xBBB2", 0, 2)),
            record(W2, S2, 0, 0.49, order("0xEEE1", 30, 1), order("0xEEE2", 0, 2), market="502"),
            record(W3, S3, 0, 0.47, order("0xFFF1", 0, 1, "removed"), order("0xFFF2", 0, 2), market="503")]
    events = [event(W0, 500, "0xT0", S0 - 30 * MIN, [entry("0x0001", 20, 0.49, 1)]),          # 20, not 30: never judged
              event(W1, 501, "0xT1", S1 - 2 * HOUR, [entry("0xaaa1", 30, 0.49, 1)]),
              event(W1, 501, "0xT2", S1 - 90_000, [entry("0xCCC9", 30, 0.48, 1)]),             # the twin
              event(W1, 501, "0xT3", S1 + MIN, [entry("0xDDD1", 10, 0.30, 2)]),                # the model trader's
              event(W2, 502, "0xT4", S2 - HOUR, [entry("0xeee1", 30, 0.49, 1)]),
              event(W3, 503, "0xT5", S3 - HOUR, [entry("0xfff1", 20, 0.47, 1)]),               # recorded 0 (removed, final read not done)
              event(W1, 501, "0xT7", S1 - HOUR, [entry("0xnotours", 30, 0.49, 1, OTHER)])]     # another account's alone
    events += [event(W4, 600, f"0xF{n:03d}", NOW - 5 * HOUR + n * 1000, [entry(f"0xe{n:03d}", 1, 0.5, 1)]) for n in range(50)]
    rebates = [rebate("0xT1", S1 - 2 * HOUR, 0.0367, 1.0, True), rebate("0xT1", S1 - 2 * HOUR, 0.0735, 0.5, False),
               rebate("0xT3", S1 + MIN, 0.02, 1.0, True), rebate("0xT2", S1 - 90_000, 0.03, 1.0, True)]
    return rows, events, rebates


async def a_day_of_passes() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder) / "preopen.sqlite3")
        ctl, clock, notes, given = make(PREOPEN_DB=db)
        rows, events, rebates = world()
        ctl.ledger.save_many(rows) if hasattr(ctl.ledger, "save_many") else [ctl.ledger.save(r) for r in rows]
        api = ctl.api = Api(events, rebates)
        assert ctl.recon.line() == ("\n对账（每小时拿 Predict 上这个账户的成交和预挂记录逐张单对，只提醒、不改账）：还没对过（启动 5 分钟后第一次，之后每小时一次）")
        assert "对账（每小时拿 Predict 上这个账户的成交和预挂记录逐张单对" in ctl.status()
        await ctl.recon.run(NOW)
        r = ctl.recon
        matches = [q for base, q in api.asked if base == "/orders/matches"]
        assert len(matches) == 2, "57 of the account's fills: two pages of 50"
        assert matches[0] == {"signerAddress": ACCOUNT, "executedAfter": str(NOW - 32 * HOUR), "executedBefore": str(NOW - 2 * MIN), "first": "50"}, matches[0]
        assert matches[1]["after"] == "50"
        asked = [q for base, q in api.asked if base == "/maker-rebates"]
        assert [(q["fee_in_collateral"], q["first"], q["occurred_after"], q["occurred_before"]) for q in asked] == [
            ("true", "150", str(NOW - 32 * HOUR), str(NOW - 2 * MIN)), ("false", "150", str(NOW - 32 * HOUR), str(NOW - 2 * MIN))], asked
        assert [j["window"] for j in r.judged] == [W1], "W0 too old, W2 too new, W3 not final, W4 not the mode's"
        assert W0 in r.done and W0 not in r.pending and set(r.pending) == {W2, W3}, (r.done, set(r.pending))
        assert r.alone == 51, "the model trader's fill and the 50 on another strategy's window"
        (x,) = r.found
        assert x["kind"] == "twin" and x["window"] == W1
        j = r.judged[0]
        assert j["ok"] == 1 and near(j["estimate"], 0.0735) and near(j["paid"], 0.0367 + 0.03675), j
        assert len(notes) == 1 and notes[0][0] == P.RECONCILE_NOTE_KEY, notes
        assert notes[0][1] == ("⚠️ 预挂对账：Predict 上的成交和预挂记录对不上。只是提醒，记录、复盘和止损都没改：\n"
                               "· BTC 5分涨跌 涨 48.0¢：Predict 成交 30 份，单号和记录里这一档的对不上（记录记了 0 份，状态 not_found）"), notes[0][1]
        assert set(ctl.ledger.kept(P.RECONCILE_TOLD_KEY)) == {x["key"]}
        line = r.line()
        assert line.startswith("\n对账（每小时拿 Predict 上这个账户的成交和预挂记录逐张单对，只提醒、不改账）：") and "对了 1 场、1 张单" in line, line
        assert "有 1 处对不上（近 3 天，最近的：BTC 5分涨跌 涨 48.0¢：Predict 成交 30 份，单号和记录里这一档的对不上" in line, line
        assert "这些场次的返佣：预估 +$0.07，Predict 实发 +$0.07（发的份额按 Predict 给的价格折成美元）" in line, line
        assert "对账（" in ctl.status() and "有 1 处对不上" in ctl.status()
        # nothing changed: the records as saved
        assert [ctl.ledger.rows[p["slug"]]["orders"] for p in rows] == [p["orders"] for p in rows]
        # an hour on: the reads overlap by 20 minutes; a rebate Predict listed late joins W1; W2 due now
        api.rebates.append(rebate("0xT1", NOW - 5 * MIN, 0.01, 1.0, True))
        api.asked.clear()
        await r.run(NOW + HOUR)
        matches = [q for base, q in api.asked if base == "/orders/matches"]
        assert matches == [{"signerAddress": ACCOUNT, "executedAfter": str(NOW - 22 * MIN), "executedBefore": str(NOW + 58 * MIN), "first": "50"}], matches
        asked = [q for base, q in api.asked if base == "/maker-rebates"]
        assert {(q["occurred_after"], q["occurred_before"]) for q in asked} == {(str(NOW - 22 * MIN), str(NOW + 58 * MIN))}, asked
        assert [j["window"] for j in r.judged] == [W1, W2] and r.judged[1]["ok"] == 1
        assert near(r.judged[0]["paid"], 0.0367 + 0.03675 + 0.01), "the late rebate joined its window"
        assert len(notes) == 1 and len(r.found) == 1, "nothing new, nothing told again"
        # 6 hours past W3's start: judged as its records stand
        await r.run(S3 + 6 * HOUR)
        assert [j["window"] for j in r.judged] == [W1, W2, W3] and len(notes) == 2
        assert "BTC 5分涨跌 涨 47.0¢：Predict 成交 20 份，记录 0 份" in notes[1][1] and "单号" not in notes[1][1], notes[1][1]
        assert len(given) == 2 and given[0][0] == P.RECONCILE_NOTE_KEY
        # no chat took the second notice: untold, said again the next pass
        given[1][1]()
        assert len(ctl.ledger.kept(P.RECONCILE_TOLD_KEY)) == 1
        await r.run(S3 + 7 * HOUR)
        assert len(notes) == 3 and "Predict 成交 20 份，记录 0 份" in notes[2][1] and "48.0¢" not in notes[2][1]
        # five days on: what is past keeping is let go — the mismatches (3 days), the fills and rebates read, the windows judged
        await r.run(NOW + 5 * 86_400_000)
        assert r.found == [] and r.seen == {} and r.pending == {} and r.done == {} and r.rebate_tx == {} and r.tx_judged == {}, r.__dict__
        assert "全部对上" in r.line() and "近 24 小时对了 0 场" in r.line(), r.line()
        ctl.ledger.close()
        # a restart: the same mismatches found again, never told again
        again, clock, notes, given = make(PREOPEN_DB=db)
        again.api = Api(events, rebates)
        await again.recon.run(S3 + 6 * HOUR + 30 * MIN)
        assert len(again.recon.found) == 2 and notes == [], (again.recon.found, notes)
        again.ledger.close()
    print("A_DAY_OF_PASSES_OK")


async def read_twice_counted_once() -> None:
    """The next read goes 20 minutes back over the last: a fill and the rebates of those minutes read again count once. Two rows
    alike in every field in one read (two of the account's orders filled alike in one trade): two rebates."""
    ctl, clock, notes, given = make()
    rows, events, _ = world()
    for p in rows:
        ctl.ledger.save(p)
    for e in events:
        if e["transactionHash"] == "0xT4":
            e["executedAt"] = iso(S2 - MIN)  # W2's fill: in the last 20 minutes of the first read
    same = [rebate("0xT1", NOW - 10 * MIN, 0.02, 1.0, True), rebate("0xT1", NOW - 10 * MIN, 0.02, 1.0, True)]
    api = ctl.api = Api(events, same)
    await ctl.recon.run(NOW)
    assert near(ctl.recon.judged[0]["paid"], 0.04), ctl.recon.judged[0]
    api.asked.clear()
    await ctl.recon.run(NOW + HOUR)
    asked = [q for base, q in api.asked]
    assert all(int(q.get("executedAfter") or q.get("occurred_after")) < S2 - MIN for q in asked), "both read over again"
    assert near(ctl.recon.judged[0]["paid"], 0.04), ctl.recon.judged[0]
    assert [(j["window"], j["ok"]) for j in ctl.recon.judged] == [(W1, 1), (W2, 1)] and len(ctl.recon.found) == 1, ctl.recon.found
    ctl.ledger.close()
    print("READ_TWICE_COUNTED_ONCE_OK")


async def a_fill_predict_lacks() -> None:
    """A record's fill with none of Predict's on its window at all: judged all the same (the records' side), said."""
    ctl, clock, notes, given = make()
    W5, S5 = "btc-updown-5m-5", NOW - 50 * MIN
    ctl.ledger.save(record(W5, S5, 0, 0.49, order("0x5551", 30, 1), order("0x5552", 0, 2)))
    ctl.api = Api([], [])
    await ctl.recon.run(NOW)
    assert [x["kind"] for x in ctl.recon.found] == ["missing"] and [j["window"] for j in ctl.recon.judged] == [W5]
    assert notes[0][1].endswith("· BTC 5分涨跌 涨 49.0¢：记录有成交 30 份，Predict 上这张单没有成交"), notes
    ctl.ledger.close()
    print("A_FILL_PREDICT_LACKS_OK")


async def started_with_the_mode() -> None:
    """Controller.run starts the reconcile beside its other jobs; PREOPEN_RECONCILE=off: not at all."""
    for env, expect in (({}, True), ({"PREOPEN_RECONCILE": "off"}, False)):
        ctl, clock, notes, given = make(**env)

        async def idle(*args, **kwargs) -> None:
            await asyncio.Event().wait()

        async def quiet() -> None:
            return None
        for name in ("account_loop", "discovery_loop", "refresh_loop", "cancellation_loop", "sniff_loop", "reconcile_loop"):
            setattr(ctl, name, idle)
        ctl.adopting, ctl.place_workers, ctl.on_stop = (lambda: (None for _ in ())), (lambda: 0), quiet
        names, real = [], asyncio.create_task

        def counting(coro, **kw):
            names.append(kw.get("name") or "")
            return real(coro, **kw)
        with unittest.mock.patch.object(asyncio, "create_task", counting):
            task = real(ctl.run())
            await asyncio.sleep(0.05)
            ctl.stop.set()
            await asyncio.gather(task, return_exceptions=True)
        assert ("preopen-reconcile" in names) is expect, (env, names)
        assert "preopen-discovery" in names
        ctl.ledger.close()
    print("STARTED_WITH_THE_MODE_OK")


async def told_only_when_taken() -> None:
    ctl, clock, notes, given = make()
    rows, events, rebates = world()
    for p in rows:
        ctl.ledger.save(p)
    ctl.api = Api(events, rebates)
    ctl.owner.live_notify = lambda text, key="": notes.append(key) and False  # no chat subscribed, no administrator
    await ctl.recon.run(NOW)
    assert notes == [P.RECONCILE_NOTE_KEY] and ctl.recon.told == {} and given == [], "not taken: not marked told"
    await ctl.recon.run(NOW + HOUR)
    assert notes == [P.RECONCILE_NOTE_KEY] * 2, "said again the next pass"
    ctl.ledger.close()
    print("TOLD_ONLY_WHEN_TAKEN_OK")


async def what_it_cannot_read() -> None:
    # more than RECONCILE_PAGES pages: nothing of it taken, read whole the next pass
    ctl, clock, notes, given = make()
    rows, events, rebates = world()
    for p in rows:
        ctl.ledger.save(p)
    api = ctl.api = Api(events, rebates)
    pages = P.RECONCILE_PAGES
    P.RECONCILE_PAGES = 1
    try:
        await ctl.recon.run(NOW)
    finally:
        P.RECONCILE_PAGES = pages
    r = ctl.recon
    assert r.read_to == 0 and r.pending == {} and r.seen == {} and not r.last_ms, "nothing taken"
    assert r.error == "要读的成交超过 50 笔，这次没读完，下个小时再读" and r.line().endswith("还没对成：要读的成交超过 50 笔，这次没读完，下个小时再读")
    await r.run(NOW)
    assert [j["window"] for j in r.judged] == [W1] and r.error == ""
    # the rebates not read: the fills judged all the same, the estimate alone said
    ctl2, clock, notes, given = make()
    for p in rows:
        ctl2.ledger.save(p)
    ctl2.api = Api(events, rebates)
    ctl2.api.fail_rebates = "Predict 接口限流冷却中（3 秒后重试）"
    await ctl2.recon.run(NOW)
    r2 = ctl2.recon
    assert [j["window"] for j in r2.judged] == [W1] and len(r2.found) == 1 and r2.rebate_error.startswith("Predict 接口限流冷却中")
    assert "这些场次的返佣预估 +$0.07（Predict 实发的没读成：Predict 接口限流冷却中（3 秒后重试））" in r2.line(), r2.line()
    # the rebates more than RECONCILE_PAGES pages: said, the fills judged all the same
    ctl4, clock, notes, given = make()
    for p in rows:
        ctl4.ledger.save(p)
    many = [rebate("0xT1", NOW - HOUR + n, 0.001, 1.0, True) for n in range(301)]
    ctl4.api = Api(events, many)
    pages = P.RECONCILE_PAGES
    P.RECONCILE_PAGES = 2  # (the fills: 57, two pages of 50; the rebates: 301, more than two of 150)
    try:
        await ctl4.recon.run(NOW)
    finally:
        P.RECONCILE_PAGES = pages
    assert ctl4.recon.rebate_error == "返佣记录超过 300 条，这次没读完" and [j["window"] for j in ctl4.recon.judged] == [W1], ctl4.recon.rebate_error
    ctl4.ledger.close()
    # no account address
    ctl3, clock, notes, given = make()
    ctl3.owner.live.wallet.maker = ""
    await ctl3.recon.run(NOW)
    assert ctl3.recon.error == "不知道 Predict 账户地址，没法对账" and "还没对成：不知道 Predict 账户地址" in ctl3.recon.line()
    for c in (ctl, ctl2, ctl3):
        c.ledger.close()
    print("WHAT_IT_CANNOT_READ_OK")


async def the_loop_and_the_switch() -> None:
    base = {"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:"}
    assert m.Config.from_env(base).preopen_reconcile is True
    assert m.Config.from_env({**base, "PREOPEN_RECONCILE": "off"}).preopen_reconcile is False
    off, clock, notes, given = make(PREOPEN_RECONCILE="off")
    assert off.reconciling() is False and "对账（每小时拿 Predict 上这个账户的成交和预挂记录逐张单对，只提醒、不改账）：关（PREOPEN_RECONCILE=off）" in off.status()
    off.ledger.close()
    # the loop: the first pass RECONCILE_FIRST_S after the start, an hour apart; a pass that fails is said, the loop goes on
    ctl, clock, notes, given = make()
    rows, events, rebates = world()
    for p in rows:
        ctl.ledger.save(p)
    ctl.api = Api(events, rebates)
    assert ctl.reconciling() is True
    first, every = P.RECONCILE_FIRST_S, P.RECONCILE_EVERY_S
    P.RECONCILE_FIRST_S, P.RECONCILE_EVERY_S = 0, 0.01
    boom = [1]
    run = ctl.recon.run

    async def flaky(now: int) -> None:
        if boom:
            boom.pop()
            raise m.RemoteError("Predict 接口未返回有效 JSON")
        await run(now)
    ctl.recon.run = flaky
    try:
        task = asyncio.create_task(ctl.reconcile_loop())
        for _ in range(300):
            if ctl.recon.last_ms:
                break
            await asyncio.sleep(0.01)
        assert ctl.recon.last_ms == NOW and [j["window"] for j in ctl.recon.judged] == [W1], "the loop went on past the failure"
        assert not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    finally:
        P.RECONCILE_FIRST_S, P.RECONCILE_EVERY_S = first, every
    ctl.ledger.close()
    print("THE_LOOP_AND_THE_SWITCH_OK")


def the_bot_side() -> None:
    bot = make_bot(LIVE_NOTIFY="off")
    # the other strategies' orders' hashes
    bot.sim_save([("t1", {"status": "filled", "shares": 5.0, "live": {"hash": "0xABC", "local_hash": "0xDEF", "state": "done"}}),
                  ("t2", {"status": "open", "shares": 0.0, "live": {"state": "placing"}}), ("t3", {"status": "open", "shares": 0.0})])
    bot.rules = types.SimpleNamespace(recs={"r1": {"mode": "on", "orders": [{"hash": "0x123", "api_hash": "0x456"}, {"paper": True}]}})
    assert bot.live_other_hashes() == {"0xabc", "0xdef", "0x123", "0x456"}, bot.live_other_hashes()
    # the notice: said with LIVE_NOTIFY off, to the administrator's private chat when no chat is subscribed; an hour apart passes
    assert P.RECONCILE_NOTE_KEY in L.LiveBot.LIVE_NOTE_MUST and L.LiveBot.LIVE_NOTE_EVERY[P.RECONCILE_NOTE_KEY] == 60
    bot.config = dataclasses.replace(bot.config, admin_id=bot.config.admin_id or 4242)
    told = []
    bot.telegram = types.SimpleNamespace()
    bot.deliver = lambda key, job: told.append(key) or True
    assert bot.live_notify("⚠️ 预挂对账：…", key=P.RECONCILE_NOTE_KEY)
    assert len(told) == 1 and told[0].endswith(":" + m.subscription_key(bot.config.admin_id, 0)), told
    assert not bot.live_notify("⚠️ 开盘前预挂：…", key="preopen:error:x"), "an ordinary notice stays off"
    bot.live_noted[P.RECONCILE_NOTE_KEY] -= 61
    assert bot.live_notify("⚠️ 预挂对账：…", key=P.RECONCILE_NOTE_KEY) and len(told) == 2, "the next pass's notice not held back"
    print("THE_BOT_SIDE_OK")


async def main_() -> None:
    parsing()
    judging()
    await a_day_of_passes()
    await read_twice_counted_once()
    await a_fill_predict_lacks()
    await started_with_the_mode()
    await told_only_when_taken()
    await what_it_cannot_read()
    await the_loop_and_the_switch()
    the_bot_side()
    print("ALL_OK")


if __name__ == "__main__":
    asyncio.run(main_())
