"""1.155.12 — the pre-open mode's own loss line, PREOPEN_MAX_DAILY_LOSS_USD (the owner, after asking whether the day's loss stop
withdraws every pre-open order and whether changing its amount lifts it: "预挂的加个止损线").

- 0 (the default): nothing changes — the day's stop of all three (LIVE_MAX_DAILY_LOSS_USD) as before.
- Set: today's (Beijing) settled P&L of the pre-open mode alone at or under −line stops that mode — every resting pair withdrawn by
  the cancellation loop (a free withdrawal: quoted again later), nothing new placed, the owner told once. The model trader and the
  rule taker go on.
- Once tripped it holds for the rest of the day: a later win taking the figure back over the line, a lowered line, a restart, the
  page's 恢复 / /live resume do not lift it.
- The line raised past both the line it tripped at and the day's loss, or set to 0, lifts it at once (no restart: a top-level
  setting) and says so; raised but not past the loss, it stays stopped at the new line. The next Beijing day starts afresh.
- /preopen, the control page and the resume reply say it.

Run: python tests/test_preopen_loss_line.py
"""
import asyncio
import copy
import dataclasses
import datetime as dt
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW
DAY = 86_400_000
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot = T["make_bot"]


def day_of(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).date().isoformat()


def settled(slug: str, ms: int, pnl: float) -> dict:
    """A pre-open pair settled on the Beijing day of ``ms`` with ``pnl`` (the day's figure: Ledger.day_pnl)."""
    orders = {side: {"hash": f"0x{slug}{side}", "id": f"{slug}-{side}", "state": "final", "index_set": index_set, "filled": 20.0 if side == "up" else 0.0,
                     "body": {"data": {"order": {"hash": f"0x{slug}{side}", "tokenId": f"{slug}{side}", "side": 0,
                                                 "makerAmount": str(L.to_wei(9.8)), "takerAmount": str(L.to_wei(20))}}}}
              for side, index_set in (("up", 2), ("down", 1))}
    return {"slug": slug, "key": "BTC-15M", "window": slug, "level": 0, "attempt": 0, "price": "0.49", "shares": "20", "phase": "closed",
            "accounted": True, "accounted_day": day_of(ms), "result": "down", "pnl": pnl, "start_ms": ms - 3_600_000,
            "cancel_ms": ms - 3_620_000, "expiry_ms": ms - 3_610_000, "market_id": "777",
            "name": slug, "orders": orders}


def make(**env):
    """The test suite's controller (tp.controller), the day's stop of all three off unless given, the owner's notices kept."""
    ctl, api, clock = tp.controller(**{"LIVE_MAX_DAILY_LOSS_USD": "0", **env})
    notes: list[str] = []
    ctl.owner.live_notify = lambda text, key="": notes.append(text) or True
    return ctl, api, clock, notes


def set_line(ctl, usd: float) -> None:
    """The control page saving PREOPEN_MAX_DAILY_LOSS_USD: the bot's configuration replaced (Bot.apply_config), no controller restarted."""
    ctl.owner.config = dataclasses.replace(ctl.owner.config, preopen_max_daily_loss_usd=float(usd))


async def until(cond, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"waited {timeout:g}s")


async def off_by_default() -> None:
    """0: no stop of its own, whatever the mode lost; /preopen says there is none."""
    ctl, api, clock, notes = make()
    assert ctl.loss_line() == 0.0 and m.Config.__dataclass_fields__["preopen_max_daily_loss_usd"].default == 0.0
    ctl.ledger.save(settled("a", clock.ms, -500.0))
    ctl.check_loss_stop(clock.ms)
    assert ctl.withdrawing() == "" and ctl.loss_stop() == "" and notes == [] and ctl.loss_rec == {}
    # (1.155.20: beside it the maker rebate on the day's fills — 20 Up at 49¢, 200 bps: 0.25 × 2% × 0.49 × 20 = $0.049)
    assert "\n止损：预挂今日已结算 −$500.00（另有挂单返佣预估 +$0.05）；没设预挂当日止损线（控制台预挂一组“预挂当日止损线”）；总停机线不设" in ctl.status()
    await tp.PreopenTests.finish(None, ctl)
    # ...and the day's stop of all three as before (LIVE_MAX_DAILY_LOSS_USD $200 against −$500)
    ctl, api, clock, notes = make(LIVE_MAX_DAILY_LOSS_USD="200")
    ctl.ledger.save(settled("a", clock.ms, -500.0))
    assert ctl.withdrawing() == "已达到今日真实亏损上限" and ctl.loss_stop() == ""
    await tp.PreopenTests.finish(None, ctl)


async def trips_withdraws_and_holds() -> None:
    ctl, api, clock, notes = make(PREOPEN_MAX_DAILY_LOSS_USD="100")
    pairs = await tp.PreopenTests.book_of(None, ctl, api, 3)  # three resting pairs, six open orders
    assert all(p["phase"] == "active" for p in pairs) and ctl.due(clock.ms) == []
    ctl.ledger.save(settled("s1", clock.ms, -60.0))
    ctl.check_loss_stop(clock.ms)
    assert ctl.withdrawing() == "" and notes == [] and ctl.due(clock.ms) == []
    assert "预挂当日止损线 $100（预挂再亏 $40.00 就停预挂）" in ctl.status()
    # −$105 settled today: the mode stops — withdrawing says why, every resting pair is due (whatever its cancel time), nothing new
    ctl.ledger.save(settled("s2", clock.ms, -45.0))
    how = "把“预挂当日止损线”改到大于 $105 或改成 0 就恢复，不改的话北京时间 0 点自动恢复"
    why = f"预挂止损：预挂今日已结算 −$105.00，到了预挂当日止损线 $100，今天不再挂；{how}"
    assert ctl.withdrawing() == why == ctl.loss_stop() == ctl.blocked() == ctl.hold(), ctl.withdrawing()
    assert sorted(p["slug"] for p in ctl.due(clock.ms)) == sorted(p["slug"] for p in pairs)
    # the cancellation loop: the trip kept and told once, the six orders withdrawn — a free withdrawal (no attempt used up)
    task = asyncio.create_task(ctl.cancellation_loop())
    try:
        await until(lambda: len(api.removed) == 6 and len(notes) == 1)
    finally:
        ctl.stop.set()
        await asyncio.gather(task, return_exceptions=True)
        ctl.stop.clear()  # (the loop ended for the test: the mode itself goes on)
    rows = ctl.ledger.rows
    assert all(rows[p["slug"]]["phase"] != "active" and rows[p["slug"]]["reason"] == "到时撤单或真实交易暂停" and rows[p["slug"]].get("free") for p in pairs)
    assert not any(P.counts_against(rows[p["slug"]]) for p in pairs), "a free withdrawal: none of the window's attempts used up"
    assert ctl.loss_rec == {"day": day_of(clock.ms), "line": 100.0, "pnl": -105.0, "at": clock.ms}, ctl.loss_rec
    assert notes == ["🛑 开盘前预挂：预挂今日已结算 −$105.00，到了预挂当日止损线 $100——预挂的挂单全部撤掉、今天不再挂（撤单以 Predict 的确认为准；"
                     "已成交的等结果照常结算）。原策略和规则吃单照常。想今天恢复：把控制台“预挂当日止损线”改到大于 $105（今天预挂已亏的数）或改成 0，"
                     "保存后马上恢复；不改的话北京时间 0 点自动恢复（点“恢复”或 /live resume 不解除它）。"], notes
    ctl.check_loss_stop(clock.ms + 500)
    assert len(notes) == 1, "told once"
    status = ctl.status()
    assert status.startswith(f"开盘前自动预挂：暂停，{why}\n"), status[:300]
    assert "预挂当日止损线 $100（已触发：今天不再挂）" in status
    # a win settled since (a filled pair of before the stop): −$95, over the line again — held all the same
    clock.ms += 600_000
    ctl.ledger.save(settled("s3", clock.ms, 10.0))
    ctl.check_loss_stop(clock.ms)
    held = ("预挂止损：今天 09:00 预挂已结算亏到 −$105.00，到了预挂当日止损线 $100，今天不再挂（现在 −$95.00）；"
            "把“预挂当日止损线”改到大于 $100 或改成 0 就恢复，不改的话北京时间 0 点自动恢复")
    assert ctl.withdrawing() == held and len(notes) == 1, ctl.withdrawing()
    # a line lowered under the trip's: still stopped, nothing kept anew
    set_line(ctl, 80)
    ctl.check_loss_stop(clock.ms)
    lowered = ("预挂止损：预挂今日已结算 −$95.00，到了预挂当日止损线 $80，今天不再挂；"
               "把“预挂当日止损线”改到大于 $100 或改成 0 就恢复，不改的话北京时间 0 点自动恢复")  # (past the trip's $100 to lift it)
    assert ctl.withdrawing() == lowered and ctl.loss_rec["line"] == 100.0 and len(notes) == 1, ctl.withdrawing()
    # raised past the trip's $100 but not past it far enough to matter (−$95 above −$96 — and $96 is under the trip's $100): stopped
    set_line(ctl, 96)
    ctl.check_loss_stop(clock.ms)
    assert ctl.withdrawing().startswith("预挂止损：今天 09:00 预挂已结算亏到 −$105.00，到了预挂当日止损线 $100") and len(notes) == 1
    # raised past the trip's $100, the day (−$95) above the new line: lifted at once — said; the pairs quoted again later
    set_line(ctl, 101)
    assert ctl.withdrawing() == "", "at once, before the loop's pass"
    ctl.check_loss_stop(clock.ms)
    assert ctl.loss_rec == {} and ctl.ledger.kept(P.LOSS_STOP_KEY) == {}
    assert notes[-1] == ("▶️ 开盘前预挂：预挂止损已解除——预挂当日止损线改成了 $101，今天预挂已结算 −$95.00；恢复挂单，撤掉的场次还没到“距开场不足几秒不再新挂”的会重新挂。"
                         "预挂今天再亏到 −$101.00 会再停"), notes[-1]
    # a further loss: tripped again at the new line, told again
    ctl.ledger.save(settled("s4", clock.ms, -6.0))
    ctl.check_loss_stop(clock.ms)
    assert ctl.withdrawing().startswith("预挂止损：预挂今日已结算 −$101.00，到了预挂当日止损线 $101，今天不再挂；") and len(notes) == 3
    assert notes[-1].startswith("🛑 开盘前预挂：预挂今日已结算 −$101.00，到了预挂当日止损线 $101——")
    # raised, but not past the day's loss: stopped at the new line (kept at it: a later win does not lift it either)
    ctl.ledger.save(settled("s5", clock.ms, -4.0))  # −$105
    set_line(ctl, 104)
    ctl.check_loss_stop(clock.ms)
    assert ctl.loss_rec["line"] == 104.0 and len(notes) == 4 and "到了预挂当日止损线 $104——" in notes[-1]
    assert "改到大于 $105（今天预挂已亏的数）" in notes[-1]
    ctl.ledger.save(settled("s6", clock.ms, 5.0))  # −$100: over the $104 line, held by its trip
    assert ctl.withdrawing().startswith("预挂止损：今天 09:10 预挂已结算亏到 −$105.00，到了预挂当日止损线 $104，今天不再挂（现在 −$100.00）"), ctl.withdrawing()
    ctl.ledger.save(settled("s7", clock.ms, -5.0))  # −$105 again
    # set to 0: lifted at once
    set_line(ctl, 0)
    assert ctl.withdrawing() == ""
    ctl.check_loss_stop(clock.ms)
    assert ctl.loss_rec == {} and notes[-1] == ("▶️ 开盘前预挂：预挂止损已解除——预挂当日止损线改成了 0（不设），今天预挂已结算 −$105.00；"
                                               "恢复挂单，撤掉的场次还没到“距开场不足几秒不再新挂”的会重新挂"), notes[-1]
    # back to $100 the same day, −$105 still: stopped again (a line is judged by the day's figure)
    set_line(ctl, 100)
    assert ctl.withdrawing().startswith("预挂止损：预挂今日已结算 −$105.00")
    ctl.check_loss_stop(clock.ms)
    # the next Beijing day: nothing of today's — today's P&L starts at nothing
    clock.ms = int(dt.datetime(2026, 11, 7, 0, 0, 1, tzinfo=m.BEIJING).timestamp() * 1000)
    assert ctl.loss_today() is None and ctl.daily_pnl() == 0.0 and ctl.withdrawing() == ""
    ctl.check_loss_stop(clock.ms)
    assert len(notes) == 6, "no lift notice at midnight: the trip's notice said it would end then"
    await tp.PreopenTests.finish(None, ctl)


async def kept_across_a_restart() -> None:
    with tempfile.TemporaryDirectory() as folder:
        db = {"STATE_DB": str(pathlib.Path(folder) / "state.sqlite3")}
        ctl, api, clock, notes = make(PREOPEN_MAX_DAILY_LOSS_USD="50", **db)
        ctl.ledger.save(settled("s1", clock.ms, -70.0))
        ctl.check_loss_stop(clock.ms)
        ctl.ledger.save(settled("s2", clock.ms, 30.0))  # −$40: over the line, held by the trip
        assert ctl.withdrawing().startswith("预挂止损：今天 09:00 预挂已结算亏到 −$70.00，到了预挂当日止损线 $50")
        await tp.PreopenTests.finish(None, ctl)
        again, api, clock, notes = make(PREOPEN_MAX_DAILY_LOSS_USD="50", **db)  # a restart (a deploy): the trip read back
        assert again.loss_rec["line"] == 50.0 and again.withdrawing().startswith("预挂止损：今天 09:00 预挂已结算亏到 −$70.00")
        again.check_loss_stop(clock.ms)
        assert notes == [], "nothing said again"
        await tp.PreopenTests.finish(None, again)


async def beside_the_day_stop_of_all_three() -> None:
    """The bot itself: the model trader not stopped by the pre-open line; the resume (the page's 恢复) not lifting it, and saying so;
    the control page's figures."""
    r = make_bot(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_MAX_DAILY_LOSS_USD="100")
    await r.live_prepare()
    r.preopen = P.Controller(r)
    assert r.control_value("PREOPEN_MAX_DAILY_LOSS_USD") == "100" and r.preopen.loss_line() == 100.0
    r.preopen.ledger.save(settled("s1", r.market.now_ms(), -105.0))
    r.live_check_kill(r.sim_trades(), r.market.now_ms())
    why = r.preopen.loss_stop()
    assert why.startswith("预挂止损：预挂今日已结算 −$105.00，到了预挂当日止损线 $100") and r.preopen.withdrawing() == why
    assert r.live_killed() == "" and r.live_paused() == "", "the model trader's day goes on: −$105 of $1,000"
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert reply == f"▶️ 真实交易已恢复：满足条件的建议会重新下单；开盘前预挂模式仍不挂单：{why}。", reply
    assert r.preopen.withdrawing() == why, "not lifted by the resume"
    assert r.preopen_page()["loss_stop"] == why
    # the line raised past the loss on the page (Bot.apply_config): lifted, no controller restarted
    ctl = r.preopen
    r.apply_config(dataclasses.replace(r.config, preopen_max_daily_loss_usd=200.0))
    assert r.preopen is ctl and ctl.withdrawing() == "" and ctl.loss_stop() == ""
    r.__dict__.pop("preopen_page_held", None)  # (the page's copy, past its PREOPEN_PAGE_SECONDS)
    assert "loss_stop" not in r.preopen_page(), "left out while it does not hold the mode (the block as before 1.155.12)"
    # the day's stop of all three still counts the pre-open mode's loss (−$105 of a $100 cap: tripped, as before)
    r.apply_config(dataclasses.replace(r.config, live_max_daily_loss_usd=100.0))
    r.live_check_kill(r.sim_trades(), r.market.now_ms())
    assert r.live_killed().startswith("今日已结算亏损 −$105.00") and ctl.withdrawing() == r.live_killed()
    ctl.ledger.close()


def control_page() -> None:
    form = m.CONTROL_FORMS["PREOPEN_MAX_DAILY_LOSS_USD"]
    assert form == {"kind": "number", "group": "预挂", "presets": ["0", "50", "100", "200", "300", "500"], "unit": "$", "zero": "不设"}
    label = next((lab, hint) for k, lab, hint in m.CONTROL_KEYS if k == "PREOPEN_MAX_DAILY_LOSS_USD")
    assert label[0] == "预挂当日止损线（$）" and "点“恢复”或 /live resume 不解除它" in label[1]
    keys = [k for k, _, _ in m.CONTROL_KEYS]
    assert keys.index("PREOPEN_MAX_DAILY_LOSS_USD") == keys.index("PREOPEN_MAX_OPEN_USD") + 1
    base = {"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:"}
    assert m.Config.from_env(base).preopen_max_daily_loss_usd == 0.0
    assert m.Config.from_env({**base, "PREOPEN_MAX_DAILY_LOSS_USD": "150.5"}).preopen_max_daily_loss_usd == 150.5
    for bad in ("-1", "abc", "1e12"):
        try:
            m.Config.from_env({**base, "PREOPEN_MAX_DAILY_LOSS_USD": bad})
        except ValueError as error:
            assert "PREOPEN_MAX_DAILY_LOSS_USD" in str(error), error
        else:
            raise AssertionError(bad)
    page = m.CONTROL_PAGE
    assert '"PREOPEN_MAX_DAILY_LOSS_USD"' in page and "预挂当日止损线 " in page and "开盘前预挂不会因此恢复——" in page
    assert P.usd_short(105.0) == "$105" and P.usd_short(105.37) == "$105.37" and P.usd_short(1000) == "$1,000"


async def quote_all(ctl) -> tuple[list[str], list[str]]:
    """One discovery pass (a full scan), every queued level put to place_pair as the placement workers would (as
    test_audit_preopen's _quote_all): the windows placed, and those held back ("held": the worker parks them, nothing sent)."""
    ctl.full_scan_ms = 0
    await ctl.discover()
    for slug, (_, c) in list(ctl.parked.items()):  # (a listing's deeper levels, their wait over)
        if c.pop("deep_wait", None):
            del ctl.parked[slug]
            ctl.queue.put_nowait((P.queue_rank(c), slug, c))
    placed, held = [], []
    while not ctl.queue.empty():
        _, _, c = ctl.queue.get_nowait()
        ctl.account_at = ctl.now()
        got = await ctl.place_pair(c)
        assert got in ("", "held"), (c["slug"], got)
        ctl.queued.discard(c["slug"])
        (held if got else placed).append(c["slug"])
    return sorted(placed), sorted(held)


async def quoted_again_after_the_lift() -> None:
    """What the lift's notice says: the withdrawn windows still before their entry cutoff are quoted again (new orders), none
    of their attempts used up by the stop — and nothing is quoted while it stands."""
    rows = [tp.market(at=NOW + k * 15 * 60_000, mid=200 + k) for k in range(1, 5)]
    ctl, api, clock = tp.controller(rows, PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="60", PREOPEN_SHARES="10",
                                    LIVE_MAX_DAILY_LOSS_USD="0", PREOPEN_MAX_DAILY_LOSS_USD="50")
    notes: list[str] = []
    ctl.owner.live_notify = lambda text, key="": notes.append(text) or True
    windows, held = await quote_all(ctl)
    first = {x["orders"]["up"]["hash"] for x in ctl.ledger.rows.values()}
    assert len(windows) == 4 and held == [] and len(first) == 4, windows
    ctl.ledger.save(settled("lost", clock.ms, -60.0))  # an earlier window settled today: −$60 against the $50 line
    task = asyncio.create_task(ctl.cancellation_loop())
    try:
        await until(lambda: len(api.removed) == 8 and len(notes) == 1)
    finally:
        ctl.stop.set()
        await asyncio.gather(task, return_exceptions=True)
        ctl.stop.clear()
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    waiting = [x for x in ctl.ledger.rows.values() if not x.get("accounted") and x["phase"] != "active"]
    clock.ms = max(clock.ms, *(int(x.get("retry_ms") or 0) for x in waiting))  # the withdrawn pairs' records read a minute on
    for x in waiting:
        ctl.bookkeep(x)
        ctl.launch_reconcile(x)
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert all(x.get("accounted") for x in ctl.ledger.rows.values()), "the withdrawn pairs cleared"
    sent = len(api.sent)
    assert await quote_all(ctl) == ([], windows), "nothing quoted while the stop stands: each window held back (parked, no attempt)"
    assert len(api.sent) == sent and not [x for x in ctl.ledger.rows.values() if x["phase"] == "active"]
    set_line(ctl, 70)  # past the $50 it tripped at and the $60 lost
    ctl.check_loss_stop(clock.ms)
    assert ctl.withdrawing() == "" and len(notes) == 2 and notes[-1].startswith("▶️ 开盘前预挂：预挂止损已解除"), notes
    assert await quote_all(ctl) == (windows, []), "every window quoted again"
    again = {x["orders"]["up"]["hash"] for x in ctl.ledger.rows.values() if x["phase"] == "active"}
    assert len(again) == 4 and not again & first, "new orders"
    strikes = P.window_strikes(ctl.ledger.rows.values())  # ("lost", this test's settled record, has no reason: not the stop's)
    assert not set(strikes) & set(windows), f"the stop counted against no window: {strikes}"
    await tp.PreopenTests.finish(None, ctl)


async def main() -> None:
    control_page()
    await off_by_default()
    await trips_withdraws_and_holds()
    await kept_across_a_restart()
    await beside_the_day_stop_of_all_three()
    await quoted_again_after_the_lift()


asyncio.run(main())
print("PREOPEN_LOSS_LINE_OK")
