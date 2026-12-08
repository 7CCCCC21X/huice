"""1.155.0 — the review page's 模型 EV 对实际盈亏 after the owner's screenshot of another review ("复盘可以参考这种 优化下"): the curve by
each bet's moment (a window's start, a record's order) instead of one point a day, the table by market with its windows, shares and
cost and a 合计, what has a fill and no result yet, the conclusion in one sentence, today / yesterday.

Run: python tests/test_ev_curve.py
"""
import datetime as dt
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P


def bj(mo, d, h, mi=0):
    return int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


# --- the curve: the running sums at each moment, σ as EvSpread's, one point a moment, thinned with its ends kept -----------------
rng = random.Random(5)
bets = []
for k in range(60):
    at = bj(12, 2, 0) + (k // 3) * 300_000  # three bets a moment (three cards' windows starting together)
    price, shares = rng.choice([0.47, 0.48, 0.49]), rng.choice([10, 20, 40])
    event = f"id:{k % 25}"  # some bets share an event (one market's two sides, a re-quote)
    bets.append(m.ev_bet(at, "预挂", rng.choice(["BTC 5 分钟", "ETH 5 分钟"]), price, shares, 0.5, (0.5 - price) * shares,
                         ((1.0 if rng.random() < 0.5 else 0.0) - price) * shares, event, rng.choice([1, -1])))
bets += [m.ev_bet(bj(12, 2, 3), "原策略吃单", "上证指数", 0.40, 50, 0.55, 7.5, 30.0)]  # a bet without an event stands alone
bets.sort(key=lambda b: b["at"])
pts = m.ev_points(bets)
moments = sorted({b["at"] for b in bets})
assert [p["t"] for p in pts] == moments and pts[-1]["bets"] == len(bets), "one point a moment, the bets of one moment together"
for p in pts:
    upto = [b for b in bets if b["at"] <= p["t"]]
    spread = m.EvSpread()
    for b in upto:
        spread.add(b)
    assert abs(p["ev"] - sum(b["ev"] for b in upto)) < 1e-3 and abs(p["pnl"] - sum(b["pnl"] for b in upto)) < 1e-3, p
    assert abs(p["sigma"] - math.sqrt(spread.var)) < 1e-3, (p, math.sqrt(spread.var))  # kept as it goes: the same as summed afresh
thin = m.ev_points(bets, limit=5)
assert len(thin) == 5 and thin[0] == pts[0] and thin[-1] == pts[-1], thin  # evenly, the first and the last kept
assert m.ev_points([]) == [] and m.EV_POINTS_MAX == 360

# --- a group's shares and cost (成交场次 / 份数 / 成本) ---------------------------------------------------------------------------------
g = m.ev_group("x", bets)
assert g["shares"] == round(sum(b["shares"] for b in bets), 4) and abs(g["cost"] - sum(b["shares"] * b["price"] for b in bets)) < 1e-3
assert g["events"] == len({b["event"] for b in bets if b["event"]}) + 1  # the bet without an event one sample of its own

# --- the timeline: the curve, what has a fill and no result yet within the span ------------------------------------------------------
now = bj(12, 2, 11)
pending = [{"at": bj(12, 2, 10, 55), "day": "2026-12-02", "event": "window:a"}, {"at": bj(12, 2, 10, 55), "day": "2026-12-02", "event": "window:a"},
           {"at": bj(12, 1, 9), "day": "2026-12-01", "event": "window:b"}]
tl = m.sim_ev_timeline(bets, now, first="2026-12-02", last="2026-12-02", label="今天", pending=pending)
assert tl["points"] == pts and tl["pending"] == 1 and tl["points_max"] == m.EV_POINTS_MAX, tl["pending"]  # one window, the other day's not in the span
assert (tl["first"], tl["last"]) == ("2026-12-02", "2026-12-02")
assert m.sim_ev_timeline(bets, now, pending=pending)["pending"] == 2  # the last 30 days: both windows

# --- the bot: the model trader's records with a fill and no result, the pre-open mode's windows -------------------------------------
bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), Clock(now), None)
trades = [{"status": "filled", "shares": 10, "payout": None, "opened": bj(12, 2, 9), "market_id": "77", "market": "SSE"},
          {"status": "settled", "shares": 10, "payout": 1.0, "price": 0.4, "edge": 0.1, "fair": 0.5, "opened": bj(12, 2, 9), "market_id": "78", "market": "SSE"},
          {"status": "resting", "shares": 0, "payout": None, "opened": bj(12, 2, 9), "market_id": "79", "market": "SSE"}]
ev = bot.sim_ev(trades, preopen=False)
assert ev["pending"] == 1 and ev["total"]["bets"] == 1, (ev["pending"], ev["total"])
rows = [{"slug": "w1", "key": "BTC5", "name": "BTC 5 分钟 12-02 10:55", "start_ms": bj(12, 2, 10, 55), "orders": {"up": {"state": "open", "filled": 20}, "down": {"state": "open"}}},
        {"slug": "w2", "key": "BTC5", "name": "BTC 5 分钟 12-02 10:50", "start_ms": bj(12, 2, 10, 50), "orders": {"up": {"state": "open"}, "down": {"state": "open"}}}]
waiting = P.ev_pending(rows)
assert len(waiting) == 1 and waiting[0]["at"] == bj(12, 2, 10, 55) and waiting[0]["day"] == "2026-12-02", waiting  # a fill, not accounted

# --- 1.155.15: the hourly check makes a quote only for the records that hold a fill ---------------------------------------------------
# (the owner's /diag, 12-09 00:27: the event loop held 1602 ms in preopen.quote_made ← quote_of ← ev_bets — every record's quote
# made, twice, for the few in a hundred that had filled.) The bets and the pending windows are the very ones the whole ledger's
# quotes gave; a record without a fill costs no quote.
def old_bets(rows):  # ev_bets and ev_pending as they read the ledger until 1.155.15: every sent record's quote
    windows, waiting = {}, {}
    for pair in rows:
        if not any(o.get("state") not in P.NEVER_PLACED for o in (pair.get("orders") or {}).values()):
            continue
        q = P.quote_made(pair)
        if q["pending"] and q["window"] not in waiting and q.get("start_ms"):
            day = dt.datetime.fromtimestamp(int(q["start_ms"]) / 1000, m.BEIJING).date().isoformat()
            waiting[q["window"]] = {"at": int(q["start_ms"]), "day": day, "event": m.ev_event(pair.get("market_id"), f"preopen:{q['window']}")}
        if not q["settled"]:
            continue
        kept = {side: (q[f"filled_{side}"], q["side_pnl"][side]) for side in ("up", "down") if q[f"filled_{side}"] > 0 and q["side_pnl"][side] is not None}
        if not kept:
            continue
        w = windows.setdefault(q["window"], {"q": q, "up": 0.0, "down": 0.0, "ev": 0.0, "pnl": 0.0, "cost": 0.0, "mid": pair.get("market_id")})
        for side, (f, x) in kept.items():
            w[side] += f
            w["ev"] += (0.5 - q["price"]) * f
            w["pnl"] += x
            w["cost"] += q["price"] * f
    out = []
    for w in windows.values():
        filled = w["up"] + w["down"]
        bet = m.ev_bet(w["q"]["start_ms"], "预挂", w["q"]["card"], w["cost"] / filled, filled, 0.5, w["ev"], w["pnl"],
                       m.ev_event(w["mid"], f"preopen:{w['q']['window']}"), 1 if w["up"] >= w["down"] else -1)
        bet["var"] = (w["up"] - w["down"]) ** 2 * 0.25
        out.append(bet)
    return out, list(waiting.values())


def ledger(rng, n):
    rows = []
    for i in range(n):
        start = bj(12, 1, 0) + (i // 6) * 300_000
        fill = lambda: rng.choice([0, 0, 0, 0, 0, 0, 0, 0, None, "", 10, 20.0, "5"])  # (a fill kept as a number, a text, or not at all)
        up, down = fill(), fill()
        accounted = rng.choice([True, True, True, False, None, 1, 0])
        state = rng.choice(["cancelled", "cancelled", "open", "not_sent", "rejected"])  # (NEVER_PLACED among them: a record never sent)
        result = rng.choice(["up", "down", "split", "", None, "odd"])
        price = rng.choice([0.49, 0.48, 0.47])
        rows.append({"key": "BTC-5M", "slug": f"btc-updown-5m-{start // 1000}" + ("" if i % 6 == 0 else f"#{i % 6}"), "name": "BTC 5分涨跌 12-01 00:00",
                     "market_id": rng.choice([str(1000 + i // 6), "", None]), "start_ms": rng.choice([start, start, start, 0]),
                     "created_ms": start - 3_600_000, "phase": rng.choice(["done", "closing", "active"]), "accounted": accounted,
                     "price": price, "shares": 20.0, "attempt": 0, "result": result, "pnl": rng.choice([0.0, 5.1, -4.9, None]),
                     "orders": rng.choice([{"up": {"state": state, "filled": up, "fill_ms": start - 60_000}, "down": {"state": state, "filled": down}},
                                           {"up": {"state": state, "filled": up}}, {"down": {"state": "cancelled", "filled": down}}, {}, None])})
    return rows


assert {"not_sent", "rejected"} <= set(P.NEVER_PLACED), P.NEVER_PLACED
made, real_made = [0], P.quote_made


def counted(pair):
    made[0] += 1
    return real_made(pair)


for seed in range(40):
    rows = ledger(random.Random(seed), 300)
    want_bets, want_pending = old_bets(rows)
    sent = [r for r in rows if any(o.get("state") not in P.NEVER_PLACED for o in (r.get("orders") or {}).values())]
    with_fill = [r for r in sent if P.has_fill(r)]
    assert all(P.has_fill(r) == (real_made(r)["filled"] > 0) for r in rows), seed  # (has_fill: quote_made's own count)
    P.quote_made = counted
    try:
        made[0] = 0
        assert P.ev_bets(rows) == want_bets, seed
        bets_made = made[0]
        made[0] = 0
        assert P.ev_pending(rows) == want_pending, seed
        pending_made = made[0]
    finally:
        P.quote_made = real_made
    assert bets_made == sum(1 for r in with_fill if r.get("accounted")) and pending_made == sum(1 for r in with_fill if not r.get("accounted")), seed
    assert bets_made + pending_made == len(with_fill) < len(sent) / 2, (seed, len(with_fill), len(sent))  # one quote a record with a fill, none for the rest
    if seed == 0:
        assert want_bets and want_pending, (len(want_bets), len(want_pending))  # (the ledgers do hold both)
# ...and the check itself: no quote for a ledger that holds no fill, whatever its size
P.quote_made = counted
try:
    made[0] = 0
    idle = [{"slug": f"w{i}", "key": "BTC-5M", "start_ms": bj(12, 2, 10), "accounted": True,
             "orders": {"up": {"state": "cancelled", "filled": 0}, "down": {"state": "cancelled"}}} for i in range(500)]
    assert P.ev_bets(idle) == [] and P.ev_pending(idle) == [] and made[0] == 0, made
finally:
    P.quote_made = real_made

# --- the page --------------------------------------------------------------------------------------------------------------------
page = m.JOURNAL_PAGE
for want in ("function evCurve(", "运气范围（模型 ±2σ）", "曲线每个点的数字", 'data-r="today">今天', 'data-r="yesterday">昨天', "结论：实际比模型",
             "还看不出比", "另有 \"+ev.pending+\" 场有成交还没结算，没算在内", '"成交场次","份数","成本"', "合计", "--evm:", "--evband:"):
    assert want in page, want
print("EV_CURVE_OK")
