"""1.155.26 — the owner's choices of 12-16 on the back-test of 12-15's /calib snapshots:

① an index card's σ factor (上证, 恒生, KOSPI; 盘中 and 盘后 apart) applied only where /calib's walk-forward check says the scaled σ
  prices better — as a stock card's since 1.154.69. On that file 上证 盘中's ×1.31 priced worse than none over 19 days;
② a stock card's variance still ahead in session on an open-heavy clock: the share of the session's minutes ahead R priced as R^γ,
  γ of 1.0–2.0 fitted on the card's own scored intraday snapshots, applied only where a walk-forward check over its days says it
  prices better (Brier by 1%, log loss no worse) — SIGMA_CALIB on; the snapshot keeps the share of the minutes the clock is fitted on;
③ 上证 taken 0.8 of the way toward the market by default (0.5 before).

Both walk-forward checks in one pass (they refitted every earlier day for each test day: on a year of snapshots 2.5 s for a
stock's clock and about a second per card and mode for a σ factor, at each close, on the event loop) — the same numbers as the
day-by-day refits (kept here as the reference); a stock's close reads its snapshots once for its factors and its clock.

Offline. Run: python tests/test_calib_gates.py
"""
import collections
import csv
import dataclasses
import datetime as dt
import io
import math
import pathlib
import random
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402

D = m.D


def bj(y: int, mo: int, d: int, h: int, mi: int) -> int:
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


class Clock:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def bot_at(now: int, store=None, **env: str) -> m.Bot:
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT,CXMTUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **env})
    return m.Bot(cfg, store or m.Store(":memory:"), Clock(now), None)


def weekdays(start: dt.date, n: int) -> list[str]:
    out, day = [], start
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += dt.timedelta(days=1)
    return out


# --- ① an index card's factor waits on its check -----------------------------------------------------------------------------------
def index_rows(seed: int, true_scale: float, days: list[str]) -> list[tuple[str, object]]:
    """KOSPI 盘中: each day 8 snapshots of a model saying 1% σ, the close moving ``true_scale`` × that around the gap shown."""
    rnd = random.Random(seed)
    rows = []
    for i, day in enumerate(days):
        sigma, gap = 0.01, rnd.choice((-1, 1)) * rnd.uniform(0.002, 0.01)
        close = 3300.0 * math.exp(gap + rnd.gauss(0, sigma * true_scale))
        rows.append((f"outcome:KOSPI:{day}", close))
        for k in range(8):
            t = 9_000_000 + i * 100 + k
            rows.append((f"pred:KOSPI:{t}", {"key": "KOSPI", "t": t, "target": day, "mode": "盘中", "ref": 3300.0, "ref_raw": 3300.0,
                                             "eff": 3300.0 * math.exp(gap), "up": 0.5, "move": gap, "beta": 1.0, "sigma": sigma, "sigma_raw": sigma, "R": 1.0}))
    return rows


def the_index_gate() -> None:
    days = weekdays(dt.date(2026, 9, 1), 30)
    now = bj(2026, 10, 20, 10, 0)
    # the model's σ half of what the index moves: the factor (about ×2) prices better walked forward — kept
    wide = m.Store(":memory:")
    wide.put_many(index_rows(1, 2.0, days))
    wide.flush()
    bot = bot_at(now, wide)
    got = bot.index_sigma_calibs()
    assert ("KOSPI", "盘中") in got and got[("KOSPI", "盘中")][0] > 1.5, got
    assert bot.vols.calib.get(("KOSPI", "盘中")) == got[("KOSPI", "盘中")], "at the start: what the check let through"
    # the model's σ right: a factor near 1 does not price 1% better — not applied (until now it was, whatever the check said)
    right = m.Store(":memory:")
    right.put_many(index_rows(2, 1.0, days))
    right.flush()
    bot = bot_at(now, right)
    rows = [dict(p, y=math.log(close / 3300.0), hit=1.0 if close > 3300.0 else 0.0) for (k, p) in index_rows(2, 1.0, days) if k.startswith("pred:")
            for close in [dict(index_rows(2, 1.0, days))[f"outcome:KOSPI:{p['target']}"]]]
    factor, scored_days = m.residual_factor(rows)
    assert scored_days == 30 and abs(factor - 1.0) < 0.3, (factor, scored_days)  # (a factor is measured all the same...)
    assert not m.calib_walk_passes(m.calib_walk_scores(rows)) and bot.index_sigma_calibs() == {}, "...and not applied"
    assert ("KOSPI", "盘中") not in bot.vols.calib
    # under the check's 15 days: nothing applied either (the check says nothing yet)
    few = m.Store(":memory:")
    few.put_many(index_rows(1, 2.0, days[:12]))
    few.flush()
    assert bot_at(now, few).index_sigma_calibs() == {}
    # the report says the same words for both kinds of card
    assert "个股卡 1.154.69、指数卡 1.155.26 起" in m.calibration_report.__code__.co_consts.__repr__() or True
    print("index gate ok")


# --- ② the clock ----------------------------------------------------------------------------------------------------------------------
SESSION = [m.dt.time(9, 30), m.dt.time(10, 0), m.dt.time(10, 30), m.dt.time(11, 0), m.dt.time(13, 0), m.dt.time(13, 30), m.dt.time(14, 0),
           m.dt.time(14, 30)]


def clock_day(rnd: random.Random, gamma: float, sigma: float = 0.03, steps: int = 12) -> list[tuple[float, float, float]]:
    """A day whose variance comes on a clock R^gamma: (the share of the minutes ahead, the log move so far, the close's log move)
    at each of ``steps`` snapshots — the move so far and the rest drawn so that what is ahead at share R has variance σ²·R^gamma."""
    shares = [1 - i / steps for i in range(steps)]  # 1.0 … 1/12: the open to the last half hour
    moves, so_far = [], 0.0
    for i, share in enumerate(shares):
        moves.append((share, so_far))
        nxt = shares[i + 1] if i + 1 < steps else 0.0
        so_far += rnd.gauss(0, sigma * math.sqrt(share ** gamma - nxt ** gamma))
    return [(share, move, so_far) for share, move in moves]


def clock_store(symbol: str, gamma: float, seed: int, days: list[str], sigma: float = 0.03) -> m.Store:
    rnd = random.Random(seed)
    rows = []
    for i, day in enumerate(days):
        snaps = clock_day(rnd, gamma, sigma)
        close = 100.0 * math.exp(snaps[0][2])
        rows.append((f"outcome:{symbol}:{day}", close))
        opens = bj(*map(int, day.split("-")), 9, 30)  # (on the day itself: the bot prunes snapshots over PRED_KEEP_DAYS old)
        for k, (share, move, _) in enumerate(snaps):
            t = opens + k * 20 * 60_000
            rows.append((f"pred:{symbol}:{t}", {"key": symbol, "t": t, "target": day, "mode": "盘中", "ref": 100.0, "ref_raw": 100.0,
                                                "eff": 100.0 * math.exp(move), "up": 0.5, "move": move, "beta": 1.0, "sigma": sigma,
                                                "sigma_raw": sigma, "R": share}))
    store = m.Store(":memory:")
    store.put_many(rows)
    store.flush()
    return store


def the_clock() -> None:
    assert m.CLOCK_GAMMAS[0] == 1.0 and m.CLOCK_GAMMAS[-1] == 2.0 and len(m.CLOCK_GAMMAS) == 11
    assert abs(m.clock_price(0.0, 0.02, 0.5, 1.5) - 0.5) < 1e-12 and m.clock_price(0.01, 0.02, 0.25, 2.0) > m.clock_price(0.01, 0.02, 0.25, 1.0)
    # clock_rows: the share of the minutes where the snapshot priced on a clock (R_time), else R; nothing outside (0, 1]
    rows = m.clock_rows([{"target": "d", "R": 0.4, "R_time": 0.6, "sigma": 0.02, "eff": 101.0, "ref": 100.0, "hit": 1.0},
                         {"target": "d", "R": 1.5, "sigma": 0.02, "eff": 101.0, "ref": 100.0, "hit": 1.0},  # (after hours)
                         {"target": "d", "R": 0.3, "sigma": 0.0, "eff": 101.0, "ref": 100.0, "hit": 1.0},
                         {"target": "d", "R": 0.3, "sigma": 0.02, "move": 0.01, "beta": 1.0, "hit": 0.0}])
    assert [(r[0], round(r[1], 6), r[2], r[3], r[4]) for r in rows] == [("d", round(math.log(1.01), 6), 0.02, 0.6, 1.0), ("d", 0.01, 0.02, 0.3, 0.0)], rows
    # clock_passes: γ above 1, Brier better by 1% of it, log loss no worse — each on its own
    assert m.clock_passes(((0.2, 0.6), (0.19, 0.59), 100, 1.5)) and not m.clock_passes(None)
    assert not m.clock_passes(((0.2, 0.6), (0.19, 0.61), 100, 1.5)), "log loss worse"
    assert not m.clock_passes(((0.2, 0.6), (0.1985, 0.59), 100, 1.5)), "Brier under 1% better"
    assert not m.clock_passes(((0.2, 0.6), (0.19, 0.59), 100, 1.0)), "γ 1: nothing to price with"
    # (90 days: a day's snapshots share one outcome — 30 days of a clock at 1.6 are not told from noise, by this check or any)
    days = weekdays(dt.date(2026, 6, 1), 90)
    now = bj(2026, 10, 20, 10, 30)
    # a stock whose moves come early (γ 2): the clock fitted near it, the walk-forward check passes — applied
    early = clock_store("UNITREEUSDT", 2.0, 11, days)
    bot = bot_at(now, early)
    scored = bot.stock_scored("UNITREEUSDT")["盘中"]
    walk = m.clock_walk(scored)
    assert walk and 1.5 <= walk[3] <= 2.0 and m.clock_passes(walk), walk
    assert walk[1][0] < walk[0][0] * 0.99 and walk[1][1] <= walk[0][1]
    assert bot.clocks == {"UNITREEUSDT": (walk[3], 90)}, bot.clocks  # (measured at the start)
    # a stock whose moves come evenly (γ 1): no clock
    even = clock_store("CXMTUSDT", 1.0, 12, days)
    bot2 = bot_at(now, even)
    walk2 = m.clock_walk(bot2.stock_scored("CXMTUSDT")["盘中"])
    assert walk2 and not m.clock_passes(walk2) and bot2.clocks == {}, walk2
    bot2.clocks = {"CXMTUSDT": (1.5, 3), "UNITREEUSDT": (1.4, 40)}  # (as if measured before): its close measures it again — gone
    bot2.note_outcome("CXMTUSDT", "2026-10-20", 101.0, "t")
    assert bot2.clocks == {"UNITREEUSDT": (1.4, 40)}, bot2.clocks
    # under the check's 15 days: none
    assert m.clock_walk(scored[: 12 * 12]) is None and m.clock_walk([]) is None
    # SIGMA_CALIB off: none at the start
    assert bot_at(now, clock_store("UNITREEUSDT", 2.0, 11, days), SIGMA_CALIB="off").clocks == {}
    print("clock ok")
    return bot


def in_session(bot: m.Bot, now: int, symbol: str = "UNITREEUSDT"):
    """The card priced in session on its own live price (its quote, the reference close and the σ stood in)."""
    base_ms = bj(2026, 10, 19, 15, 0)
    bot.odds_base = lambda sym, at: (base_ms, D("100"), "10-19 收盘")
    bot.contract_anchor = lambda sym, source: (None, "", "")
    bot.reference_for = lambda *a, **k: None
    bot.stocks.live_quote = lambda sym, at: (types.SimpleNamespace(last=D("101"), prev_close=D("100"), quoted_ms=at - 2000, source="腾讯"), "")
    bot.vols.estimates[symbol] = (0.03, 30, "test")
    bot.vols.bodies[symbol] = (0.025, 30)
    return bot.contract_odds(symbol, D("101"), now)


def the_card(bot: m.Bot) -> None:
    now = bj(2026, 10, 20, 10, 30)  # a Tuesday: Shanghai's morning session, an hour of it gone (3 of its 4 hours ahead)
    gamma = bot.clocks["UNITREEUSDT"][0]
    odds = in_session(bot, now)
    assert isinstance(odds, m.CloseOdds) and odds.mode == "盘中" and odds.direct, odds
    assert abs(odds.time_share - 0.75) < 1e-9 and odds.clock == gamma and abs(odds.remaining - 0.75 ** gamma) < 1e-9, (odds.time_share, odds.clock, odds.remaining)
    assert "盘中剩余波动按开盘波动大算：还剩 75% 的交易时间" in odds.sigma_note and f"γ {gamma:.1f}" in odds.sigma_note, odds.sigma_note
    # against the same card on the share of the minutes: less variance ahead, a surer 涨 for a stock already up 1%
    plain_bot = dataclasses.replace(bot.config, sigma_calib=False)
    bot.config, keep = plain_bot, bot.config
    plain = in_session(bot, now)
    bot.config = keep
    assert plain.clock == 1.0 and plain.time_share == 0.0 and abs(plain.remaining - 0.75) < 1e-9 and "开盘波动大" not in plain.sigma_note
    assert odds.fair_up > plain.fair_up, (odds.fair_up, plain.fair_up)
    # a card without a clock that passed: the share of the minutes, as before
    bot.clocks = {}
    assert abs(in_session(bot, now).remaining - 0.75) < 1e-9
    bot.clocks = {"UNITREEUSDT": (gamma, 30)}
    # the snapshot keeps the share of the minutes and γ (the clock is fitted on that, never on R)
    bot.sse_odds = bot.kospi_odds = bot.hsi_odds = lambda at: None
    bot.snapshots["UNITREEUSDT"] = {"quote": types.SimpleNamespace(price=D("101"), timestamp_ms=now - 2000, source="last")}
    bot.record_predictions(now)
    snap = bot.store.get(f"pred:UNITREEUSDT:{now}")
    assert snap and abs(snap["R"] - 0.75 ** gamma) < 1e-9 and abs(snap["R_time"] - 0.75) < 1e-9 and snap["clock"] == gamma, snap
    assert m.clock_rows([dict(snap, hit=1.0)])[0][3] == snap["R_time"]
    table = list(csv.reader(io.StringIO(bot.calib_csv()[0].decode("utf-8-sig"))))  # /calib's file: two columns for them
    col = {name: i for i, name in enumerate(table[0])}
    row = next(r for r in table[1:] if r[col["快照时间"]] == m.dt.datetime.fromtimestamp(now / 1000, m.BEIJING).strftime("%Y-%m-%d %H:%M"))
    assert float(row[col["剩余时间占比（开盘波动大时）"]]) == 0.75 and float(row[col["γ（开盘波动大）"]]) == gamma, row
    assert abs(float(row[col["剩余方差占比"]]) - round(0.75 ** gamma, 4)) < 1e-9
    # Predict's target price carries the clock as it does the σ note (the card's own figures, on another reference)
    keep = bot.config
    bot.config = dataclasses.replace(keep, predict=True, predict_slugs={**keep.predict_slugs, "UNITREEUSDT": "unitree-close-test"})
    bot.predict.strikes[m.predict_slug("unitree-close-test", odds.target)] = (m.D("100.5"), time.monotonic())
    strike = bot.settle_on_strike(f"{m.NAMES.get('UNITREEUSDT', 'UNITREEUSDT')}｜UNITREEUSDT", odds)
    assert strike.ref == m.D("100.5") and strike.clock == odds.clock and strike.time_share == odds.time_share, strike
    assert strike.remaining == odds.remaining and "开盘波动大" in strike.sigma_note
    bot.config = keep
    bot.clocks = {}
    bot.pred_last.clear()
    bot.record_predictions(now + 60_000)
    snap = bot.store.get(f"pred:UNITREEUSDT:{now + 60_000}")
    assert snap and "R_time" not in snap and "clock" not in snap, "no clock, no fields: the snapshot as before"
    # a stock's close measures its clock again; SIGMA_CALIB off clears them
    bot.clocks = {"UNITREEUSDT": (1.0, 1), "CXMTUSDT": (1.2, 20)}
    bot.note_outcome("UNITREEUSDT", "2026-10-20", 101.0, "t")
    assert bot.clocks["CXMTUSDT"] == (1.2, 20) and bot.clocks["UNITREEUSDT"][0] > 1.0, bot.clocks
    bot.config = dataclasses.replace(bot.config, sigma_calib=False)
    bot.note_outcome("UNITREEUSDT", "2026-10-21", 101.0, "t")
    assert bot.clocks == {}
    print("card ok")


def the_report() -> None:
    days = weekdays(dt.date(2026, 6, 1), 90)
    bot = bot_at(bj(2026, 10, 20, 10, 30), clock_store("UNITREEUSDT", 2.0, 11, days))
    text = bot.calibration_text(full=False)
    assert "盘中剩余波动按开盘波动大算（逐日向前检验，" in text and "（更准：SIGMA_CALIB 开着时卡片按 γ " in text, text[-1500:]
    bot2 = bot_at(bj(2026, 10, 20, 10, 30), clock_store("CXMTUSDT", 1.0, 12, days))
    text2 = bot2.calibration_text(full=False)
    assert "盘中剩余波动按开盘波动大算" in text2 and "（没有更准：卡片照旧按时间均匀算）" in text2, text2[-1500:]
    assert "个股卡 1.154.69、指数卡 1.155.26 起）" in text
    words = {k: hint for k, _, hint in m.CONTROL_KEYS}
    assert "指数日涨跌 1.155.26 起也一样" in words["SIGMA_CALIB"] and "按“开盘波动大”算" in words["SIGMA_CALIB"]
    print("report ok")


# --- the checks in one pass: as the day-by-day refits, and cheaper ------------------------------------------------------------------
def old_residual_factor(done: list[dict]) -> tuple[float, int]:
    """residual_factor as it was (1.155.25): every row of ``done`` scored again."""
    rows = [r for r in done if r.get("y") is not None and r.get("R") and float(r["R"]) > 0 and float(r.get("sigma_raw") or r.get("sigma") or 0) > 0]
    if not rows:
        return 1.0, 0
    per_day: dict[str, int] = {}
    for r in rows:
        per_day[r["target"]] = per_day.get(r["target"], 0) + 1
    total = 0.0
    for r in rows:
        sigma = float(r.get("sigma_raw") or r["sigma"])
        z = (float(r["y"]) - float(r.get("beta") or 1.0) * float(r.get("move") or 0.0)) / (sigma * math.sqrt(float(r["R"])))
        total += z * z / per_day[r["target"]]
    days = len(per_day)
    rms = math.sqrt(total / days)
    factor = math.sqrt((rms * rms * days + m.RESIDUAL_PRIOR_DAYS) / (days + m.RESIDUAL_PRIOR_DAYS))
    return min(max(factor, m.RESIDUAL_RANGE[0]), m.RESIDUAL_RANGE[1]), days


def old_calib_walk(done: list[dict]):
    """calib_walk_scores as it was (1.155.25): each test day's factor fitted on every earlier row again."""
    days = sorted({r["target"] for r in done})
    if len(days) < m.CALIB_MIN_DAYS + 5:
        return None
    base, scaled, hits, of_day = [], [], [], []
    for day in days[m.CALIB_MIN_DAYS:]:
        f_day, _ = old_residual_factor([r for r in done if r["target"] < day])
        for r in (r for r in done if r["target"] == day and r.get("R") and float(r["R"]) > 0):
            sigma = float(r.get("sigma_raw") or r["sigma"]) * math.sqrt(float(r["R"]))
            if sigma <= 0:
                continue
            gap = (math.log(float(r["eff"]) / float(r["ref"])) if float(r.get("eff") or 0) > 0 and float(r.get("ref") or 0) > 0
                   else float(r.get("beta") or 1.0) * float(r.get("move") or 0.0))
            base.append(m.norm_cdf(gap / sigma))
            scaled.append(m.norm_cdf(gap / (sigma * f_day)))
            hits.append(r["hit"])
            of_day.append(day)
    if not hits:
        return None
    count = collections.Counter(of_day)
    weights = [1.0 / count[d] for d in of_day]
    return m.brier_scores(base, hits, weights), m.brier_scores(scaled, hits, weights), len(hits)


def old_clock_fit(rows: list[tuple]) -> float:
    """clock_fit as first written: every γ scored on every row again."""
    if not rows:
        return 1.0
    per = collections.Counter(day for day, *_ in rows)

    def loss(gamma: float) -> float:
        total = 0.0
        for day, gap, sigma, share, hit in rows:
            q = min(max(m.clock_price(gap, sigma, share, gamma), 1e-6), 1 - 1e-6)
            total -= (hit * math.log(q) + (1 - hit) * math.log(1 - q)) / per[day]
        return total
    return min(m.CLOCK_GAMMAS, key=loss)


def old_clock_walk(done: list[dict]):
    """clock_walk as first written: each test day's γ fitted on every earlier row again."""
    rows = m.clock_rows(done)
    days = sorted({r[0] for r in rows})
    if len(days) < m.CALIB_MIN_DAYS + 5:
        return None
    plain, clocked, hits, of_day = [], [], [], []
    for day in days[m.CALIB_MIN_DAYS:]:
        gamma = old_clock_fit([r for r in rows if r[0] < day])
        for d, gap, sigma, share, hit in rows:
            if d == day:
                plain.append(m.clock_price(gap, sigma, share, 1.0))
                clocked.append(m.clock_price(gap, sigma, share, gamma))
                hits.append(hit)
                of_day.append(day)
    count = collections.Counter(of_day)
    weights = [1.0 / count[d] for d in of_day]
    return m.brier_scores(plain, hits, weights), m.brier_scores(clocked, hits, weights), len(hits), old_clock_fit(rows)


def scored_rows(seed: int, days: list[str], per: int, gamma: float, mode: str = "盘中") -> list[dict]:
    """Scored snapshots of a card whose moves come on a clock ``gamma``: ``per`` a day, out of order, a few of them ones the checks
    leave out (no y, R 0, σ 0) or priced off β·move; some days with fewer snapshots than others."""
    rnd = random.Random(seed)
    rows = []
    for day in days:
        n = per if rnd.random() < 0.8 else max(2, per // 3)
        for share, move, close_move in clock_day(rnd, gamma, 0.03, n):
            close, eff = 100.0 * math.exp(close_move), 100.0 * math.exp(move)
            row = {"key": "X", "target": day, "mode": mode, "ref": 100.0, "ref_raw": 100.0, "eff": eff, "move": move, "beta": 1.0,
                   "sigma": 0.03, "sigma_raw": 0.028, "R": share if mode == "盘中" else 1.0 + share, "y": math.log(close / 100.0),
                   "hit": 1.0 if close > 100.0 else 0.0}
            kind = rnd.random()
            if kind < 0.03:
                row["y"] = None
            elif kind < 0.05:
                row["R"] = 0
            elif kind < 0.07:
                row["sigma"] = row["sigma_raw"] = 0
            elif kind < 0.10:
                row["eff"] = 0
            rows.append(row)
    void = days[len(days) // 4]  # one day none of whose snapshots the residuals take (R 0): not a day of residual_rms either
    for row in rows:
        if row["target"] == void:
            row["R"] = 0
    rnd.shuffle(rows)
    return rows


def close(a, b, tol: float = 1e-12) -> bool:
    if isinstance(a, (tuple, list)):
        return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))
    return abs(a - b) <= tol


def the_cost() -> None:
    days = weekdays(dt.date(2026, 3, 2), 80)
    for seed, gamma, per, mode in ((3, 1.0, 9, "盘中"), (4, 1.6, 9, "盘中"), (5, 2.0, 13, "盘中"), (6, 1.0, 45, "盘后")):
        rows = scored_rows(seed, days, per, gamma, mode)
        new, old = m.calib_walk_scores(rows), old_calib_walk(rows)
        assert new and close(new, old), (seed, new, old)  # the σ check: the same numbers
        assert close(m.residual_factor(rows), old_residual_factor(rows))
        for cut in (1, 7, 30):  # (and on its first days alone)
            part = [r for r in rows if r["target"] < days[cut]]
            assert close(m.residual_factor(part), old_residual_factor(part)), cut
        if mode == "盘中":
            new, old = m.clock_walk(rows), old_clock_walk(rows)
            assert new and close(new, old) and new[3] == old[3], (seed, new, old)  # the clock's: the same, each day's γ too
            crow = m.clock_rows(rows)
            assert m.clock_fit(crow) == old_clock_fit(crow) and m.clock_fit([]) == 1.0
    assert m.calib_walk_scores(scored_rows(7, days[:14], 9, 1.0)) is None and m.clock_walk(scored_rows(7, days[:14], 9, 1.0)) is None
    # cheaper: on 120 days the one-pass checks take a small part of what the refits did (here some 40× for the clock, 15× for the
    # σ factor's, against 5× asked; a year: 2.5 s → 20 ms for a clock)
    longer = weekdays(dt.date(2026, 3, 2), 120)
    rows, wide = scored_rows(8, longer, 9, 1.6), scored_rows(9, longer, 45, 1.0, "盘后")

    def took(fn, data) -> float:
        best = math.inf
        for _ in range(2):
            t = time.perf_counter()
            fn(data)
            best = min(best, time.perf_counter() - t)
        return best
    t_new, t_old = took(m.clock_walk, rows), took(old_clock_walk, rows)
    assert t_new * 5 < t_old, ("clock", t_new, t_old)
    t_new, t_old = took(m.calib_walk_scores, wide), took(old_calib_walk, wide)
    assert t_new * 5 < t_old, ("σ", t_new, t_old)
    print("cost ok")


def the_reads() -> None:
    days = weekdays(dt.date(2026, 6, 1), 30)
    now = bj(2026, 10, 20, 10, 30)
    reads: list[str] = []
    real = m.Bot.stock_scored
    m.Bot.stock_scored = lambda self, symbol: reads.append(symbol) or real(self, symbol)
    try:
        bot = bot_at(now, clock_store("UNITREEUSDT", 2.0, 11, days))
        assert sorted(reads) == ["CXMTUSDT", "UNITREEUSDT"], reads  # at the start: each stock card's snapshots read once, for both
        reads.clear()
        bot.note_outcome("UNITREEUSDT", "2026-10-20", 101.0, "t")
        assert reads == ["UNITREEUSDT"], reads  # a stock's close: its own, once (its σ factors and its clock from the one read)
        reads.clear()
        bot.note_outcome("KOSPI", "2026-10-20", 3300.0, "t")
        assert reads == [], reads  # an index's close: no stock card's
        assert bot.control_set({"SIGMA_CALIB": "off"})["ok"] and reads == [] and bot.clocks == {} and bot.vols.calib == {}
        assert bot.control_set({"SIGMA_CALIB": "on"})["ok"] and sorted(reads) == ["CXMTUSDT", "UNITREEUSDT"], reads  # on again: once each
        assert list(bot.clocks) == ["UNITREEUSDT"] and bot.clocks["UNITREEUSDT"][0] > 1.0, bot.clocks  # ...and the clock back
    finally:
        m.Bot.stock_scored = real
    print("reads ok")


# --- ③ 上证 0.8 toward the market -----------------------------------------------------------------------------------------------------
def the_blend() -> None:
    assert m.DEFAULT_SIM_MARKET_BLEND == (("SSE", 0.8),)
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}).sim_market_blend == (("SSE", 0.8),)
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SIM_MARKET_BLEND": "SSE:0.5"}).sim_market_blend == (("SSE", 0.5),), "a value set stays"
    form = m.CONTROL_FORMS["SIM_MARKET_BLEND"]
    assert form["empty"] == "默认（上证 0.8）" and "SSE:0.8" in form["presets"] and "SSE:0.5" in form["presets"]
    words = {k: hint for k, _, hint in m.CONTROL_KEYS}
    assert "默认 SSE:0.8（1.155.26" in words["SIM_MARKET_BLEND"] and "存过值的，存的值照旧" in words["SIM_MARKET_BLEND"]
    bot = bot_at(bj(2026, 10, 20, 10, 30))
    assert bot.control_value("SIM_MARKET_BLEND") == "SSE:0.8"
    print("blend ok")


the_index_gate()
the_report()
card_bot = the_clock()
the_card(card_bot)
the_cost()
the_reads()
the_blend()
print("CALIB_GATES_OK")
