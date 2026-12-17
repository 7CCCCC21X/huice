"""1.155.30 — the eighth outside audit (12-17, on 1.155.29): what was found true and fixed.

  * a stock card's hold (near its daily limit, halted) kept while its exchange feed is quiet in session — check_cards lifted it on
    the first quiet minute, and the next hour's windows were bid again at the limit; out of the session it lifts as before;
  * the calendars: the A50's expiry steps over SGX holidays (October 2027: the 27th, not the 28th, a holiday); the half-day tables
    (HK_HALF_DAYS, SG_HALF_DAYS) in the running-out reminder; KR_LATE_DAYS asked for the year's CSAT day from September;
  * the configured secrets' own values masked in every log line and error (a bare private key, a raw API or control key);
  * each change made on the control page kept (control:log: when, from where, what — a setting's new value beside its old), a
    setting saved told to the owner's private chat;
  * the event loop held three minutes: the watching thread ends the process (Railway restarts it) and the next start tells the owner;
  * the rate-limit groups copied before the loop walks them (a pool thread adds to that dict);
  * the image is built only with the native signer (coincurve) in place;
  * the rule texts no longer say a flat close settles Up (Predict's 15-minute markets settle a tie 50-50).

Offline. Run: python tests/test_audit11.py
"""
import asyncio
import contextlib
import datetime as dt
import io
import inspect
import json
import logging
import pathlib
import sys
import tempfile
import threading
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import preopen as P  # noqa: E402
import test_preopen as TP  # noqa: E402

TOKEN, KEY = "k" * 24, "right-key-123456"


class Clock:
    config = None

    def now_ms(self) -> int:
        return 1_795_000_000_000


def paper(**env) -> m.Bot:
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                    "WEB_CONTROL_KEY": KEY, "ADMIN_USER_ID": "4242", **env}), m.Store(":memory:"), Clock(), None)


def body_of(raw: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()
    return reader


# --- a stock card's hold through a quiet feed ----------------------------------------------------------------------------------
async def hold_kept() -> None:
    sk = next(r for r in m.WINDOW_UPDOWN_MARKETS if r.key == "SKHYNIX-15M")
    ctl, api, clock = TP.controller([TP.market("skhynix"), TP.market("skhynix", at=TP.NOW + 30 * 60_000, mid=9)])
    try:
        quote = lambda last, fetched: types.SimpleNamespace(last=m.D(last), prev_close=m.D("100000"), quoted_ms=fetched, fetched_ms=fetched)
        ctl.owner.stocks = types.SimpleNamespace(live={sk.symbol: quote("129000", clock.ms)})  # 10:00 KST, 2% under the limit up
        await ctl.check_cards(clock.ms)
        held = ctl.card_holds["SKHYNIX-15M"]
        assert held.startswith("SK 海力士 现价 129,000.00 距涨停"), held
        # the feed goes quiet (no fetch for over a minute) in session: the hold stays, said so once
        clock.ms += 66_000
        await ctl.check_cards(clock.ms)
        assert ctl.card_holds["SKHYNIX-15M"] == held + P.STALE_HOLD, ctl.card_holds
        clock.ms += 6_000
        await ctl.check_cards(clock.ms)
        assert ctl.card_holds["SKHYNIX-15M"] == held + P.STALE_HOLD, "the note not doubled"
        assert P.STALE_HOLD in ctl.status(), ctl.status()
        # a window within the hour is still passed by while it stands
        assert ctl.card_holds.get("SKHYNIX-15M") and P.CARD_HOLD_NEAR_MS == 60 * 60_000
        # a fresh quote away from the limit: lifted
        ctl.owner.stocks.live[sk.symbol] = quote("110000", clock.ms + 6_000)
        clock.ms += 6_000
        await ctl.check_cards(clock.ms)
        assert "SKHYNIX-15M" not in ctl.card_holds, ctl.card_holds
        # held again, then the feed quiet after the session (16:00 KST): lifted — the next session judges anew
        ctl.owner.stocks.live[sk.symbol] = quote("129500", clock.ms + 6_000)
        clock.ms += 6_000
        await ctl.check_cards(clock.ms)
        assert "SKHYNIX-15M" in ctl.card_holds
        clock.ms = TP.NOW + 6 * 3600_000
        await ctl.check_cards(clock.ms)
        assert "SKHYNIX-15M" not in ctl.card_holds, ctl.card_holds
        # a card not held and a quiet feed in session: nothing judged, no hold made
        clock.ms = TP.NOW + 20 * 60_000
        ctl.owner.stocks.live[sk.symbol] = quote("129500", clock.ms - 120_000)
        await ctl.check_cards(clock.ms)
        assert "SKHYNIX-15M" not in ctl.card_holds
    finally:
        ctl.ledger.close()
    print("HOLD_KEPT_OK")


# --- calendars ---------------------------------------------------------------------------------------------------------------
def calendars() -> None:
    m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})  # (the built-in tables in force: CALENDAR is configured by each config read)
    assert m.a50_expiry(dt.date(2027, 10, 27)) and not m.a50_expiry(dt.date(2027, 10, 28)), "10-28 is an SGX holiday"
    assert m.a50_expiry(dt.date(2026, 12, 30)) and not m.a50_expiry(dt.date(2026, 12, 29)), "a month without an SGX holiday as before"
    assert m.a50_expiry(dt.date(2027, 1, 28)) and not m.a50_expiry(dt.date(2027, 1, 27))
    tables = m.calendar_tables({"hk": frozenset([dt.date(2027, 12, 31)])})
    assert tables["HK_HALF_DAYS"] == m.CALENDAR.hk_half and tables["SG_HALF_DAYS"] == m.CALENDAR.sg_half, sorted(tables)
    assert max(m.CALENDAR.hk_half) == dt.date(2027, 12, 31)
    full = {k: frozenset([dt.date(2030, 1, 1)]) for k in ("sh", "hk", "kr", "sg")}
    near = m.calendar_warning(full, dt.date(2027, 12, 10))
    assert "HK_HALF_DAYS" in near and "SG_HALF_DAYS" in near and "2027-12-31" in near, near
    assert m.kr_late_warning(dt.date(2027, 8, 31)) == "" and m.kr_late_warning(dt.date(2026, 12, 17)) == ""
    late = m.kr_late_warning(dt.date(2027, 9, 1))
    assert late == "KR_LATE_DAYS 还没有 2027 年韩国高考（晚一小时开盘）的日子", late
    text = m.calendar_warning(full, dt.date(2027, 9, 1))
    assert late in text and text.startswith("⚠️ 假期表："), text
    m.CALENDAR.configure(m.CALENDAR.hk_half, m.NoHolidays(), m.CALENDAR.sg_holidays, m.CALENDAR.sg_half)
    assert m.kr_late_warning(dt.date(2027, 9, 1)) == "", "none: meant"
    m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "KR_LATE_DAYS": "2027-11-18"})
    assert m.kr_late_warning(dt.date(2027, 9, 1)) == ""
    m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
    print("CALENDARS_OK")


# --- secrets' own values masked ----------------------------------------------------------------------------------------------
def secrets_masked() -> None:
    key = "ab" * 32
    tx = "0x" + "cd" * 32
    try:
        n = m.register_secrets({"PREDICT_PRIVATE_KEY": key, "PREDICT_API_KEY": "short", "WEB_CONTROL_KEY": "control-key-1234567",
                                "PREOPEN_API_KEYS": "lane-key-aaaaaaaa1, lane-key-bbbbbbbb2", "TELEGRAM_BOT_TOKEN": "123:abc"})
        assert n == 6, n  # (1.155.34, the ninth outside audit, S-07: PREOPEN_API_KEYS's whole value too, beside its two keys)
        line = f"k {key} K 0x{key.upper()} tx {tx} short ctl control-key-1234567 lane lane-key-bbbbbbbb2"
        out = m.redact_secrets(line)
        assert key not in out.lower() and "control-key-1234567" not in out and "lane-key-bbbbbbbb2" not in out, out
        assert tx in out and "short" in out and out.count("[SECRET]") == 4 and "0x[SECRET]" not in out, out
        m.register_secrets({"PREDICT_PRIVATE_KEY": "0x" + key})  # given with its 0x: the bare key masked too
        assert m.redact_secrets(f"bare {key}.") == "bare [SECRET].", m.redact_secrets(f"bare {key}.")
        n = m.register_secrets({"PREDICT_PRIVATE_KEY": key, "PREDICT_API_KEY": "short", "WEB_CONTROL_KEY": "control-key-1234567",
                                "PREOPEN_API_KEYS": "lane-key-aaaaaaaa1, lane-key-bbbbbbbb2", "TELEGRAM_BOT_TOKEN": "123:abc"})
        assert m.clean_error(ValueError(f"签名失败：{key}")) == "签名失败：[SECRET]"
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "密钥 %s", (key,), None)
        assert "[SECRET]" in m.RedactingFormatter("%(message)s").format(record)
        assert "register_secrets(os.environ)" in inspect.getsource(m.main), "the environment's values registered at the start"
    finally:
        m.register_secrets({})
    assert m.redact_secrets("ok " + "ab" * 32) == "ok " + "ab" * 32, "none registered: nothing masked"
    print("SECRETS_OK")


# --- the control page's changes kept and told --------------------------------------------------------------------------------
async def control_log() -> None:
    bot = paper()
    told: list[str] = []
    bot.key_notice = told.append
    web = m.WebServer(bot, 0, TOKEN)

    async def post(data: dict, client: str = "203.0.113.9") -> dict:
        body = json.dumps({"key": KEY, **data}).encode()
        status, _, out = await web.control(body_of(body), f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", client)
        return json.loads(out)

    res = await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "30"}})
    assert res["ok"], res
    log = bot.store.get("control:log")
    assert len(log) == 1 and log[0]["action"] == "set" and log[0]["client"] == "203.0.113.9", log
    assert "PREOPEN_CANCEL_SECONDS=30（原 20）" in log[0]["message"] and abs(log[0]["at"] - time.time() * 1000) < 60_000, log
    assert len(told) == 1 and told[0].startswith("⚙️ 控制台改了设置（北京时间 ") and "地址 203.0.113.9" in told[0], told
    assert "PREOPEN_CANCEL_SECONDS=30（原 20）" in told[0]
    # the same again: kept, not told (nothing changed)
    res = await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "30"}})
    assert res["ok"] and "没有变化" in res["message"] and len(bot.store.get("control:log")) == 2 and len(told) == 1, (res, told)
    # refused: kept, marked as not done (1.155.34, the ninth outside audit, S-12: an attempt is worth knowing too), never told
    res = await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "abc"}})
    log = bot.store.get("control:log")
    assert not res["ok"] and len(log) == 3 and log[-1]["ok"] is False and log[-1]["action"] == "set" and len(told) == 1, (res, log)
    assert "ok" not in log[0] and "❌ 没执行" in bot.control_log_text() and bot.control_log_text().count("｜203.0.113.9｜set") == 3
    # a wrong key: not an action at all
    body = json.dumps({"key": "wrong-key-123456", "action": "reset"}).encode()
    await web.control(body_of(body), f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", "198.51.100.7")
    assert len(bot.store.get("control:log")) == 3
    # reset: kept and told
    res = await post({"action": "reset"}, "198.51.100.8")
    log = bot.store.get("control:log")
    changes = [t for t in told if t.startswith("⚙️")]  # (the wrong key above was told as such: WebServer.key_alert)
    assert res["ok"] and log[-1]["action"] == "reset" and log[-1]["client"] == "198.51.100.8", log
    assert len(changes) == 2 and "已清除" in changes[-1] and "地址 198.51.100.8" in changes[-1], told
    # the last CONTROL_LOG_KEEP kept
    web.CONTROL_LOG_KEEP = 3
    for value in ("31", "32"):
        await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": value}})
    log = bot.store.get("control:log")
    assert len(log) == 3 and "PREOPEN_CANCEL_SECONDS=32（原 31）" in log[-1]["message"] and log[0]["action"] == "reset", log
    assert web.CONTROL_LOGGED >= {"set", "reset", "preset", "stop", "pause", "cancel"} and not web.CONTROL_LOGGED & {"check", "orders", "positions"}
    print("CONTROL_LOG_OK")


# --- a held loop ends the process ------------------------------------------------------------------------------------------
def loop_hang() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        watch = m.LoopWatch()
        watch.hang_file = str(pathlib.Path(tmp) / "loop-hang.json")
        exits: list[int] = []
        watch.exit = exits.append
        watch.ident = threading.get_ident()
        # a beat late by a second: kept as a stall, nothing ended
        watch.alive, watch.beat_at = True, time.monotonic() - 1.0
        spy = threading.Thread(target=watch.spy, daemon=True)
        spy.start()
        time.sleep(0.15)
        watch.alive = False
        spy.join(2)
        assert exits == [] and not pathlib.Path(watch.hang_file).exists()
        # a beat overdue HANG_S: the stack told, a note left, the process ended
        watch.alive, watch.beat_at = True, time.monotonic() - watch.HANG_S - 1
        said = io.StringIO()
        with contextlib.redirect_stderr(said):  # (written straight to stderr — not through logging, whose lock the loop may hold)
            spy = threading.Thread(target=watch.spy, daemon=True)
            spy.start()
            spy.join(2)
        assert exits == [1] and not spy.is_alive(), exits
        assert said.getvalue().startswith("主循环 ") and "秒没有动静（卡在 " in said.getvalue() and "loop_hang" in said.getvalue(), said.getvalue()[:300]
        note = json.loads(pathlib.Path(watch.hang_file).read_text())
        assert note["overdue"] >= watch.HANG_S and note["where"], note
        told = watch.take_hang()
        assert told.startswith(f"⚠️ 上次运行时主循环 {note['overdue']} 秒没有动静（卡在 ") and "已重新启动" in told, told
        assert not pathlib.Path(watch.hang_file).exists() and watch.take_hang() == "", "told once"
        assert m.LoopWatch().take_hang() == "", "no file named: nothing"
        # the bot's own: the note beside its state database; read at the start of run()
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "STATE_DB": str(pathlib.Path(tmp) / "bot.sqlite3")}),
                    m.Store(":memory:"), Clock(), None)
        assert bot.loop_watch.hang_file == str(pathlib.Path(tmp) / "loop-hang.json")
        assert paper(STATE_DB=":memory:").loop_watch.hang_file == "", "an in-memory database: none"
        assert "self.loop_watch.take_hang()" in inspect.getsource(m.Bot.run)
    print("LOOP_HANG_OK")


# --- the rest: copies, the image, the texts ------------------------------------------------------------------------------------
def the_rest() -> None:
    source = inspect.getsource(m)
    assert source.count("list((PREDICT_BUCKETS_SAID.get(key) or {})") == 3, "the loop-side walks over a copy"
    assert "for s in (PREDICT_BUCKETS_SAID" not in source and "for g, s in (PREDICT_BUCKETS_SAID" not in source
    if (ROOT / "Dockerfile").exists():  # (not in the image: the Dockerfile copies the code and the tests alone, and its build runs this)
        docker = (ROOT / "Dockerfile").read_text()
        test_stage = docker[docker.index("FROM base AS test"):docker.index("\nFROM base\n")]
        check = test_stage.index("coincurve missing: orders would be signed in pure Python")
        assert check < test_stage.index("tests/run_all.py") and "startswith('coincurve')" in test_stage
    rules = (ROOT / "rules.py").read_text().split('"""')[1]
    assert "an end equal to the start settles Up)" not in rules and "settle a tie 50-50" in rules, rules[:300]
    hints = dict((k, h) for k, _, h in m.CONTROL_KEYS)
    assert "Predict 的规则是平局五五开" in hints["RULE_GOLD_SHUT_CENTS"] and "按涨结算" not in hints["RULE_OIL_SHUT_CENTS"]
    if (ROOT / "README.md").exists():  # (likewise)
        readme = (ROOT / "README.md").read_text()
        assert "Predict 的规则是平局五五开" in readme and "只有加密的 1 小时市场是“收盘不低于开盘为涨”" in readme
        assert "所以这里的平局按涨是回测的假设，不是 Predict 的规则。" in readme and "亏钱也说明平局按涨" not in readme
    print("THE_REST_OK")


def main() -> None:
    asyncio.run(hold_kept())
    calendars()
    secrets_masked()
    asyncio.run(control_log())
    loop_hang()
    the_rest()
    print("AUDIT11_OK")


if __name__ == "__main__":
    main()
