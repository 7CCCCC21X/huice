"""1.155.43 — two days the calendar had wrong (the read-only audit of 12-23, P2-018 and P1-002; the owner: 开始做).

- Hong Kong's half days (12-24, 12-31, 02-05): the futures trade on to 12:30, but 12:00–13:00 was left out of every quote's age as
  the lunch break, so a futures page frozen from 11:57 passed for a live one at 12:20 and for the 12:30 close after it, and
  priced the after-hours card until the next session's open (12-28 09:15). A half day has no lunch break (SessionCalendar.lunch).
- Korea's first trading day of a year (2027: 01-04) opens at 10:00 KST and closes as usual. Unknown to the calendar, the KOSPI card
  took the last close, still standing, for a live index from 09:02 KST, and the pre-open mode took 09:00 for SK Hynix's opening
  window — none that day — and would have bid on the 10:00 one. Now worked out from HOLIDAYS_KR (krx_first_day; KR_LATE_OPEN_DAYS:
  auto by default, days may be listed, none); the exam day, which moves the whole session, stays KR_LATE_DAYS'.

Checked: the calendar facts; the futures' checks on a half day beside the same minutes of an ordinary one; the HSI card on
12-24 (held at 12:01, refused from 12:07 to 12-28, priced with a live quote); the KOSPI card before, at and after 10:00 on 01-04;
the day's variance over its shorter session; SK Hynix's windows and the pre-open mode's first window.

Run: python tests/test_special_days.py
"""
import datetime as dt
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as p

D = m.D
KST = dt.timezone(dt.timedelta(hours=9))
FIRST, HALF, PLAIN = dt.date(2027, 1, 4), dt.date(2026, 12, 24), dt.date(2026, 12, 23)


def bj(mo, d, h, mi, s=0, y=2026):
    return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)


def kr(mo, d, h, mi, s=0, y=2027):
    return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


def config(**env):
    return m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **env})


def the_calendar() -> None:
    cfg, cal = config(), m.CALENDAR
    kr_days = cfg.holidays["kr"]
    # Korea's first trading day of each year: 01-01 a holiday whatever the table says, the weekend and a listed holiday stepped over
    assert m.krx_first_day(2027, kr_days) == FIRST and m.krx_first_day(2026, kr_days) == dt.date(2026, 1, 2)
    assert m.krx_first_day(2027, frozenset()) == FIRST and m.krx_first_day(2028, kr_days) == dt.date(2028, 1, 3)
    assert m.krx_first_day(2027, frozenset({FIRST})) == dt.date(2027, 1, 5)
    # opens at 10:00, closes as usual; no other day does
    assert cal.late_open("kr", FIRST) and cal.sessions("kr", FIRST) == ((dt.time(10, 0), dt.time(15, 30)),)
    assert cal.close_time("kr", FIRST) == dt.time(15, 30) and cal.kr_time(m.KRX_SETTLED, FIRST) == m.KRX_SETTLED
    assert cal.kr_time(m.KRX_NXT_AFTER, FIRST) == m.KRX_NXT_AFTER and m.closing_auction_start("kr", FIRST) == dt.time(15, 20)
    assert cal.note("kr", FIRST) == "晚 1 小时开盘，照常收盘"
    for day in (dt.date(2027, 1, 5), dt.date(2027, 1, 1), dt.date(2026, 12, 30), dt.date(2027, 2, 10), dt.date(2027, 3, 2)):
        assert not cal.late_open("kr", day) and cal.sessions("kr", day) == m.SESSIONS["kr"] and cal.note("kr", day) == "", day
    assert not cal.late_open("hk", FIRST) and not cal.late_open("sh", FIRST), "Korea's alone"
    assert cal.sessions("hk", FIRST) == m.SESSIONS["hk"] and cal.sessions("sh", FIRST) == m.SESSIONS["sh"]
    # the exam day is the other table's: the whole session an hour late, not this rule's as well
    exam = dt.date(2026, 11, 19)
    config(KR_LATE_OPEN_DAYS="2026-11-19")
    assert not cal.late_open("kr", exam) and cal.sessions("kr", exam) == ((dt.time(10, 0), dt.time(16, 30)),)
    assert cal.note("kr", exam) == "高考日延后 1 小时"
    # KR_LATE_OPEN_DAYS: none, days listed beside auto or alone, a wrong value named
    config(KR_LATE_OPEN_DAYS="none")
    assert not cal.late_open("kr", FIRST) and cal.sessions("kr", FIRST) == m.SESSIONS["kr"]
    config(KR_LATE_OPEN_DAYS="auto,2027-03-02")
    assert cal.late_open("kr", FIRST) and cal.late_open("kr", dt.date(2027, 3, 2))
    config(KR_LATE_OPEN_DAYS="2027-03-02")
    assert not cal.late_open("kr", FIRST) and cal.late_open("kr", dt.date(2027, 3, 2))
    config(HOLIDAYS_KR="2027-01-01,2027-01-04")
    assert not cal.late_open("kr", FIRST) and cal.late_open("kr", dt.date(2027, 1, 5)), "the operator's own holidays"
    for bad in ("none,auto", "2027-02-30", "soon"):
        try:
            config(KR_LATE_OPEN_DAYS=bad)
            raise AssertionError(bad)
        except ValueError as error:
            assert "KR_LATE_OPEN_DAYS" in str(error), (bad, error)
    config(KR_LATE_OPEN_DAYS="")
    assert cal.late_open("kr", FIRST), "empty: the default"
    config()
    # the break between two sessions: none where the day has one
    assert cal.lunch("hk", PLAIN) == (dt.time(12, 0), dt.time(13, 0)) and cal.lunch("sh", PLAIN) == (dt.time(11, 30), dt.time(13, 0))
    assert cal.lunch("hk", HALF) is None and cal.lunch("kr", PLAIN) is None and cal.lunch("kr", FIRST) is None
    # what the helpers say on the day
    assert m.session_state("kr", kr(1, 4, 9, 59)) == "未开盘" and m.session_state("kr", kr(1, 4, 10, 0)) == "开盘中"
    assert m.stock_live_window("kr", kr(1, 4, 9, 59), kr_days) is None and m.stock_live_window("kr", kr(1, 4, 10, 0), kr_days)
    assert m.stock_live_window("kr", kr(1, 4, 15, 44), kr_days) and m.stock_live_window("kr", kr(1, 4, 15, 45), kr_days) is None
    # a whole day's variance over the shorter session: 1 until the open, none behind it at the open, half at half time
    share = lambda h, mi: m.session_remaining("kr", kr(1, 4, h, mi), dt.date(2026, 12, 30), kr_days)
    assert [share(h, mi) for h, mi in ((8, 0), (9, 30), (10, 0))] == [(1.0, FIRST)] * 3 and share(12, 45) == (0.5, FIRST)
    assert m.session_remaining("kr", kr(1, 5, 9, 0), FIRST, kr_days) == (1.0, dt.date(2027, 1, 5))
    assert m.session_remaining("kr", kr(1, 5, 12, 15), FIRST, kr_days)[0] == 0.5, "an ordinary day: over its 390 minutes"
    assert m.session_remaining("hk", bj(12, 24, 9, 30), PLAIN, cfg.holidays["hk"])[0] == 150 / 330, "a half day as before"
    # the opening minutes the trader keeps out of are 10:00's
    bot = m.Bot(cfg, m.Store(":memory:"), Clock(kr(1, 4, 9, 0)), None)
    mk = types.SimpleNamespace(key="KOSPI", kind="close", settle={"key": "KOSPI"})
    quiet = {at: bool(bot.sim_open_quiet(mk, kr(1, 4, *at))) for at in ((8, 59), (9, 1), (9, 54), (9, 59), (10, 1), (10, 30))}
    minutes = cfg.sim_open_quiet_minutes
    assert minutes and quiet == {(8, 59): False, (9, 1): False, (9, 54): minutes >= 6, (9, 59): True, (10, 1): True, (10, 30): False}, quiet
    print("THE_CALENDAR_OK")


def futures(quoted_ms: int, now: int, spot_ms: int = 0, spot: str = "24595") -> m.FuturesQuote:
    return m.FuturesQuote("恒指期货(12/2026)日市", D("24846"), D("24520"), None, None, None, quoted_ms, "东方财富", D(spot), "东方财富",
                          D("24510.09"), spot_ms=spot_ms or quoted_ms, session="日市", fetched_ms=now)


def half_day() -> None:
    cfg = config()
    feed = m.IndexFutures(True, cfg.holidays["hk"])
    stuck = lambda day: futures(bj(12, day, 11, 57), bj(12, day, 11, 57))
    # the half day: no lunch break — not current after three minutes (futures_stale), no price after ten (futures_problem), and
    # neither once the session has ended at 12:30, through to the next one's open
    assert feed.futures_stale(stuck(24), bj(12, 24, 12, 0)) == ""
    assert feed.futures_stale(stuck(24), bj(12, 24, 12, 1)) == "恒指期货报价停在 12-24 11:57，已超 3 分钟未更新"
    assert feed.futures_problem(stuck(24), bj(12, 24, 12, 7)) == "" and feed.futures_problem(stuck(24), bj(12, 24, 12, 8)) == "报价停在 12-24 11:57，已超 10 分钟未更新"
    ended = "报价停在 12-24 11:57，到 12-24 12:30 收市时已超 10 分钟未更新"
    for now in (bj(12, 24, 12, 31), bj(12, 24, 15, 0), bj(12, 24, 18, 0), bj(12, 28, 9, 0)):
        assert feed.futures_problem(stuck(24), now) == ended, (m.stamp(now), feed.futures_problem(stuck(24), now))
        assert feed.futures_stale(stuck(24), now) == "恒指期货" + ended.replace("10 分钟", "3 分钟"), m.stamp(now)
    # a quote that kept moving to the end stands, and the three-minute rule is counted to 12:30
    assert feed.futures_problem(futures(bj(12, 24, 12, 29, 58), 0), bj(12, 24, 15, 0)) == ""
    assert feed.futures_stale(futures(bj(12, 24, 12, 29, 58), 0), bj(12, 24, 15, 0)) == ""
    assert feed.futures_problem(futures(bj(12, 24, 12, 25), 0), bj(12, 24, 15, 0)) == "" and "3 分钟" in feed.futures_stale(futures(bj(12, 24, 12, 25), 0), bj(12, 24, 15, 0))
    # the same minutes of an ordinary day: the break is left out, as before — 11:57's quote is three minutes old at 13:00
    for now in (bj(12, 23, 12, 1), bj(12, 23, 12, 31), bj(12, 23, 13, 0)):
        assert feed.futures_stale(stuck(23), now) == "" and feed.futures_problem(stuck(23), now) == "", m.stamp(now)
    assert "已超 3 分钟" in feed.futures_stale(stuck(23), bj(12, 23, 13, 1)) and "已超 10 分钟" in feed.futures_problem(stuck(23), bj(12, 23, 13, 8))
    # the cash index: on a half day 12:00–12:10 is its closing auction (ten minutes allowed), not a break
    cash = lambda d, h, mi, s, now: feed.spot_problem(futures(now, now, bj(12, d, h, mi, s)), now)
    assert cash(24, 11, 59, 58, bj(12, 24, 12, 9, 50)) == "" and cash(24, 11, 58, 0, bj(12, 24, 12, 9, 50)) == "恒指现货停在 12-24 11:58，已超 10 分钟未更新"
    still = m.IndexFutures(True, cfg.holidays["hk"])
    q = futures(bj(12, 24, 11, 50), 0, spot="24600")
    assert still.spot_still(q, bj(12, 24, 11, 50)) == "" and "没有变动" in still.spot_still(q, bj(12, 24, 12, 6)), "sixteen minutes of trading time"
    still = m.IndexFutures(True, cfg.holidays["hk"])
    q = futures(bj(12, 23, 11, 50), 0, spot="24600")
    assert still.spot_still(q, bj(12, 23, 11, 50)) == "" and still.spot_still(q, bj(12, 23, 13, 4)) == "" and "没有变动" in still.spot_still(q, bj(12, 23, 13, 6))
    print("HALF_DAY_OK")


def hsi_card() -> None:
    """The card itself on 12-24: the futures 24,846 against 24,600 at the 12:10 close (+1%)."""
    close = bj(12, 24, 12, 10)

    def look(quoted, now):
        bot = m.Bot(config(STATE_DB=":memory:"), m.Store(":memory:"), Clock(now), None)
        bot.store.put("anchor:HSI", [close, "24600", "12:10 现货收市时", "12/2026", close + 3_000, close + 3_000])
        bot.hsi_daily.daily = {HALF: D("24595.00")}
        bot.hsi.quote, bot.hsi.families = futures(quoted, now), {}
        return bot.hsi_odds(now)
    # the page frozen since 12:11 (a minute after the close): held from the fourth minute, then no price, to the 28th's open
    odds = look(close + 60_000, bj(12, 24, 12, 13))
    assert isinstance(odds, m.CloseOdds) and not odds.warn and not odds.stale, odds
    odds = look(close + 60_000, bj(12, 24, 12, 15))
    assert isinstance(odds, m.CloseOdds) and odds.stale == odds.warn == "恒指期货报价停在 12-24 12:11，已超 3 分钟未更新", odds
    for now in (bj(12, 24, 12, 22), bj(12, 24, 12, 28), bj(12, 24, 12, 31), bj(12, 24, 15, 0), bj(12, 28, 9, 0)):
        odds = look(close + 60_000, now)
        assert isinstance(odds, str) and "报价停在 12-24 12:11" in odds and "已超 10 分钟未更新" in odds, (m.stamp(now), odds)
    # a futures quote that moved to the end prices the card after it, as any evening
    odds = look(bj(12, 24, 12, 29, 55), bj(12, 24, 15, 0))
    assert isinstance(odds, m.CloseOdds) and not odds.warn and not odds.stale and odds.target == dt.date(2026, 12, 28), odds
    print("HSI_CARD_OK")


def anchor_labels() -> None:
    """1.155.49: the anchor is called by the day's own hours — 12:10 and 12:30 on a half day (12-24's report said \"16:10 现货收市时\" of the price at 12:10)."""
    for day, close, end in ((24, (12, 10), "12:30"), (23, (16, 10), "16:30")):
        at, name = (lambda mi, s=0: bj(12, day, close[0], close[1] + mi, s)), "%02d:%02d" % close
        for quoted, read, label, exact in ((at(0, 1), at(0, 3), f"{name} 现货收市时", True), (at(-2), at(0, 3), f"{name} 前 2 分钟的报价近似", False),
                                           (at(2, 1), at(2, 3), f"{name} 后 2 分钟首笔近似", False)):
            bot = m.Bot(config(STATE_DB=":memory:"), m.Store(":memory:"), Clock(read), None)
            q = futures(quoted, read)
            bot.note_hsi_close_print(q)
            assert bot.store.get("anchor:HSI")[:3] == [at(0), "24846", label], (day, label, bot.store.get("anchor:HSI"))
            anchor, note, approximate = bot.hsi_anchor(q, dt.date(2026, 12, day), read)
            assert (anchor, note, approximate, bot.anchor_quality(note, approximate)) == (D("24846"), label, not exact, 0 if exact else 1), (day, note)
        # none noted: the day session's own last price stands in, the farther of the two approximations; before its end, what is missing
        bot = m.Bot(config(STATE_DB=":memory:"), m.Store(":memory:"), Clock(at(30)), None)
        q = futures(at(19, 58), at(30))
        anchor, note, approximate = bot.hsi_anchor(q, dt.date(2026, 12, day), at(30))
        assert (anchor, note, approximate) == (D("24846"), f"日市 {end} 收市（近似：缺 {name} 现货收市时的期货价，未含 {name}–{end} 期货变动）", True), (day, note)
        assert bot.anchor_quality(note, approximate) == 2, note
        assert bot.hsi_anchor(futures(at(8), at(9)), dt.date(2026, 12, day), at(9)) == (
            None, f"缺少恒指期货在 12-{day} {name} 现货收市时的价格（只能在收市时记录）；{end} 日市收市后按收市价近似", False), day
    print("ANCHOR_LABELS_OK")


def kospi_card() -> None:
    """KOSPI on 01-04 after 12-30's close of 5,000 (12-31 and 01-01 shut), KR200 −1% since: the open is 10:00 KST."""
    last = dt.date(2026, 12, 30)

    def look(now, price="5000", **env):
        cfg = config(SYMBOLS="SKHYNIXUSDT", HSI_FUTURES="off", SSE_INDEX="off", PROB_VOL="KOSPI=2", KOSPI_BETA_DYNAMIC="off", KOSPI_BETA="1",
                     PREDICT="off", KOSPI_PROXIES="off", **env)
        bot = m.Bot(cfg, m.Store(":memory:"), Clock(now), None)
        close = m.Bot.kospi_day_close_ms(last)
        # (Naver before and in the hour: today's stamp on the last close)
        bot.kospi.quote = m.IndexQuote("KOSPI", D(price), D("5000"), None, None, None, now - 3_000, "Naver", fetched_ms=now - 1_000)
        bot.kospi.daily[last] = D("5000")
        bot.anchors["KOSPI"], bot.kospi_anchor_note = (close, D("1000")), "15:30 一分钟K"
        bot.hl.quotes["KR200"] = m.HlQuote("xyz:KR200", D("990"), None, D("990"), None, None, now - 20_000)
        return bot, bot.kospi_odds(now)
    for h, mi in ((8, 50), (9, 0), (9, 3), (9, 16), (9, 59)):
        bot, odds = look(kr(1, 4, h, mi))
        assert isinstance(odds, m.CloseOdds) and odds.mode == "盘后" and not odds.direct and odds.target == FIRST, ((h, mi), odds)
        assert abs(float(odds.effective) - 4950) < 1e-6 and odds.fair_up < 0.4 and odds.remaining == 1.0, ((h, mi), odds.fair_up, odds.remaining)
        assert bot.kospi.session(kr(1, 4, h, mi))[0] is False
    # what the calendar without the day does: from 09:02 the standing close as a live index — 50¢ a side with the market 1% down
    _, odds = look(kr(1, 4, 9, 3), KR_LATE_OPEN_DAYS="none")
    assert isinstance(odds, m.CloseOdds) and odds.direct and abs(odds.fair_up - 0.5) < 0.01, odds
    # from 10:00 the session's own rules: no price in the first two minutes on the last close, then the live index
    _, odds = look(kr(1, 4, 10, 1))
    assert odds == "KOSPI 开盘头两分钟仍等于昨收，视为尚未开出，暂不输出新概率", odds
    _, odds = look(kr(1, 4, 10, 3), price="4960")
    assert isinstance(odds, m.CloseOdds) and odds.direct and odds.effective == D("4960") and 0.99 < odds.remaining < 1, odds
    # Sina, the session's second source, from 10:02; not at 09:30
    index = look(kr(1, 4, 9, 30))[0].kospi
    names = lambda now: [s[0] for s in index.sources(now)]
    assert "新浪" not in names(kr(1, 4, 9, 30)) and "新浪" not in names(kr(1, 4, 10, 1)) and "新浪" in names(kr(1, 4, 10, 3))
    config()
    print("KOSPI_CARD_OK")


def hynix_windows() -> None:
    """SK Hynix's 15-minute card on 01-04: its windows begin at 10:00 KST, and the pre-open mode leaves the first one out."""
    cfg = config()
    card = next(r for r in m.WINDOW_UPDOWN_MARKETS if r.key == "SKHYNIX-15M")
    days = cfg.holidays["kr"]
    exists = {(h, mi): card.exists(kr(1, 4, h, mi), days) for h, mi in ((8, 45), (9, 0), (9, 45), (10, 0), (10, 15), (15, 15), (15, 30))}
    assert exists == {(8, 45): False, (9, 0): False, (9, 45): False, (10, 0): True, (10, 15): True, (15, 15): True, (15, 30): False}, exists
    assert card.exists(kr(1, 5, 9, 0), days) and card.current(kr(1, 4, 8, 0), days).start_ms + 60_000 == kr(1, 4, 10, 0)
    quiet = p.OPEN_FIRST_MINUTES * 60_000
    opening = {(d, h, mi): p.session_opening(card, kr(1, d, h, mi), days, quiet) for d, h, mi in ((4, 9, 0), (4, 10, 0), (4, 10, 15), (5, 9, 0), (5, 10, 0))}
    assert opening == {(4, 9, 0): False, (4, 10, 0): True, (4, 10, 15): False, (5, 9, 0): True, (5, 10, 0): False}, opening
    print("HYNIX_WINDOWS_OK")


def main() -> None:
    assert m.CALENDAR.late_open("kr", FIRST) and m.CALENDAR.kr_late_open == (True, frozenset()), "known as imported, before any setting is read"
    the_calendar()
    half_day()
    hsi_card()
    anchor_labels()
    kospi_card()
    hynix_windows()
    print("SPECIAL_DAYS_OK")


if __name__ == "__main__":
    main()
