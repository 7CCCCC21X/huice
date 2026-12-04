import dataclasses, asyncio, sys, time, math, json, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
D = m.D
kst = dt.timezone(dt.timedelta(hours=9))
def bj(y, mo, d, h, mi): return int(dt.datetime(y, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
def kr(y, mo, d, h, mi): return int(dt.datetime(y, mo, d, h, mi, tzinfo=kst).timestamp() * 1000)

# --- reproduce the worked examples ------------------------------------------------------------
eff = D("7080.92") * D("1107.15") / D("1126.60")
assert abs(float(eff) - 6958.6726) < 0.001, eff
o = m.close_odds("KOSPI", D("7080.92"), eff, 0.03022993, 1.0, dt.date(2026, 9, 28), D("0.01"), "", "", "")
assert abs(o.z - (-0.57609)) < 1e-4 and abs(o.up * 100 - 28.2278) < 0.01 and abs(o.down * 100 - 71.7722) < 0.01, (o.z, o.up, o.down)
assert f"{o.fair_up * 100:.1f}" == "28.2" and f"{o.fair_down * 100:.1f}" == "71.8"
eff = D("24510.09") * D("24501") / D("24504")
assert abs(float(eff) - 24507.0893) < 0.001
h = m.close_odds("恒生指数", D("24510.09"), eff, 0.00979369, 1.0, dt.date(2026, 9, 28), D("0.01"), "", "", "")
assert f"{h.fair_up * 100:.1f}" == "49.5" and f"{h.fair_down * 100:.1f}" == "50.5", (h.up, h.down)
# flat is split in half; the three add to 1
k = m.close_odds("SK", D("1857000"), D("1850000"), 0.03, 1.0, dt.date(2026, 9, 28), m.price_tick("kr", D("1857000")), "", "", "")
assert abs(k.up + k.flat + k.down - 1) < 1e-12 and k.flat > 0.001 and abs(k.fair_up - (k.up + k.flat / 2)) < 1e-12
# sensitivity table from the write-up (same price, different σ)
for sig, up in ((0.016642, 14.77), (0.043580, 34.47)):
    assert abs(m.close_odds("x", D("7080.92"), D("7080.92") * D("1107.15") / D("1126.60"), sig, 1, dt.date.today(), D("0.01"), "", "", "").up * 100 - up) < 0.01

# --- ticks, sessions, volatility ----------------------------------------------------------------
assert m.price_tick("kr", D("1857000")) == 1000 and m.price_tick("kr", D("45000")) == 50 and m.price_tick("hk", D("35.95")) == D("0.05")
assert m.price_tick("hk", D("15")) == D("0.02") and m.price_tick("sh", D("488")) == D("0.01") and m.price_tick("hk", D("1"), index=True) == D("0.01")
# 1.85.0: a day that has already moved far widens the σ ahead (big_move_widen), in the odds and their note — the SSE on
# 10-23 09:57: −1.68% against a 0.8%/day σ (2.1 of them) 27 minutes in, 89% of the session left, 65% of the day's variance in session
assert m.big_move_widen(0.01, 0.008, 1.5) == 1.0 and m.big_move_widen(0.05, 0.008, 0) == 1.0 and m.big_move_widen(0.05, 0, 1.5) == 1.0
assert abs(m.big_move_widen(-0.016930, 0.008, 1.5) - 1.41083) < 1e-4 and m.big_move_widen(0.05, 0.008, 1.5) == 2.0 and m.BIG_MOVE_WIDEN_MAX == 2.0
sse_args = ("上证指数", D("3658.03"), D("3596.62"), 0.008 * math.sqrt(0.65), 0.886, dt.date(2026, 10, 23), D("0.01"), "", "上证现货 3,596.62（盘中直接用现货）", "x")
sse = m.close_odds(*sse_args, sigma_day=0.008, big_move=1.5)
assert abs(sse.widen - 1.41083) < 1e-4 and abs(sse.sigma - sse.sigma_daily * math.sqrt(0.886) * sse.widen) < 1e-12
assert sse.sigma_note == "x；今日已动 2.1 个日 σ（-1.68% / 0.80%），剩余 σ ×1.41" and 0.02 < sse.fair_up < 0.03, (sse.sigma_note, sse.fair_up)
assert " × 1.41 = " in sse.detail()[3] and sse.detail()[3].startswith("σ 日 0.64%（x；今日已动"), sse.detail()[3]
plain = m.close_odds(*sse_args)
assert plain.widen == 1.0 and plain.fair_up < 0.005 and plain.sigma_note == "x" and " × 1" not in plain.detail()[3], (plain.fair_up, plain.detail()[3])
assert m.close_odds(*sse_args, sigma_day=0.008, big_move=0).widen == 1.0, "PROB_BIG_MOVE_SIGMAS=0: never"
assert m.close_odds(*sse_args, sigma_day=0.008, big_move=3).widen == 1.0, "2.1 daily σ is under three of them"
given = m.close_odds(*sse_args, sigma_day=0.008, big_move=1.5, widen=1.41083)
assert given.widen == 1.41083 and given.sigma_note == "x", "a multiplier given is kept as it is, nothing added to the note"
assert m.close_odds(*sse_args[:9], "", widen=1.5).sigma_note == "" and m.close_odds(*sse_args[:9], "", sigma_day=0.008, big_move=1.5).sigma_note.startswith("今日已动")
# the model's error variants keep the day's multiplier (model_swing), so the error band is of the widened odds
wide = m.close_odds(*sse_args[:3], sse.sigma_daily * m.MODEL_SIGMA_ERROR, *sse_args[4:], widen=sse.widen)
assert abs(m.model_swing(sse) - abs(wide.fair_up - sse.fair_up)) < 1e-12 and m.model_swing(sse) > m.model_swing(plain)
# 1.122.0: a proxy-mapped estimate's error is β and σ wrong together too — the corners of the error box, not each edge alone
proxy = m.close_odds("KOSPI", D("4000"), D("4040"), 0.02, 0.8, dt.date(2026, 11, 6), D("0.01"), "r", "HL KR200 代理", "x", beta=0.8, mode="盘后")
assert not proxy.direct and abs(proxy.move - math.log(4040 / 4000) / 0.8) < 1e-12
corners = []
for beta in (0.8 + m.MODEL_BETA_ERROR, 0.8 - m.MODEL_BETA_ERROR):
    eff = D("4000") * D(str(math.exp(beta * proxy.move)))
    for sigma in (0.02, 0.02 * m.MODEL_SIGMA_ERROR, 0.02 / m.MODEL_SIGMA_ERROR):
        corners.append(m.close_odds("KOSPI", D("4000"), eff, sigma, 0.8, dt.date(2026, 11, 6), D("0.01"), "", "", "", widen=proxy.widen).fair_up)
edges = [m.close_odds("KOSPI", D("4000"), D("4040"), 0.02 * f, 0.8, dt.date(2026, 11, 6), D("0.01"), "", "", "", widen=proxy.widen).fair_up for f in (m.MODEL_SIGMA_ERROR, 1 / m.MODEL_SIGMA_ERROR)]
assert abs(m.model_swing(proxy) - max(abs(v - proxy.fair_up) for v in [*corners, *edges])) < 1e-12 and m.model_swing(proxy) > max(abs(v - proxy.fair_up) for v in edges)
assert m.model_swing(proxy) > max(abs(corners[0] - proxy.fair_up), abs(corners[3] - proxy.fair_up)), "more than either β edge alone"
frac, target = m.session_remaining("kr", kr(2026, 9, 25, 10, 0), dt.date(2026, 9, 24))
assert target == dt.date(2026, 9, 25) and abs(frac - 330 / 390) < 1e-9, frac               # 09:00–15:30 = 390 min, 330 left
frac, target = m.session_remaining("hk", bj(2026, 9, 25, 12, 30), dt.date(2026, 9, 24))
assert abs(frac - 180 / 330) < 1e-9 and target == dt.date(2026, 9, 25)                        # lunch break counts nothing
frac, target = m.session_remaining("sh", bj(2026, 9, 25, 8, 0), dt.date(2026, 9, 24)); assert frac == 1 and target == dt.date(2026, 9, 25)
frac, target = m.session_remaining("sh", bj(2026, 9, 25, 15, 5), dt.date(2026, 9, 24)); assert abs(frac - 1 / 240) < 1e-9  # closed, not final yet
frac, target = m.session_remaining("sh", bj(2026, 9, 25, 15, 20), dt.date(2026, 9, 25)); assert frac == 1 and target == dt.date(2026, 9, 28)  # Fri → Mon
frac, target = m.session_remaining("kr", kr(2026, 9, 26, 12, 0), dt.date(2026, 9, 23)); assert frac == 1 and target == dt.date(2026, 9, 28)  # Saturday
s, n = m.realised_vol([D(100), D(101), D(99), D(100)]); assert n == 3 and 0.01 < s < 0.02
book = m.VolBook({"HSI": 0.012})
assert book.get("HSI", "HSI") == (0.012, "PROB_VOL 手动设定") and book.get("X", "sh")[0] == 0.035 and "暂无历史" in book.get("X", "sh")[1]
book.record("X", [D(100 * (1.02 if i % 2 else 1)) for i in range(21)], "币安日K")
sig, note = book.get("X", "sh"); assert 0.025 < sig < 0.035 and "币安日K 20 日" in note, (sig, note)
assert not book.due("HSI") and not book.due("X") and book.due("Y")
# intraday: only the open→close share of the daily variance is still ahead once the session has opened
closes = [D(100)] + [D(100 * (1.02 if i % 2 else 1)) for i in range(1, 21)]
opens = [None] + [(a * b).sqrt() for a, b in zip(closes, closes[1:])]  # opens halfway: gap = body each day
share, n = m.intraday_share(opens, closes); assert n == 20 and abs(share - 0.5) < 1e-9, share
assert m.intraday_share([None] * 21, closes) is None and m.intraday_share(opens[:5], closes[:5]) is None  # too few opens
assert m.intraday_share([None] + closes[1:], closes)[0] == m.INTRADAY_SHARE_BOUNDS[0]  # all gap, no session move: clamped
book.record("X", closes, "指数日K", opens)
full, _ = book.get("X", "sh"); part, note = book.get("X", "sh", intraday=True)
# 1.122.0: the in-session σ straight from the open→close returns, blended with the prior's in-session part — not the day's σ cut
# by the share (a gap taken back inside the session leaves the day's σ small and the session's large)
body, nb = m.body_vol(opens, closes)
assert nb == 20 and abs(body - math.log(1.02) / 2 * math.sqrt(20 / 19)) < 1e-9 and m.body_vol(opens[:5], closes[:5]) is None and m.body_vol([None] * 21, closes) is None
prior_in = m.PRIOR_VOL["sh"] * math.sqrt(0.65)
assert abs(part - math.sqrt((20 * body ** 2 + m.PRIOR_WEIGHT * prior_in ** 2) / (20 + m.PRIOR_WEIGHT))) < 1e-12 \
    and f"指数日K 20 日开盘到收盘 {body * 100:.2f}% 与盘中先验 {prior_in * 100:.2f}% 加权（盘中直接估，不按份额扣跳空）" in note, note
assert part < full * math.sqrt(share), "the day's σ here is the body and the gap together; the body alone is less"
flipped = [D(100)] + [D(100 * (1.02 if i % 2 else 1)) for i in range(1, 21)]  # the same closes, but each day gaps the other way and takes it back: the day's σ unchanged…
back_opens = [None] + [c_prev * c_prev / c for c_prev, c in zip(flipped, flipped[1:])]  # open = prev² / close: gap = −body (the close back where it was, in log terms twice over)
book.record("X", flipped, "指数日K", back_opens)
assert book.get("X", "sh", intraday=True)[0] > part, "…while the sessions moved twice as much: the body σ says so, the share formula would have cut it"
book.record("X", closes, "指数日K", opens)
book.record("X", closes, "指数日K"); part, note = book.get("X", "sh", intraday=True)  # no opens: the prior share (1.70.0), named as such
assert abs(part - book.get("X", "sh")[0] * math.sqrt(0.65)) < 1e-12 and "盘中按先验取 65% 方差（开盘跳空历史不足，先验扣除）" in note, note
book.shares["HSI"] = (0.64, 30); assert abs(book.get("HSI", "HSI", intraday=True)[0] - 0.012 * 0.8) < 1e-12  # manual σ too
assert abs(m.VolBook({}).get("HSI", "HSI", intraday=True)[0] - 0.013 * math.sqrt(0.55)) < 1e-12 and m.VolBook({}).get("HSI", "HSI")[0] == 0.013
# 1.70.0: the bars are saved and come back after a restart (while young); a failed read is retried in 10 minutes, its reason shown
st = m.Store(":memory:")
saved = m.VolBook({}, st)
saved.record("X", closes, "指数日K", opens)
rec = st.get("vol:X"); assert rec["source"] == "指数日K" and len(rec["closes"]) == 21 and rec["opens"][0] is None and rec["opens"][1] == str(opens[1]), rec
again = m.VolBook({}, st)
assert again.load() == 1 and again.estimates["X"][1:] == (20, "指数日K") and abs(again.shares["X"][0] - 0.5) < 1e-9 and again.due("X"), "restored, and due for a fresh read"
assert again.get("X", "sh", intraday=True) == saved.get("X", "sh", intraday=True)
st.put("vol:X", {**rec, "at": rec["at"] - m.VOL_KEEP_SECONDS - 1})
assert m.VolBook({}, st).load() == 0, "too old after a restart: the prior"
again.failed("X", "网络错误 (TimeoutError)")
assert not again.due("X") and m.time.monotonic() - again.refreshed["X"] > again.REFRESH_SECONDS - m.VOL_RETRY_SECONDS - 1
assert "指数日K 20 日" in again.get("X", "sh")[1], "the bars in hand stand"
empty = m.VolBook({}); empty.failed("Y", "HTTP 500")
assert "暂无历史（日K未取得：HTTP 500）" in empty.get("Y", "hk")[1] and not empty.due("Y")
empty.record("Y", closes, "指数日K"); assert "Y" not in empty.errors and empty.due("Y") is False
# today's daily bar is not a finished day until 15 minutes after the close
bars = [(dt.date(2026, 9, 23), D(1)), (dt.date(2026, 9, 28), D(2))]
assert m.finished_bars(bars, "kr", kr(2026, 9, 28, 12, 30)) == bars[:1] and m.finished_bars(bars, "kr", kr(2026, 9, 28, 15, 44)) == bars[:1]
assert m.finished_bars(bars, "kr", kr(2026, 9, 28, 15, 45)) == bars and m.finished_bars(bars, "sh", bj(2026, 9, 28, 15, 15)) == bars
assert m.parse_prob_vol("unitreeusdt=3.5, HSI=1.2") == {"UNITREEUSDT": 0.035, "HSI": 0.012}
for bad in ["X=abc", "X=0", "X=150"]:
    try: m.parse_prob_vol(bad); assert False, bad
    except ValueError: pass
c = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}); assert c.probability and c.prob_vol == {}
assert not m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PROBABILITY": "off"}).probability

# --- Bot integration ---------------------------------------------------------------------------
async def run():
    class FakeTelegram:
        def __init__(self): self.sent = []
        async def call(self, *a, **k): return True
        async def send(self, chat, thread, text, reply_markup=None, parse_mode=None): self.sent.append(text)
    class FakeMarket(m.Binance):
        def __init__(self, c): super().__init__(c); self.now = kr(2026, 9, 26, 12, 0); self.calls = []
        def now_ms(self): return self.now
        async def sync_clock(self): pass
        async def prices(self): return {"SKHYNIXUSDT": {"symbol": "SKHYNIXUSDT", "price": "1340", "time": self.now}}
        async def get(self, path, **p):
            self.calls.append((path, p.get("interval"), p.get("startTime")))
            if p.get("interval") == "1m": return [[p["startTime"], "1", "1", "1", "1350", "5", p["startTime"] + 59999]]
            if p.get("interval") == "1d": return [[0, 0, 0, 0, str(1300 + (i % 2) * 20), 0, 0] for i in range(32)]
            return []
    hl_calls = []
    async def fake_json(url, payload=None, timeout=15):
        hl_calls.append(payload["type"])
        if payload["type"] == "candleSnapshot":
            t = payload["req"]["endTime"]; return [{"t": t - 120000, "c": "1120"}, {"t": t - 60000, "c": "1126.60"}]
        return [{"universe": [{"name": "xyz:KR200"}, {"name": "xyz:SKHX"}]}, [{"markPx": "1107.15", "prevDayPx": "1120"}, {"markPx": "1340", "prevDayPx": "1350"}]]
    kospi_json = json.dumps({"datas": [{"closePrice": "7,080.92", "compareToPreviousClosePrice": "63.01", "compareToPreviousPrice": {"code": "2"},
                                         "fluctuationsRatio": "0.90", "localTradedAt": "2026-09-23T15:30:00+09:00", "marketStatus": "CLOSE"}]}).encode()
    # SK hynix's own KRX sessions (Yahoo 000660.KS): 31 finished days alternating ±1.5%, opens halfway
    days, d = [], dt.date(2026, 9, 23)
    while len(days) < 31:
        if d.weekday() < 5: days.append(d)
        d -= dt.timedelta(days=1)
    days.reverse()
    yclose = [1300000 * (1.03 if i % 2 else 1.0) for i in range(31)]
    yopen = [yclose[0]] + [math.sqrt(a * b) for a, b in zip(yclose, yclose[1:])]
    ystamps = [int(dt.datetime(x.year, x.month, x.day, 9, tzinfo=kst).timestamp()) for x in days]
    yahoo = json.dumps({"chart": {"result": [{"meta": {"gmtoffset": 32400}, "timestamp": ystamps,
                                              "indicators": {"quote": [{"open": yopen, "close": yclose}]}}]}}).encode()
    async def fake_get(url, timeout=15, headers=None):
        if "000660.KS" in url and "range=3mo" in url: return yahoo
        if "index/KOSPI" in url: return kospi_json
        if "index/KPI200" in url: return kospi_json.replace(b"7,080.92", b"1,126.12")
        raise m.RemoteError("skip")
    m.http_json = fake_json; m.http_get = fake_get
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "SKHYNIXUSDT", "HSI_FUTURES": "off",
                             "FX_RATES": "KRW=1390", "PROB_VOL": "KOSPI=3.022993", "ALERT_THRESHOLD_PCT": "0.3", "MIN_ALERT_GAP_SECONDS": "0"})
    store0 = None
    store = m.Store(":memory:"); tg = FakeTelegram(); bot = m.Bot(cfg, store, FakeMarket(cfg), tg)
    krm = m.STOCK_MARKETS["kr"]
    bot.stocks.closes["SKHYNIXUSDT"] = m.StockMarket.baseline(m.StockTicker("kr", "000660"), krm, "Naver", dt.date(2026, 9, 23), D("1857000"), D("1841000"))
    store.put("subscriptions", {"1:0": {"chat": 1, "thread": 0, "active": True}})
    await bot.one_cycle()
    alert = [x for x in tg.sent if "下跌超过 0.3%" in x]; assert alert, tg.sent
    assert "🎲 09-28收 涨 <b>" in alert[0] and alert[0].index("🎲") < alert[0].index("📝"), alert[0]
    close_ms = kr(2026, 9, 23, 15, 30)
    assert bot.anchors["SKHYNIXUSDT"] == (close_ms, D("1350")), bot.anchors
    assert bot.anchors["KOSPI"] == (close_ms, D("1126.60")) and "candleSnapshot" in hl_calls, bot.anchors
    assert "SKHYNIXUSDT" in bot.vols.estimates and bot.vols.estimates["SKHYNIXUSDT"][1:] == (30, "Yahoo日K"), bot.vols.estimates
    assert abs(bot.vols.shares["SKHYNIXUSDT"][0] - 0.5) < 1e-6  # gap and session split like the indices
    assert store.get("anchor:KOSPI") == [close_ms, "1126.60", "15:30 一分钟K"]  # persisted for restarts
    now = bot.market.now_ms()
    bot.hl.quotes["KR200"] = dataclasses.replace(bot.hl.quotes["KR200"], fetched_ms=now - 30_000)  # pin to the fake clock
    ko = bot.kospi_odds(bot.market.now_ms())
    assert isinstance(ko, m.CloseOdds) and ko.target == dt.date(2026, 9, 28) and f"{ko.fair_up * 100:.1f}" == "28.2", ko
    co = bot.contract_odds("SKHYNIXUSDT", D("1340"), bot.market.now_ms())
    assert isinstance(co, m.CloseOdds) and co.unit == "KRW" and abs(float(co.effective) - 1857000 * 1340 / 1350) < 1e-6 and co.target == dt.date(2026, 9, 28), co
    assert "币安 1,340 / 收盘时刻 1,350 → -0.741%" in co.proxy_note
    # /status rows
    tg.sent.clear(); await bot.process_message({"text": "/status", "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
    st = tg.sent[-1]
    assert "🎲 KOSPI 09-28收 涨 <b>28.2¢</b>｜跌 <b>71.8¢</b>（有效 6,958.67·σ 3.02%）" in st, st
    assert "└ 🎲 09-28收 涨 <b>" in st or "├ 🎲 09-28收 涨 <b>" in st, st
    # /prob detail
    tg.sent.clear(); await bot.process_message({"text": "/prob", "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
    pr = tg.sent[-1]
    assert "<b>📍 KOSPI</b>" in pr and "参考收盘 <b>7,080.92</b>（09-23 收盘）→ 目标 09-28 收盘" in pr and "σ 日 3.02%（PROB_VOL 手动设定）× √1.000 = 3.02%｜z -0.576" in pr, pr
    assert "HL KR200 标记价 1,107.15 / 收盘时刻 1,126.6 → -1.726% × β 1（暂定，未校准）·盘后样本 0 日，满 5 日起自动回归（KOSPI200 代理）" in pr and "公平价 涨 <b>28.2¢</b> / 跌 <b>71.8¢</b>" in pr, pr
    assert "<b>📍 SK 海力士｜SKHYNIXUSDT</b>" in pr and "参考收盘 <b>1,857,000 KRW</b>（09-23 14:30·Naver）" in pr and "Yahoo日K 30 日" in pr, pr
    assert "📍 恒生指数" not in pr  # HSI disabled
    # 1.117.0: KOSPI's β is fitted from the bot's own after-hours record like the A50 one (proxy_beta: the slope over the closed target
    # days, blended with KOSPI_BETA as 10 pseudo-days); KOSPI_BETA_DYNAMIC=off keeps the configured β
    now_ms = bot.market.now_ms()
    assert bot.proxy_beta("KOSPI", 1.0, now_ms) == (1.0, "β 1（暂定，未校准）·盘后样本 0 日，满 5 日起自动回归")
    for i, mv in enumerate((0.004, -0.006, 0.01, 0.002, -0.011, 0.007)):  # 6 target days whose close moved 0.7 × the KR200 move
        day = (dt.date(2026, 8, 4) + dt.timedelta(days=i)).isoformat()
        store.put(f"pred:KOSPI:{now_ms - (20 - i) * 86_400_000}", {"key": "KOSPI", "target": day, "mode": "盘后", "ref_raw": 7000.0, "ref": 7000.0, "move": mv, "R": 1.0, "beta": 1.0})
        store.put(f"outcome:KOSPI:{day}", 7000.0 * math.exp(0.7 * mv))
    bot.beta_cache.clear()
    beta, note = bot.proxy_beta("KOSPI", 1.0, now_ms)
    assert abs(beta - (6 * 0.7 + 10 * 1.0) / 16) < 1e-9 and note == "β 0.89（近 6 日盘后回归 0.70，与先验 1 按 10 日权重合成）", (beta, note)
    ko = bot.kospi_odds(now_ms)
    assert isinstance(ko, m.CloseOdds) and ko.beta == beta and "→ -1.726% × β 0.89（近 6 日盘后回归 0.70，与先验 1 按 10 日权重合成）（KOSPI200 代理）" in ko.proxy_note, ko.proxy_note
    assert abs(float(ko.effective) - 7080.92 * math.exp(beta * math.log(1107.15 / 1126.6))) < 1e-6, ko.effective
    kept_cfg, bot.config = bot.config, dataclasses.replace(bot.config, kospi_beta_dynamic=False, kospi_beta=0.9)
    fixed = bot.kospi_odds(now_ms)
    assert fixed.beta == 0.9 and "× β 0.9（KOSPI_BETA 固定）（KOSPI200 代理）" in fixed.proxy_note, fixed.proxy_note
    bot.config = kept_cfg
    store.delete_keys([k for k, _ in store.items("pred:KOSPI:")] + [k for k, _ in store.items("outcome:KOSPI:")]); bot.beta_cache.clear()
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_BETA_DYNAMIC": "off"}).kospi_beta_dynamic is False and bot.config.kospi_beta_dynamic is True
    # --- KR200 anchor: restart, 5-minute fallback, recorded mark, never the KOSPI200 cash level ---------
    k, hl = bot.kospi.quote, bot.hl.quotes["KR200"]
    async def no_candles(url, payload=None, timeout=15): raise m.RemoteError("HTTP 500: 接口请求失败")
    m.http_json = no_candles
    bot2 = m.Bot(cfg, store, FakeMarket(cfg), FakeTelegram()); bot2.kospi.quote = k; bot2.hl.quotes["KR200"] = hl
    await bot2.kospi_anchor(k, hl)  # restart mid-holiday: the saved anchor is used, HL is not asked
    assert bot2.anchors["KOSPI"] == (close_ms, D("1126.60")) and bot2.kospi_anchor_note == "15:30 一分钟K"
    five = []
    async def only_5m(url, payload=None, timeout=15):
        five.append(payload["req"]["interval"])
        if payload["req"]["interval"] == "1m": return []  # older than HL's 5,000 one-minute candles
        t = payload["req"]["endTime"]; return [{"t": t - 300000, "c": "1126.40"}]
    m.http_json = only_5m
    bot3 = m.Bot(cfg, m.Store(":memory:"), FakeMarket(cfg), FakeTelegram()); bot3.kospi.quote = k; bot3.hl.quotes["KR200"] = hl
    await bot3.kospi_anchor(k, hl)
    assert five == ["1m", "5m"] and bot3.anchors["KOSPI"] == (close_ms, D("1126.40")) and bot3.kospi_anchor_note == "15:30 五分钟K"
    o3 = bot3.kospi_odds(now); assert isinstance(o3, m.CloseOdds) and "/ 15:30 五分钟K 1,126.4" in o3.proxy_note, o3.proxy_note
    m.http_json = no_candles
    bot4 = m.Bot(cfg, m.Store(":memory:"), FakeMarket(cfg), FakeTelegram()); bot4.kospi.quote = k; bot4.hl.quotes["KR200"] = hl
    bot4.kospi.quote200 = k  # a KOSPI200 cash level is available but must not stand in for the perp anchor
    await bot4.kospi_anchor(k, hl)
    msg = bot4.kospi_odds(now)
    assert isinstance(msg, str) and "缺少 HL KR200 在 09-23 15:30 的同源锚点" in msg and "HTTP 500" in msg, msg
    # 1.74.0: in the first two minutes after the open a KOSPI level still equal to the previous close is no print yet
    kbot = m.Bot(cfg, m.Store(":memory:"), FakeMarket(cfg), FakeTelegram())
    kbot.kospi.quote = m.IndexQuote("KOSPI", D("3400"), D("3400"), None, None, None, kr(2026, 9, 28, 9, 0), "Naver")
    assert kbot.kospi_odds(kr(2026, 9, 28, 9, 1)) == "KOSPI 开盘头两分钟仍等于昨收，视为尚未开出，暂不输出新概率"
    assert isinstance(kbot.kospi_odds(kr(2026, 9, 28, 9, 3)), m.CloseOdds), kbot.kospi_odds(kr(2026, 9, 28, 9, 3))
    kbot.kospi.quote = m.IndexQuote("KOSPI", D("3390"), D("3400"), None, None, None, kr(2026, 9, 28, 9, 0), "Naver")
    assert isinstance(kbot.kospi_odds(kr(2026, 9, 28, 9, 1)), m.CloseOdds), kbot.kospi_odds(kr(2026, 9, 28, 9, 1))
    # 1.75.0: an index unchanged for a quarter hour of the session is a market that is not trading (an outage, a circuit
    # breaker), whatever the feed's clock says; the level was first seen at 09:01 KST (08:01 Beijing)
    kbot.kospi.quote = m.IndexQuote("KOSPI", D("3390"), D("3400"), None, None, None, kr(2026, 9, 28, 9, 16), "Naver")
    assert isinstance(kbot.kospi_odds(kr(2026, 9, 28, 9, 16)), m.CloseOdds)  # a quarter hour exactly: not yet
    kbot.kospi.quote = m.IndexQuote("KOSPI", D("3390"), D("3400"), None, None, None, kr(2026, 9, 28, 9, 17), "Naver")
    assert kbot.kospi_odds(kr(2026, 9, 28, 9, 17)) == "KOSPI 现货 09-28 08:01 起已 15 分钟没有变动，视为临时休市或行情中断，暂不输出新概率", kbot.kospi_odds(kr(2026, 9, 28, 9, 17))
    kbot.kospi.quote = m.IndexQuote("KOSPI", D("3391"), D("3400"), None, None, None, kr(2026, 9, 28, 9, 17), "Naver")
    assert isinstance(kbot.kospi_odds(kr(2026, 9, 28, 9, 17)), m.CloseOdds)  # it moved: a level again
    bot5 = m.Bot(cfg, m.Store(":memory:"), FakeMarket(cfg), FakeTelegram()); bot5.kospi.quote = k
    at_close = dataclasses.replace(hl, mark=D("1126.9"), fetched_ms=close_ms + 20_000)
    await bot5.kospi_anchor(k, at_close)  # the live mark seen right after the close is recorded ...
    bot5.anchors.clear(); bot5.retry_ok = lambda key, every=60: True
    await bot5.kospi_anchor(k, hl)          # ... and used when the candles are gone
    assert bot5.anchors["KOSPI"] == (close_ms, D("1126.9")) and bot5.kospi_anchor_note == "15:30 后两分钟内实时价近似"
    # a stale HL mark (refresh failing) gives no new probability
    bot.hl.quotes["KR200"] = dataclasses.replace(hl, fetched_ms=now - 11 * 60_000)
    assert "HL KR200 报价已超 10 分钟未更新" in bot.kospi_odds(now)
    bot.hl.quotes["KR200"] = hl
    # before the open (1.65.2) Naver stamps its quote with the day while the figure is still the last close: the odds
    # stay, against that close and its anchor, instead of "基准停在今天"
    pre = kr(2026, 9, 28, 8, 21)
    bot.kospi.quote = dataclasses.replace(k, quoted_ms=pre)
    bot.hl.quotes["KR200"] = dataclasses.replace(hl, fetched_ms=pre - 5_000)
    po = bot.kospi_odds(pre)
    assert isinstance(po, m.CloseOdds) and po.target == dt.date(2026, 9, 28) and po.mode == "盘后" and f"{po.fair_up * 100:.1f}" == "28.2", po
    assert "基准停在" in bot.kospi_odds(kr(2026, 9, 28, 9, 30)) or isinstance(bot.kospi_odds(kr(2026, 9, 28, 9, 30)), str)  # in session, a pre-open print is not today's: no odds from it
    bot.kospi.quote, bot.hl.quotes["KR200"] = k, hl
    diag = "\n".join(bot.diag_state(now))
    assert "KR200 锚点：1,126.6 @" in diag and "（15:30 一分钟K·HL）" in diag and "KOSPI 波动率：3.02%（PROB_VOL 手动设定）" in diag, diag
    assert "KOSPI 概率：涨 28.2¢" in diag, diag
    # missing anchor / stale reference are explained instead of guessed
    bot.anchors.pop("SKHYNIXUSDT")
    assert bot.contract_odds("SKHYNIXUSDT", D("1340"), bot.market.now_ms()) == "等待币安在收盘时刻的价格"
    assert bot.odds_row("等待币安在收盘时刻的价格") == "🎲 概率暂缺：等待币安在收盘时刻的价格"
    bot.config = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "SKHYNIXUSDT", "PROBABILITY": "off"})
    assert bot.contract_odds("SKHYNIXUSDT", D("1340"), 0) is None and bot.kospi_odds(0) is None
    print("PROB_OK")

# --- HSI: night session anchored to the day-session close ------------------------------------------
async def hsi():
    class FakeTelegram:
        async def call(self, *a, **k): return True
        async def send(self, *a, **k): pass
    class FakeMarket:
        def __init__(self): self.config = None
        def now_ms(self): return bj(2026, 9, 25, 21, 0)
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "HK0625USDT", "PROB_VOL": "HSI=0.979369"})
    bot = m.Bot(cfg, m.Store(":memory:"), FakeMarket(), FakeTelegram())
    now = bj(2026, 9, 25, 21, 0)
    bot.hsi.quote = m.FuturesQuote("恒指期货(09/2026)夜市", D("24501"), D("24504"), None, None, None, bj(2026, 9, 25, 20, 59), "etnet", D("24510.09"), "etnet", D("24760"))
    o = bot.hsi_odds(now)
    # no print was recorded at the 16:10 cash close (e.g. a restart): the night's 前收市 (16:30 day close) stands in, labelled
    assert isinstance(o, m.CloseOdds) and f"{o.fair_up * 100:.1f}" == "49.5" and o.target == dt.date(2026, 9, 28) and "日市 16:30 收市（近似" in o.proxy_note, o
    assert o.warn and "24,504" in o.proxy_note, o
    # between the day close and the night open (17:00 since 2026-07-20 — 1.155.11; 17:15 before), still without a 16:10 print:
    # the 16:30 close, approximate → 50/50, no advice
    bot.hsi.quote = m.FuturesQuote("恒指期货(09/2026)日市", D("24527"), D("24691"), None, None, None, bj(2026, 9, 25, 16, 29), "etnet", D("24510.09"), "etnet", D("24760"))
    o = bot.hsi_odds(bj(2026, 9, 25, 16, 50)); assert abs(o.fair_up - 0.5) < 1e-9 and o.effective == D("24510.09") and o.warn, o
    # with the 16:10 print recorded, the 16:10–16:30 move counts: 24,527 vs 24,410 at the cash close
    bot.store.put("anchor:HSI", [bj(2026, 9, 25, 16, 10), "24410", "16:10 现货收市时", "09/2026", bj(2026, 9, 25, 16, 10)])
    o = bot.hsi_odds(bj(2026, 9, 25, 16, 50))
    assert abs(float(o.effective) - 24510.09 * 24527 / 24410) < 1e-6 and 0.65 < o.fair_up < 0.72 and not o.warn, o
    bot.store.delete_prefix("anchor:HSI")
    # cash session: live index against yesterday's close, remaining time shrinks
    bot.hsi.quote = m.FuturesQuote("x", D("24600"), D("24691"), None, None, None, bj(2026, 9, 28, 10, 0), "etnet", D("24600"), "etnet", D("24510.09"))
    o = bot.hsi_odds(bj(2026, 9, 28, 10, 0))
    assert o.ref == D("24510.09") and o.effective == D("24600") and o.target == dt.date(2026, 9, 28) and abs(o.remaining - 300 / 330) < 1e-9 and o.fair_up > 0.5, o
    assert o.ref_note == "09-25 收盘" and abs(o.sigma_daily - 0.00979369 * math.sqrt(0.55)) < 1e-12 and "盘中按先验取 55% 方差" in o.sigma_note, o  # no open data: the prior share (1.70.0)
    bot.vols.shares["HSI"] = (0.64, 39)
    o = bot.hsi_odds(bj(2026, 9, 28, 10, 0)); assert abs(o.sigma_daily - 0.00979369 * 0.8) < 1e-12 and "盘中取 64% 方差" in o.sigma_note, o
    bot.hsi.quote = m.FuturesQuote("恒指期货(09/2026)夜市", D("24501"), D("24504"), None, None, None, bj(2026, 9, 25, 20, 59), "etnet", D("24510.09"), "etnet", D("24760"))
    assert bot.hsi_odds(now).sigma_daily == 0.00979369  # after hours the next opening gap is still ahead: full σ
    # 1.70.0: the index history falls back to Yahoo when Tencent fails; a window whose sources all fail is retried in 10 minutes
    days = []
    d = dt.date(2026, 9, 24)
    while len(days) < 45:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    days.reverse()
    hk = dt.timezone(dt.timedelta(hours=8))
    stamps = [int(dt.datetime(x.year, x.month, x.day, 9, 30, tzinfo=hk).timestamp()) for x in days]
    yahoo = {"chart": {"result": [{"meta": {"gmtoffset": 28800}, "timestamp": stamps,
                                   "indicators": {"quote": [{"open": [24000 + 10 * i for i in range(45)],
                                                             "close": [24000 + 10 * i + (5 if i % 2 else -5) for i in range(45)]}]}}]}}
    calls = []

    async def fake_fetch(url, headers=None, *a, **k):
        calls.append(url)
        if "finance.yahoo.com" in url and "%5EHSI" in url:
            return json.dumps(yahoo).encode()
        raise m.RemoteError("网络错误 (TimeoutError)")
    saved_fetch, m.fetch_source = m.fetch_source, fake_fetch
    override = bot.vols.overrides.pop("HSI")  # PROB_VOL pins σ and skips the history: the read is for a bot without it
    try:
        for table in (bot.vols.estimates, bot.vols.shares, bot.vols.refreshed, bot.vols.errors):
            table.pop("HSI", None)
        await bot.refresh_odds_inputs(now)
        assert bot.vols.estimates["HSI"][1:] == (40, "指数日K") and "HSI" in bot.vols.shares and "HSI" not in bot.vols.errors, (bot.vols.estimates, bot.vols.errors)
        assert any("hkHSI" in u for u in calls) and any("%5EHSI" in u for u in calls), calls
        assert bot.store.get("vol:HSI")["source"] == "指数日K" and len(bot.store.get("vol:HSI")["closes"]) == 41
        bot.vols.refreshed.pop("HSI", None)

        async def all_fail(url, *a, **k):
            raise m.RemoteError("网络错误 (TimeoutError)")
        m.fetch_source = all_fail
        await bot.refresh_odds_inputs(now)
        assert bot.vols.estimates["HSI"][1] == 40 and "tencent: 网络错误" in bot.vols.errors["HSI"] and "yahoo: 网络错误" in bot.vols.errors["HSI"], bot.vols.errors
        assert not bot.vols.due("HSI") and m.time.monotonic() - bot.vols.refreshed["HSI"] > bot.vols.REFRESH_SECONDS - m.VOL_RETRY_SECONDS - 1, "again in 10 minutes"
    finally:
        m.fetch_source = saved_fetch
        bot.vols.overrides["HSI"] = override
    print("HSI_PROB_OK")
asyncio.run(run()); asyncio.run(hsi())
