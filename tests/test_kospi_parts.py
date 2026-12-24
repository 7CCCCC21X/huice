"""1.155.8 — the KOSPI card after hours: priced from the median of three Hyperliquid contracts' moves since the 15:30 close (KR200,
EWY, SK Hynix — each against its own anchor, the latter two in KR200's size: KOSPI_PROXIES), not from KR200's alone.

KR200 trades about $1m a day and on a violent night has stood whole percents from the others (07-30 05:00 KST: −6.65% against
EWY's −0.95%; the open the next morning +0.33%). Checked here: the median itself and what the card says of it; KR200 1% from
it said on the card's face, holding nothing back; KR200 1.5% from it (KOSPI_PROXIES_HOLD) — which to believe is not known:
nothing suggested, the order resting on the card withdrawn, and so for ten minutes after, so that a difference standing at
the line does not withdraw and place the order at every look; a contract missing (no quote, an old one, no anchor) → KR200
alone, said, never a pause; KOSPI_PROXIES=off → the card as it was; each contract's anchor from its own candles, kept across
restarts, never another market's or another close's — the last close's in the hour before the open; a pushed price of either
contract looks at the KOSPI card; the snapshot and /calib's export keep each contract's move; the trade's evidence lists
them; the page shows the remark and the hold.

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
    # KOSPI_PROXIES_HOLD: percent; 0 / off = never
    hold = lambda value: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_PROXIES_HOLD": value}).kospi_proxies_hold
    assert cfg.kospi_proxies_hold == 0.015 and hold("") == 0.015 and hold(" 1.5 ") == 0.015, cfg.kospi_proxies_hold
    assert hold("0") == 0.0 and hold("0.0") == 0.0 and hold(" OFF ") == 0.0 and hold("none") == 0.0
    assert hold("3") == 0.03 and hold("0.5") == 0.005 and hold("20") == 0.2
    for bad in ("0.4", "20.5", "-1", "abc", "nan", "inf", "1.5%", "1,5"):
        try:
            hold(bad)
            raise AssertionError(bad)
        except ValueError as error:
            assert str(error) == "KOSPI_PROXIES_HOLD 应是 0（或 off：不暂停），或 0.5～20 之间的百分数，如 1.5", (bad, error)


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
    # SK Hynix the middle one, the other side: KR200 +1.8%, EWY +0.31% × 0.96, SK Hynix +1.2% × 0.64
    three(bot, "1018", "150.47", "1012")
    o = bot.kospi_odds(NOW)
    assert abs(o.move - 0.64 * math.log(1.012)) < 1e-12 and o.remark == "KR200 +1.80% 离另两个合约远（EWY +0.30%·海力士 +0.77%，已折算）：按中间值 +0.77% 定价", (o.move, o.remark)
    assert not o.warn and not o.stale, o
    # just under 1% from the median — as the card shows the two, the difference of the two percentages: priced from it,
    # nothing said (the three always differ a little)
    three(bot, "990.04", "150", "1000")  # KR200 −0.996% (as a log move −1.001%), the others flat: the median 0
    o = bot.kospi_odds(NOW)
    assert abs(o.move) < 1e-12 and o.effective == D("5000") and o.remark == "" and o.parts, o
    three(bot, "989.9", "150", "1000")  # KR200 −1.01%: over the line
    assert bot.kospi_odds(NOW).remark.startswith("KR200 -1.01% 离另两个合约远（EWY +0.00%·海力士 +0.00%，已折算）：按中间值 +0.00%")
    three(bot, "1010.04", "150", "1000")  # ... and above: +1.004% (as a log move +0.999%)
    assert bot.kospi_odds(NOW).remark.startswith("KR200 +1.00% 离另两个合约远（EWY +0.00%·海力士 +0.00%，已折算）：按中间值 +0.00%")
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
    """07-30's figures: KR200 −6.65%, EWY −0.95%, SK Hynix −1.81% — the card no longer follows KR200 down; and 5.5% apart,
    which of the two to believe is not known: the card holds (KOSPI_PROXIES_HOLD; 0 = it trades on the median)."""
    bot, free, alone = night(), night(KOSPI_PROXIES_HOLD="0"), night(KOSPI_PROXIES="off")
    for b in (bot, free, alone):
        three(b, "933.5", "148.575", "981.9")
    o, was = free.kospi_odds(NOW), alone.kospi_odds(NOW)
    assert abs(o.move - 0.64 * math.log(0.9819)) < 1e-12 and abs(was.move - math.log(0.9335)) < 1e-12, (o.move, was.move)
    assert f"{o.fair_up * 100:.1f}" == "27.9" and f"{was.fair_up * 100:.1f}" == "4.3", (o.fair_up, was.fair_up)  # 涨 27.9¢ where KR200 alone said 4.3¢ (the open the next morning: +0.33%)
    assert o.remark == "KR200 -6.65% 离另两个合约远（EWY -0.91%·海力士 -1.16%，已折算）：按中间值 -1.16% 定价", o.remark
    assert not o.warn and not o.stale, o
    assert was.remark == "" and was.parts == () and was.proxy_note == "HL KR200 中间价 933.5 / 收盘时刻 1,000 → -6.650% × β 1（KOSPI_BETA 固定）（KOSPI200 代理）", was.proxy_note
    assert not was.warn and not was.stale, "KR200 alone has nothing to stand apart from: as before 1.155.8"
    held = bot.kospi_odds(NOW)  # the default: the same estimate, shown, with the reason — and nothing suggested from it
    assert held.warn == "KR200 -6.65% 与另两个合约（EWY -0.91%·海力士 -1.16%，已折算）相差 1.5% 以上，不知道该信哪个", held.warn
    assert held.stale == held.warn and held.remark == "", "held and withdrawn; the remark's place is the hold's"
    assert held.move == o.move and held.fair_up == o.fair_up and held.effective == o.effective and held.parts == o.parts and held.proxy_note == o.proxy_note
    text = "\n".join(held.detail())
    assert "⚠️ KR200 -6.65% 与另两个合约" in text and "ℹ️" not in text, text


def held() -> None:
    """KOSPI_PROXIES_HOLD (1.5%): KR200 that far from the median of the three — measured as the remark's line is — holds the
    card; for ten minutes after the two were last that far apart it holds still."""
    def at(kr200, ewy="150", skhx="1000", **env):
        bot = night(**env)
        three(bot, kr200, ewy, skhx)
        return bot.kospi_odds(NOW)
    # the line, either side of it and either way (the others flat: the median 0) — as the card shows the two, the
    # difference of the two percentages
    o = at("985.1")  # −1.49% (as a log move −1.501%)
    assert not o.warn and not o.stale and o.remark.startswith("KR200 -1.49% 离另两个合约远"), o
    o = at("984.9")  # −1.51%
    assert o.warn == "KR200 -1.51% 与另两个合约（EWY +0.00%·海力士 +0.00%，已折算）相差 1.5% 以上，不知道该信哪个" and o.stale == o.warn and o.remark == "", o
    o = at("1014.9")  # +1.49%
    assert not o.warn and not o.stale and o.remark.startswith("KR200 +1.49% 离另两个合约远"), o
    o = at("1015.1")  # +1.51% (as a log move +1.499%)
    assert o.warn.startswith("KR200 +1.51% 与另两个合约（EWY +0.00%·海力士 +0.00%，已折算）相差 1.5% 以上") and o.stale == o.warn and o.remark == "", o
    # against the median, not against the far one of the other two: KR200 +1.19%, EWY flat (the middle one), SK Hynix −0.97%
    o = at("1012", "150", "985")
    assert not o.warn and not o.stale and o.remark.startswith("KR200 +1.20% 离另两个合约远（EWY +0.00%·海力士 -0.96%，已折算）：按中间值 +0.00%"), o
    assert not at("995", "146.9", "990.6").warn, "KR200 the near one of a wide three: nothing to hold for"
    # the setting: never, or another line
    for value in ("0", "off"):
        o = at("933.5", "148.575", "981.9", KOSPI_PROXIES_HOLD=value)
        assert not o.warn and not o.stale and o.remark, (value, o)
    o = at("975", KOSPI_PROXIES_HOLD="3")  # −2.53%
    assert not o.warn and o.remark, o
    o = at("968", KOSPI_PROXIES_HOLD="2.5")  # −3.25%
    assert o.warn == "KR200 -3.20% 与另两个合约（EWY +0.00%·海力士 +0.00%，已折算）相差 2.5% 以上，不知道该信哪个" and o.stale == o.warn, o.warn
    # a contract missing: KR200 alone, as before 1.155.8 — there is nothing to stand apart from, and no pause: not in the
    # ten minutes after the three were last seen that far apart either (the card does not hang on the other two's feed)
    bot = night(); three(bot, "933.5", "148.575", "981.9")
    assert bot.kospi_odds(NOW).warn and bot.kospi_far_ms == NOW
    del bot.hl.quotes[EWY]
    o = bot.kospi_odds(NOW + 60_000)
    assert not o.warn and not o.stale and o.parts == () and o.proxy_note.endswith("｜EWY 没有报价：暂只按 KR200"), o
    # ten minutes: the hold withdraws the resting order, and a difference standing at the line would withdraw it and place it
    # again at every look. Back within the line the card holds until the three have stood there ten minutes
    minute = 60_000

    def look(bot, now, kr200, ewy="150", skhx="1000"):
        three(bot, kr200, ewy, skhx, now=now)
        return bot.kospi_odds(now)
    bot = night()
    assert look(bot, NOW, "985.2").warn == "" and bot.kospi_far_ms == 0, "never yet that far apart: nothing lingers"
    assert look(bot, NOW + minute, "984").warn.endswith("相差 1.5% 以上，不知道该信哪个") and bot.kospi_far_ms == NOW + minute
    o = look(bot, NOW + 2 * minute, "989")  # back to 1.1% apart
    assert o.warn == (f"KR200 -1.10% 与另两个合约（EWY +0.00%·海力士 +0.00%，已折算）{m.hhmm(NOW + minute)} 还相差 1.5% 以上，"
                      "等回到 1.5% 以内满 10 分钟"), o.warn
    assert o.stale == o.warn and o.remark == "" and abs(o.move) < 1e-12 and o.parts, "held as it was, the estimate shown"
    o = look(bot, NOW + 5 * minute, "1000")  # the three alike: still within the ten minutes
    assert "还相差 1.5% 以上" in o.warn and o.stale == o.warn, o.warn
    assert look(bot, NOW + 11 * minute - 1, "989").warn and bot.kospi_far_ms == NOW + minute, "the last millisecond of the ten minutes"
    o = look(bot, NOW + 11 * minute, "989")  # ten minutes within the line: the card is its own again
    assert not o.warn and not o.stale and o.remark.startswith("KR200 -1.10% 离另两个合约远"), o
    # each look that finds them that far apart starts the ten minutes again
    assert look(bot, NOW + 12 * minute, "984").warn and look(bot, NOW + 15 * minute, "983").warn and bot.kospi_far_ms == NOW + 15 * minute
    assert look(bot, NOW + 24 * minute, "989").warn and not look(bot, NOW + 25 * minute, "989").warn
    # switched off, nothing is remembered and nothing lingers
    bot = night(KOSPI_PROXIES_HOLD="0")
    assert not look(bot, NOW, "933.5").warn and bot.kospi_far_ms == 0 and not look(bot, NOW + minute, "989").warn


async def held_orders() -> None:
    """What the hold does to the trader: nothing opened on the card, the order resting on it withdrawn — and placed again
    once the hold is over. With the hold off the card trades on the median."""
    def predict_night(**env):
        bot = night(PREDICT="on", **env)
        three(bot, "933.5", "148.575", "981.9")
        return bot

    def book(bot, now, asks):
        slug = m.predict_slug(bot.config.predict_slugs["KOSPI"], dt.date(2026, 11, 27))
        bot.predict.books["KOSPI"] = m.PredictBook("KOSPI", slug, "999", "KOSPI", ((D("0.08"), D("500")),), tuple((D(p), D("500")) for p in asks), now)
        return next(x for x in bot.sim_markets(now) if x.key == "KOSPI")
    cheap = ("0.10", "0.12", "0.20", "0.40", "0.60")  # 涨 offered at 10¢ where the median says 27.9¢
    bot = predict_night()
    mk = book(bot, NOW, cheap)
    assert mk.hold == "KR200 -6.65% 与另两个合约（EWY -0.91%·海力士 -1.16%，已折算）相差 1.5% 以上，不知道该信哪个" and mk.price_problem == mk.hold, mk
    assert abs(mk.fair_up - 0.2794) < 0.0001, "the estimate is still the median's, shown"
    await (await bot.sim_decide(NOW))
    assert not bot.sim_trades(), bot.sim_trades()
    free = predict_night(KOSPI_PROXIES_HOLD="0")
    mk = book(free, NOW, cheap)
    assert mk.hold == "" and mk.price_problem == "", mk
    await (await free.sim_decide(NOW))
    bought = list(free.sim_trades().values())
    assert len(bought) == 1 and bought[0]["side"] == "up" and not bought[0]["maker"] and bought[0]["shares"] == 300, bought
    # an order resting on the card when the three part: withdrawn, the hold its reason
    bot = predict_night(SIM_WAYS="maker", SIM_MAKER_SESSION="off", SIM_MAKER_POINTS="off")
    three(bot, "990", "148.5", "990")  # the three alike enough (KR200 −1.0%, the median −0.96%)
    book(bot, NOW, ("0.30", "0.32", "0.40", "0.60"))
    await (await bot.sim_decide(NOW))
    resting = {tid: t for tid, t in bot.sim_trades().items() if t.get("maker") and not t.get("withdrawn")}
    assert len(resting) >= 1 and all(t["status"] == "resting" for t in resting.values()), bot.sim_trades()
    later = NOW + 5_000
    bot.market.now = later
    three(bot, "933.5", "148.5", "990", now=later)  # KR200 falls away from the other two
    mk = book(bot, later, ("0.30", "0.32", "0.40", "0.60"))
    for trade in resting.values():
        assert bot.sim_requote_reason(trade, mk, later) == f"{mk.hold}，撤单" and "相差 1.5% 以上" in mk.hold, bot.sim_requote_reason(trade, mk, later)
    await (await bot.sim_decide(later))
    after = bot.sim_trades()
    assert after and all(t["status"] == "cancelled" and t["withdrawn"]["why"].endswith("相差 1.5% 以上，不知道该信哪个，撤单") for t in after.values()), after
    # back together: held for the ten minutes — nothing placed — then quoted again
    for minutes, placed in ((1, False), (9, False), (11, True)):
        now = later + minutes * 60_000
        bot.market.now = now
        three(bot, "990", "148.5", "990", now=now)
        mk = book(bot, now, ("0.30", "0.32", "0.40", "0.60"))
        assert bool(mk.hold) == (not placed) and bool(mk.price_problem) == (not placed), (minutes, mk.hold)
        await (await bot.sim_decide(now))
        assert any(t["status"] == "resting" for t in bot.sim_trades().values()) == placed, (minutes, bot.sim_trades())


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
    # 1.155.49 (P2-020): the three are read together, so one more than three minutes behind KR200's own (20 s old here) has stopped
    quote(bot, "SKHX", "990", age_s=201)
    alone(bot, f"海力士 报价停在 {m.stamp(NOW - 201_000, seconds=False)}")
    quote(bot, "SKHX", "990", age_s=200)
    assert bot.kospi_odds(NOW).parts, "three minutes behind it, not more: used"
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
    bot = night(KOSPI_PROXIES_HOLD="0")
    three(bot, "933.5", "148.575", "981.9")
    bot.record_predictions(NOW)
    snaps = [v for _, v in bot.store.items("pred:KOSPI:")]
    assert len(snaps) == 1 and snaps[0]["mode"] == "盘后" and abs(snaps[0]["move"] - 0.64 * math.log(0.9819)) < 1e-12, snaps
    assert list(snaps[0]["parts"]) == ["KR200", "EWY", "SKHX"] and abs(snaps[0]["parts"]["KR200"] - math.log(0.9335)) < 1e-12, snaps[0]["parts"]
    assert "三合约中间值" in snaps[0]["proxy"] and not snaps[0]["warn"]
    table = list(csv.reader(io.StringIO(bot.calib_csv()[0].decode("utf-8-sig"))))
    col = {name: i for i, name in enumerate(table[0])}
    assert "各合约涨跌（对数，已折算）" in col and tuple(table[0]) == m.Bot.CALIB_COLUMNS  # (1.155.26: two columns after it)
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
    quote(bot, "SKHX", "981.9", age_s=200)
    assert bot.odds_numbers("KOSPI", "KOSPI", bot.kospi_odds(NOW))["quote_ms"] == NOW - 200_000, "the oldest of the three it priced from"
    assert alone.odds_numbers("KOSPI", "KOSPI", alone.kospi_odds(NOW))["quote_ms"] == NOW - 20_000
    # measured against Predict's own target price the remark and the parts go along (settle_on_strike rebuilds the odds)
    pbot = night(PREDICT="on", KOSPI_PROXIES_HOLD="0"); three(pbot, "933.5", "148.575", "981.9")
    raw = pbot.kospi_odds(NOW)
    pbot.predict.strikes[m.predict_slug(pbot.config.predict_slugs["KOSPI"], raw.target)] = (D("5010"), time.monotonic())
    shown = pbot.settle_on_strike("KOSPI", raw)
    assert shown.ref == D("5010") and shown.remark == raw.remark and shown.parts == raw.parts and shown.remark, shown
    assert not shown.warn and not shown.stale, shown
    # held (the default): the record says so — the snapshot keeps the reason, the estimate and each contract's move (which
    # of the two was the nearer can be scored later; β's fit passes a held snapshot by: proxy_beta), the numbers and the
    # evidence carry the hold in place of the remark, and Predict's own target price does not lift it
    hbot = night(PREDICT="on"); three(hbot, "933.5", "148.575", "981.9")
    hbot.record_predictions(NOW)
    snap = [v for _, v in hbot.store.items("pred:KOSPI:")][0]
    assert snap["warn"] == "KR200 -6.65% 与另两个合约（EWY -0.91%·海力士 -1.16%，已折算）相差 1.5% 以上，不知道该信哪个", snap
    assert list(snap["parts"]) == ["KR200", "EWY", "SKHX"] and abs(snap["move"] - 0.64 * math.log(0.9819)) < 1e-12, snap
    raw = hbot.kospi_odds(NOW)
    numbers = hbot.odds_numbers("KOSPI", "KOSPI", raw)
    assert numbers["warn"] == snap["warn"] and numbers["remark"] == "" and numbers["source"] == "代理估算", numbers
    ev = hbot.close_evidence("KOSPI", raw, NOW)
    assert ev["basis"]["warn"] == snap["warn"] and "remark" not in ev["basis"] and len(ev["sources"]) == 4, ev["basis"]
    hbot.predict.strikes[m.predict_slug(hbot.config.predict_slugs["KOSPI"], raw.target)] = (D("5010"), time.monotonic())
    shown = hbot.settle_on_strike("KOSPI", raw)
    assert shown.ref == D("5010") and shown.warn == raw.warn and shown.stale == raw.stale and shown.parts == raw.parts and shown.remark == "", shown
    assert "｜按三合约中间值｜⚠️ KR200 -6.65% 与另两个合约" in "\n".join(hbot.diag_state(NOW))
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
        why = "KR200 -6.65% 与另两个合约（EWY -0.91%·海力士 -1.16%，已折算）相差 1.5% 以上，不知道该信哪个"
        state["odds"] = m.dataclasses.replace(odds, remark="", warn=why, stale=why)  # held: the reason where the remark was
        await tab.reload(); await tab.wait_for_selector("#g-index .card")
        text = await tab.inner_text("#g-index")
        assert "⚠️ " + why in text and "ℹ️" not in text, text
        assert await tab.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await browser.close()
    await web.stop()


async def run() -> None:
    settings()
    the_median()
    the_night_it_is_for()
    held()
    await held_orders()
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
