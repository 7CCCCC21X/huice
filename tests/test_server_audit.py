"""1.154.89 — an outside audit (11-29) of the web server and the probability page's data; what held, fixed:

- J03 journal.json made a list row of every record (100,001 of them) to send 300: the rows are made of the trades listed alone
  (every open one, the latest JOURNAL_HISTORY finished ones), and the totals of each kind, way and of the real orders apart
  are added up from each record's terms worked out once (sim_stat_row / sim_stats_of). Checked here against the 1.154.88 build
  itself (reference_payload, below) on the same records: the same JSON to the byte — ids, order, totals — for the list, every
  record (?all=1) and the whole records (the exports: journal.csv, /export json).
- BE-01 (held since 1.154.82): a card's records under 按市场 since a version (rows=1&since=…) — the moment counted and cached apart.
- UI-P0-10 a NaN or an Infinity anywhere made the answer JSON no browser parses (json.dumps writes them): written as null,
  tried strictly first so a payload without one is written once, as before, to the byte (web_json).
- UI-P1-13 a cached body's gzip is kept with it and gone with it (a body never compressed twice; data.json no longer wipes the
  review page's), and a large one is compressed on threads of its own, never on the event loop.
- UI-P0-08 the event stream compared its whole body — clock and all — and sent every open page the same cards once a second:
  the cards' figures alone are compared now; when nothing changes, a beat (an event the page sees) every STREAM_PING_SECONDS.
- BE-02 a thin book's ten levels were all the page got: it priced a $100 buy on them and framed the edge red. A side's levels go
  on while those sent are worth less than PREDICT_PAGE_DEPTH_USD; "more" says the server holds more than were sent.
- BE-03 sim_stats counted as open the filled records alone while open_cost summed the part-filled resting ones too: 持仓 0 笔（$25）.

Optional: SERVER_AUDIT_BENCH=100001 python tests/test_server_audit.py — the cold build of journal.json and ?all=1 with that many
finished records, the 1.154.88 build's beside it (reference_payload), and the bodies compared.

Run: python tests/test_server_audit.py
"""
import asyncio
import datetime as dt
import gzip
import json
import os
import pathlib
import random
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(11, 29, 10)
TOKEN = "s" * 24


class Clock:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


def strict(body: bytes):
    """JSON as a browser's JSON.parse reads it: NaN / Infinity are no JSON."""
    def refuse(word):
        raise ValueError(f"not JSON: {word}")
    return json.loads(body.decode("utf-8"), parse_constant=refuse)


def make_bot(env: dict | None = None) -> "m.Bot":
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                             "SIM_MARKETS": "all", **(env or {})})
    bot = m.Bot(cfg, m.Store(":memory:"), Clock(NOW), None)
    bot.sim_markets = lambda now: []
    return bot


ITEMS = [("恒生指数", "close", "HSI", {"key": "HSI", "target": "2026-11-27", "line": 24600.0}),
         ("KOSPI", "close", "KOSPI", {"key": "KOSPI", "target": "2026-11-26", "line": 3300.0}),
         ("BTC 15分涨跌 10:00–10:15", "updown", "BTC-15M", {"window": True, "start": 1}),
         ("BTC 日涨跌 11-27", "updown", "BTC-DAY", {}),
         ("ETH 先触 1k/3k", "touch", "ETH-TOUCH", {}),
         ("BTC 10月价格", "range", "BTC-RANGE", {}),
         ("$牛来 市值", "ladder", "NIULAI", {}),
         ("HYPE 反超 SOL", "flip", "HYPE-SOL", {})]


def records(n: int, seed: int = 11, open_n: int | None = None) -> list[tuple[str, dict]]:
    """``n`` paper records of every kind, status and way — real orders, markouts, fills, part-filled resting ones, equal order
    times (the sort's ties) — spread over the last month. ``open_n``: that many open (resting, filled) ones at the end, every
    other one finished (the audit's case: 100,001 finished records); else any record may be open."""
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        item, kind, key, settle = ITEMS[i % len(ITEMS)]
        opened = NOW - rnd.randint(0, 30 * 86_400_000) // 1000 * 1000
        if i % 17 == 0 and out:
            opened = out[-1][1]["opened"]  # (a tie: the order among equals is the records' own)
        maker, price = i % 3 == 0, round(0.05 + rnd.random() * 0.9, 2)
        order = float(rnd.choice([10, 25, 50, 100]))
        status = rnd.choice(["settled"] * 6 + ["expired", "cancelled", "resting", "filled"])
        if open_n is not None:
            status = rnd.choice(["resting", "filled"]) if i >= n - open_n else rnd.choice(["settled"] * 6 + ["expired", "cancelled"])
        shares = order if status in {"settled", "filled"} else 0.0
        if status == "resting" and maker and i % 2:
            shares = order / 4  # part-filled, still resting
        fair = min(0.99, price + rnd.random() * 0.2)
        t = {"market": f"{key.lower()}-{i}", "slug": f"{key.lower()}-{i}", "item": item, "kind": kind, "key": key,
             "side": "up" if i % 2 else "down", "label": ("挂" if maker else "吃") + ("涨" if i % 2 else "跌"), "maker": maker,
             "fair": fair, "signal": fair - price, "opened": opened, "settle": dict(settle), "price": price, "shares": shares,
             "order": order, "status": status, "edge": fair - price, "fill_fair": fair - 0.01,
             "payout": rnd.choice([0.0, 1.0, 1.0, 0.5]) if status == "settled" else 0.0, "note": "x",
             "confirm": rnd.choice(["confirmed", "mismatch", ""]), "version": {"code": f"1.154.{80 + i % 9}"}}
        if status in {"settled", "filled"} or shares:
            t["filled"] = opened + 1000
            t["fills"] = [{"at": opened + 1000, "shares": shares, "fair": fair - 0.02, **({"judged": fair - 0.03} if i % 4 == 0 else {})}]
        if status == "settled":
            t["settled"] = opened + 3_600_000
        if i % 5 == 0:
            t["markout"] = {"1m": {"at": opened + 60_000, "mid": price + 0.01, "move": 0.01 * (i % 3 - 1), "fair_move": 0.002},
                            **({"5m": {"at": opened + 300_000, "mid": None, "move": 0.0}} if i % 2 else {})}
        if i % 7 == 0:
            t["live"] = {"state": "done", "order_id": f"0x{i:06x}", "want": {"limit": price},
                         "events": [{"at": opened + 500, "what": "placed"}]}
        if i % 13 == 0:
            t["driver"], t["driver_name"] = f"D{i % 3}", f"驱动 {i % 3}"
        out.append((f"{t['market']}|{t['side']}|{'挂' if maker else '吃'}", t))
    return out


def fill(bot, n: int, seed: int = 11, open_n: int | None = None) -> None:
    bot.store.put_many((f"sim:{tid}", t) for tid, t in records(n, seed, open_n))


def reference_payload(self, full: bool = False, history: int | None = None) -> dict:
    """Bot.journal_payload as 1.154.88 built it (a3a2791): every record made into a row, the rows not listed thrown away; every
    total its own walk of the records (sim_stats). The J03 check's yardstick."""
    S = m
    now_ms = self.market.now_ms()
    trades = sorted(self.sim_trades().items(), key=lambda kv: kv[1].get("opened", 0), reverse=True)
    values = [t for _, t in trades]
    real = [t for t in values if isinstance(t.get("live"), dict)]
    markets = {}
    if any(t["status"] in {"resting", "filled"} for t in values):
        try:
            markets = {mk.market: mk for mk in self.sim_markets(now_ms)}
        except Exception:
            pass
    rows = [self.journal_row(tid, t, markets.get(t["market"]), now_ms, full) for tid, t in trades]
    marks = self.sim_marks(markets, now_ms)
    totals = S.summary_of(values, marks)
    limit = self.JOURNAL_HISTORY if history is None else int(history)
    shown = rows
    if limit > 0:
        kept = {r["id"] for r in [r for r in rows if r["status"] not in {"resting", "filled"}][:limit]}
        shown = [r for r in rows if r["status"] in {"resting", "filled"} or r["id"] in kept]

    def part(trades, marks):
        held = S.summary_of([t for t in trades if t.get("status") in {"filled", "resting"}], marks)
        # 1.155.10 (outside audits, 12-04: A §4 平 vs 赢): a part's settled records won / lost / even by their P&L's sign, as the
        # pre-open mode's and the rule taker's parts beside it on the live tiles count theirs
        pnls = lambda ts: [(t["payout"] - t["price"]) * t["shares"] for t in ts if t["status"] == "settled"]
        signs = lambda ts: {"wins": sum(x > 1e-9 for x in pnls(ts)), "losses": sum(x < -1e-9 for x in pnls(ts)), "ties": sum(abs(x) <= 1e-9 for x in pnls(ts))}
        today = dt.datetime.fromtimestamp(now_ms / 1000, S.BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
        since = {"今天": int(today.timestamp() * 1000), "近 7 天": int((today - dt.timedelta(days=6)).timestamp() * 1000)}
        done = [t for t in trades if t["status"] == "settled" and t.get("settled")]
        return {"total": {**S.sim_stats(trades), **signs(trades)},
                "recent": [{"name": name, **stats, **signs([t for t in done if int(t["settled"]) >= since[name]])}
                           for name, stats in self.sim_recent_stats(trades).items()],
                "unrealized": held["unrealized"], "marked": held["marked"]}
    return {"version": S.VERSION, "server_ms": now_ms, "generated_at": S.stamp(now_ms) + "（北京时间）",
            "enabled": self.config.sim and self.config.predict, "mode": "paper",
            "live_mode": str(getattr(self.config, "live_mode", "off") or "off"), "edge": self.config.sim_edge,
            "color_style": self.config.color_style,  # (1.154.89, D02 — the review page's colours: the one new key, where journal_payload has it)
            "shares": self.config.sim_shares, "ways": S.sim_scope(self.config)[0], "scope": S.sim_scope(self.config)[1],
            "total": S.sim_stats(values),
            "recent": [{"name": name, **stats} for name, stats in self.sim_recent_stats().items()],
            "kinds": [{"key": kind, "name": name, **S.sim_stats([t for t in values if t["kind"] == kind])}
                      for kind, name in S.SIM_KINDS.items() if any(t["kind"] == kind for t in values)],
            "modes": [{"name": name, **S.sim_stats([t for t in values if t["maker"] == maker])}
                      for name, maker in (("挂单", True), ("吃单", False)) if any(t["maker"] == maker for t in values)],
            "groups": S.sim_groups(values), "sources": S.sim_sources(values), "blocks": S.sim_blocks_marked(self.sim_blocks(), values),  # (1.155.50: "went")
            "versions": self.version_starts(),
            "summary": self.summary_rows(values, marks),
            "analysis": self.sim_analysis(values, marks),
            "unrealized": totals["unrealized"], "marked": totals["marked"],
            **({"real": part(real, marks), "paper": part([t for t in values if not isinstance(t.get("live"), dict)], marks)} if real else {}),
            "real_more": self.real_more(now_ms),  # (1.155.2 — the tiles' real money beside the model trader's: the one more new key, where journal_payload has it)
            "group_cap": self.config.sim_group_usd, "history": limit, "more": len(rows) - len(shown), "trades": shown}


def as_json(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")


# --- J03: the rows of the trades listed alone; the same bytes as 1.154.88 ----------------------------------------------------------
bot = make_bot()
fill(bot, 1500)
calls = {"n": 0}
plain_row = bot.journal_row
bot.journal_row = lambda *a: (calls.__setitem__("n", calls["n"] + 1), plain_row(*a))[1]
values = list(bot.sim_trades().values())
open_n = sum(t["status"] in {"resting", "filled"} for t in values)
finished = len(values) - open_n
assert finished > m.Bot.JOURNAL_HISTORY and open_n > 0 and sum(isinstance(t.get("live"), dict) for t in values) > 0
for history in (None, 5, 0):
    calls["n"] = 0
    mine = bot.journal_payload(history=history)
    made = calls["n"]
    calls["n"] = 0
    theirs = reference_payload(bot, history=history)
    assert as_json(mine) == as_json(theirs), history  # the very same answer: ids, order, totals, every table
    listed = len(theirs["trades"])
    assert made == listed and calls["n"] == len(values), (history, made, listed)  # 1.154.88: a row for every record
    if history is None:
        assert listed == open_n + m.Bot.JOURNAL_HISTORY and mine["more"] == finished - m.Bot.JOURNAL_HISTORY, (listed, mine["more"])
# the exports: every whole record (journal.json?full=1, /export json) and journal.csv — the same as 1.154.88's
assert as_json(bot.journal_payload(full=True, history=0)) == as_json(reference_payload(bot, full=True, history=0))
csv_now = bot.journal_csv()
bot.journal_payload = lambda full=False, history=None: reference_payload(bot, full, history)
assert bot.journal_csv() == csv_now and csv_now.count("\n") == len(values) + 1
del bot.journal_payload
# the route: the list is the same body before and after (cached as before), ?all=1 every record
web = m.WebServer(bot, 0, TOKEN)
st, ctype, body = web.journal_json("")
assert st == 200 and body == m.web_json(reference_payload(bot))[0] and web.cache["journal.json"][1] is body
st, _, every = web.journal_json("all=1")
assert st == 200 and len(json.loads(every)["trades"]) == len(values) and json.loads(every)["more"] == 0
# the real orders' and the paper records' tiles (1.154.82): the same as summed record by record
assert as_json(bot.journal_payload()["real"]) == as_json(reference_payload(bot)["real"])
bot.journal_row = plain_row

# --- BE-03: a part-filled resting order is a position held (sim_stats, sim_stats_of and summary_of alike) -------------------------
part = {"status": "resting", "maker": True, "price": 1.0, "shares": 25.0, "order": 100.0, "kind": "close", "edge": 0.1, "opened": NOW,
        "market": "p", "side": "up", "payout": 0.0, "fair": 0.6}
s = m.sim_stats([part])
assert (s["open"], s["open_cost"], s["resting"], s["partial"]) == (1, 25.0, 1, 1), s  # was 持仓 0 笔（$25.00）
assert m.sim_stats_of([m.sim_stat_row(part)]) == s and m.summary_of([part])["open"] == 1
assert m.sim_stats([{**part, "shares": 0.0}])["open"] == 0 and m.sim_stats([{**part, "status": "filled", "shares": 100.0}])["open"] == 1
assert as_json(m.sim_stats(values)) == as_json(m.sim_stats_of([m.sim_stat_row(t) for t in values]))  # to the last digit
held = [t for t in values if t["status"] in {"filled", "resting"} and float(t.get("shares") or 0) > 0]
assert m.sim_stats(values)["open"] == len(held) == m.summary_of(values)["open"]

# --- BE-01: a card's records since a version (held since 1.154.82): counted from that moment, cached apart --------------------------
since = BJ(11, 27, 23, 30)
card = "恒生指数"
mine = [t for t in values if m.card_of(t) == card]
ask = lambda q: json.loads(web.route("GET", f"/p/{TOKEN}/journal.json", q)[2])
web.CACHE_SECONDS = {}
later = ask(f"rows=1&since={since}&card={card}")
whole = ask(f"rows=1&card={card}")
assert len(whole["trades"]) == len(mine) and len(later["trades"]) == sum(int(t["opened"]) >= since for t in mine) < len(mine)
assert later["from"] == "2026-11-27" and later["to"] == "2026-11-29" and "from" not in whole
web.CACHE_SECONDS = dict(m.WebServer.CACHE_SECONDS)
web.cache.clear()
ask(f"rows=1&since={since}&card={card}")
ask(f"rows=1&since={since + 60_000}&card={card}")
keys = sorted(k for k in web.cache if k.startswith("journal.json?rows"))
assert len(keys) == 2 and all("since=" in k for k in keys), keys
bot.store.close()

# --- UI-P0-10: NaN / Infinity written as null; a payload without one exactly as before, written once ---------------------------------
nan, inf = float("nan"), float("inf")
odd = {"a": 1.5, "b": nan, "c": [inf, -inf, {"d": nan}], "e": (1, nan), nan: "key", "s": "文字", "dec": D("1.20"), "when": dt.date(2026, 11, 29)}
body, patched = m.web_json(odd)
got = strict(body)
assert patched and got == {"a": 1.5, "b": None, "c": [None, None, {"d": None}], "e": [1, None], "null": "key", "s": "文字", "dec": "1.20", "when": "2026-11-29"}, got
clean = {"a": [1, 2.5, {"b": "文字", "c": D("3.1")}], "d": None, "e": True}
walks = {"n": 0}
plain_finite = m.finite_json
m.finite_json = lambda v, path=(): (walks.__setitem__("n", walks["n"] + 1), plain_finite(v, path))[1]
assert m.web_json(clean) == (json.dumps(clean, ensure_ascii=False, default=str).encode("utf-8"), False) and walks["n"] == 0  # no second walk
m.web_json(odd)
assert walks["n"] >= 1  # (only when the strict write failed: one walk, its every level)
m.finite_json = plain_finite
loop = []
loop.append(loop)
try:
    m.web_json({"x": loop, "y": nan})
    raise AssertionError("a cycle is no JSON")
except ValueError as error:
    assert "Circular" in str(error)
# every JSON answer of the server: data.json, a record, live.json — and the log says it once
nbot = make_bot()
said = []
nbot.log_limited = lambda key, text, every=60: said.append((key, text))
payload = nbot.odds_payload()
payload["items"].append({"name": "坏卡", "symbol": "BAD", "group": "contract", "fair_up": nan, "move": inf, "predict": {"fair": nan, "bids": [[0.4, inf]]}})
nbot.odds_payload = lambda: payload
nweb = m.WebServer(nbot, 0, TOKEN)
st, _, body = nweb.route("GET", f"/p/{TOKEN}/data.json")
bad = next(i for i in strict(body)["items"] if i["name"] == "坏卡")
assert st == 200 and bad["fair_up"] is None and bad["move"] is None and bad["predict"]["bids"] == [[0.4, None]], bad
assert said and said[0][0] == "web-nan", said
nbot.live_payload = lambda: {"server_ms": NOW, "generated_at": "x", "items": [{"name": "坏卡", "fair_up": nan}]}
live_body, sig = nweb.live_body()
assert strict(live_body)["items"][0]["fair_up"] is None and strict(sig) == {"items": [{"name": "坏卡", "fair_up": None}]}
nbot.store.put("sim:t1", {**part, "fair": nan, "item": "x", "label": "挂涨", "slug": "p"})
st, _, body = nweb.route("GET", f"/p/{TOKEN}/journal.json", "id=t1")
assert st == 200 and strict(body)["trade"]["fair"] is None
nbot.store.close()

# --- BE-02: a thin side goes deeper than ten levels; a deep one says it was cut ---------------------------------------------------------
lv = lambda rows: tuple((D(str(p)), D(str(q))) for p, q in rows)
thin = lv([(0.40 + i / 100, 10) for i in range(15)])        # fifteen levels, $64 in all
deep = lv([(0.40 + i / 200, 500) for i in range(20)])       # $200+ a level
sent, more = m.page_levels(thin, True, 1000.0)
assert len(sent) == 15 and not more and sent[0] == [0.40, 10.0]
sent, more = m.page_levels(deep, True, 1000.0)
assert len(sent) == m.PREDICT_SHOW_DEPTH and more  # (ten worth $2,000+: enough for any buy under $1,000)
sent, more = m.page_levels(lv([(0.95, 50)] * 12), False, 1000.0)  # bids: a No buy at 1 − bid = 5¢ — $2.50 a level
assert len(sent) == 12 and not more
bbot = make_bot()
out = {}
book = m.PredictBook("X", "x", "9", "x", lv([(0.30, 10)] * 3), thin, NOW - 1000, 200)
bbot.book_block(out, book, 0.60, 0.02, 0.0, "", ("涨", "跌"), NOW)
assert len(out["asks"]) == 15 and "more" not in out
server = {e["label"]: e for e in out["edges"]}["吃涨"]
assert server["short"] is True and abs(server["size"] - 150) < 1e-9  # the fifteen levels hold $70.50: the server buys them all — and the page has all fifteen
cut = {}
bbot.book_block(cut, m.PredictBook("X", "x", "9", "x", deep, deep, NOW - 1000, 200), 0.60, 0.02, 0.0, "", ("涨", "跌"), NOW)
assert cut["more"] == [True, True] and len(cut["asks"]) == len(cut["bids"]) == 10, cut.get("more")  # (a No buy at 1 − bid: $250+ a level too)
cut = {}
bbot.book_block(cut, m.PredictBook("X", "x", "9", "x", thin, deep, NOW - 1000, 200), 0.60, 0.02, 0.0, "", ("涨", "跌"), NOW)
assert cut["more"] == [False, True] and len(cut["bids"]) == 15, cut.get("more")
bbot.store.close()


# --- UI-P1-13: a cached body's gzip kept with it, made once, off the event loop when large ------------------------------------------
async def gzip_checks() -> None:
    gbot = make_bot()
    gweb = m.WebServer(gbot, 0, TOKEN)
    made: list[tuple[int, str, int]] = []
    plain_gzip = gzip.compress

    def counted(data, compresslevel=9, **kw):
        made.append((len(data), threading.current_thread().name, compresslevel))
        return plain_gzip(data, compresslevel=compresslevel, **kw)
    gzip.compress = counted
    try:
        big = json.dumps({"trades": [{"id": i, "text": "持仓 " * 20} for i in range(4000)]}, ensure_ascii=False).encode("utf-8")
        assert m.WebServer.GZIP_THREAD_BYTES <= len(big) < m.WebServer.GZIP_FAST_BYTES
        journal = gweb.cached("journal.json", lambda: big)
        for i in range(40):  # data.json and control.json, new every second: the review page's gzip stays
            gweb.cache.pop("data.json", None)
            small = gweb.cached("data.json", lambda: json.dumps({"i": i, "pad": "x" * 600}).encode())
            assert gzip.decompress(await gweb.compress(small)) == small
            assert gzip.decompress(await gweb.compress(journal)) == big
        mine = [x for x in made if x[0] == len(big)]
        assert len(mine) == 1 and mine[0][1].startswith("web-gzip") and mine[0][2] == m.WebServer.GZIP_LEVEL, mine  # once, on its own thread
        assert all(x[1] == threading.current_thread().name for x in made if x[0] != len(big))  # (a small body: inline, as before)
        # gone with its body: replaced, then dropped
        newer = gweb.cache["journal.json"] = (time.monotonic() + 30, big + b" ")
        await gweb.compress(newer[1])
        assert gweb.zips["journal.json"][0] is newer[1] and len([x for x in made if x[0] == len(big)]) == 1
        gweb.cache.pop("journal.json")
        gweb.zips_prune()
        assert "journal.json" not in gweb.zips
        # two requests at once for a body not yet compressed: one compression
        made.clear()
        third = gweb.cached("journal.json", lambda: big + b"  ")
        a, b = await asyncio.gather(gweb.compress(third), gweb.compress(third))
        assert a == b and gzip.decompress(a) == third and len(made) == 1, made
        # a whole history's body (GZIP_FAST_BYTES and more): the fast level, on a thread
        made.clear()
        huge = gweb.cached("journal.json?all", lambda: (b'{"x":"' + b"0123456789abcdef" * (m.WebServer.GZIP_FAST_BYTES // 16 + 1) + b'"}'))
        assert gzip.decompress(await gweb.compress(huge)) == huge and made[0][2] == m.WebServer.GZIP_FAST_LEVEL and made[0][1].startswith("web-gzip")
        # the pages: made once at the start, never again
        made.clear()
        assert await gweb.compress(gweb.pages["page"]) is gweb.gzipped[gweb.pages["page"]] and not made
        # over the wire: the same body unpacked, Content-Length that of the gzip
        port = await gweb.start()
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"GET /p/{TOKEN}/journal.json HTTP/1.1\r\nHost: x\r\nAccept-Encoding: gzip\r\n\r\n".encode())
        await w.drain()
        data = await r.read()
        w.close()
        head, _, payload = data.partition(b"\r\n\r\n")
        assert b"Content-Encoding: gzip" in head and f"Content-Length: {len(payload)}".encode() in head and gzip.decompress(payload) == gweb.cache["journal.json"][1]
        await gweb.stop()
    finally:
        gzip.compress = plain_gzip
        gbot.store.close()


asyncio.run(gzip_checks())


# --- UI-P0-08: the stream sends a change once, its clock aside; a beat (an event) when nothing changes ------------------------------
async def stream_checks() -> None:
    sbot = make_bot()
    state = {"ms": NOW, "price": "24,650"}

    def live():
        state["ms"] += 1000  # the clock moves at every build, as live_payload's does
        return {"server_ms": state["ms"], "generated_at": m.stamp(state["ms"]) + "（北京时间）",
                "items": [{"name": "恒生指数", "symbol": "", "effective": state["price"], "quote_ms": NOW}]}
    sbot.live_payload = live
    sweb = m.WebServer(sbot, 0, TOKEN)
    sweb.CACHE_SECONDS = {**sweb.CACHE_SECONDS, "live.json": 0.0}
    sweb.STREAM_SECONDS, sweb.STREAM_PING_SECONDS = 0.02, 0.3
    port = await sweb.start()
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(f"GET /p/{TOKEN}/events HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    await w.drain()
    await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
    assert await asyncio.wait_for(r.readuntil(b"\n\n"), 5) == b"retry: 2000\n\n"
    events = []

    async def read_for(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                events.append(await asyncio.wait_for(r.readuntil(b"\n\n"), max(0.01, end - time.monotonic())))
            except asyncio.TimeoutError:
                break
    await read_for(1.0)
    lives = [e for e in events if e.startswith(b"event: live\n")]
    beats = [e for e in events if e.startswith(b"event: beat\n")]
    assert len(lives) == 1, [e[:40] for e in events]  # ~50 builds, each with a new clock: one event (was: one a build)
    first = json.loads(lives[0][len(b"event: live\ndata: "):])
    assert first["server_ms"] > NOW and first["generated_at"] and first["items"][0]["effective"] == "24,650"  # the whole body, clock and all
    assert 2 <= len(beats) <= 5 and all(isinstance(json.loads(b[len(b"event: beat\ndata: "):])["server_ms"], int) for b in beats), beats
    events.clear()
    state["price"] = "24,700"  # a card's figure moves: at once
    await read_for(0.25)
    assert [json.loads(e[len(b"event: live\ndata: "):])["items"][0]["effective"] for e in events if e.startswith(b"event: live\n")] == ["24,700"], events
    sbot.stopping.set()
    w.close()
    await sweb.stop()
    sbot.store.close()


asyncio.run(stream_checks())


# --- optional: the cold build with many records, 1.154.88's beside it ---------------------------------------------------------------
if os.environ.get("SERVER_AUDIT_BENCH"):
    n = int(os.environ["SERVER_AUDIT_BENCH"])
    big_bot = make_bot()
    fill(big_bot, n + 12, seed=5, open_n=12)  # (n finished records and a dozen open ones)
    big_bot.sim_trades()
    for query, history in (("", None), ("all=1", 0)):
        bweb = m.WebServer(big_bot, 0, TOKEN)
        began = time.perf_counter()
        body = bweb.journal_json(query)[2]
        mine_s = time.perf_counter() - began
        began = time.perf_counter()
        old = m.web_json(reference_payload(big_bot, history=history))[0]
        old_s = time.perf_counter() - began
        print(f"journal.json?{query or '(list)'} with {n:,} records: {mine_s:.2f} s (1.154.88: {old_s:.2f} s), {len(body):,} bytes, same={body == old}")
        assert body == old
    big_bot.store.close()

print("SERVER_AUDIT_OK")
