"""1.155.31 — the KOSPI card holds the evening before Korea's year-end ex-dividend day (the owner, 12-17, from the eighth outside
audit's points: "KOSPI 年末除息那晚暂停").

That day the index opens without the dividends of every company whose record date is the year's end (KRX's estimate: 1.58% in
2020; less since the 2023 reform), while the after-hours proxies (HL's KR200, EWY, SK Hynix) carry no such drop: the card would
price the ex-day's close as if nothing were to come off it. Checked here: the day itself (the KRX trading day before the year's
last — KRX's notice for 2025 said 12-29, the closing day 12-30; 2026: 12-29), KOSPI_EXDIV_DAYS (auto by default, days listed
beside it, none), the hold after hours on that close (the estimate shown with the reason, nothing suggested, the resting order
withdrawn — stale, as an outlier KR200 holds), with the three contracts or KR200 alone, never on another night, never in the
session (the index carries the drop itself), and the outlier's own clock kept beside it.

Run: python tests/test_kospi_exdiv.py
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
KST = dt.timezone(dt.timedelta(hours=9))


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


def quote(bot, name, price, now, age_s=20):
    """test_kospi_parts' quote: a contract's mark and mid, read age_s ago."""
    key = "KR200" if name == "KR200" else m.kospi_part_key(name)
    bot.hl.quotes[key] = m.HlQuote(f"xyz:{name}", D(price), None, D(price), None, None, now - age_s * 1000)


def anchor(bot, name, price, close):
    bot.anchors[m.kospi_part_key(name)], bot.kospi_part_notes[name] = (close, D(price)), "15:30 一分钟K"


def kr(y, mo, d, h, mi, s=0):
    return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)


def night_of(day: dt.date, now: int, **env) -> m.Bot:
    """test_kospi_parts' night, for the night after ``day``'s close (KOSPI closed at 5,000, KR200's anchor 1,000, β 1, σ 2% a day)."""
    env = {"SYMBOLS": "SKHYNIXUSDT", "HSI_FUTURES": "off", "SSE_INDEX": "off", "PROB_VOL": "KOSPI=2", "KOSPI_BETA_DYNAMIC": "off",
           "KOSPI_BETA": "1", "PREDICT": "off", **env}
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **env}), m.Store(":memory:"), Clock(now), None)
    close = m.Bot.kospi_day_close_ms(day)
    bot.kospi.quote = m.IndexQuote("KOSPI", D("5000"), D("4990"), None, None, None, close + 20_000, "Naver", fetched_ms=close + 600_000)
    bot.kospi.daily[day] = D("5000")
    bot.anchors["KOSPI"], bot.kospi_anchor_note = (close, D("1000")), "15:30 一分钟K"
    return bot


def three(bot: m.Bot, day: dt.date, now: int, kr200="990", ewy="148.2", skhx="985") -> None:
    close = m.Bot.kospi_day_close_ms(day)
    quote(bot, "KR200", kr200, now), quote(bot, "EWY", ewy, now), quote(bot, "SKHX", skhx, now)
    anchor(bot, "EWY", "150", close), anchor(bot, "SKHX", "1000", close)


def the_day() -> None:
    kr_days = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}).holidays.get("kr", frozenset())
    assert m.krx_year_end_exdiv(2025, kr_days) == dt.date(2025, 12, 29), "KRX's own notice for 2025: 12-29 (the closing day 12-30)"
    assert m.krx_year_end_exdiv(2026, kr_days) == dt.date(2026, 12, 29)
    assert m.krx_year_end_exdiv(2027, kr_days) == dt.date(2027, 12, 29)
    assert m.krx_year_end_exdiv(2028, kr_days) == dt.date(2028, 12, 28), "12-30, 12-31 a weekend: the last day 12-29, the ex-day 12-28"
    assert m.krx_year_end_exdiv(2026, frozenset()) == dt.date(2026, 12, 29), "12-31 shut whatever the table says"
    assert m.krx_year_end_exdiv(2026, frozenset({dt.date(2026, 12, 29)})) == dt.date(2026, 12, 28), "a holiday in between is stepped over"
    assert m.krx_year_end_exdiv(2026, frozenset({dt.date(2026, 12, 30)})) == dt.date(2026, 12, 28), "the last day moves, so does the ex-day"
    # the setting
    exdiv = lambda value: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KOSPI_EXDIV_DAYS": value}).kospi_exdiv
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}).kospi_exdiv == (True, frozenset()) and exdiv("") == (True, frozenset())
    assert exdiv(" AUTO ") == (True, frozenset()) and exdiv("none") == (False, frozenset()) and exdiv("off") == (False, frozenset())
    assert exdiv("auto, 2027-02-25") == (True, frozenset({dt.date(2027, 2, 25)})) and exdiv("2027-02-25") == (False, frozenset({dt.date(2027, 2, 25)}))
    for bad in ("none,auto", "none 2027-02-25", "2027-02-30", "soon"):
        try:
            exdiv(bad)
            raise AssertionError(bad)
        except ValueError as error:
            assert "KOSPI_EXDIV_DAYS" in str(error), (bad, error)
    print("THE_DAY_OK")


def held() -> None:
    day, now = dt.date(2026, 12, 28), kr(2026, 12, 29, 2, 0)  # the night after 12-28's close: it prices 12-29's, the ex-day's
    bot = night_of(day, now)
    three(bot, day, now)
    o = bot.kospi_odds(now)
    why = "12-29 是韩国除息日：开盘时指数会扣掉分红（往年约 0.7%～1.6%），盘后的合约价格不含这一跌，这一晚不下新单、挂着的撤掉；开盘后照常（KOSPI_EXDIV_DAYS）"
    assert isinstance(o, m.CloseOdds) and o.mode == "盘后" and o.target == dt.date(2026, 12, 29), o
    assert o.warn == why and o.stale == why and o.remark == "", (o.warn, o.stale, o.remark)
    assert abs(float(o.effective) - 5000 * 0.99) < 1e-6, "the estimate itself unchanged: shown with the reason"
    assert why in "\n".join(o.detail()), o.detail()
    # before the open on the day itself (still the same close priced): held
    three(bot, day, kr(2026, 12, 29, 8, 50))
    assert bot.kospi_odds(kr(2026, 12, 29, 8, 50)).stale == why
    # KR200 alone (the other two off): held the same
    alone = night_of(day, now, KOSPI_PROXIES="off")
    quote(alone, "KR200", "990", now)
    o = alone.kospi_odds(now)
    assert isinstance(o, m.CloseOdds) and o.warn == why and o.stale == why, o
    # an outlier KR200 the same night: the ex-day's reason said, the outlier's clock still set (its ten minutes after)
    out = night_of(day, now)
    three(out, day, now, kr200="970", ewy="150", skhx="1000")  # KR200 −3%, the others flat
    o = out.kospi_odds(now)
    assert o.stale == why and out.kospi_far_ms == now, (o.stale, out.kospi_far_ms)
    # none: not held
    off = night_of(day, now, KOSPI_EXDIV_DAYS="none")
    three(off, day, now)
    o = off.kospi_odds(now)
    assert not o.warn and not o.stale, o
    # another night: not held (auto: 12-29 alone)
    other_day, other_now = dt.date(2026, 12, 22), kr(2026, 12, 23, 2, 0)
    other = night_of(other_day, other_now)
    three(other, other_day, other_now)
    o = other.kospi_odds(other_now)
    assert o.target == dt.date(2026, 12, 23) and not o.warn and not o.stale, o
    # ...unless listed
    listed = night_of(other_day, other_now, KOSPI_EXDIV_DAYS="auto,2026-12-23")
    three(listed, other_day, other_now)
    assert listed.kospi_odds(other_now).stale.startswith("12-23 是韩国除息日"), "a day listed beside auto"
    print("HELD_OK")


def in_session() -> None:
    """12-29 in the session: the index itself carries the drop — priced, not held."""
    now = kr(2026, 12, 29, 10, 30)
    bot = night_of(dt.date(2026, 12, 28), now)
    bot.kospi.quote = m.IndexQuote("KOSPI", D("4950"), D("5000"), None, None, None, now - 5_000, "Naver", fetched_ms=now - 2_000)
    bot.kospi.session = lambda now_ms: (True, "")
    bot.kospi.problem = lambda q, now_ms: ""
    o = bot.kospi_odds(now)
    assert isinstance(o, m.CloseOdds) and not o.warn and not o.stale, o
    assert "盘中直接用现货" in o.proxy_note, o.proxy_note
    print("IN_SESSION_OK")


def main() -> None:
    the_day()
    held()
    in_session()
    print("KOSPI_EXDIV_OK")


if __name__ == "__main__":
    main()
