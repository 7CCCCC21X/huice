"""1.155.8 — the KOSPI card after hours: priced from the median of three Hyperliquid contracts' moves since the 15:30 close (KR200,
EWY, SK Hynix — each against its own anchor, the latter two in KR200's size: KOSPI_PROXIES), not from KR200's alone.

KR200 trades about $1m a day and on a violent night has stood whole percents from the others (07-30 05:00 KST: −6.65% against
EWY's −0.95%; the open the next morning +0.33%). Checked here: the median itself and what the card says of it; KR200 far from
it said on the card's face, holding nothing back; a contract missing (no quote, an old one, no anchor) → KR200 alone, said,
never a pause; KOSPI_PROXIES=off → the card as it was; each contract's anchor from its own candles, kept across restarts,
never another market's or another close's — the last close's in the hour before the open; a pushed price of either contract
looks at the KOSPI card; the snapshot and /calib's export keep each contract's move; the trade's evidence lists them; the page
shows the remark.

Run: python tests/test_kospi_parts.py
"""
import asyncio
import csv
import datetime as dt
import io
import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
KST = dt.timezone(dt.timedelta(hours=9))
DAY = dt.date(2026, 11, 26)  # a Thursday; the night after it prices Friday's close
CLOSE = m.Bot.kospi_day_close_ms(DAY)
EWY, SKHX = m.kospi_part_key("EWY"), m.kospi_part_key("SKHX")


def kr(mo, d, h, mi, s=0):
    return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)


NOW = kr(11, 27, 2, 0)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


def night(now=NOW, store=None, **env):
    """A bot in the night after DAY's close: KOSPI closed at 5,000, KR200's anchor 1,000 in hand, β 1, σ 2% a day."""
    env = {"SYMBOLS": "SKHYNIXUSDT", "HSI_FUTURES": "off", "SSE_INDEX": "off", "PROB_VOL": "KOSPI=2", "KOSPI_BETA_DYNAMIC": "off",
           "KOSPI_BETA": "1", "PREDICT": "off", **env}
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **env}), store or m.Store(":memory:"), Clock(now), None)
    bot.kospi.quote = m.IndexQuote("KOSPI", D("5000"), D("4990"), None, None, None, kr(11, 26, 15, 30, 20), "Naver", fetched_ms=kr(11, 26, 15, 40))
    bot.kospi.daily[DAY] = D("5000")
    bot.anchors["KOSPI"], bot.kospi_anchor_note = (CLOSE, D("1000")), "15:30 一分钟K"
    return bot


def quote(bot, name, price, age_s=20, now=NOW, mid=True):
    key = "KR200" if name == "KR200" else m.kospi_part_key(name)
    bot.hl.quotes[key] = m.HlQuote(f"xyz:{name}", D(price), None, D(price) if mid else None, None, None, now - age_s * 1000)


def anchor(bot, name, price, note="15:30 一分钟K", close=CLOSE):
    bot.anchors[m.kospi_part_key(name)], bot.kospi_part_notes[name] = (close, D(price)), note


def three(bot, kr200, ewy, skhx, now=NOW):
    """The three contracts quoted (anchors: KR200 1,000, EWY 150, SK Hynix 1,000)."""
    quote(bot, "KR200", kr200, now=now), quote(bot, "EWY", ewy, now=now), quote(bot, "SKHX", skhx, now=now)
    anchor(bot, "EWY", "150"), anchor(bot, "SKHX", "1000")


def settings() -> None:
    """KOSPI_PROXIES: two contracts with their scales, or off; the HL client reads them under keys of their own."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
    assert cfg.kospi_proxies == {"EWY": ("xyz", "EWY", 0.96), "SKHX": ("xyz", "SKHX", 0.64)}, cfg.kospi_proxies
    assert m.hl_markets(cfg)["KOSPI/EWY"] == ("xyz", "EWY") and m.hl_markets(cfg)["KOSPI/SKHX"] == ("xyz", "SKHX") and m.hl_markets(cfg)["KR200"] == ("xyz", "KR200")
    assert m.hl_markets(cfg)["SKHYNIXUSDT"] == ("xyz", "SKHX"), "the contract's own quote stays beside the card's"
    off = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_PROXIES": "off"})
    assert off.kospi_proxies == {} and not [k for k in m.hl_markets(off) if k.startswith("KOSPI/")]
    for env in ({"KOSPI_INDEX": "off"}, {"HL_INDEX": "off"}):  # no KOSPI card, or no KR200 for it: nothing more is read
        assert not [k for k in m.hl_markets(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **env})) if k.startswith("KOSPI/")], env
    own = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_PROXIES": " xyz:ewy*0.9 , smsn*0.7 "})
    assert own.kospi_proxies == {"EWY": ("xyz", "EWY", 0.9), "SMSN": ("", "SMSN", 0.7)}, own.kospi_proxies
    for bad in ("xyz:EWY*0.96", "xyz:EWY*0.96,xyz:SKHX*0.64,xyz:SMSN*0.68", "xyz:EWY*0.96,xyz:KR200*1", "xyz:EWY*0.96,xyz:EWY*0.9",
                "xyz:EWY*0,xyz:SKHX*0.64", "xyz:EWY*abc,xyz:SKHX*0.64", "xyz:EWY*9,xyz:SKHX*0.64", "a:b:c*1,xyz:SKHX*0.64", "xyz:EWY*nan,xyz:SKHX*0.64"):
        try:
            m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_PROXIES": bad})
            raise AssertionError(bad)
        except ValueError as error:
            assert "KOSPI_PROXIES" in str(error), (bad, error)
    assert set(night().hl.tickers) == {"SKHYNIXUSDT", "KR200", EWY, SKHX} and set(night(KOSPI_PROXIES="off").hl.tickers) == {"SKHYNIXUSDT", "KR200"}


def the_median() -> None:
    """The card's proxy move is the middle one of the three; each contract against its own anchor, in KR200's size."""
    bot = night()
    three(bot, "990", "148.2", "985")  # KR200 −1.005% (log), EWY −1.207% × 0.96 = −1.159%, SK Hynix −1.511% × 0.64 = −0.967%: KR200 the middle one
    o = bot.kospi_odds(NOW)
    assert isinstance(o, m.CloseOdds) and o.mode == "盘后" and o.target == dt.date(2026, 11, 27), o
    assert abs(float(o.effective) - 5000 * 0.99) < 1e-6 and abs(o.move - math.log(0.99)) < 1e-12, (o.effective, o.move)
    assert o.proxy_note == ("HL 三合约中间值 -1.000%（KR200 中间价 990 / 收盘时刻 1,000 → -1.000%｜EWY 148.2 / 150 → -1.200% × 0.96 = -1.152%"
                            "｜海力士 985 / 1,000 → -1.500% × 0.64 = -0.963%） × β 1（KOSPI_BETA 固定）（KOSPI200 代理）"), o.proxy_note
    assert o.remark == "" and not o.warn and not o.stale, o
    assert [n for n, _ in o.parts] == ["KR200", "EWY", "SKHX"] and abs(o.parts[0][1] - math.log(0.99)) < 1e-12 \
        and abs(o.parts[1][1] - 0.96 * math.log(148.2 / 150)) < 1e-12 and abs(o.parts[2][1] - 0.64 * math.log(0.985)) < 1e-12, o.parts
    # EWY the middle one: KR200 −2.02%, EWY −1.005% × 0.96 = −0.965%, SK Hynix −1.005% × 0.64 = −0.643% — and KR200 over 1% from it: said
    three(bot, "980", "148.5", "990")
    o = bot.kospi_odds(NOW)
    assert abs(float(o.effective) - 5000 * math.exp(0.96 * math.log(148.5 / 150))) < 1e-6 and abs(o.move - 0.96 * math.log(0.99)) < 1e-12, o.effective
    assert o.remark == "KR200 -2.00% 离另两个合约远（EWY -0.96%·海力士 -0.64%，已折算）：按中间值 -0.96% 定价", o.remark
    assert o.proxy_note.startswith("HL 三合约中间值 -0.960%（KR200 中间价 980 / 收盘时刻 1,000 → -2.000%｜EWY 148.5 / 150 → -1.000% × 0.96 = -0.960%｜"), o.proxy_note
    assert not o.warn and not o.stale, "said, and nothing held back: the card trades on the median"
    assert "ℹ️ KR200 -2.00% 离另两个合约远" in "\n".join(o.detail()) and "⚠️" not in "\n".join(o.detail())
    # SK Hynix the middle one, the other side: KR200 +3%, EWY +0.5% × 0.96, SK Hynix +1.2% × 0.64
    three(bot, "1030", "150.75", "1012")
    o = bot.kospi_odds(NOW)
    assert abs(o.move - 0.64 * math.log(1.012)) < 1e-12 and o.remark.startswith("KR200 +3.00% 离另两个合约远（EWY +0.48%·海力士 +0.77%，已折算）：按中间值 +0.77%"), (o.move, o.remark)
    # just under 1% from the median: priced from it, nothing said (the three always differ a little)
    three(bot, "990.5", "150", "1000")  # KR200 −0.955%, the others flat: the median 0
    o = bot.kospi_odds(NOW)
    assert abs(o.move) < 1e-12 and o.effective == D("5000") and o.remark == "" and o.parts, o
    three(bot, "990", "150", "1000")  # KR200 −1.005%: over the line
    assert bot.kospi_odds(NOW).remark.startswith("KR200 -1.00% 离另两个合约远（EWY +0.00%·海力士 +0.00%，已折算）：按中间值 +0.00%")
    # the line is KR200 against the median, not against either of the others: KR200 −0.50%, SK Hynix −0.60% (the middle one), EWY
    # −2.0% — 1.5% from KR200, and nothing to say: the card stands a tenth of a percent from where KR200 alone would put it
    three(bot, "995", "146.9", "990.6")
    o = bot.kospi_odds(NOW)
    assert abs(o.move - 0.64 * math.log(0.9906)) < 1e-12 and o.remark == "" and o.parts, (o.move, o.remark)
    three(bot, "995", "149.06", "969.2")  # the same with EWY the middle one (−0.60%) and SK Hynix the far one (−2.0%)
    o = bot.kospi_odds(NOW)
    assert abs(o.move - 0.96 * math.log(149.06 / 150)) < 1e-12 and o.remark == "" and o.parts, (o.move, o.remark)
    # the book's mid where there is one (the anchor is a traded candle's close), the mark where there is none: KR200's rule (kr200_price)
    bot.hl.quotes[EWY] = m.HlQuote("xyz:EWY", D("149.9"), None, D("148.5"), None, None, NOW - 20_000)
    o = bot.kospi_odds(NOW)
    assert "EWY 148.5 / 150 → -1.000% × 0.96" in o.proxy_note and abs(o.parts[1][1] - 0.96 * math.log(148.5 / 150)) < 1e-12, o.proxy_note
    assert bot.close_evidence("KOSPI", o, NOW)["sources"][2]["type"] == "中间价"
    bot.hl.quotes[EWY] = m.HlQuote("xyz:EWY", D("149.9"), None, None, None, None, NOW - 20_000)
    o = bot.kospi_odds(NOW)
    assert "EWY 149.9 / 150 →" in o.proxy_note and abs(o.parts[1][1] - 0.96 * math.log(149.9 / 150)) < 1e-12, o.proxy_note
    assert bot.close_evidence("KOSPI", o, NOW)["sources"][2]["type"] == "标记价"
    # the fitted β multiplies the median as it did KR200's move
    bot.config = m.dataclasses.replace(bot.config, kospi_beta=0.8)
    three(bot, "980", "148.5", "990")
    o = bot.kospi_odds(NOW)
    assert o.beta == 0.8 and abs(float(o.effective) - 5000 * math.exp(0.8 * 0.96 * math.log(0.99))) < 1e-6 and abs(o.move - 0.96 * math.log(0.99)) < 1e-9, o


def the_night_it_is_for() -> None:
    """07-30's figures: KR200 −6.65%, EWY −0.95%, SK Hynix −1.81% — the card no longer follows KR200 down."""
    bot, alone = night(), night(KOSPI_PROXIES="off")
    for b in (bot, alone):
        three(b, "933.5", "148.575", "981.9")
    o, was = bot.kospi_odds(NOW), alone.kospi_odds(NOW)
    assert abs(o.move - 0.64 * math.log(0.9819)) < 1e-12 and abs(was.move - math.log(0.9335)) < 1e-12, (o.move, was.move)
    assert f"{o.fair_up * 100:.1f}" == "27.9" and f"{was.fair_up * 100:.1f}" == "4.3", (o.fair_up, was.fair_up)  # 涨 27.9¢ where KR200 alone said 4.3¢ (the open the next morning: +0.33%)
    assert o.remark == "KR200 -6.65% 离另两个合约远（EWY -0.91%·海力士 -1.16%，已折算）：按中间值 -1.16% 定价", o.remark
    assert was.remark == "" and was.parts == () and was.proxy_note == "HL KR200 中间价 933.5 / 收盘时刻 1,000 → -6.650% × β 1（KOSPI_BETA 固定）（KOSPI200 代理）", was.proxy_note


def one_missing() -> None:
    """A contract the card cannot use: KR200 alone as before 1.155.8, and the note says which and why — never a pause."""
    def alone(bot, why):
        o = bot.kospi_odds(NOW)
        assert isinstance(o, m.CloseOdds), o
        assert abs(float(o.effective) - 5000 * 0.98) < 1e-6 and o.parts == () and o.remark == "" and not o.warn, o
        assert o.proxy_note == f"HL KR200 中间价 980 / 收盘时刻 1,000 → -2.000% × β 1（KOSPI_BETA 固定）（KOSPI200 代理）｜{why}：暂只按 KR200", o.proxy_note
    bot = night(); three(bot, "980", "148.5", "990")
    del bot.hl.quotes[EWY]
    alone(bot, "EWY 没有报价")
    bot.hl.notes[EWY] = "未找到市场 xyz:EWY（该 dex 共 3 个市场），可用 HL_TICKERS 指定"
    alone(bot, "EWY 没有报价（未找到市场 xyz:EWY（该 dex 共 3 个市场））")
    bot = night(); three(bot, "980", "148.5", "990")
    quote(bot, "SKHX", "990", age_s=601)  # over ten minutes old (HL_STALE_MS), KR200's own fresh
    alone(bot, f"海力士 报价停在 {m.stamp(NOW - 601_000, seconds=False)}")
    quote(bot, "SKHX", "990", age_s=599)
    assert bot.kospi_odds(NOW).parts, "ten minutes not yet over: used"
    bot = night(); three(bot, "980", "148.5", "990")
    del bot.anchors[SKHX]
    alone(bot, "海力士 缺 15:30 锚点")
    bot.kospi_part_errors["SKHX"] = "HTTP 500: 接口请求失败"
    alone(bot, "海力士 缺 15:30 锚点（HTTP 500: 接口请求失败）")
    bot = night(); three(bot, "980", "148.5", "990")
    anchor(bot, "EWY", "150", close=CLOSE - 86_400_000)  # the day before's close: not this close's anchor
    alone(bot, "EWY 缺 15:30 锚点")
    del bot.hl.quotes[SKHX]
    alone(bot, "EWY 缺 15:30 锚点；海力士 没有报价")
    # KR200's own rules stand as they were: without it, or with an old one, no odds — whatever the other two say
    bot = night(); three(bot, "980", "148.5", "990")
    quote(bot, "KR200", "980", age_s=601)
    assert "HL KR200 报价已超 10 分钟未更新" in bot.kospi_odds(NOW)
    del bot.hl.quotes["KR200"]
    assert bot.kospi_odds(NOW) == "缺少 HL KR200 代理"
    quote(bot, "KR200", "980"); del bot.anchors["KOSPI"]
    assert "缺少 HL KR200 在 11-26 15:30 的同源锚点" in bot.kospi_odds(NOW)


def switched_off() -> None:
    """KOSPI_PROXIES=off: the card as it was — KR200 alone, the old note, whatever else is quoted."""
    bot = night(KOSPI_PROXIES="off")
    three(bot, "980", "148.5", "990")  # (quotes and anchors lying about: not read)
    o = bot.kospi_odds(NOW)
    assert abs(float(o.effective) - 4900) < 1e-6 and o.parts == () and o.remark == "", o
    assert o.proxy_note == "HL KR200 中间价 980 / 收盘时刻 1,000 → -2.000% × β 1（KOSPI_BETA 固定）（KOSPI200 代理）", o.proxy_note
    assert not [line for line in bot.diag_state(NOW) if "KOSPI 同看" in line]


def in_session() -> None:
    """While Seoul trades the card is the cash index's own: the contracts are not looked at."""
    now = kr(11, 27, 10, 0)
    bot = night(now)
    three(bot, "933.5", "148.575", "981.9", now=now)
    bot.kospi.quote = m.IndexQuote("KOSPI", D("5050"), D("5000"), None, None, None, now - 5_000, "Naver", fetched_ms=now - 2_000)
    o = bot.kospi_odds(now)
    assert isinstance(o, m.CloseOdds) and o.direct and o.parts == () and o.remark == "" and o.effective == D("5050"), o


async def before_the_open() -> None:
    """From about 08:00 KST Naver stamps its quote with the day while the figure is still the last close: the three contracts
    are measured from that close's anchors (the day's own 15:30 is hours away), and nothing is looked up for them."""
    pre = kr(11, 27, 8, 30)
    bot = night(pre)
    bot.kospi.quote = m.dataclasses.replace(bot.kospi.quote, quoted_ms=kr(11, 27, 8, 21), fetched_ms=pre - 5_000)
    three(bot, "980", "148.5", "990", now=pre)
    o = bot.kospi_odds(pre)
    assert isinstance(o, m.CloseOdds) and o.mode == "盘后" and o.target == dt.date(2026, 11, 27), o
    assert abs(o.move - 0.96 * math.log(0.99)) < 1e-12 and [n for n, _ in o.parts] == ["KR200", "EWY", "SKHX"] and o.remark, o
    asked = []

    async def hl(url, payload=None, timeout=15):
        asked.append(payload)
        return []
    m.http_json = hl
    await bot.kospi_part_anchors(bot.kospi.quote)
    assert asked == [] and bot.anchors[EWY] == (CLOSE, D("150")) and bot.anchors[SKHX] == (CLOSE, D("1000")) and bot.kospi_odds(pre).parts, (asked, bot.anchors)
    ev = bot.close_evidence("KOSPI", o, pre)  # the trade's evidence in that hour: the same three, from the same anchors
    assert [s["what"] for s in ev["sources"]][1:] == ["HL KR200 永续", "HL EWY 永续", "HL 海力士 永续"] and "EWY 148.5 / 150 →" in ev["proxy"]["parts"], ev


async def anchors() -> None:
    """Each contract's anchor is its own candle ending at 15:30 KST: 1 minute, else 5 minutes; kept across restarts."""
    asked = []
    closes = {("xyz:EWY", "1m"): "150.5", ("xyz:SKHX", "5m"): "1001.5", ("xyz:KR200", "1m"): "999"}

    async def hl(url, payload=None, timeout=15):
        assert payload["type"] == "candleSnapshot", payload
        req = payload["req"]
        asked.append((req["coin"], req["interval"]))
        assert req["endTime"] == CLOSE, req
        span = {"1m": 60_000, "5m": 300_000}[req["interval"]]
        price = closes.get((req["coin"], req["interval"]))
        return [{"t": CLOSE - span, "T": CLOSE - 1, "c": price}] if price else []  # (SK Hynix's minute: older than the 1-minute candles kept)
    m.http_json = hl
    store = m.Store(":memory:")
    bot = night(store=store)
    quote(bot, "KR200", "980"), quote(bot, "EWY", "148.5"), quote(bot, "SKHX", "990")
    await bot.kospi_part_anchors(bot.kospi.quote)
    assert asked == [("xyz:EWY", "1m"), ("xyz:SKHX", "1m"), ("xyz:SKHX", "5m")], asked
    assert bot.anchors[EWY] == (CLOSE, D("150.5")) and bot.anchors[SKHX] == (CLOSE, D("1001.5")), bot.anchors
    assert bot.kospi_part_notes == {"EWY": "15:30 一分钟K", "SKHX": "15:30 五分钟K"} and not bot.kospi_part_errors
    assert store.get(f"anchor:{EWY}") == [CLOSE, "150.5", "15:30 一分钟K", "xyz:EWY"] and store.get(f"anchor:{SKHX}") == [CLOSE, "1001.5", "15:30 五分钟K", "xyz:SKHX"]
    assert bot.anchors["KOSPI"] == (CLOSE, D("1000")) and store.get("anchor:KOSPI") is None, "KR200's own anchor is kospi_anchor's, untouched"
    o = bot.kospi_odds(NOW)  # KR200 −2.02%, EWY ln(148.5/150.5) × 0.96 = −1.284%, SK Hynix ln(990/1001.5) × 0.64 = −0.739%: EWY against ITS anchor
    assert abs(o.move - 0.96 * math.log(148.5 / 150.5)) < 1e-12 and "EWY 148.5 / 150.5 →" in o.proxy_note and "海力士 990 / 1,001.5 →" in o.proxy_note, o.proxy_note
    await bot.kospi_part_anchors(bot.kospi.quote)
    assert len(asked) == 3, "in hand: not asked again"
    # a restart: the saved anchors, Hyperliquid not asked
    async def down(url, payload=None, timeout=15):
        raise m.RemoteError("HTTP 500: 接口请求失败")
    m.http_json = down
    again = night(store=store)
    quote(again, "KR200", "980"), quote(again, "EWY", "148.5"), quote(again, "SKHX", "990")
    await again.kospi_part_anchors(again.kospi.quote)
    assert again.anchors[EWY] == (CLOSE, D("150.5")) and again.anchors[SKHX] == (CLOSE, D("1001.5")) and again.kospi_part_notes["SKHX"] == "15:30 五分钟K"
    assert not again.kospi_part_errors and abs(again.kospi_odds(NOW).move - o.move) < 1e-12
    # a saved anchor of another market (KOSPI_PROXIES pointed elsewhere since) is not this contract's: read again — here, failing
    store.put(f"anchor:{EWY}", [CLOSE, "150.5", "15:30 一分钟K", "flx:EWY"])
    third = night(store=store)
    quote(third, "KR200", "980"), quote(third, "EWY", "148.5"), quote(third, "SKHX", "990")
    await third.kospi_part_anchors(third.kospi.quote)
    assert EWY not in third.anchors and third.anchors[SKHX] == (CLOSE, D("1001.5")), third.anchors
    assert third.kospi_part_errors == {"EWY": "HTTP 500: 接口请求失败；HTTP 500: 接口请求失败"}, third.kospi_part_errors
    o3 = third.kospi_odds(NOW)
    assert o3.parts == () and o3.proxy_note.endswith("｜EWY 缺 15:30 锚点（HTTP 500: 接口请求失败；HTTP 500: 接口请求失败）：暂只按 KR200"), o3.proxy_note
    # one attempt a minute: the failing one is not asked again at once; a minute on it is, and the card takes the three again
    m.http_json = hl; asked.clear()
    await third.kospi_part_anchors(third.kospi.quote)
    assert asked == [], asked
    third.anchor_tries.clear()
    await third.kospi_part_anchors(third.kospi.quote)
    assert asked == [("xyz:EWY", "1m")] and third.anchors[EWY] == (CLOSE, D("150.5")) and not third.kospi_part_errors and third.kospi_odds(NOW).parts
    # an older close's saved anchor is not this close's; a contract quoted before the close has no anchor to look up yet
    store.put(f"anchor:{EWY}", [CLOSE - 86_400_000, "140", "15:30 一分钟K", "xyz:EWY"])
    fourth = night(store=store); asked.clear()
    quote(fourth, "EWY", "148.5")
    await fourth.kospi_part_anchors(fourth.kospi.quote)
    assert fourth.anchors[EWY] == (CLOSE, D("150.5")) and asked == [("xyz:EWY", "1m")], (fourth.anchors, asked)
    early = night(store=m.Store(":memory:")); asked.clear()
    early.hl.quotes[EWY] = m.HlQuote("xyz:EWY", D("150"), None, D("150"), None, None, CLOSE - 60_000)
    await early.kospi_part_anchors(early.kospi.quote)
    assert asked == [] and EWY not in early.anchors
    # the cycle's own job reads them after KR200's, and reports the one it could not read
    m.http_json = down
    wired = night(store=m.Store(":memory:"))
    quote(wired, "KR200", "980"), quote(wired, "EWY", "148.5"), quote(wired, "SKHX", "990")
    wired.record_predictions = lambda now_ms: None
    result = await wired.refresh_odds_inputs(NOW)
    assert "KOSPI 同看·EWY 锚点：HTTP 500" in result.error and "KOSPI 同看·海力士 锚点：HTTP 500" in result.error, result
    m.http_json = hl
    wired.anchor_tries.clear()
    await wired.refresh_odds_inputs(NOW)
    assert wired.anchors[EWY] == (CLOSE, D("150.5")) and wired.anchors[SKHX] == (CLOSE, D("1001.5")) and wired.kospi_odds(NOW).parts


async def pushed() -> None:
    """A pushed price of either contract looks at the KOSPI card — once it has moved a basis point, not at every frame."""
    bot = night()
    three(bot, "980", "148.5", "990")
    looked = []
    bot.priced = lambda keys, now=False: looked.append(sorted(keys))
    ctx = lambda coin, price: m.HlQuote(coin, D(price), None, D(price), None, None, NOW)
    subscribed = {coin: hangs for coin, hangs in bot.hl_stream.coins().items() if coin.startswith("xyz:")}  # (the flip cards' coins beside them)
    assert subscribed == {"xyz:SKHX": [("quote", "SKHYNIXUSDT"), ("quote", SKHX)], "xyz:KR200": [("quote", "KR200")], "xyz:EWY": [("quote", EWY)]}, subscribed
    bot.hl_pushed("xyz:EWY", ctx("xyz:EWY", "148.6"))
    assert looked == [["KOSPI"]] and bot.hl.quotes[EWY].mid == D("148.6"), looked
    bot.hl_pushed("xyz:EWY", ctx("xyz:EWY", "148.6"))    # the same price (its funding moved): the quote is the newer one, nothing to look at
    bot.hl_pushed("xyz:EWY", ctx("xyz:EWY", "148.61"))   # 0.7 of a basis point
    assert looked == [["KOSPI"]] and bot.hl.quotes[EWY].mid == D("148.61"), looked
    bot.hl_pushed("xyz:EWY", ctx("xyz:EWY", "148.62"))   # 1.3 from the one last looked at
    assert looked == [["KOSPI"], ["KOSPI"]], looked
    bot.hl_pushed("xyz:SKHX", ctx("xyz:SKHX", "991"))    # SK Hynix: the contract's own quote and the card's, from the one frame
    assert looked[-1] == ["KOSPI"] and len(looked) == 3 and bot.hl.quotes[SKHX].mid == D("991") and bot.hl.quotes["SKHYNIXUSDT"].mid == D("991"), looked
    bot.hl_pushed("xyz:KR200", ctx("xyz:KR200", "980"))  # KR200's: every frame, as before
    bot.hl_pushed("xyz:KR200", ctx("xyz:KR200", "980"))
    assert looked[-2:] == [["KOSPI"], ["KOSPI"]] and len(looked) == 5, looked
    assert abs(bot.kospi_odds(NOW).move - sorted([math.log(0.98), 0.96 * math.log(148.62 / 150), 0.64 * math.log(0.991)])[1]) < 1e-12


def kept() -> None:
    """The snapshot keeps each contract's move beside the median; /calib's export gives them a column; the trade's
    evidence lists the three contracts; the page's numbers carry the remark; Predict's target price keeps both."""
    bot = night()
    three(bot, "933.5", "148.575", "981.9")
    bot.record_predictions(NOW)
    snaps = [v for _, v in bot.store.items("pred:KOSPI:")]
    assert len(snaps) == 1 and snaps[0]["mode"] == "盘后" and abs(snaps[0]["move"] - 0.64 * math.log(0.9819)) < 1e-12, snaps
    assert list(snaps[0]["parts"]) == ["KR200", "EWY", "SKHX"] and abs(snaps[0]["parts"]["KR200"] - math.log(0.9335)) < 1e-12, snaps[0]["parts"]
    assert "三合约中间值" in snaps[0]["proxy"] and not snaps[0]["warn"]
    table = list(csv.reader(io.StringIO(bot.calib_csv()[0].decode("utf-8-sig"))))
    col = {name: i for i, name in enumerate(table[0])}
    assert table[0][-1] == "各合约涨跌（对数，已折算）" and tuple(table[0]) == m.Bot.CALIB_COLUMNS
    assert table[1][col["各合约涨跌（对数，已折算）"]] == f"KR200={round(math.log(0.9335), 6)}；EWY={round(0.96 * math.log(148.575 / 150), 6)}；SKHX={round(0.64 * math.log(0.9819), 6)}", table[1]
    assert float(table[1][col["代理涨跌（对数）"]]) == round(0.64 * math.log(0.9819), 6)
    # KR200 alone: no such record, an empty cell
    alone = night(KOSPI_PROXIES="off"); three(alone, "933.5", "148.575", "981.9"); alone.record_predictions(NOW)
    assert "parts" not in [v for _, v in alone.store.items("pred:KOSPI:")][0]
    assert list(csv.reader(io.StringIO(alone.calib_csv()[0].decode("utf-8-sig"))))[1][-1] == ""
    # β's own fit (proxy_beta) reads the snapshot's move: the median, in KR200's size as before
    o = bot.kospi_odds(NOW)
    ev = bot.close_evidence("KOSPI", o, NOW)
    assert [s["what"] for s in ev["sources"]] == ["参考收盘", "HL KR200 永续", "HL EWY 永续", "HL 海力士 永续"], ev["sources"]
    assert [s["symbol"] for s in ev["sources"][1:]] == ["xyz:KR200", "xyz:EWY", "xyz:SKHX"] and ev["sources"][2]["price"] == 148.575
    assert ev["proxy"]["proxy"] == "Hyperliquid KR200、EWY、海力士 三个永续涨跌的中间值（KR200 跟踪 KOSPI200）" and ev["proxy"]["anchor"] == 1000.0, ev["proxy"]
    assert ev["proxy"]["parts"] == ("EWY 148.575 / 150 → -0.950% × 0.96 = -0.912%（锚点 15:30 一分钟K）；"
                                    "海力士 981.9 / 1,000 → -1.810% × 0.64 = -1.162%（锚点 15:30 一分钟K）"), ev["proxy"]["parts"]
    assert ev["basis"]["remark"] == o.remark and ev["basis"]["warn"] == ""
    ev1 = alone.close_evidence("KOSPI", alone.kospi_odds(NOW), NOW)
    assert [s["what"] for s in ev1["sources"]] == ["参考收盘", "HL KR200 永续"] and "parts" not in ev1["proxy"] and "remark" not in ev1["basis"], ev1
    assert ev1["proxy"]["proxy"] == "Hyperliquid KR200 永续（跟踪 KOSPI200）"
    numbers = bot.odds_numbers("KOSPI", "KOSPI", o)
    assert numbers["remark"] == o.remark and numbers["warn"] == "" and numbers["source"] == "代理估算", numbers
    quote(bot, "SKHX", "981.9", age_s=300)
    assert bot.odds_numbers("KOSPI", "KOSPI", bot.kospi_odds(NOW))["quote_ms"] == NOW - 300_000, "the oldest of the three it priced from"
    assert alone.odds_numbers("KOSPI", "KOSPI", alone.kospi_odds(NOW))["quote_ms"] == NOW - 20_000
    # measured against Predict's own target price the remark and the parts go along (settle_on_strike rebuilds the odds)
    pbot = night(PREDICT="on"); three(pbot, "933.5", "148.575", "981.9")
    raw = pbot.kospi_odds(NOW)
    pbot.predict.strikes[m.predict_slug(pbot.config.predict_slugs["KOSPI"], raw.target)] = (D("5010"), time.monotonic())
    shown = pbot.settle_on_strike("KOSPI", raw)
    assert shown.ref == D("5010") and shown.remark == raw.remark and shown.parts == raw.parts and shown.remark, shown
    # /diag: each contract's quote, anchor and move; which proxy the card priced from
    quote(bot, "SKHX", "981.9")
    diag = "\n".join(bot.diag_state(NOW))
    assert "KOSPI 同看·EWY：148.575（HL xyz:EWY 中间价）｜20 秒前｜锚点 150 @ 11-26 14:30（15:30 一分钟K）｜-0.950% × 0.96" in diag, diag
    assert "KOSPI 同看·海力士：981.9（HL xyz:SKHX 中间价）｜20 秒前｜锚点 1,000 @ 11-26 14:30（15:30 一分钟K）｜-1.810% × 0.64" in diag, diag
    assert "｜按三合约中间值｜ℹ️ KR200 -6.65% 离另两个合约远" in diag, diag
    del bot.hl.quotes[EWY]; bot.hl.notes[EWY] = "获取失败（HTTP 502）"; bot.kospi_part_errors["SKHX"] = "x"
    diag = "\n".join(bot.diag_state(NOW))
    assert "KOSPI 同看·EWY：无（获取失败（HTTP 502））｜锚点 150 @" in diag and "｜最近查找失败：x" in diag and "｜EWY 没有报价（获取失败（HTTP 502））：暂只按 KR200" in diag, diag


async def page() -> None:
    """The page: the remark on the card's face (it holds nothing back), the three contracts in the detail's 代理 row."""
    assert '"warn","remark","proxy_note"' in m.WEB_PAGE and 'if(it.remark){' in m.WEB_PAGE, "the event stream patches the remark in; the card draws it"
    assert 'parts:"另两个合约"' in m.JOURNAL_PAGE and 'remark:"备注"' in m.JOURNAL_PAGE, "the trade's record names the new fields"
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    now = int(time.time() * 1000)  # the page shows ages against the real clock
    local = dt.datetime.fromtimestamp(now / 1000, KST)
    bot = night(now)
    bot.market.now = now
    odds = m.dataclasses.replace(
        m.close_odds("KOSPI", D("5000"), D("4942"), 0.02, 1.0, local.date() + dt.timedelta(days=1), D("0.01"), "11-26 收盘",
                     "HL 三合约中间值 -1.160%（KR200 中间价 933.5 / 收盘时刻 1,000 → -6.650%｜EWY 148.575 / 150 → -0.950% × 0.96 = -0.912%"
                     "｜海力士 981.9 / 1,000 → -1.810% × 0.64 = -1.162%） × β 1（KOSPI_BETA 固定）（KOSPI200 代理）", "σ", mode="盘后"),
        remark="KR200 -6.65% 离另两个合约远（EWY -0.91%·海力士 -1.16%，已折算）：按中间值 -1.16% 定价", parts=(("KR200", -0.0688), ("EWY", -0.0092), ("SKHX", -0.0117)))
    state = {"odds": odds}
    bot.kospi_odds = lambda now_ms: state["odds"]
    web = m.WebServer(bot, 0, "t" * 20); web.CACHE_SECONDS = {}; port = await web.start()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
        tab = await browser.new_page(viewport={"width": 390, "height": 900})
        await tab.goto(f"http://127.0.0.1:{port}/p/{'t' * 20}")
        await tab.wait_for_selector("#g-index .card")
        text = await tab.inner_text("#g-index")
        assert "ℹ️ KR200 -6.65% 离另两个合约远（EWY -0.91%·海力士 -1.16%，已折算）：按中间值 -1.16% 定价" in text, text
        assert "⚠️" not in text, text  # a remark, not a hold
        await tab.click("#g-index details summary")
        opened = await tab.inner_text("#g-index details")
        assert "HL 三合约中间值 -1.160%" in opened and "海力士 981.9 / 1,000 → -1.810% × 0.64 = -1.162%" in opened, opened
        wide = await tab.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert wide, "the long 代理 row must not push the page wider than the phone"
        state["odds"] = m.dataclasses.replace(odds, remark="")
        await tab.reload(); await tab.wait_for_selector("#g-index .card")
        assert "ℹ️" not in await tab.inner_text("#g-index")
        await browser.close()
    await web.stop()


async def run() -> None:
    settings()
    the_median()
    the_night_it_is_for()
    one_missing()
    switched_off()
    in_session()
    await before_the_open()
    await anchors()
    await pushed()
    kept()
    await page()
    print("KOSPI_PARTS_OK")


asyncio.run(run())
