"""Audit of the automatic redeem (自动领取): regression tests for the verified findings fixed here (fakes only, offline —
never Predict, a BNB node or Telegram)."""
import asyncio, json, pathlib, sys, tempfile, time, urllib.parse
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m  # noqa: F401
import live as L

# test_trading's fakes (FakeApi, FakeChain, make_bot …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, market_json, NOW, WEI = T["make_bot"], T["market_json"], T["NOW"], T["WEI"]
MIN = 60_000


def cond(mid) -> str:
    return "0x" + f"{int(mid):064x}"


def mk(mid, won=0, status=None):
    """A two-outcome market by Predict's word: unresolved, or resolved with index set ``won`` the winner."""
    raw = {**market_json(str(mid), status=status or ("RESOLVED" if won else "REGISTERED")), "conditionId": cond(mid)}
    if won:
        raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == won else "LOST"} for o in raw["outcomes"]]
    return raw


def held(mid, index_set=1, shares=10):
    """``shares`` held on a market's outcome (a row in the documented shape: no time on it)."""
    return {"id": f"p{mid}:{index_set}", "market": {"id": int(mid), "title": f"window {mid}"},
            "outcome": {"name": "Up" if index_set == 1 else "Down", "indexSet": index_set}, "amount": str(shares * WEI)}


class Canned:
    """Predict's REST API in miniature, under the REAL PredictApi: GET /positions paged by first / after (a cursor per page,
    none on the last), GET /markets/{id}. Every request is logged."""
    def __init__(self):
        self.rows, self.markets, self.log = [], {}, []

    def __call__(self, url, payload=None, timeout=15, headers=None):
        path = url.replace(m.PREDICT_REST, "")
        self.log.append(path)
        if path.startswith("/positions?"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            first, start = int(q["first"][0]), int(q["after"][0][1:]) if "after" in q else 0
            more = start + first < len(self.rows)
            return json.dumps({"success": True, "data": self.rows[start:start + first], "cursor": f"c{start + first}" if more else None}).encode()
        if path.startswith("/markets/"):
            return json.dumps({"success": True, "data": self.markets[path.split("/")[2]]}).encode()
        raise m.RemoteError(f"HTTP 404: {path}")


async def ready_bot(**env):
    bot = make_bot(**env)
    await bot.live_prepare()
    assert bot.live.ready, bot.live.not_ready_why
    return bot


def notices(bot) -> list:
    """The bot's Telegram notices, kept instead of sent: [(key, text)]."""
    sent: list = []
    bot.live_notify = lambda text, key="": sent.append((key, text))
    return sent


# --- RDM-POSITIONS-CUT ----------------------------------------------------------------------------------------------------------
async def positions_cut():
    """RDM-POSITIONS-CUT: the redeem read the positions through api.positions() — ORDERS_PAGES_MAX pages (1000 rows at 50 a page)
    — and never looked whether that was the whole list. The bot never burns a losing token, so while Predict lists resolved
    losers the list grows with every filled window (how fast is not measured): a winner listed past the cut was never redeemed
    by any round, the round said 持仓 1000 个：输掉的 1000 and /live redeem check 赢的都领完了. The redeem now reads LIVE_REDEEM_PAGES
    deep with its own answer (positions_read), the minute readers keep their twenty pages and their flag, and a list longer
    still is said — the summary, the check, /live redeem, one notice an hour — never taken for the whole."""
    bot = await ready_bot()
    server, plain = Canned(), m._http_get
    m._http_get = server
    try:
        api = L.PredictApi(m.PREDICT_REST, "k", None)
        api.jwt, api.ORDERS_PAGE = "t", 5  # five rows a page: the shared cap (ORDERS_PAGES_MAX = 20 pages) ends at row 100
        bot.live.api = api
        dead = [str(9000 + i) for i in range(120)]  # 120 old positions resolved against the bot, marked lost long ago
        for mid in dead:
            bot.store.put(f"live:redeemed:{mid}:1", {"at": NOW - 86_400_000, "lost": True})
        server.rows = [held(mid) for mid in dead] + [held(500)]  # the winner is row 121, Predict lists the oldest first
        server.markets["500"] = mk(500, won=1)
        # the once-a-minute readers keep their twenty pages and their flag
        assert len(await api.positions()) == 100 and api.positions_complete is False
        # (a) the automatic round reads its own way deeper: the winner past the cut redeemed — once
        server.log.clear()
        done = await bot.live_redeem(NOW)
        assert len(done) == 1 and "已领取 window 500 Up 10 份：0xredeem" in done[0], (done, bot.live_redeem_last)
        assert [cid for cid, *_ in bot.live.chain.redeemed] == [cond(500)] and bot.store.get("live:redeemed:500:1")["tx"] == "0xredeem"
        pages = [p for p in server.log if p.startswith("/positions")]
        assert len(pages) == 25 and server.log.count("/markets/500") == 1, server.log  # 121 rows at 5 a page; the lost ones not read
        assert api.positions_complete is False, "the redeem's read writes no flag of the minute readers"
        assert bot.live_redeem_last["cut"] == 0 and "其余没检查" not in bot.live_redeem_summary(bot.live_redeem_last), bot.live_redeem_last
        assert bot.live_redeem_last["counts"] == {"redeemed": 1, "lost": 120}, bot.live_redeem_last
        assert await bot.live_redeem(NOW + 10 * MIN) == [] and len(bot.live.chain.redeemed) == 1, "never twice"
        report = await bot.live_redeem_report(NOW + 11 * MIN)
        assert "其余没检查" not in report and "结论：有持仓已经发过领取交易并上链" in report, report  # the whole list read: no cut words
        # (b) a list longer than even the redeem's own read (here 10 pages = 50 rows): said everywhere, never an all-clear
        bot.LIVE_REDEEM_PAGES = 10
        sent = notices(bot)
        assert await bot.live_redeem(NOW + 20 * MIN) == []
        last = bot.live_redeem_last
        assert last["cut"] == 50 and last["counts"] == {"lost": 50}, last
        assert bot.live_redeem_summary(last) == "持仓 50 个：输掉的 50；⚠️ 持仓列表超过 50 条，只读到前 50 条，其余没检查", bot.live_redeem_summary(last)
        assert [k for k, _ in sent] == ["redeem:cut"] and "超过 50 条，只读到前 50 条" in sent[0][1] and "Predict 网站" in sent[0][1], sent
        assert "持仓列表超过 50 条" in bot.live_errors[-1], bot.live_errors[-1:]
        assert "持仓列表超过 50 条，只读到前 50 条，其余没检查" in bot.live_redeem_status_line(), bot.live_redeem_status_line()
        report = await bot.live_redeem_report(NOW + 21 * MIN)
        verdict = next(line for line in report.split("\n") if line.startswith("结论："))
        assert verdict.startswith("结论：持仓列表超过 50 条，只读到前 50 条，其余没检查") and "赢的都领完了" not in report, report
        assert "持仓 50 个：输掉的 50（⚠️ 持仓列表超过 50 条，只读到前 50 条，其余没检查）" in report, report
        answer = await bot.live_action("redeem", [], NOW + 22 * MIN)
        assert answer.startswith("读到的持仓里没有可领取的：持仓 50 个：输掉的 50；⚠️ 持仓列表超过 50 条") and "没有可领取的已结算持仓" not in answer, answer
        assert [k for k, _ in sent] == ["redeem:cut"], ("one notice an hour, on its own timer", sent)
        # (c) a stand-in client without positions_read: its own read and its own flag, as before
        bot.LIVE_REDEEM_PAGES = L.LiveBot.LIVE_REDEEM_PAGES
        fake = T["FakeApi"]()
        fake.positions_rows, fake.markets["500"], fake.positions_complete = [held(500)], mk(500, won=1), False
        bot.live.api = fake
        bot.store.delete_keys(["live:redeemed:500:1"])
        done = await bot.live_redeem(NOW + 80 * MIN)
        assert len(done) == 1 and bot.live_redeem_last["cut"] == 1, bot.live_redeem_last
    finally:
        m._http_get = plain
    print("RDM_POSITIONS_CUT_OK")


asyncio.run(positions_cut())


# --- RDM-ROUND-VOID -------------------------------------------------------------------------------------------------------------
def due(bot) -> float:
    """Seconds until the next automatic redeem round is due (live_redeem_tick's own test)."""
    return bot.LIVE_REDEEM_SECONDS - (time.monotonic() - bot.live_last_redeem)


async def auto_round(bot):
    """One automatic round, as the redeem's own timer starts it when due."""
    bot.live_last_redeem = -1e9
    bot.live_redeem_tick()
    await bot.live_redeem_task


async def round_void():
    """RDM-ROUND-VOID: the tick stamps the clock before the round runs, and a round that could not look — the key's 429 cooldown
    (shared with the pre-open mode's orders and cancels), one failed positions read, the sign-in not there yet — or whose market
    reads a rate limit cut short, left every waiting winner ten more minutes (the round a win had brought included). Such a round
    now brings the next one soon: after the cooldown, 30 / 60 / 120 s, three times in a row at most, never later than a round
    already due; a round that looked, a mid-pass failure, low gas and the dry run keep the ten minutes."""
    cooling_text = "Predict 接口限流冷却中（15 秒后重试）"

    async def account(*winners):
        bot = await ready_bot()
        fake = bot.live.api
        fake.blocked_until, plain = 0.0, fake.positions
        fake.positions_rows = [held(mid) for mid in winners]
        fake.markets.update({str(mid): mk(mid, won=1) for mid in winners})
        return bot, fake, plain

    # (a) the key cooling when the round starts: nothing read — the next round the cooldown's end + 30 s on, not 600
    bot, fake, plain = await account(500)

    async def refused():
        raise m.RemoteError(cooling_text, 15)
    fake.positions, fake.blocked_until = refused, time.monotonic() + 15
    await auto_round(bot)
    assert bot.live_redeem_last["error"] == "读取持仓失败：" + cooling_text and bot.live.chain.redeemed == [], bot.live_redeem_last
    assert 40 <= due(bot) <= 46, due(bot)
    task = bot.live_redeem_task
    bot.live_redeem_tick()
    assert bot.live_redeem_task is task, "inside the wait: no round"
    fake.positions, fake.blocked_until = plain, 0.0
    bot.live_last_redeem -= due(bot) + 1  # the wait is over
    bot.live_redeem_tick()
    assert bot.live_redeem_task is not task
    await bot.live_redeem_task
    assert [cid for cid, *_ in bot.live.chain.redeemed] == [cond(500)] and bot.live_redeem_again_n == 0, bot.live_redeem_last
    assert due(bot) > 595, ("a round that looked keeps the ten minutes", due(bot))
    # (b) the positions read failing round after round: 30, 60, 120 s, then the usual cadence; a round that looks starts over
    bot, fake, plain = await account(500)

    async def down():
        raise m.RemoteError("HTTP 500: Internal Server Error")
    fake.positions, waits = down, []
    for _ in range(5):
        await auto_round(bot)
        waits.append(round(due(bot)))
    assert waits == [30, 60, 120, 600, 600] and bot.live_redeem_last["error"] == "读取持仓失败：HTTP 500: Internal Server Error", (waits, bot.live_redeem_last)
    fake.positions = plain
    await auto_round(bot)
    assert len(bot.live.chain.redeemed) == 1 and due(bot) > 595 and bot.live_redeem_again_n == 0
    fake.positions = down
    await auto_round(bot)
    assert round(due(bot)) == 30, due(bot)
    # (c) never inside the cooldown, and never later than a round already due (min, as live_redeem_soon)
    fake.blocked_until = time.monotonic() + 100
    bot.live_last_redeem = time.monotonic()
    bot.live_redeem_pull(5)
    assert 129 <= due(bot) <= 131, due(bot)
    fake.blocked_until = 0.0
    bot.live_redeem_soon()
    assert due(bot) <= 20, due(bot)
    bot.live_redeem_pull(45)
    assert due(bot) <= 20, ("a sooner round is not put off", due(bot))
    # (d) not signed in yet: the next round past the sign-in's once-a-minute throttle, not ten minutes on
    bot, fake, plain = await account(500)
    bot.live.account_error = "账户校验失败：RPC 超时"
    await auto_round(bot)
    assert bot.live_redeem_last["error"].startswith("真实交易未就绪") and 58 <= due(bot) <= 66, (bot.live_redeem_last, due(bot))
    # (e) a rate limit in the middle of the market reads: the rest once the cooldown is over (7 s + 30 s), not ten minutes on
    bot, fake, plain = await account(501, 502, 503)
    reads, market = [], fake.market

    async def limited(mid):
        reads.append(str(mid))
        if len(reads) == 2:
            fake.blocked_until = time.monotonic() + 7
            raise m.RemoteError("HTTP 429: Too Many Requests", 7)
        return await market(mid)
    fake.market = limited
    await auto_round(bot)
    assert bot.live_redeem_last["counts"] == {"redeemed": 1, "unread": 2} and bot.live_redeem_last["limited"], bot.live_redeem_last
    assert 35 <= due(bot) <= 38, due(bot)
    fake.blocked_until = 0.0
    await auto_round(bot)
    assert sorted(cid for cid, *_ in bot.live.chain.redeemed) == [cond(501), cond(502), cond(503)] and due(bot) > 595, bot.live_redeem_last
    # (f) the usual cadence: a failure in the middle of the pass (its own label), no gas, a dry run, /live redeem
    bot, fake, plain = await account(500)
    bot.position_time = lambda row: 1 // 0
    await auto_round(bot)
    assert bot.live_redeem_last["error"].startswith("这一轮中途出错：") and due(bot) > 595, (bot.live_redeem_last, due(bot))
    del bot.position_time
    bot.live.chain.bnb = 10 ** 13
    await bot.live.refresh_balance()
    await auto_round(bot)
    assert bot.live_redeem_last["counts"] == {"claimable": 1} and bot.live.chain.redeemed == [] and due(bot) > 595, bot.live_redeem_last
    bot.live.chain.bnb = 10 ** 17
    await bot.live.refresh_balance()
    fake.positions = down
    bot.live_last_redeem = stamp = time.monotonic()
    report = await bot.live_redeem_report(NOW)  # (RDM-CHECK-ABORT: the check answers with what it has; it used to raise here)
    assert "结论：这次读不了持仓：HTTP 500" in report, report
    try:
        await bot.live_redeem(NOW)
        assert False, "/live redeem's read failed"
    except m.RemoteError as error:
        assert "HTTP 500" in str(error)
    assert bot.live_last_redeem == stamp, "/live redeem and the check never move the automatic clock"
    # (g) no round has looked for half an hour (a cause that does not pass): said on Telegram, once an hour
    sent = notices(bot)
    bot.live_redeem_whole_at = time.monotonic() - bot.LIVE_REDEEM_STUCK_SECONDS - 1
    for _ in range(3):
        await auto_round(bot)
    assert [k for k, _ in sent] == ["redeem:read"] and "分钟没能看完持仓（读取持仓失败：HTTP 500" in sent[0][1], sent
    fake.positions = plain
    await auto_round(bot)
    assert time.monotonic() - bot.live_redeem_whole_at < 5 and len(bot.live.chain.redeemed) == 1
    print("RDM_ROUND_VOID_OK")


asyncio.run(round_void())


# --- RDM-UNSENT-RETRY-GRID ------------------------------------------------------------------------------------------------------
class Clock:
    """live.py's ``time`` made virtual (monotonic and wall clock): a test lets minutes pass at once (``L.time = Clock()``)."""
    def __init__(self):
        self.t = 1_000_000.0

    def monotonic(self):
        return self.t

    def time(self):
        return 1.79e9 + self.t

    def __getattr__(self, name):
        return getattr(time, name)


class Behind(T["FakeChain"]):
    """The chain a moment behind Predict's result: a condition's redeem reverts in the gas estimate (TxNotSent: nothing sent,
    nothing spent) until the chain has its result. ``ready``: condition -> clock time; ``at``: condition -> when redeemed."""
    def __init__(self, clock):
        super().__init__()
        self.clock, self.ready, self.at, self.refused = clock, {}, {}, 0

    async def redeem(self, cid, index_set, amount, neg, yb):
        if self.clock.t < self.ready.get(cid, 0.0):
            self.refused += 1
            raise L.TxNotSent("RPC 错误：execution reverted")
        tx = await super().redeem(cid, index_set, amount, neg, yb)
        self.at[cid] = self.clock.t
        return tx


async def unsent_retry_grid():
    """RDM-UNSENT-RETRY-GRID: a redeem that never left (TxNotSent: the chain a moment behind Predict's result, an RPC blip) waits,
    and nothing brings a round when the wait ends: the retry is the next round that comes, and one coming inside the wait
    starts the ten minutes afresh. The package's first fix pulled the next round to the wait's end — with the chain behind,
    every win's first try fails so and each brought a round of its own (a positions read and market reads more on the key the
    orders share: 20-60 % more a day), the cap of three in a row never reached; and after the fourth failure it said 「下一轮再试，
    最迟约 10 分钟」 while a round inside the wait made it 14.5. Now no round is brought: a position's first such try waits a
    minute (the rounds that come anyway take it), the later ones five, and the texts say 1～11 / 5～15 分钟后的下一轮 — the
    bound a round inside the wait gives. Driven through the real tick on a virtual clock; fakes only."""
    import re
    plain_time = L.time
    clock = L.time = Clock()
    try:
        async def run_for(bot, seconds, events=()):
            """The redeem's own timer for ``seconds``: a tick every LIVE_REDEEM_TICK_SECONDS, each round run to its end (a round
            takes no virtual time); ``events`` ((offset, callable)) happen on their tick. The rounds' start times."""
            start, starts, todo = clock.t, [], sorted(events, key=lambda e: e[0])
            while clock.t - start < seconds:
                while todo and todo[0][0] <= clock.t - start:
                    todo.pop(0)[1]()
                before = bot.live_redeem_task
                bot.live_redeem_tick()
                if bot.live_redeem_task is not before:
                    starts.append(clock.t)
                    await bot.live_redeem_task
                clock.t += bot.LIVE_REDEEM_TICK_SECONDS
            return starts

        async def account(*mids):
            bot = await ready_bot()
            chain = bot.live.chain = Behind(clock)
            fake = bot.live.api
            fake.positions_rows = [held(mid) for mid in mids]
            fake.markets.update({str(mid): mk(mid) for mid in mids})
            bot.live_last_redeem = clock.t  # (a round just ran)
            return bot, fake, chain, notices(bot)

        def span(text):
            """The seconds a text promises the retry in, (soonest, latest), from its 「a～b 分钟后的下一轮」."""
            found = re.search(r"(\d+)～(\d+) 分钟后的下一轮", text)
            assert found, ("the retry said with its bound", text)
            return int(found[1]) * 60, int(found[2]) * 60

        due = lambda bot: bot.LIVE_REDEEM_SECONDS - (clock.t - bot.live_last_redeem)
        left = lambda bot, key: bot.LIVE_REDEEM_RETRY_SECONDS - (clock.t - bot.live_redeem_failed[key])
        # (a) the round a win brings finds the chain behind: the first try never left — a minute's wait and no round brought for
        #     it (the next is the usual one, ten minutes after this round's start); the line and the ⚠️ say 1～11 分钟后的下一轮
        bot, fake, chain, sent = await account()
        fake.positions_rows, fake.markets["510"] = [held(510)], mk(510, won=1)
        chain.ready[cond(510)] = clock.t + 10 ** 6
        bot.live_redeem_soon("510")
        starts = await run_for(bot, 30)
        tf, note = starts[0], bot.live_errors[-1]
        assert len(starts) == 1 and bot.live_redeem_last["counts"] == {"failed": 1}, bot.live_redeem_last
        assert note.endswith("领取 window 510 失败：RPC 错误：execution reverted（交易没发出，1～11 分钟后的下一轮再试）"), note
        assert sent == [("redeem:fail", "⚠️ 自动领取：1 个已结算的持仓没领成（window 510：RPC 错误：execution reverted），"
                                        "1～11 分钟后的下一轮自动再试。/live redeem check 查看原因")], sent
        assert 0 < left(bot, "live:redeemed:510:1") <= bot.LIVE_REDEEM_UNSENT_FIRST_SECONDS, left(bot, "live:redeemed:510:1")
        assert due(bot) > bot.LIVE_REDEEM_SECONDS - 15, ("no round brought for the retry", due(bot))  # (before: 291 — pulled)
        # (b) the worst case it promises: another win's round inside that minute finds it waiting and starts the ten minutes
        #     afresh; the chain has the result a minute on. Retried by the next round that comes — inside 1～11 minutes, and no
        #     round but the one the win brought and the usual one
        chain.ready[cond(510)] = tf + 60
        starts = await run_for(bot, 15 * 60, [(25, lambda: bot.live_redeem_soon())])
        assert len(starts) == 2 and starts[0] - tf < 60 and chain.at.get(cond(510)) == starts[1], (starts, tf, chain.at)
        lo, hi = span(note)
        assert lo <= chain.at[cond(510)] - tf <= hi, (chain.at[cond(510)] - tf, note)
        assert len(chain.redeemed) == 1 and bot.live_redeem_unsent == {}, (chain.redeemed, bot.live_redeem_unsent)
        # (c) the chain refusing on: the second, third and fourth tries in a row wait five minutes; the second and third say
        #     5～15 分钟后的下一轮; the market stays named for the first three (the retry reads it first), not after — winners the
        #     chain refuses for good never take every round's reads — so the fourth, back in the rotation, says the wait and the
        #     turn with no latest (FR-UNSENT-RETRY-TEXT: its 5～15 was broken with more markets than a round reads: 20-40 minutes)
        bot, fake, chain, sent = await account()
        fake.positions_rows, fake.markets["520"] = [held(520)], mk(520, won=1)
        chain.ready[cond(520)] = clock.t + 10 ** 6
        for runs in (1, 2, 3, 4):
            bot.live_redeem_failed.clear()  # (its wait over)
            bot.live_last_redeem = -1e9  # (a round due)
            starts = await run_for(bot, 5)
            tf, note = starts[0], bot.live_errors[-1]
            wait = bot.LIVE_REDEEM_UNSENT_FIRST_SECONDS if runs == 1 else bot.LIVE_REDEEM_UNSENT_RETRY_SECONDS
            said = ("1～11 分钟后的下一轮" if runs == 1 else "5～15 分钟后的下一轮" if runs <= bot.LIVE_REDEEM_UNSENT_NAMED
                    else f"每轮最多读 {bot.LIVE_REDEEM_READS} 个市场，5 分钟后起轮到读它的市场时")
            assert note.endswith(f"（交易没发出，{said}再试）"), (runs, note)
            assert wait - 10 < left(bot, "live:redeemed:520:1") <= wait and due(bot) > bot.LIVE_REDEEM_SECONDS - 10, (runs, due(bot))
            assert bot.live_redeem_unsent == {"live:redeemed:520:1": runs}, bot.live_redeem_unsent
            assert ("520" in bot.live_redeem_first) == (runs <= bot.LIVE_REDEEM_UNSENT_NAMED), (runs, bot.live_redeem_first)
        # the reviewer's case: another win's round 250 s after the fourth (inside its five minutes), then the chain has it — the
        # retry 14.5 minutes on (said: 最迟约 10 分钟 before, then 5～15 — FR-UNSENT-RETRY-TEXT: no latest now), after the 5 said
        chain.ready[cond(520)] = tf + 260
        starts = await run_for(bot, 20 * 60, [(245, lambda: bot.live_redeem_soon())])
        assert chain.at.get(cond(520)) is not None and 5 * 60 <= chain.at[cond(520)] - tf, (starts, tf, note)
        assert chain.at[cond(520)] - tf > 14 * 60 and bot.live_redeem_unsent == {}, (chain.at[cond(520)] - tf, bot.live_redeem_unsent)
        # (d) a flow: six wins seven minutes apart beside three markets still open, the chain in step with Predict's result or
        #     90 s behind it. Behind, every first try never leaves — and brings no round: the same rounds as in step, one market
        #     read more per retry and nothing else on the key the orders share; each win redeemed once, within 1～11 minutes of
        #     its failed try (the round the win brought: 20 s after it)

        async def flow(lag):
            opened, wins = [str(900 + i) for i in range(3)], [str(530 + i) for i in range(6)]
            bot, fake, chain, sent = await account(*opened, *wins)
            reads, rounds, market, listing, won = [], [], fake.market, fake.positions, {}

            async def counting(mid):
                reads.append(str(mid))
                return await market(mid)

            async def listed():
                rounds.append(clock.t)
                return await listing()
            fake.market, fake.positions = counting, listed

            def settle(mid):
                def now():
                    fake.markets[mid] = mk(mid, won=1)
                    chain.ready[cond(mid)] = clock.t + lag
                    won[mid] = clock.t
                    bot.live_redeem_soon(mid)  # (as the pre-open mode's settle_pair on Predict's final result)
                return now
            await run_for(bot, 3600, [(60 + 420 * i, settle(mid)) for i, mid in enumerate(wins)])
            assert sorted(cid for cid, *_ in chain.redeemed) == sorted(cond(mid) for mid in wins), ("each win once", chain.redeemed, bot.live_redeem_last)
            return {"rounds": len(rounds), "reads": len(reads), "refused": chain.refused, "late": [chain.at[cond(mid)] - won[mid] for mid in wins]}
        step, late = await flow(0), await flow(90)
        assert step["refused"] == 0 and late["refused"] == 6, (step, late)
        assert late["rounds"] == step["rounds"], ("a redeem that never left brings no round of its own", late["rounds"], step["rounds"])
        assert late["reads"] - step["reads"] == late["refused"], ("one market read more per retry, nothing else", late["reads"], step["reads"])
        assert all(60 <= v <= bot.LIVE_REDEEM_SOON_SECONDS + 11 * 60 + bot.LIVE_REDEEM_TICK_SECONDS for v in late["late"]), late["late"]
        # (e) /live redeem check moves no clock; a sent failure (its gas paid; its transaction may yet be mined) keeps its hour
        bot, fake, chain, sent = await account()
        fake.positions_rows, fake.markets["540"] = [held(540)], mk(540, won=1)
        chain.fail, stamp = "交易失败（已回滚）", bot.live_last_redeem
        await bot.live_redeem_report(NOW)
        assert bot.live_last_redeem == stamp and chain.redeemed == []
        starts = await run_for(bot, 30, [(0, lambda: bot.live_redeem_soon("540"))])
        assert len(starts) == 1 and bot.live_errors[-1].endswith("（一小时后再试）") and bot.live_redeem_unsent == {}, bot.live_errors[-1:]
        assert bot.LIVE_REDEEM_RETRY_SECONDS - 60 < left(bot, "live:redeemed:540:1") and due(bot) > bot.LIVE_REDEEM_SECONDS - 15, due(bot)
        assert [k for k, _ in sent] == ["redeem:fail"] and "一小时后自动再试" in sent[0][1], sent
    finally:
        L.time = plain_time
    print("RDM_UNSENT_RETRY_GRID_OK")


asyncio.run(unsent_retry_grid())


# --- RDM-SOON-NO-TARGET (the name kept through a retry of a redeem that never left) ---------------------------------------------
async def soon_names_the_market():
    """RDM-SOON-NO-TARGET: live_redeem_soon only moved the clock. With more than forty markets unjudged, the round a win brought
    read the forty longest unread — and the market that had just settled, read a round before as still open, waited for a later
    round. The win's market is now named (sim_settle, the pre-open settle_pair) and read first by the next real round, inside the
    cap; once read it goes back into the rotation. Kept named through its first LIVE_REDEEM_UNSENT_NAMED redeems in a row that
    never left, so the retry after the wait reads it first too; the check reads it first and leaves the name."""
    bot = await ready_bot()
    fake, chain, CAP = bot.live.api, bot.live.chain, bot.LIVE_REDEEM_READS
    newer = [str(600 + i) for i in range(45)]
    fake.markets.update({mid: mk(mid) for mid in newer})
    fake.markets["500"] = mk(500)
    fake.positions_rows = [held(mid) for mid in newer] + [held(500)]  # no time on the rows: Predict's own order, window 500 last
    reads, market = [], fake.market

    async def counting(mid):
        reads.append(str(mid))
        return await market(mid)
    fake.market = counting

    async def look(at):
        reads.clear()
        done = await bot.live_redeem(at)
        assert len(reads) <= CAP, ("never more than the cap a round", len(reads))
        return done, list(reads)

    def won(mid, at):
        """Predict's final result on a real record of this market, in the bot's favour (what asks for a round within seconds)."""
        fake.markets[mid] = mk(mid, won=1)
        record = {"shares": 10.0, "order": 10.0, "side": "up", "status": "filled", "maker": False, "revisions": [], "market_id": mid,
                  "live": {"state": "done", "events": [], "want": {"market_id": mid, "index_set": 1}}}
        bot.sim_settle(record, 1.0, "Predict 结算：Up", at, "Predict 最终结果")

    done, r1 = await look(NOW)
    assert done == [] and r1 == newer[:CAP], r1
    done, r2 = await look(NOW + 10 * MIN)  # the six not reached first — 500 read, still open — then the rest
    assert done == [] and r2[:6] == newer[CAP:] + ["500"], r2
    won("500", NOW + 11 * MIN)
    reads.clear()
    report = await bot.live_redeem_report(NOW + 11 * MIN + 1000)  # the check reads it first too, and leaves the name
    assert reads[0] == "500" and "window 500 / Up 10 份，约 $10.00" in report, (reads[:3], report)
    assert bot.live_redeem_first.keys() == {"500"}, bot.live_redeem_first
    done, r3 = await look(NOW + 11 * MIN + 20_000)  # the round the win brought
    assert r3[0] == "500" and len(done) == 1 and "已领取 window 500 Up 10 份：0xredeem" in done[0], (done, r3)
    assert bot.live_redeem_first == {} and [cid for cid, *_ in chain.redeemed] == [cond(500)], bot.live_redeem_first
    # a named market still unresolved: read once, first, then back in the rotation
    bot.live_redeem_soon(newer[CAP])
    done, r4 = await look(NOW + 20 * MIN)
    assert r4[0] == newer[CAP] and bot.live_redeem_first == {}, (r4[:3], bot.live_redeem_first)
    # the chain behind Predict's result: the named market read first, its redeem never left — still named; inside the wait not
    # read and still named; after the wait read first and redeemed, the name gone
    chain.fail_unsent = "RPC 错误：execution reverted"
    won(newer[0], NOW + 21 * MIN)
    done, r5 = await look(NOW + 21 * MIN + 20_000)
    assert r5[0] == newer[0] and done == [] and newer[0] in bot.live_redeem_first, (r5[:3], bot.live_redeem_last)
    done, r6 = await look(NOW + 24 * MIN)
    assert newer[0] not in r6 and newer[0] in bot.live_redeem_first and bot.live_redeem_last["counts"]["waiting"] == 1, (r6[:3], bot.live_redeem_last)
    chain.fail_unsent = ""
    bot.live_redeem_failed.clear()  # (the wait over)
    done, r7 = await look(NOW + 27 * MIN)
    assert r7[0] == newer[0] and len(done) == 1 and f"已领取 window {newer[0]}" in done[0] and bot.live_redeem_first == {}, (done, r7[:3])
    # a name with nothing to judge there is forgotten by the next real round
    bot.live_redeem_soon("999")
    await look(NOW + 30 * MIN)
    assert bot.live_redeem_first == {}
    # a win settled without a market (an older record): the clock alone, as before
    bot.live_last_redeem = time.monotonic()
    bot.live_redeem_soon()
    assert bot.live_redeem_first == {} and due(bot) <= 20
    print("RDM_SOON_NO_TARGET_OK")


asyncio.run(soon_names_the_market())


# --- RDM-ROUND-LOCK-STALL -------------------------------------------------------------------------------------------------------
class Node(L.Chain):
    """The REAL Chain (send, wait, redeem; the real signing with the SDK's test key) over a scripted JSON-RPC node that takes
    every transaction; ``mines`` False: it mines none. A node that mines answers the first receipt poll; one that does not is
    given no time at all (the real wait would poll 120 s)."""
    def __init__(self, wallet, mines=False):
        super().__init__("https://rpc.invalid", wallet)
        self.mines, self.sent = mines, []

    async def rpc(self, method, params):
        if method == "eth_sendRawTransaction":
            self.sent.append(params[0])
            return "0x" + f"{len(self.sent):064x}"
        if method == "eth_getTransactionReceipt":
            return {"blockNumber": "0x10", "status": "0x1"} if self.mines else None
        return {"eth_getTransactionCount": "0x1", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_getBalance": hex(10 ** 17),
                "eth_call": "0x" + "0" * 63 + "1"}[method]

    async def wait(self, tx_hash, timeout=120.0):
        return await super().wait(tx_hash, timeout=5 if self.mines else 0)


async def round_lock_stall():
    """RDM-ROUND-LOCK-STALL: a round holds the redeem lock for its whole pass, each winner waiting up to 120 s for its receipt —
    with a node that takes the transactions and mines none, N × two minutes. /live redeem check waited for that lock with no bound
    and said nothing until the round ended, and /live showed 正在领取 with no start. The check now waits a minute at most and then
    answers without its dry run (never beside the round), /live says since when; and after one receipt that did not come in time
    the round sends nothing more — the rest stay 可领取 for the next round, the pending one keeps its hour."""
    # F1: the check while a round holds the lock (its one redeem waiting for a receipt)
    bot = await ready_bot()
    fake, chain = bot.live.api, bot.live.chain
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    receipt, plain = asyncio.Event(), chain.redeem

    async def slow(*args):
        await receipt.wait()
        return await plain(*args)
    chain.redeem = slow
    bot.live_last_redeem = -1e9
    bot.live_redeem_tick()
    while not bot.redeem_lock().locked():
        await asyncio.sleep(0)
    bot.REDEEM_CHECK_WAIT_SECONDS = 0
    report = await asyncio.wait_for(bot.live_redeem_report(NOW + MIN), 2)  # (before: no answer until the round ended)
    assert "结论：有一轮领取正在进行（10-05 10:00 起，已 0 分钟）" in report and "持仓 1 个" not in report, report
    assert "｜正在领取（10-05 10:00 起）｜" in bot.live_redeem_status_line(), bot.live_redeem_status_line()
    assert "｜正在领取（10-05 10:00 起）" in report and "签名钱包" in report, report  # what it has: the switches, the status, the gas
    # ...a round that ends within the wait: the full report, as before
    bot.REDEEM_CHECK_WAIT_SECONDS = 5
    later = asyncio.create_task(bot.live_redeem_report(NOW + MIN))
    await asyncio.sleep(0.2)
    receipt.set()
    report = await asyncio.wait_for(later, 4)
    await bot.live_redeem_task
    assert "持仓 1 个：已领仍列着 1" in report and "正在进行" not in report, report
    assert [cid for cid, *_ in chain.redeemed] == [cond(500)] and bot.live_redeem_since == 0, "redeemed once"
    assert "正在领取" not in bot.live_redeem_status_line(), bot.live_redeem_status_line()
    # F2: a node that takes every transaction and mines none — one transaction, the rest left 可领取 for the next round
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})
    node = bot.live.chain = Node(bot.live.wallet)
    try:
        await node.wait("0xabc")
        assert False, "no receipt"
    except L.TxPending as error:
        assert str(error) == "交易 0xabc 在 0 秒内未上链" and error.tx_hash == "0xabc" and isinstance(error, m.RemoteError)
    sent = notices(bot)
    assert await bot.live_redeem(NOW) == []
    assert len(node.sent) == 1, ("one transaction into a node that confirms none", len(node.sent))
    assert bot.live_redeem_last["counts"] == {"failed": 1, "claimable": 2}, bot.live_redeem_last
    assert list(bot.live_redeem_failed) == ["live:redeemed:501:1"], bot.live_redeem_failed
    assert bot.LIVE_REDEEM_RETRY_SECONDS - 5 < bot.LIVE_REDEEM_RETRY_SECONDS - (time.monotonic() - bot.live_redeem_failed["live:redeemed:501:1"]), "its hour"
    assert not any(bot.store.get(f"live:redeemed:{mid}:1") for mid in (501, 502, 503)), "no mark"
    assert "这一轮其余的先不发" in bot.live_redeem_summary(bot.live_redeem_last) and [k for k, _ in sent] == ["redeem:fail"], (bot.live_redeem_last, sent)
    assert "一小时后自动再试" in sent[0][1] and "在 0 秒内未上链" in sent[0][1], sent
    # ...the node mining again: the next round sends the other two, and the pending one is looked up by its receipt first and
    # booked with its own transaction — never sent again (1.150.0, RDM-RECEIPT-POLL: it used to wait its hour unannounced, mined)
    node.mines = True
    done = await bot.live_redeem(NOW + 10 * MIN)
    assert len(done) == 3 and len(node.sent) == 3 and bot.live_redeem_last["counts"] == {"redeemed": 3}, (done, bot.live_redeem_last)
    assert done[0].startswith("💵 已领取 window 501 Up 10 份：") and bot.live_redeem_failed == {}, (done, bot.live_redeem_failed)
    # control: a node that mines — every winner, one transaction each, as before
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})
    node = bot.live.chain = Node(bot.live.wallet, mines=True)
    assert len(await bot.live_redeem(NOW)) == 3 and len(node.sent) == 3 and all(bot.store.get(f"live:redeemed:{mid}:1") for mid in (501, 502, 503))
    print("RDM_ROUND_LOCK_STALL_OK")


asyncio.run(round_lock_stall())


# --- RDM-ROW-ABORT --------------------------------------------------------------------------------------------------------------
async def row_abort():
    """RDM-ROW-ABORT: an index set int() cannot read ('YES' on a row, '1.0' on a market's outcome) raised out of the pass — every
    round ended there (读取持仓失败 …invalid literal…), /live redeem check answered one line, and under the rotation the odd row's
    market, never read, sorted first every round: nothing at all redeemed. A row whose amount is no whole number, or that names no
    market, was dropped without a word. Each is now 缺字段 with its reason — no read, no transaction, no mark, never a guessed
    side — and the round goes on; an emptied row (amount 0) stays out of the count as before."""
    bot = await ready_bot()
    fake, chain = bot.live.api, bot.live.chain
    odd_market = mk(902, won=1)
    odd_market["outcomes"][0]["indexSet"] = "1.0"  # the market's own outcome: no whole number
    fake.markets.update({"900": mk(900, won=1), "902": odd_market, "903": mk(903, won=1), "901": mk(901, won=1), "905": mk(905)})
    fake.positions_rows = [{**held(900), "outcome": {"name": "Up", "indexSet": "YES"}},  # the row's index set: no number
                           held(902),
                           {**held(903), "amount": "7.5"},  # an amount that is no whole number of wei
                           {"id": "pX", "market": "?", "outcome": {"name": "Up", "indexSet": 1}, "amount": str(4 * WEI)},  # no market id
                           {**held(904), "amount": "0"},  # emptied: nothing held
                           held(905),  # open
                           held(901, shares=25)]  # an ordinary winner, listed last
    sent = notices(bot)
    await auto_round(bot)
    last = bot.live_redeem_last
    assert not last.get("error"), last  # (before: 读取持仓失败 / 这一轮中途出错：invalid literal for int() with base 10: 'YES')
    assert [(cid, index_set, amount) for cid, index_set, amount, *_ in chain.redeemed] == [(cond(901), 1, 25 * WEI)], chain.redeemed
    assert last["counts"] == {"redeemed": 1, "fields": 4, "open": 1}, last
    assert not any(bot.store.get(f"live:redeemed:{mid}:{i}") for mid in ("900", "902", "903") for i in (0, 1, 2)), "no mark, never a guess"
    assert bot.live_redeem_summary(last) == "持仓 6 个：领了 1，缺字段 4，未结算 1", bot.live_redeem_summary(last)
    assert [k for k, _ in sent] == ["", "redeem:fields"] and "已领取 window 901 Up 25 份" in sent[0][1], sent  # the 💵 line...
    assert sent[1][1].startswith("⚠️ 自动领取：4 个持仓缺字段，机器人领不了（"), sent  # ...and (RDM-FIELDS-SILENT) the four 缺字段, told once
    report = await bot.live_redeem_report(NOW + MIN)
    assert report.startswith("🔎 自动领取自检") and "缺字段：" in report, report
    for why in ("持仓的 indexSet 读不懂（'YES'），分不出是哪一边", "市场详情读不懂（", "持仓的份数（amount）读不懂（'7.5'）", "持仓没写市场编号"):
        assert why in report, (why, report)
    # the round after: the open market resolved in the bot's favour is redeemed (the odd row before it holds nothing up)
    fake.markets["905"] = mk(905, won=1)
    await auto_round(bot)
    assert [cid for cid, *_ in chain.redeemed] == [cond(901), cond(905)] and not bot.live_redeem_last.get("error"), (chain.redeemed, bot.live_redeem_last)
    # a row with no index set at all keeps its old words
    fake.positions_rows = [{**held(906), "outcome": {"name": "Up"}}]
    fake.markets["906"] = mk(906, won=1)
    assert "持仓没写 indexSet，分不出是哪一边" in await bot.live_redeem_report(NOW + 2 * MIN)
    print("RDM_ROW_ABORT_OK")


asyncio.run(row_abort())


# --- RDM-OPEN-SHAPES ------------------------------------------------------------------------------------------------------------
async def open_shapes():
    """RDM-OPEN-SHAPES: a position is redeemed (or written off) only when the market says both — the settled status word and a
    winner it can read — and that stays: a named result without the settled word may still be a proposal (a redeem then can be
    mined for nothing; never a lost mark on less than settled). But half an answer read 未结算 for ever: the check said
    结算后自动领取 beside 市场状态 RESOLVED, nothing was pushed. It is now its own kind, 结算读不出, with the missing half named,
    and told on Telegram once it has stood half an hour (six hours for a named result without the settled word), an hour apart.
    Nothing is sent and nothing written for it."""
    def advance(bot, seconds):
        """``seconds`` pass for the unclear positions' clocks (the round that first met each)."""
        for k in bot.live_redeem_unclear:
            bot.live_redeem_unclear[k] -= seconds

    # (1) RESOLVED, no winner readable (outcomes without a status, no resolution object)
    bot = await ready_bot()
    fake, chain = bot.live.api, bot.live.chain
    fake.markets["101"] = {**market_json("101", status="RESOLVED"), "conditionId": cond(101)}
    fake.positions_rows = [held(101, 1), held(101, 2)]
    sent = notices(bot)
    await bot.live_redeem(NOW)
    assert bot.live_redeem_last["counts"] == {"unclear": 2}, bot.live_redeem_last  # (before: {"open": 2})
    assert chain.redeemed == [] and not any(bot.store.get(f"live:redeemed:101:{i}") for i in (1, 2)), "nothing sent, nothing written"
    assert bot.live_redeem_summary(bot.live_redeem_last) == "持仓 2 个：结算读不出 2"
    report = await bot.live_redeem_report(NOW + MIN)
    assert "Predict 的结算读不出（机器人不会去领）：" in report and "Predict 写了已结算，但读不出哪一边赢（市场状态 RESOLVED）" in report, report
    assert "结算后自动领取" not in report and "赢的都领完了" not in report and "结论：有持仓的市场 Predict 的结算读不出" in report, report
    for _ in range(2):  # ten, twenty minutes on: not yet
        advance(bot, 600)
        await bot.live_redeem(NOW + MIN)
    assert sent == [], sent
    advance(bot, 1200)  # forty minutes
    await bot.live_redeem(NOW + 40 * MIN)
    assert [k for k, _ in sent] == ["redeem:unclear"] and "2 个持仓 Predict 的结算读不出（window 101：Predict 写了已结算，但读不出哪一边赢，市场状态 RESOLVED）" in sent[0][1], sent
    assert "不会去领、也不记成输" in sent[0][1] and "结算读不出" in bot.live_errors[-1], sent
    advance(bot, 600)
    await bot.live_redeem(NOW + 50 * MIN)
    assert len(sent) == 1, "an hour apart"
    # ...the winner readable later: redeemed once, the loser written off, nothing left remembered
    fake.markets["101"]["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == 2 else "LOST"} for o in fake.markets["101"]["outcomes"]]
    done = await bot.live_redeem(NOW + 60 * MIN)
    assert len(done) == 1 and [(cid, i) for cid, i, *_ in chain.redeemed] == [(cond(101), 2)] and bot.store.get("live:redeemed:101:1")["lost"] is True
    assert bot.live_redeem_unclear == {}, bot.live_redeem_unclear
    # (2) a named result without the settled word (CLOSED; a proposal looks so): not redeemed, the other side NOT written off
    bot = await ready_bot()
    fake, chain = bot.live.api, bot.live.chain
    fake.markets["201"] = mk(201, won=2, status="CLOSED")
    fake.positions_rows = [held(201, 1), held(201, 2)]
    sent = notices(bot)
    await bot.live_redeem(NOW)
    assert bot.live_redeem_last["counts"] == {"unclear": 2} and chain.redeemed == [], bot.live_redeem_last
    assert bot.store.get("live:redeemed:201:1") is None and bot.store.get("live:redeemed:201:2") is None, "no lost mark on less than settled"
    report = await bot.live_redeem_report(NOW + MIN)
    assert "Predict 写了结果（Down），但市场状态不是已结算（市场状态 CLOSED）" in report, report
    advance(bot, 40 * 60)
    await bot.live_redeem(NOW + 40 * MIN)
    assert sent == [], ("a proposal may stand for hours: not yet", sent)
    advance(bot, 6 * 3600)
    await bot.live_redeem(NOW + 7 * 60 * MIN)
    assert [k for k, _ in sent] == ["redeem:unclear"] and "Predict 写了结果（Down），但市场状态不是已结算" in sent[0][1], sent
    # (3) guards: the documented settled shape as before; a market still open stays 未结算 and is never told
    bot = await ready_bot()
    fake, chain = bot.live.api, bot.live.chain
    fake.markets.update({"301": mk(301, won=2), "302": mk(302)})
    fake.positions_rows = [held(301, 1), held(301, 2), held(302, 1), held(302, 2)]
    sent = notices(bot)
    done = await bot.live_redeem(NOW)
    assert len(done) == 1 and bot.live_redeem_last["counts"] == {"redeemed": 1, "lost": 1, "open": 2}, bot.live_redeem_last
    assert bot.store.get("live:redeemed:301:1")["lost"] is True and bot.store.get("live:redeemed:301:2")["tx"] == "0xredeem"
    fake.positions_rows = [row for row in fake.positions_rows if row["id"] != "p301:2"]  # (redeemed: Predict lists it no more)
    report = await bot.live_redeem_report(NOW + MIN)
    assert "结论：现在没有可领取的：赢的都领完了，剩下的还没结算，结算后自动领取" in report and "结算读不出" not in report, report
    await bot.live_redeem(NOW + 7 * 60 * MIN)
    assert [k for k, _ in sent] == [""] and bot.live_redeem_unclear == {}, sent  # the 💵 line alone
    print("RDM_OPEN_SHAPES_OK")


asyncio.run(open_shapes())


# --- RDM-YB-NEGRISK-APPROVAL ----------------------------------------------------------------------------------------------------
KEY, PA = T["KEY"], T["PA"]
SEL_APPROVED = L.Chain.encode("isApprovedForAll(address,address)", ["address", "address"], [PA, PA])[:4]
SEL_SET = L.Chain.encode("setApprovalForAll(address,bool)", ["address", "bool"], [PA, True])[:4]
# both SDKs' address tables, as data (predict_sdk constants.py / @predictdotfun/sdk Constants.js)
SDK = {56: {"CONDITIONAL_TOKENS": "0x22DA1810B194ca018378464a58f6Ac2B10C9d244", "NEG_RISK_CONDITIONAL_TOKENS": "0x22DA1810B194ca018378464a58f6Ac2B10C9d244",
            "YIELD_BEARING_CONDITIONAL_TOKENS": "0x9400F8Ad57e9e0F352345935d6D3175975eb1d9F",
            "YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS": "0xF64b0b318AAf83BD9071110af24D24445719A07F"},
       97: {"CONDITIONAL_TOKENS": "0x2827AAef52D71910E8FBad2FfeBC1B6C2DA37743", "NEG_RISK_CONDITIONAL_TOKENS": "0x2827AAef52D71910E8FBad2FfeBC1B6C2DA37743",
            "YIELD_BEARING_CONDITIONAL_TOKENS": "0x38BF1cbD66d174bb5F3037d7068E708861D68D7f",
            "YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS": "0x26e865CbaAe99b62fbF9D18B55c25B5E079A93D5"}}


class ApprovalChain(L.Chain):
    """The REAL check_approvals / set_approvals over a chain where nothing is approved: every isApprovedForAll read and every
    setApprovalForAll sent is recorded as (tokens contract, operator)."""
    def __init__(self, wallet):
        super().__init__("https://rpc.invalid", wallet)
        self.reads, self.sets = [], []

    async def call(self, to, data):
        if data[:4] == SEL_APPROVED:
            self.reads.append((to.lower(), "0x" + data[4 + 32 + 12:4 + 64].hex()))
        return b"\x00" * 32  # nothing approved, no allowance

    async def send(self, to, data, value=0, **kw):
        if data[:4] == SEL_SET:
            self.sets.append((to.lower(), "0x" + data[4 + 12:4 + 32].hex()))
        return "0x" + "11" * 32

    async def wait(self, tx_hash, timeout=120.0):
        return {"blockNumber": "0x1", "status": "0x1", "logs": []}


async def yb_negrisk_approval():
    """RDM-YB-NEGRISK-APPROVAL: on the yield-bearing track all three outcome-token approvals were read and set on
    YIELD_BEARING_CONDITIONAL_TOKENS; both SDKs put the multi-outcome exchange and the adapter on the track's multi-outcome
    tokens, YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS — a different contract on chains 56 and 97. --approve signed two grants
    neither SDK sends (and never the one a yield-bearing multi-outcome redeem needs), --live-check read OK for it. The steps
    now name the SDKs' pairs; the labels, the USDT steps and the standard track (one address) are as they were."""
    assert SDK[56]["YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS"].lower() != SDK[56]["YIELD_BEARING_CONDITIONAL_TOKENS"].lower()
    for chain_id in (56, 97):
        for account in ("", PA):
            for yb in (True, False):
                chain = ApprovalChain(L.Wallet(KEY, chain_id, account))
                a = L.ADDRESSES[chain_id]
                p = "YIELD_BEARING_" if yb else ""
                pairs = [(SDK[chain_id][p + "CONDITIONAL_TOKENS"].lower(), a[p + "CTF_EXCHANGE"].lower()),
                         (SDK[chain_id][p + "NEG_RISK_CONDITIONAL_TOKENS"].lower(), a[p + "NEG_RISK_CTF_EXCHANGE"].lower()),
                         (SDK[chain_id][p + "NEG_RISK_CONDITIONAL_TOKENS"].lower(), a[p + "NEG_RISK_ADAPTER"].lower())]
                word = "收益型" if yb else ""
                assert [label for label, _, _ in chain.approval_steps(yb)] == [
                    f"{word}结果代币 → 交易所", f"{word}结果代币 → 多结果交易所", f"{word}结果代币 → 多结果适配器",
                    f"{word}USDT 额度 → 交易所", f"{word}USDT 额度 → 多结果交易所"]
                assert [ok for _, ok in await chain.check_approvals(yb)] == [False] * 5
                assert chain.reads == pairs, (chain_id, account, yb, chain.reads)  # (before: the yield-bearing track read 0x9400… three times)
                steps = await chain.set_approvals(yb)
                assert [outcome.startswith("已完成") for _, outcome in steps] == [True] * 5, steps
                assert chain.sets == pairs, (chain_id, account, yb, chain.sets)
        assert L.ADDRESSES[chain_id]["NEG_RISK_CONDITIONAL_TOKENS"] == SDK[chain_id]["NEG_RISK_CONDITIONAL_TOKENS"]
        assert L.tokens_key(True, False) in L.ADDRESSES[chain_id] and L.tokens_key(True, True) in L.ADDRESSES[chain_id]
    print("RDM_YB_NEGRISK_APPROVAL_OK")


asyncio.run(yb_negrisk_approval())


# --- RDM-REVERT-REASON-DROPPED --------------------------------------------------------------------------------------------------
class RpcNode:
    """A BNB JSON-RPC node in miniature under the REAL Chain.rpc (main._http_get replaced while ``with node:``): it answers
    by method — a value is the result, {"error": {...}} the error object, bytes a raw body, an exception is raised (the
    request failed on the way), a callable decides per call from the params — and logs every (method, params)."""
    def __init__(self, **answers):
        self.answers, self.log, self.plain = dict(answers), [], None

    def __call__(self, url, payload=None, timeout=15, headers=None):
        method, params = payload["method"], payload["params"]
        self.log.append((method, params))
        answer = self.answers[method]
        if callable(answer):
            answer = answer(params)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, bytes):
            return answer
        if isinstance(answer, dict) and set(answer) == {"error"}:
            return json.dumps({"jsonrpc": "2.0", "id": 1, "error": answer["error"]}).encode()
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": answer}).encode()

    def methods(self):
        return [method for method, _ in self.log]

    def __enter__(self):
        self.plain, m._http_get = m._http_get, self
        return self

    def __exit__(self, *exc):
        m._http_get = self.plain


def revert(data, wording="upstream", reason=""):
    """eth_estimateGas reverting: go-ethereum keeps the revert bytes in ``data`` (and a reason string in the message);
    BNB Chain's client (1.5.16+) also repeats them after the message."""
    message = "execution reverted" + (f": {reason}" if reason else "")
    return {"error": {"code": 3, "message": message + (f": {data}" if wording == "bsc" else ""), "data": data}}


async def revert_reason():
    """RDM-REVERT-REASON-DROPPED: Chain.rpc kept only the error's message and dropped its data, so a redeem reverting in
    simulation with a custom error read the bare 「RPC 错误：execution reverted」 whatever the cause (missing approval, amount
    over the balance, the yield vault) — the only evidence there is, since such a redeem never leaves the bot. The selector
    is now kept, after the 120-character cut, with the error's name when both SDKs' ABIs declare it; a reason string, a
    Panic and the node's other answers read as before; the exception classes are untouched."""
    approval = "0xe237d922" + "00" * 12 + "ab" * 20 + "00" * 12 + "cd" * 20
    balance = "0x03dee4c5" + "00" * 128
    string = "0x08c379a0" + L.Chain.encode("x(string)", ["string"], ["result for condition not received yet"])[4:].hex()
    chain = L.Chain("https://rpc.example", L.Wallet(KEY, 56, PA))

    async def estimate_fails(answer) -> str:
        with RpcNode(eth_getTransactionCount="0x5", eth_gasPrice="0x5", eth_estimateGas=answer) as node:
            try:
                await chain.redeem("0x" + "ab" * 32, 1, 7 * WEI, False, False)
                assert False, "the estimate reverted"
            except L.TxNotSent as error:
                assert node.methods() == ["eth_getTransactionCount", "eth_gasPrice", "eth_estimateGas"], node.methods()
                assert error.retry_after == 0 and str(error) == chain.error
                return str(error)

    for wording in ("upstream", "bsc"):
        text = await estimate_fails(revert(approval, wording))
        assert text.startswith("RPC 错误：execution reverted（合约错误 0xe237d922 ERC1155MissingApprovalForAll") and text.count("e237d922") == 1, (wording, text)
        other = await estimate_fails(revert(balance, wording))
        assert "0x03dee4c5 ERC1155InsufficientBalance" in other and other != text, (wording, other)
        assert await estimate_fails(revert(string, wording, "result for condition not received yet")) == "RPC 错误：execution reverted: result for condition not received yet"
        assert await estimate_fails(revert("0xdeadbeef" + "00" * 32, wording)) == "RPC 错误：execution reverted（合约错误 0xdeadbeef）"
    # unchanged: no data, empty data, the node's other refusals; a long message keeps the selector (cut before it, not through it)
    assert await estimate_fails({"error": {"code": 3, "message": "execution reverted"}}) == "RPC 错误：execution reverted"
    assert await estimate_fails({"error": {"code": 3, "message": "execution reverted", "data": "0x"}}) == "RPC 错误：execution reverted"
    assert await estimate_fails({"error": {"code": -32000, "message": "nonce too low: next nonce 6, tx nonce 5"}}) == "RPC 错误：nonce too low: next nonce 6, tx nonce 5"
    long = await estimate_fails({"error": {"code": 3, "message": "execution reverted" + " x" * 150, "data": approval}})
    assert "0xe237d922 ERC1155MissingApprovalForAll" in m.clean_error(long) and len(long) <= 280, long
    assert await estimate_fails({"error": {"code": -32000}}) == "RPC 错误：code -32000"  # (before: 「RPC 错误：None」)
    # a read (eth_call) answered with a revert: a plain RemoteError carrying the same words
    with RpcNode(eth_call=revert(approval, "bsc")):
        try:
            await chain.usdt_balance()
            assert False
        except m.RemoteError as error:
            assert not isinstance(error, L.TxNotSent) and "（合约错误 0xe237d922" in str(error), str(error)
    print("RDM_REVERT_REASON_DROPPED_OK")


asyncio.run(revert_reason())


# --- RDM-UNSENT-AS-SENT ---------------------------------------------------------------------------------------------------------
def keccak_of(raw_hex: str) -> str:
    """The hash a node gives a raw transaction: keccak of its signed bytes."""
    return "0x" + L._eth()[5].keccak(bytes.fromhex(raw_hex.removeprefix("0x"))).hex()


def node_for(**over):
    """A healthy node for the REAL Chain: reads answered, every raw transaction taken (its hash) and mined at once."""
    answers = dict(eth_getTransactionCount="0x1", eth_gasPrice="0x3b9aca00", eth_estimateGas="0x30d40", eth_getBalance=hex(10 ** 17),
                   eth_call="0x" + "0" * 64, eth_sendRawTransaction=lambda params: keccak_of(params[0]),
                   eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x1", "logs": []}, eth_getTransactionByHash=None)
    answers.update(over)
    return RpcNode(**answers)


def refusal(message):
    return {"error": {"code": -32000, "message": message}}


async def unsent_as_sent():
    """RDM-UNSENT-AS-SENT: Chain.send turned only its three reads into TxNotSent; the node's ANSWER refusing the raw
    transaction (insufficient funds, underpriced, a full pool…) — nothing broadcast, nothing spent — was a plain RemoteError,
    i.e. a sent failure: an hour's wait and 一小时后自动再试, also when the wallet was topped up minutes later. A refusal is now
    TxNotSent (five minutes); "already known" is this very transaction (sent), "nonce too low" is looked up by its hash; a
    request that failed on the way stays a sent failure (it may have been taken); never a second raw transaction in one call.
    A refusal for the gas makes the round's winners 可领取 under the ⛽ note, not one refused send and 没领成 per winner."""
    chain = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, PA))
    tokens = L.ADDRESSES[56]["CONDITIONAL_TOKENS"]

    async def send(node):
        with node:
            try:
                return await chain.send(tokens, b"\xaa\xbb")
            finally:
                assert node.methods().count("eth_sendRawTransaction") == 1, ("one raw transaction per call", node.methods())

    for said in ("insufficient funds for gas * price + value: balance 1, tx cost 2, overshot 1", "replacement transaction underpriced",
                 "transaction underpriced: tip needed 1, tip permitted 0", "intrinsic gas too low", "txpool is full"):
        try:
            await send(node_for(eth_sendRawTransaction=refusal(said)))
            assert False, said
        except L.TxNotSent as error:  # (before: a plain RemoteError — the hour)
            assert str(error) == f"RPC 错误：{said}", str(error)
    # "already known": this very transaction is in the node — sent; its hash is the keccak of the signed bytes
    node = node_for(eth_sendRawTransaction=refusal("already known"))
    tx = await send(node)
    raw = next(params[0] for method, params in node.log if method == "eth_sendRawTransaction")
    assert tx == keccak_of(raw), tx
    # "nonce too low": looked up by its hash — this transaction (taken: sent) or another one (never left: TxNotSent)
    node = node_for(eth_sendRawTransaction=refusal("nonce too low: next nonce 6, tx nonce 5"), eth_getTransactionByHash={"hash": "0x…"})
    assert await send(node) == keccak_of(next(p[0] for meth, p in node.log if meth == "eth_sendRawTransaction"))
    assert node.methods()[-1] == "eth_getTransactionByHash" and node.log[-1][1] == [keccak_of(next(p[0] for meth, p in node.log if meth == "eth_sendRawTransaction"))]
    try:
        await send(node_for(eth_sendRawTransaction=refusal("nonce too low: next nonce 6, tx nonce 5")))
        assert False
    except L.TxNotSent as error:
        assert "nonce too low" in str(error)
    # unchanged: a request that failed on the way (it may have been taken) and an answer not known to be a refusal — sent failures
    for answer in (m.RemoteError("网络错误 (TimeoutError: timed out)"), m.RemoteError("HTTP 503: Service Unavailable"), b"<html>bad gateway</html>",
                   refusal("internal error")):
        try:
            await send(node_for(eth_sendRawTransaction=answer))
            assert False, answer
        except m.RemoteError as error:
            assert not isinstance(error, L.TxNotSent), (answer, error)
    assert (await send(node_for(eth_sendRawTransaction="0x" + "ab" * 32))) == "0x" + "ab" * 32  # the node's answer, as before
    node = node_for(eth_sendRawTransaction=None)  # a node answering null: the hash of what it was given (before: "None")
    assert await send(node) == keccak_of(next(p[0] for meth, p in node.log if meth == "eth_sendRawTransaction"))
    for read in ("eth_getTransactionCount", "eth_estimateGas"):  # a read answering null: nothing sent (before: ValueError — the hour)
        with node_for(**{read: None}) as node:
            try:
                await chain.send(tokens, b"\xaa\xbb")
                assert False
            except L.TxNotSent:
                assert "eth_sendRawTransaction" not in node.methods()

    # the round: the node refuses the first redeem for its gas (the wallet over the 0.0005 floor, but short at this gas price)
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (601, 602, 603)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (601, 602, 603)})
    bot.live.chain = L.Chain("https://rpc.invalid", bot.live.wallet)
    sent = notices(bot)
    dry = refusal("insufficient funds for gas * price + value: balance 600000000000000, tx cost 750000000000000, overshot 150000000000000")
    with node_for(eth_sendRawTransaction=dry) as node:
        assert await bot.live_redeem(NOW) == []
    assert node.methods().count("eth_sendRawTransaction") == 1, ("one refused send, not one per winner", node.methods())
    last = bot.live_redeem_last
    assert last["counts"] == {"claimable": 3} and last["low_gas"] and bot.live_redeem_failed == {}, (last, bot.live_redeem_failed)
    assert not any(bot.store.get(f"live:redeemed:{mid}:1") for mid in (601, 602, 603)), "no mark"
    assert [k for k, _ in sent] == ["redeem:gas"] and "节点拒收" in sent[0][1] and bot.live.wallet.signer in sent[0][1], sent  # not 没领成…一小时后
    assert "不够付领取交易的 gas（节点拒收）" in bot.live_redeem_summary(last), bot.live_redeem_summary(last)
    with node_for() as node:
        report = await bot.live_redeem_report(NOW + MIN)
    assert "结论：上一轮节点以 gas 不够拒收了领取交易" in report and bot.live.wallet.signer in report, report
    with node_for() as node:  # topped up: the next round redeems all three, at once (no hour)
        done = await bot.live_redeem(NOW + 10 * MIN)
    assert len(done) == 3 and node.methods().count("eth_sendRawTransaction") == 3, (done, bot.live_redeem_last)
    # a stale pending-nonce read (another transaction took the nonce): never left — its first such try: a minute, not an hour
    # (RDM-UNSENT-RETRY-GRID, its follow-up: the texts say the next round after the wait, 1～11 分钟后)
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["604"] = [held(604)], mk(604, won=1)
    bot.live.chain = L.Chain("https://rpc.invalid", bot.live.wallet)
    sent = notices(bot)
    with node_for(eth_sendRawTransaction=refusal("nonce too low: next nonce 6, tx nonce 5")):
        assert await bot.live_redeem(NOW) == []
    assert bot.live_redeem_last["counts"] == {"failed": 1} and bot.live_errors[-1].endswith("（交易没发出，1～11 分钟后的下一轮再试）"), bot.live_errors[-1:]
    left = bot.LIVE_REDEEM_RETRY_SECONDS - (time.monotonic() - bot.live_redeem_failed["live:redeemed:604:1"])
    assert left <= bot.LIVE_REDEEM_UNSENT_FIRST_SECONDS, left
    assert [k for k, _ in sent] == ["redeem:fail"] and "1～11 分钟后的下一轮自动再试" in sent[0][1] and bot.store.get("live:redeemed:604:1") is None, sent
    bot.live_redeem_failed.clear()  # (the wait over)
    with node_for():
        assert len(await bot.live_redeem(NOW + 6 * MIN)) == 1
    print("RDM_UNSENT_AS_SENT_OK")


asyncio.run(unsent_as_sent())


# --- RDM-RECEIPT-POLL (the failed poll) -----------------------------------------------------------------------------------------
def polls(*answers):
    """eth_getTransactionReceipt answering ``answers`` one after another (the last one for ever after)."""
    queue = list(answers)
    return lambda params: queue.pop(0) if len(queue) > 1 else queue[0]


MINED = {"blockNumber": "0x10", "status": "0x1", "logs": []}


async def receipt_poll():
    """RDM-RECEIPT-POLL: one receipt poll that failed (a timeout, HTTP 429 / 503, a body that is no JSON, a JSON-RPC error answer
    — a POST the HTTP layer never repeats) ended Chain.wait, and a redeem that had been sent and was mined a block later was booked
    as failed: no mark, no 💵 line, a 没领成 alert, an hour's back-off. A failed poll now means "no receipt yet": asked again to the
    same deadline. A revert still ends the wait at once, the deadline is still TxPending, a cancel still ends it."""
    chain = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, PA))
    chain.RECEIPT_POLL_SECONDS = 0
    for trouble in (m.RemoteError("网络错误 (TimeoutError: timed out)"), m.RemoteError("HTTP 503: 接口请求失败"),
                    m.RemoteError("HTTP 429: 接口限流，等待后重试"), b"<html>502</html>", {"error": {"code": -32005, "message": "limit exceeded"}}):
        with RpcNode(eth_getTransactionReceipt=polls(trouble, MINED)) as node:
            assert (await chain.wait("0xtxhash"))["status"] == "0x1", trouble  # (before: the RemoteError of poll 1)
        assert node.methods() == ["eth_getTransactionReceipt"] * 2, node.methods()
    # unchanged: a revert at once; no receipt to the deadline is TxPending (now saying why it was not read); a cancel ends the wait
    with RpcNode(eth_getTransactionReceipt=polls(m.RemoteError("HTTP 503: 接口请求失败"), {"blockNumber": "0x10", "status": "0x0"})):
        try:
            await chain.wait("0xtxhash")
            assert False
        except m.RemoteError as error:
            assert str(error) == "交易失败（已回滚）：0xtxhash" and not isinstance(error, L.TxPending)
    with RpcNode(eth_getTransactionReceipt=polls(None, m.RemoteError("HTTP 503: 接口请求失败"))) as node:
        try:
            await chain.wait("0xtxhash", timeout=0.05)
            assert False
        except L.TxPending as error:
            assert str(error).startswith("交易 0xtxhash 在 0 秒内未上链（回执读取失败：HTTP 503") and error.tx_hash == "0xtxhash", str(error)
    with RpcNode(eth_getTransactionReceipt=None):
        task = asyncio.create_task(chain.wait("0xtxhash"))
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
            assert False
        except asyncio.CancelledError:
            pass
    # the round: sent, mined, poll 1 failed — 💵 with the hash and the mark, no failure, no alert, one transaction
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["701"] = [held(701)], mk(701, won=1)
    bot.live.chain = L.Chain("https://rpc.invalid", bot.live.wallet)
    bot.live.chain.RECEIPT_POLL_SECONDS = 0
    sent = notices(bot)
    with node_for(eth_getTransactionReceipt=polls(m.RemoteError("HTTP 503: 接口请求失败"), MINED)) as node:
        done = await bot.live_redeem(NOW)
    tx = keccak_of(next(p[0] for meth, p in node.log if meth == "eth_sendRawTransaction"))
    assert done == [f"💵 已领取 window 701 Up 10 份：{tx}"], (done, bot.live_errors[-1:])  # (before: [] — 领取失败, an hour)
    assert bot.store.get("live:redeemed:701:1")["tx"] == tx and bot.live_redeem_failed == {} and node.methods().count("eth_sendRawTransaction") == 1
    assert [k for k, _ in sent] == [""] and "redeem:fail" not in [k for k, _ in sent], sent
    print("RDM_RECEIPT_POLL_OK")


asyncio.run(receipt_poll())


# --- RDM-PAYOUT-UNCHECKED -------------------------------------------------------------------------------------------------------
TOKENS_TOPIC = "0x2682012a4a4f1973119f1c9b90745d1bd91fa2bab387344f044cb3586864d18d"   # keccak of both SDK ABIs' PayoutRedemption
ADAPTER_TOPIC = "0x9140a6a270ef945260c03894b3c6b3b2695e9d5101feef0ff24fec960cfd3224"


def pad(address):
    return "0x" + "0" * 24 + address[2:].lower()


def payout_log(contract, redeemer, payout, cid, neg_risk=False, index_sets=(1,), amounts=(0, 0)):
    """A PayoutRedemption as the contract emits it: the tokens contract's (redeemer, collateral, parent indexed; data
    conditionId, indexSets, payout) or the adapter's (redeemer, conditionId indexed; data amounts, payout)."""
    if neg_risk:
        data = L.Chain.encode("x(uint256[],uint256)", ["uint256[]", "uint256"], [list(amounts), payout])[4:]
        return {"address": contract, "topics": [ADAPTER_TOPIC, pad(redeemer), cid], "data": "0x" + data.hex()}
    data = L.Chain.encode("x(bytes32,uint256[],uint256)", ["bytes32", "uint256[]", "uint256"], [bytes.fromhex(cid[2:]), list(index_sets), payout])[4:]
    return {"address": contract, "topics": [TOKENS_TOPIC, pad(redeemer), pad(L.ADDRESSES[56]["USDT"]), "0x" + "00" * 32], "data": "0x" + data.hex()}


async def payout_unchecked():
    """RDM-PAYOUT-UNCHECKED: 💵 已领取 was said, and the position closed for good, on a mined receipt alone — a redeem of a balance
    already gone (claimed on the website a moment before, an earlier transaction the bot did not book) is mined and pays nothing,
    yet read as paid. The payout is read from the receipt the redeem has anyway (its PayoutRedemption for this account, from the
    contract called: no extra request): a zero is said as such (and still marked: unmarked it would be redeemed again, for
    nothing); a payout says 到账 $X; a receipt that says nothing reads as before."""
    ct, adapter = L.ADDRESSES[56]["CONDITIONAL_TOKENS"], L.ADDRESSES[56]["NEG_RISK_ADAPTER"]
    other = "0x" + "77" * 20

    async def one_round(mid, logs, neg=False, rounds=1):
        bot = await ready_bot()
        fake = bot.live.api
        fake.positions_rows, fake.markets[str(mid)] = [held(mid)], {**mk(mid, won=1), "isNegRisk": neg}
        bot.live.chain = L.Chain("https://rpc.invalid", bot.live.wallet)
        sent = notices(bot)
        with node_for(eth_getTransactionReceipt={**MINED, "logs": logs}) as node:
            done = await bot.live_redeem(NOW)
            for i in range(1, rounds):
                assert await bot.live_redeem(NOW + i * 10 * MIN) == []
        txs = [keccak_of(p[0]) for meth, p in node.log if meth == "eth_sendRawTransaction"]
        return bot, done, sent, txs

    maker = (await ready_bot()).live.wallet.maker
    # (a) mined, paid nothing (a decoy: another redeemer's event, 999 USDT) — said, not 💵; marked; never sent again
    bot, done, sent, txs = await one_round(801, [payout_log(ct, other, 999 * WEI, cond(801)), payout_log(ct, maker, 0, cond(801))], rounds=3)
    assert len(txs) == 1 and len(done) == 1 and "💵" not in done[0] and "没领到 USDT" in done[0] and txs[0] in done[0], done  # (before: 💵 已领取 …)
    assert [text for _, text in sent] == done and "没领到 USDT" in bot.live_errors[-1], (sent, bot.live_errors[-1:])
    assert bot.store.get("live:redeemed:801:1") == {"at": NOW, "tx": txs[0], "amount": str(10 * WEI), "title": "window 801", "predict": False, "paid": "0"}
    assert bot.live_redeem_last["counts"] == {"kept": 1}, bot.live_redeem_last
    with node_for():
        report = await bot.live_redeem_report(NOW + 31 * MIN)
    assert "没领到 USDT" in report, report
    # (b) paid: 到账 $X in the 💵 line
    bot, done, sent, txs = await one_round(802, [payout_log(ct, maker, 10 * WEI, cond(802), index_sets=(1,))])
    assert done == [f"💵 已领取 window 802 Up 10 份，到账 $10.00：{txs[0]}"] and bot.store.get("live:redeemed:802:1")["paid"] == str(10 * WEI), done
    # (c) a receipt that says nothing: the line and the mark as before (None is never 0)
    bot, done, sent, txs = await one_round(803, [])
    assert done == [f"💵 已领取 window 803 Up 10 份：{txs[0]}"] and "paid" not in bot.store.get("live:redeemed:803:1"), done
    # (d) multi-outcome: the adapter's event (the tokens contract's own one names the adapter as redeemer and pays it — not ours)
    bot, done, sent, txs = await one_round(804, [payout_log(ct, adapter, 10 * WEI, cond(804)),
                                                 payout_log(adapter, maker, 0, cond(804), neg_risk=True, amounts=(10 * WEI, 0))], neg=True)
    assert len(done) == 1 and "没领到 USDT" in done[0], done
    bot, done, sent, txs = await one_round(805, [payout_log(adapter, maker, 10 * WEI, cond(805), neg_risk=True, amounts=(10 * WEI, 0))], neg=True)
    assert done == [f"💵 已领取 window 805 Up 10 份，到账 $10.00：{txs[0]}"], done
    # the decoder: the event's last FIELD (a last-word reading gives the index set 2, or the amount 0)
    chain = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, PA))
    receipt = {"logs": [payout_log(ct, PA, 40 * WEI, cond(1), index_sets=(2,))]}
    assert chain.redeem_payout(receipt, ct, False) == 40 * WEI and chain.redeem_payout(receipt, adapter, False) is None
    receipt = {"logs": [payout_log(adapter, PA, 60 * WEI, cond(1), neg_risk=True, amounts=(60 * WEI, 0))]}
    assert chain.redeem_payout(receipt, adapter, True) == 60 * WEI and chain.redeem_payout(receipt, ct, False) is None
    assert chain.redeem_payout({"logs": [{"address": ct, "topics": [TOKENS_TOPIC, pad(PA)], "data": "0x12"}]}, ct, False) is None
    assert chain.redeem_payout({"status": "0x1"}, ct, False) is None and chain.redeem_payout(None, ct, False) is None
    print("RDM_PAYOUT_UNCHECKED_OK")


asyncio.run(payout_unchecked())


# --- RDM-RECEIPT-POLL (the deadline, the lost answer) + RDM-RESTART-MID-SEND: the sent note -------------------------------------
class QuickChain(L.Chain):
    """The REAL Chain whose receipt wait ends after ``wait_s`` (the real one polls 120 s) and polls every 10 ms."""
    RECEIPT_POLL_SECONDS = 0.01

    def __init__(self, wallet, wait_s=0.05):
        super().__init__("https://rpc.invalid", wallet)
        self.wait_s = wait_s

    async def wait(self, tx_hash, timeout=120.0):
        return await super().wait(tx_hash, timeout=self.wait_s if self.wait_s is not None else timeout)


def make_bot_on(store, **env):
    """make_bot over ``store`` (a database file: a new Store over the same file is the next process's)."""
    plain = m.Store
    m.Store = lambda path: store
    try:
        return make_bot(**env)
    finally:
        m.Store = plain


async def sent_note():
    """RDM-RECEIPT-POLL + RDM-RESTART-MID-SEND: nothing was recorded while a redeem transaction was out. A receipt that did not
    come within the wait, or an answer to the raw transaction lost on the way, was booked as a failure with the hash forgotten
    (no mark, no 💵, an hour later a second redeem paying nothing); a restart (every deploy) before the mark made the next
    process redeem the still-listed position again — the empty second transaction announced 💵 (neg-risk: 没领成 for a paid
    position). The hash is noted on disk before the broadcast, and every round asks for its receipt before anything is sent for
    that position: status 1 is booked with THAT hash (listed or not), 0 is a failure, none leaves the position alone; only a
    note an hour old whose transaction the node does not know at all is let go, and the position redeemed again."""
    sends = lambda node: [keccak_of(p[0]) for meth, p in node.log if meth == "eth_sendRawTransaction"]
    # (a) the receipt did not come in time: failed this round (its hour), the note kept; mined since — the next round books it
    #     with ITS hash and what it paid, though Predict no longer lists the row; one transaction in all
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["901"] = [held(901)], mk(901, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    sent = notices(bot)
    with node_for(eth_getTransactionReceipt=None) as node:
        assert await bot.live_redeem(NOW) == []
    first = sends(node)
    assert len(first) == 1 and bot.live_redeem_last["counts"] == {"failed": 1} and "在 0 秒内未上链" in bot.live_errors[-1], bot.live_errors[-1:]
    note = bot.store.get("live:redeem-sent:901:1")
    assert note["tx"] == first[0] and note["at"] == NOW and note["amount"] == str(10 * WEI) and not note["neg_risk"], note  # (before: nothing)
    fake.positions_rows = []  # (redeemed: Predict lists it no more)
    paid = {**MINED, "logs": [payout_log(L.ADDRESSES[56]["CONDITIONAL_TOKENS"], bot.live.wallet.maker, 10 * WEI, cond(901))]}
    with node_for(eth_getTransactionReceipt=paid) as node:
        done = await bot.live_redeem(NOW + 10 * MIN)
    assert done == [f"💵 已领取 window 901 Up 10 份，到账 $10.00：{first[0]}"] and sends(node) == [], done  # (before: [] — no 💵, ever)
    assert bot.store.get("live:redeemed:901:1")["tx"] == first[0] and bot.store.get("live:redeem-sent:901:1") is None
    assert bot.live_redeem_failed == {} and bot.live_redeem_errors == {}, bot.live_redeem_failed
    # (b) the answer to the raw transaction lost on the way (the node took it): failed (an hour, as before), the note kept with the
    #     hash of the signed bytes; the next round finds it mined and books it — never a second transaction
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["902"] = [held(902)], mk(902, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_sendRawTransaction=lambda params: m.RemoteError("网络错误 (TimeoutError: timed out)")) as node:
        assert await bot.live_redeem(NOW) == []
    raw = sends(node)
    assert len(raw) == 1 and bot.store.get("live:redeem-sent:902:1")["tx"] == raw[0] and bot.live_errors[-1].endswith("（一小时后再试）")
    with node_for() as node:
        assert await bot.live_redeem(NOW + 10 * MIN) == [f"💵 已领取 window 902 Up 10 份：{raw[0]}"] and sends(node) == []
    # (c) no receipt yet: nothing sent beside it — the hour, and while the node still has it in its pool after that; an hour on
    #     and unknown to the node (dropped / never broadcast): let go, redeemed once more
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["903"] = [held(903)], mk(903, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_getTransactionReceipt=None) as node:
        await bot.live_redeem(NOW)
        old = sends(node)[0]
        bot.live_redeem_failed.clear()  # (as after a restart: the back-offs live in memory, the note on disk)
        assert await bot.live_redeem(NOW + MIN) == [] and len(sends(node)) == 1
        assert bot.live_redeem_last["counts"] == {"sent": 1}, bot.live_redeem_last
        node.answers["eth_getTransactionByHash"] = {"hash": old}  # an hour on, still in the node's pool
        assert await bot.live_redeem(NOW + 61 * MIN) == [] and len(sends(node)) == 1 and bot.live_redeem_last["counts"] == {"sent": 1}
        before = len(node.methods())
        report = await bot.live_redeem_report(NOW + 61 * MIN + 1000)
        assert f"领取交易已发出、还没确认上链（下一轮先查回执，不会再发）：" in report and old in report, report
        # (1.155.14, a second re-check of D2: what the last real round's look at it said, said as that — the check reads no receipt)
        assert "上一轮查到：节点里还在排队" in report, report
        assert not {"eth_getTransactionReceipt", "eth_getTransactionByHash"} & set(node.methods()[before:]), node.methods()[before:]
        assert "结论：有领取交易已经发出、还没确认上链" in report and bot.store.get("live:redeem-sent:903:1")["tx"] == old, report  # (the check reads no receipt, writes nothing)
        node.answers["eth_getTransactionByHash"] = None  # dropped
        node.answers["eth_getTransactionReceipt"] = lambda params: None if params[0] == old else MINED  # (the new one is mined)
        node.answers["eth_getTransactionCount"] = "0x2"  # (the pending nonce moved on: a new transaction, not the same bytes again)
        # 1.154.76 (an outside audit, P1-8): one "the node does not know it" lets nothing go — one node of a load-balanced RPC may
        # lag or have lost its pool while the transaction is mined after all. The note stays out, marked; the look a few minutes on
        # that says the same lets it go
        assert await bot.live_redeem(NOW + 62 * MIN) == [] and len(sends(node)) == 1 and bot.live_redeem_last["counts"] == {"sent": 1}
        assert bot.store.get("live:redeem-sent:903:1")["unknown_at"] == NOW + 62 * MIN
        assert await bot.live_redeem(NOW + 64 * MIN) == [] and len(sends(node)) == 1  # (inside the gap: still out)
        bot.live_redeem_failed.clear()
        done = await bot.live_redeem(NOW + 62 * MIN + bot.LIVE_REDEEM_UNKNOWN_GAP_MS)
    assert len(sends(node)) == 2 and done == [f"💵 已领取 window 903 Up 10 份：{sends(node)[1]}"] and bot.store.get("live:redeem-sent:903:1") is None, (done, bot.live_redeem_last)
    assert sends(node)[1] != old and "一小时没上链、节点里也查不到：重新领取" in bot.live_errors[-1], bot.live_errors[-2:]
    # (d) a note whose transaction was mined and reverted: a failure (its hour), the note gone; a revert seen by the wait: the same
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["904"] = [held(904)], mk(904, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_getTransactionReceipt=None):
        await bot.live_redeem(NOW)
    bot.live_redeem_failed.clear()
    with node_for(eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x0"}) as node:
        assert await bot.live_redeem(NOW + 10 * MIN) == [] and sends(node) == []
    assert bot.live_redeem_last["counts"] == {"failed": 1} and "交易失败（已回滚）" in bot.live_errors[-1] and bot.store.get("live:redeem-sent:904:1") is None
    assert "live:redeemed:904:1" in bot.live_redeem_failed and bot.store.get("live:redeemed:904:1") is None
    bot.live_redeem_failed.clear()
    with node_for(eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x0"}) as node:
        assert await bot.live_redeem(NOW + 80 * MIN) == [] and len(sends(node)) == 1
    assert bot.store.get("live:redeem-sent:904:1") is None and bot.live_errors[-1].endswith("（一小时后再试）")
    # ...and a raw transaction the node refused (nothing left the bot): no note either
    bot.live_redeem_failed.clear()
    with node_for(eth_sendRawTransaction=refusal("replacement transaction underpriced")):
        await bot.live_redeem(NOW + 90 * MIN)
    assert bot.store.get("live:redeem-sent:904:1") is None and bot.live_errors[-1].endswith("（交易没发出，5～15 分钟后的下一轮再试）")  # (failed before: five minutes)
    # (e) a restart while the receipt was awaited: the next process finds the note and books the first transaction (standard), or
    #     sends nothing and books it (neg-risk: before, a 没领成 for a paid position) — one transaction in all
    for neg in (False, True):
        with tempfile.TemporaryDirectory() as folder:
            path = str(pathlib.Path(folder) / "bot.sqlite3")
            store1 = m.Store(path)
            bot1 = make_bot_on(store1)
            await bot1.live_prepare()
            mid = "905" if not neg else "906"
            bot1.live.api.positions_rows, bot1.live.api.markets[mid] = [held(mid)], {**mk(mid, won=1), "isNegRisk": neg}
            bot1.live.chain = QuickChain(bot1.live.wallet, wait_s=None)  # the real 120 s wait, polled every 10 ms
            with node_for(eth_getTransactionReceipt=None) as node:
                task = asyncio.create_task(bot1.live_redeem(NOW))
                while "eth_getTransactionReceipt" not in node.methods():
                    await asyncio.sleep(0.01)
                task.cancel()  # the deploy: the process stops mid-wait
                try:
                    await task
                    assert False
                except asyncio.CancelledError:
                    pass
            first = sends(node)
            assert len(first) == 1 and store1.get(f"live:redeemed:{mid}:1") is None
            store2 = m.Store(path)  # the next process, the same database file
            bot2 = make_bot_on(store2)
            await bot2.live_prepare()
            bot2.live.api.positions_rows, bot2.live.api.markets[mid] = [held(mid)], {**mk(mid, won=1), "isNegRisk": neg}
            bot2.live.chain = QuickChain(bot2.live.wallet)
            sent = notices(bot2)
            target = L.ADDRESSES[56]["NEG_RISK_ADAPTER" if neg else "CONDITIONAL_TOKENS"]
            log = payout_log(target, bot2.live.wallet.maker, 10 * WEI, cond(mid), neg_risk=neg, amounts=(10 * WEI, 0))
            with node_for(eth_getTransactionReceipt={**MINED, "logs": [log]}) as node:
                done = await bot2.live_redeem(NOW + 30_000)
            assert done == [f"💵 已领取 window {mid} Up 10 份，到账 $10.00：{first[0]}"] and sends(node) == [], (neg, done)  # (before: a 2nd transaction)
            assert "eth_estimateGas" not in node.methods() and store2.get(f"live:redeemed:{mid}:1")["tx"] == first[0], node.methods()
            assert not any("没领成" in text for _, text in sent), sent
            store1.close()
            store2.close()
    print("RDM_RECEIPT_POLL_RESTART_MID_SEND_OK")


asyncio.run(sent_note())


# --- RDM-NEGRISK-ADAPTER-UNCHECKED ----------------------------------------------------------------------------------------------
async def adapter_unchecked():
    """RDM-NEGRISK-ADAPTER-UNCHECKED: a neg-risk redeem goes through the adapter, which needs the account's ERC-1155 approval on
    the track's multi-outcome tokens (both SDKs' REDEEM scope); nothing read or set it, and a missing one reverted the estimate
    every round as the bare 「RPC 错误：execution reverted」. After such a failure the approval is read once and, missing, named
    with the remedy (python main.py --approve) — never sent automatically; a redeem that goes through reads nothing."""
    chain = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, PA))
    blob = "0xe237d922" + "00" * 64
    word = lambda bit: "0x" + str(bit).rjust(64, "0")

    def reads(node):
        return [p[0] for meth, p in node.log if meth == "eth_call"]

    for yb, tokens, adapter in ((False, "CONDITIONAL_TOKENS", "NEG_RISK_ADAPTER"),
                                (True, "YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS", "YIELD_BEARING_NEG_RISK_ADAPTER")):
        with node_for(eth_estimateGas=revert(blob), eth_call=word(0)) as node:
            try:
                await chain.redeem("0x" + "ab" * 32, 2, 7 * WEI, True, yb)
                assert False
            except L.TxNotSent as error:
                text = str(error)  # (before: 「RPC 错误：execution reverted（合约错误 0xe237d922 …）」 alone, no read)
            assert text.startswith("多结果适配器没有这个账户结果代币的操作权") and "python main.py --approve" in text and "0xe237d922" in text, text
            assert len(reads(node)) == 1 and reads(node)[0]["to"] == L.ADDRESSES[56][tokens], reads(node)
            data = reads(node)[0]["data"]
            assert data.startswith("0xe985e9c5") and PA[2:].lower() in data and data.endswith(L.ADDRESSES[56][adapter][2:].lower()), data
            assert "eth_sendRawTransaction" not in node.methods()
        # in place, or the read fails: the error as it was
        for answer in (word(1), m.RemoteError("HTTP 503: 接口请求失败")):
            with node_for(eth_estimateGas=revert(blob), eth_call=answer):
                try:
                    await chain.redeem("0x" + "ab" * 32, 2, 7 * WEI, True, yb)
                    assert False
                except L.TxNotSent as error:
                    assert str(error).startswith("RPC 错误：execution reverted（合约错误 0xe237d922"), str(error)
        # a redeem that goes through reads nothing; a binary redeem whose estimate reverts reads nothing either
        with node_for() as node:
            await chain.redeem("0x" + "ab" * 32, 2, 7 * WEI, True, yb)
            assert reads(node) == [] and node.methods().count("eth_sendRawTransaction") == 1
        with node_for(eth_estimateGas=revert(blob)) as node:
            try:
                await chain.redeem("0x" + "ab" * 32, 2, 7 * WEI, False, yb)
                assert False
            except L.TxNotSent:
                assert reads(node) == []
    # the round: the five-minute retry as before (nothing sent, no mark), the notice naming the remedy
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["951"] = [held(951)], {**mk(951, won=1), "isNegRisk": True}
    bot.live.chain = QuickChain(bot.live.wallet)
    sent = notices(bot)
    with node_for(eth_estimateGas=revert(blob), eth_call=word(0)) as node:
        assert await bot.live_redeem(NOW) == [] and "eth_sendRawTransaction" not in node.methods()
    assert bot.live_errors[-1].endswith("（交易没发出，1～11 分钟后的下一轮再试）") and "多结果适配器没有这个账户结果代币的操作权" in bot.live_errors[-1]
    assert [k for k, _ in sent] == ["redeem:fail"] and "python main.py --approve" in sent[0][1] and bot.store.get("live:redeemed:951:1") is None, sent
    print("RDM_NEGRISK_ADAPTER_UNCHECKED_OK")


asyncio.run(adapter_unchecked())


# --- RDM-NEGRISK-AMOUNT ---------------------------------------------------------------------------------------------------------
class HeldChain(T["FakeChain"]):
    """test_trading's FakeChain with the account's on-chain balances of outcome tokens (``held``: token id -> wei; a value
    that is an exception is raised); every read logged."""
    def __init__(self, held=None):
        super().__init__()
        self.held, self.reads = dict(held or {}), []

    async def outcome_balance(self, token, neg_risk, yield_bearing, owner=None):
        self.reads.append((str(token), neg_risk, yield_bearing))
        found = self.held.get(str(token), 0)
        if isinstance(found, BaseException):
            raise found
        return found


async def negrisk_amount():
    """RDM-NEGRISK-AMOUNT: a multi-outcome redeem named Predict's listed amount; the adapter pulls exactly that — one wei more
    than held reverted the estimate every round, less left the rest on the chain behind the mark for good. The redeem now
    names the account's on-chain balance of the winning token (one free read, neg-risk only); any doubt (no id, two ids, a
    failed or zero read) keeps the listed amount; a binary redeem, the check and a round without gas read nothing."""
    async def round_with(chain, listed, neg=True, row_id=True, market_token=True, dry=False):
        bot = await ready_bot()
        fake = bot.live.api
        raw = {**mk(961, won=1), "isNegRisk": neg}
        if not market_token:
            raw["outcomes"] = [{k: v for k, v in o.items() if k != "onChainId"} for o in raw["outcomes"]]
        row = held(961)
        row["amount"] = str(listed)
        if row_id:
            row["outcome"] = {**row["outcome"], "onChainId": "9611"}
        fake.positions_rows, fake.markets["961"] = [row], raw
        bot.live.chain = chain
        if dry:
            return bot, await bot.live_redeem_report(NOW)
        return bot, await bot.live_redeem(NOW)

    # (a) listed one wei over the chain's balance: the balance is redeemed (before: the listed amount — a revert every round)
    chain = HeldChain({"9611": 100 * WEI})
    bot, done = await round_with(chain, 100 * WEI + 1)
    assert [amount for _, _, amount, *_ in chain.redeemed] == [100 * WEI] and chain.reads == [("9611", True, False)], (chain.redeemed, chain.reads)
    # (b) listed under it: the whole balance, and the line and the mark say what was redeemed (before: 100, 30 stranded)
    chain = HeldChain({"9611": 130 * WEI})
    bot, done = await round_with(chain, 100 * WEI)
    assert [amount for _, _, amount, *_ in chain.redeemed] == [130 * WEI] and done == ["💵 已领取 window 961 Up 130 份：0xredeem"], (chain.redeemed, done)
    assert bot.store.get("live:redeemed:961:1")["amount"] == str(130 * WEI)
    # (c) no id on the row: the market's token at that index set is read
    chain = HeldChain({"9611": 130 * WEI})
    await round_with(chain, 100 * WEI, row_id=False)
    assert chain.reads == [("9611", True, False)] and chain.redeemed[0][2] == 130 * WEI
    # (d) any doubt: the listed amount as before — a failed read, a zero, two different ids, no id at all
    for found in (m.RemoteError("HTTP 503: 接口请求失败"), 0):
        chain = HeldChain({"9611": found})
        await round_with(chain, 100 * WEI)
        assert chain.redeemed[0][2] == 100 * WEI, found
    chain = HeldChain({"9611": 130 * WEI})
    bot = await ready_bot()
    raw = {**mk(962, won=1), "isNegRisk": True}
    row = {**held(962), "outcome": {"name": "Up", "indexSet": 1, "onChainId": "9999"}}  # the row names another token than the market
    bot.live.api.positions_rows, bot.live.api.markets["962"] = [row], raw
    bot.live.chain = chain
    await bot.live_redeem(NOW)
    assert chain.reads == [] and chain.redeemed[0][2] == 10 * WEI, (chain.reads, chain.redeemed)
    chain = HeldChain({"9611": 130 * WEI})
    await round_with(chain, 100 * WEI, row_id=False, market_token=False)
    assert chain.reads == [] and chain.redeemed[0][2] == 100 * WEI
    # (e) a binary redeem reads nothing (the whole balance is burnt whatever the amount); the check and no gas read nothing
    chain = HeldChain({"9611": 130 * WEI})
    await round_with(chain, 100 * WEI, neg=False)
    assert chain.reads == [] and chain.redeemed[0][2] == 100 * WEI
    chain = HeldChain({"9611": 130 * WEI})
    bot, report = await round_with(chain, 100 * WEI, dry=True)
    assert chain.reads == [] and chain.redeemed == [] and "可领取" in report, report
    chain = HeldChain({"9611": 130 * WEI})
    chain.bnb = 10 ** 13
    bot = await ready_bot()
    bot.live.chain = chain
    await bot.live.refresh_balance()
    bot.live.api.positions_rows, bot.live.api.markets["961"] = [held(961)], {**mk(961, won=1), "isNegRisk": True}
    assert await bot.live_redeem(NOW) == [] and chain.reads == [] and chain.redeemed == []
    # (f) the read itself: balanceOf(maker, id) on the track's multi-outcome tokens (standard: the CONDITIONAL_TOKENS address)
    for account in ("", PA):
        real = L.Chain("https://rpc.invalid", L.Wallet(KEY, 56, account))
        for yb, tokens in ((False, "CONDITIONAL_TOKENS"), (True, "YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS")):
            with node_for(eth_call="0x" + hex(7 * WEI)[2:].rjust(64, "0")) as node:
                assert await real.outcome_balance("987654321", True, yb) == 7 * WEI
            call = node.log[-1][1][0]
            assert call["to"] == L.ADDRESSES[56][tokens] and call["data"] == "0x00fdd58e" + pad(real.wallet.maker)[2:] + hex(987654321)[2:].rjust(64, "0"), call
        with node_for(eth_call="0x"):
            assert await real.outcome_balance("1", True, False) is None
    print("RDM_NEGRISK_AMOUNT_OK")


asyncio.run(negrisk_amount())


# --- RDM-MARKS-PERMANENT --------------------------------------------------------------------------------------------------------
class LongHash(T["FakeChain"]):
    """test_trading's FakeChain with a real-length transaction hash (its 0xredeem is too short to show a cut)."""
    TX = "0x" + "5e" * 32

    async def redeem(self, cid, index_set, amount, neg, yb):
        await super().redeem(cid, index_set, amount, neg, yb)
        return self.TX


async def marks_permanent():
    """RDM-MARKS-PERMANENT: a redeemed / lost mark skips its position for good (1.131.3: no second redeem of a row Predict still
    lists, no re-read of every listed loser) — and that stays. But nothing could lift a wrong lost mark (one market read), the
    check cut the hash to 14 characters with no age and no market id, and said 过 10 分钟还在 for ever. The check now says the
    whole hash, the mark's age and the market (lost rows too), its conclusion goes by the age, and /live redeem forget <市场号>
    lifts that market's LOST marks (the next round judges it again: a loser re-marked, a winner redeemed once) — never a kept
    one (a second redeem would pay nothing)."""
    bot = await ready_bot()
    fake, chain = bot.live.api, LongHash()
    bot.live.chain = chain
    fake.markets.update({"101": mk(101, won=2), "102": mk(102, won=2)})
    fake.positions_rows = [held(101, 2, 100), held(102, 1, 40)]
    reads, market = [], fake.market

    async def counting(mid):
        reads.append(str(mid))
        return await market(mid)
    fake.market = counting
    done = await bot.live_redeem(NOW)
    assert done == [f"💵 已领取 window 101 Down 100 份：{LongHash.TX}"] and bot.store.get("live:redeemed:102:1")["lost"] is True, done
    lost = bot.store.get("live:redeemed:102:1")
    reads.clear()
    assert await bot.live_redeem(NOW + 10 * MIN) == [] and reads == [] and len(chain.redeemed) == 1, reads  # still for good: no read, no 2nd redeem
    # the check: the whole hash, the age, the market — by the age, list lag or a look on bscscan
    report = await bot.live_redeem_report(NOW + 2 * MIN)
    assert "结论：有持仓已经发过领取交易并上链，Predict 还列着：可能只是列表没更新，过半小时再查" in report, report
    before = bot.store.items("live:")
    report = await bot.live_redeem_report(NOW + 40 * MIN)
    assert bot.store.items("live:") == before, "the check writes nothing"
    assert f"window 101 / Down 100 份（市场 101，40 分前领取，交易 {LongHash.TX}）" in report, report  # (before: （交易 0x5e5e5e5e5e5e…）)
    assert "输掉的（不再读市场；判断错了可发 /live redeem forget <市场号> 重新判断）：" in report and "window 102 / Up 40 份（市场 102，40 分前判定）" in report, report
    assert "结论：有 1 个持仓 40 分前就发过领取交易并上链，Predict 一直还列着：在 bscscan.com 打开上面的交易哈希" in report and "列表没更新" not in report, report
    assert (lost.get("status"), lost.get("winner"), lost.get("how")) == ("RESOLVED", "Down", "outcomes.status"), lost  # the read a lost mark rests on
    # forget: only lost marks, only that market (10 is not 101 / 102), nothing sent
    sent = notices(bot)
    assert (await bot.live_action("redeem", ["forget"], NOW)).startswith("用法：/live redeem forget <市场号>")
    assert await bot.live_action("redeem", ["forget", "10"], NOW) == "市场 10 没有领取记录"
    answer = await bot.live_action("redeem", ["forget", "101"], NOW)
    assert "没有清除" in answer and "已清除" not in answer and bot.store.get("live:redeemed:101:2")["tx"] == LongHash.TX, answer  # a kept mark stays
    answer = await bot.live_action("redeem", ["forget", "102"], NOW)
    assert answer.startswith("已清除市场 102 的 1 条“输掉的”记录") and bot.store.get("live:redeemed:102:1") is None, answer
    assert len(chain.redeemed) == 1 and sent == [], "forget sends nothing"
    # the next round judges 102 again: still lost — marked again, no transaction, 101 not read
    reads.clear()
    assert await bot.live_redeem(NOW + 50 * MIN) == [] and reads == ["102"] and bot.store.get("live:redeemed:102:1")["lost"] is True, reads
    # a wrong lost mark: forgotten, and Predict now names Up — redeemed once, then never again
    await bot.live_action("redeem", ["forget", "102"], NOW)
    fake.markets["102"] = mk(102, won=1)
    done = await bot.live_redeem(NOW + 60 * MIN)
    assert done == [f"💵 已领取 window 102 Up 40 份：{LongHash.TX}"] and [i for _, i, *_ in chain.redeemed] == [2, 1], (done, chain.redeemed)
    assert await bot.live_redeem(NOW + 70 * MIN) == [] and len(chain.redeemed) == 2
    print("RDM_MARKS_PERMANENT_OK")


asyncio.run(marks_permanent())


# --- RDM-GAS-STALE --------------------------------------------------------------------------------------------------------------
async def gas_stale():
    """RDM-GAS-STALE: the gas gate was judged on a BNB reading of any age — USDT and BNB are re-read together, one failing half
    stores neither, and an old LOW reading kept every round at BNB 不足 (and the ⛽ note asking for BNB already sent) while /live
    redeem check, reading on its own, said 够付 gas. When the joint re-read fails the BNB is read alone; with no fresh figure at
    all a reading older than LIVE_BALANCE_STALE_S is not taken for the present — no 不足, no ⛽, nothing sent blind, said as
    unread. The stored pair (the order gate's) is never touched; a fresh low reading, a recent one, a never-read one: as before."""
    async def refused(owner=None):
        raise m.RemoteError("RPC 错误：limit exceeded")

    async def account(bnb):
        bot = await ready_bot()
        fake, chain = bot.live.api, bot.live.chain
        fake.positions_rows, fake.markets["301"] = [held(301)], mk(301, won=1)
        chain.bnb = bnb
        await bot.live.refresh_balance()
        return bot, chain

    # (a) read low, topped up since, the USDT read failing: the BNB read alone — redeemed (before: 可领取 1；签名钱包 BNB 不足)
    bot, chain = await account(10 ** 13)
    chain.bnb, chain.usdt_balance = 10 ** 17, refused
    bot.live.balance = (*bot.live.balance[:2], time.time() - 700)
    sent = notices(bot)
    assert len(await bot.live_redeem(NOW)) == 1 and len(chain.redeemed) == 1 and not bot.live_redeem_last["low_gas"], bot.live_redeem_last
    assert "redeem:gas" not in [k for k, _ in sent], sent
    assert bot.live.balance[1] == 10 ** 13 and "余额刷新失败" in bot.live_balance_gate(), "the order gate's pair untouched"
    # (b) nothing readable and the last reading 700 s old: not taken for the present — nothing sent, no 不足, no ⛽, said as unread
    bot, chain = await account(10 ** 13)
    chain.usdt_balance = chain.bnb_balance = refused
    bot.live.balance = (*bot.live.balance[:2], time.time() - 700)
    sent = notices(bot)
    assert await bot.live_redeem(NOW) == [] and chain.redeemed == [] and not bot.live_redeem_last["low_gas"], bot.live_redeem_last
    assert sent == [] and bot.live_redeem_last["counts"] == {"claimable": 1}, sent
    summary = bot.live_redeem_summary(bot.live_redeem_last)
    assert "签名钱包的 BNB 读不到（RPC 错误：limit exceeded），上次读到是 11 分钟前，这一轮先不发" in summary and "BNB 不足" not in summary, summary
    # (c) as before: a fresh low reading holds back with the ⛽ note; a recent one (300 s) with nothing readable still judges
    bot, chain = await account(10 ** 13)
    sent = notices(bot)
    assert await bot.live_redeem(NOW) == [] and chain.redeemed == [] and bot.live_redeem_last["low_gas"] and [k for k, _ in sent] == ["redeem:gas"], sent
    bot, chain = await account(10 ** 13)
    chain.usdt_balance = chain.bnb_balance = refused
    bot.live.balance = (*bot.live.balance[:2], time.time() - 300)
    assert await bot.live_redeem(NOW) == [] and chain.redeemed == [] and bot.live_redeem_last["low_gas"] and not bot.live_redeem_last["gas_unread"]
    # ...and never read at all, nothing readable: not low, tried as before
    bot, chain = await account(10 ** 17)
    chain.usdt_balance = chain.bnb_balance = refused
    bot.live.balance = None
    assert len(await bot.live_redeem(NOW)) == 1 and len(chain.redeemed) == 1
    print("RDM_GAS_STALE_OK")


asyncio.run(gas_stale())


# --- RDM-LOOP-NOT-STARTED -------------------------------------------------------------------------------------------------------
def counting(obj, names) -> list:
    """Every call of ``names`` on ``obj`` (the fake Predict API, the fake chain) logged by name, the call itself unchanged."""
    asked: list = []
    for name in names:
        async def call(*a, _real=getattr(obj, name), _name=name, **k):
            asked.append(_name)
            return await _real(*a, **k)
        setattr(obj, name, call)
    return asked


async def loop_not_started():
    """RDM-LOOP-NOT-STARTED: the redeem's own timer (live_redeem_loop, 1.131.4) was created only by a process STARTED in pause
    or on, after its sign-in. One started in LIVE=off — the documented first start — and switched to pause / on while running
    (/live mode, the control page) had none until its next restart: its rounds came from the trading step alone, whose call (the
    end of live_sync) a failing open-order read skips. The timer now starts in off too, and idles there — no sign-in, no request,
    no round — until a switch makes the bot ready; a start in pause / on keeps its order (the timer after live_prepare and the
    start notice: its first round never races that sign-in)."""
    real_run = m.Bot.run

    async def idle(self):  # the core bot's life (feeds, commands, the trading step) left out: only the redeem's own timer runs
        await self.stopping.wait()
        return 0
    m.Bot.run = idle
    try:
        bot = make_bot(LIVE="off", PREOPEN_DB=":memory:")
        fake, chain = bot.live.api, bot.live.chain
        fake.positions_rows, fake.markets["201"] = [held(201)], mk(201, won=1)
        api_log = counting(fake, ("ensure_auth", "positions", "market", "orders", "order"))
        chain_log = counting(chain, ("account_owner", "usdt_balance", "bnb_balance", "allowance"))
        bot.LIVE_REDEEM_TICK_SECONDS = 0.01
        runner = asyncio.create_task(bot.run())
        await asyncio.sleep(0.2)
        loop = bot.live_redeem_loop_task
        assert loop is not None and not loop.done(), "the redeem's own timer runs from a start in LIVE=off"
        # idle while off and not signed in — a bot that never had LIVE on stays as it was: no sign-in, no request, no round
        assert bot.live_redeem_task is None and api_log == [] and chain_log == [] and fake.calls == [] and chain.redeemed == [], (api_log, chain_log)
        assert not bot.live.ready
        # switched on while running; the trading step's open-order read would fail (its tick never reached) — no step runs here at all
        fake.fail_open = "HTTP 500: Internal Server Error"
        assert (await bot.live_set_mode("on")).startswith("真实交易模式：off → on")
        for _ in range(200):
            if chain.redeemed:
                break
            await asyncio.sleep(0.01)
        if bot.live_redeem_task is not None:
            await bot.live_redeem_task
        assert [cid for cid, *_ in chain.redeemed] == [cond(201)] and bot.store.get("live:redeemed:201:1")["tx"] == "0xredeem", chain.redeemed
        bot.live_last_redeem = -1e9  # another round due: the mark stands, nothing sent twice
        await asyncio.sleep(0.1)
        if bot.live_redeem_task is not None:
            await bot.live_redeem_task
        assert len(chain.redeemed) == 1 and bot.live_redeem_last.get("counts") == {"kept": 1}, (chain.redeemed, bot.live_redeem_last)
        # off and on again: still the one timer
        await bot.live_set_mode("off")
        await bot.live_set_mode("on")
        await asyncio.sleep(0.05)
        timers = [t for t in asyncio.all_tasks() if t.get_name() == "live-redeem-loop" and not t.done()]
        assert timers == [loop] and bot.live_redeem_loop_task is loop, timers
        bot.stopping.set()
        assert await asyncio.wait_for(runner, 5) == 0
        await asyncio.wait_for(loop, 5)
        if bot.live_redeem_task is not None:
            await bot.live_redeem_task
        # a start in on, as before: the sign-in first, the timer after it (never racing live_prepare's sign-in). The start
        # notice is queued behind Telegram's start-up check since XR-STARTUP-NOTICE-LOST (Bot.after_hello): sent once the
        # hello passed, here at once since telegram_ok is set — after the timer was started, which is harmless (the timer's
        # first round finds the bot signed in and pushes no ✅ of its own)
        bot = make_bot(PREOPEN_DB=":memory:")
        bot.telegram_ok = True
        seen, prepare = [], bot.live_prepare

        async def prepared():
            seen.append(("prepare", bot.live_redeem_loop_task))
            return await prepare()
        bot.live_prepare = prepared
        bot.live_notify = lambda text, key="": seen.append((key or text, bot.live_redeem_loop_task))
        bot.LIVE_REDEEM_TICK_SECONDS = 0.01
        runner = asyncio.create_task(bot.run())
        for _ in range(500):  # (on a busy machine a start takes longer than a tenth of a second)
            if any(k == "start" for k, _ in seen):
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert seen[0] == ("prepare", None) and ("start", bot.live_redeem_loop_task) in seen[1:] and bot.live_redeem_loop_task is not None, seen
        assert sum(1 for k, _ in seen if k == "start") == 1, seen
        bot.stopping.set()
        assert await asyncio.wait_for(runner, 5) == 0
        await asyncio.wait_for(bot.live_redeem_loop_task, 5)
        if bot.live_redeem_task is not None:
            await bot.live_redeem_task
    finally:
        m.Bot.run = real_run
    print("RDM_LOOP_NOT_STARTED_OK")


asyncio.run(loop_not_started())


# --- RDM-OFF-NO-SIGNIN ----------------------------------------------------------------------------------------------------------
async def off_no_signin():
    """RDM-OFF-NO-SIGNIN: a process started in LIVE=off does not sign in to Predict by itself (as designed: off 只记账), so
    live_redeem_tick's gate stays shut and no automatic round runs for the positions still held — a restart after /live mode off
    left the winners unclaimed — while /live said 自动领取：开｜本次启动后还没跑过, the switch to off said 已有持仓继续跟踪到结算,
    and /live redeem check (which signs in itself, opening the gate) said 已就绪 … 下一轮自动领取会领 with no word that nothing
    had run until then. Said now; what the bot does is unchanged (no sign-in, no request in off until a command signs in)."""
    off_line = "自动领取：开，但 LIVE=off 且未就绪（尚未登录 Predict），不会自动领取（/live redeem 手动领取）"
    plain = "自动领取：开｜本次启动后还没跑过｜/live redeem check 查原因"
    bot = make_bot(LIVE="off")
    fake, chain = bot.live.api, bot.live.chain
    fake.positions_rows, fake.markets["201"] = [held(201)], mk(201, won=1)
    api_log = counting(fake, ("ensure_auth", "positions", "market", "orders", "order"))
    assert bot.live_redeem_status_line() == off_line and off_line in bot.live_text(NOW), bot.live_redeem_status_line()
    assert "本次启动后还没跑过" not in bot.live_text(NOW)
    bot.live_redeem_tick()  # the gate itself unchanged: no round, no sign-in, no request
    assert bot.live_redeem_task is None and api_log == [] and not bot.live.ready, api_log
    # the check signs in by itself, as before — and now says that until then nothing had run, and until when it runs now
    report = await bot.live_redeem_report(NOW)
    assert "开关：自动领取 开｜LIVE=off｜已就绪" in report and plain in report, report
    assert ("LIVE=off 且未就绪（尚未登录 Predict）：这次自检之前自动领取没在跑；自检已登录 Predict，从现在到下次重启自动领取照常"
            "（LIVE=off 启动时不登录）") in report, report
    assert bot.live_redeem_status_line() == plain, "signed in: the gate is open, the usual line"
    await auto_round(bot)  # ready in off: the rounds run (as after a switch to off while running)
    assert [cid for cid, *_ in chain.redeemed] == [cond(201)], chain.redeemed
    assert "这次自检之前" not in await bot.live_redeem_report(NOW + MIN), "ready before this check: no such line"
    # readiness lost in off with a round behind it: said, the round kept
    bot.live.ready_error = "HTTP 401: Unauthorized"
    line = bot.live_redeem_status_line()
    assert line.startswith("自动领取：开，但 LIVE=off 且未就绪（HTTP 401: Unauthorized），不会自动领取（/live redeem 手动领取）｜上一轮 0 分钟前：持仓 1 个"), line
    # LIVE=on: the usual line; the switch to off says what a restart then does (the process itself stays signed in: rounds go on)
    on = await ready_bot()
    assert on.live_redeem_status_line() == plain, on.live_redeem_status_line()
    sent = notices(on)
    await on.live_set_mode("off")
    assert len(sent) == 1 and sent[0][1].startswith("⚪ 真实交易模式 on → off：回到只记账") and "已有持仓继续跟踪到结算" in sent[0][1], sent
    assert "但重启后（每次部署都会重启）LIVE=off 不登录 Predict、不自动领取，赢的持仓发 /live redeem 领。" in sent[0][1], sent
    assert on.live_redeem_status_line() == plain, on.live_redeem_status_line()
    # LIVE_AUTO_REDEEM=off: as before
    assert make_bot(LIVE="off", LIVE_AUTO_REDEEM="off").live_redeem_status_line() == "自动领取：关（/live redeem 手动领取）"
    print("RDM_OFF_NO_SIGNIN_OK")


asyncio.run(off_no_signin())


# --- RDM-CHECK-UNREADIES --------------------------------------------------------------------------------------------------------
async def check_unreadies():
    """RDM-CHECK-UNREADIES: the Predict account's on-chain check is one BNB RPC read, made at the start, /live check (the page's
    自检), /live mode pause|on and the not-ready retries. A read that failed there — one timeout, a public node's "limit
    exceeded" — un-readied a bot verified earlier in the same run: no new order, the redeem round starting in that minute voided
    (真实交易未就绪), until a retry a minute later (with SIM=off: the next redeem round's). A failed RE-read now keeps the
    earlier verification, the failure still reported (最近错误, and beside the ✓); a first verification that fails, and a read
    that answers another owner or none, un-ready the bot as before."""
    PA, ADDR = T["PA"], T["ADDR"]
    bot = make_bot(PREDICT_ACCOUNT=PA)
    await bot.live_prepare()
    assert bot.live.ready and bot.live.account_checked
    fake, chain = bot.live.api, bot.live.chain
    fake.positions_rows, fake.markets["401"] = [held(401)], mk(401, won=1)
    good = chain.account_owner

    async def boom(account):
        raise m.RemoteError("网络错误 (TimeoutError)")
    chain.account_owner = boom
    text = await bot.live_action("check", [], NOW)
    assert bot.live.ready and bot.live.account_checked and bot.live.account_error == "", bot.live.not_ready_why
    assert "账户校验失败：无法在链上核对 PREDICT_ACCOUNT 的控制钥匙：网络错误 (TimeoutError)" in text, text  # still reported
    assert "账户校验：✓ 私钥是这个 Predict 账户的控制钥匙（最近一次重读没读到：网络错误 (TimeoutError)，沿用本次运行早先的核对）" in text, text
    assert "🟢 运行中" in bot.live_text(NOW) and any("最近一次重读没读到" in r["v"] for r in bot.live.summary_info()), bot.live_text(NOW)
    await auto_round(bot)  # the round in that minute looks, and redeems
    assert not bot.live_redeem_last.get("error") and [cid for cid, *_ in chain.redeemed] == [cond(401)], bot.live_redeem_last
    # the same through /live mode pause and on (the page's 自检 is /live check)
    for mode in ("pause", "on"):
        reply = await bot.live_set_mode(mode)
        assert bot.live.ready and "⚠️ 未就绪" not in reply and "账户校验失败" in bot.live_errors[-1], (mode, reply)
    # a read that answers: the plain ✓ again; another owner, or none, un-readies a verified bot as before
    chain.account_owner = good
    text = await bot.live_action("check", [], NOW)
    assert bot.live.ready and "账户校验：✓ 私钥是这个 Predict 账户的控制钥匙\n" in text and "最近一次重读没读到" not in text, text
    chain.owner = "0x2222222222222222222222222222222222222222"
    await bot.live_action("check", [], NOW)
    assert not bot.live.ready and "不是 Predict 账户" in bot.live.not_ready_why, bot.live.not_ready_why
    chain.account_owner = boom  # ...and from there a failed read makes nothing ready
    await bot.live_action("check", [], NOW)
    assert not bot.live.ready and "无法在链上核对" in bot.live.not_ready_why, bot.live.not_ready_why
    chain.account_owner, chain.owner = good, ADDR
    await bot.live_action("check", [], NOW)
    assert bot.live.ready
    chain.owner = "0x" + "0" * 40
    await bot.live_action("check", [], NOW)
    assert not bot.live.ready and "链上没有 Predict 账户" in bot.live.not_ready_why, bot.live.not_ready_why
    # a first verification that fails (a restart with the node down): signed in, not ready; ready at the retry once the node answers
    fresh = make_bot(PREDICT_ACCOUNT=PA)
    answers = fresh.live.chain.account_owner
    fresh.live.chain.account_owner = boom
    await fresh.live_prepare()
    assert not fresh.live.ready and fresh.live.signed_in and "无法在链上核对" in fresh.live.not_ready_why, fresh.live.not_ready_why
    fresh.live.chain.account_owner = answers
    fresh.live_last_signin -= 61  # live_ensure_ready's once-a-minute retry is due
    await fresh.live_ensure_ready()
    assert fresh.live.ready and not fresh.live.account_reread
    print("RDM_CHECK_UNREADIES_OK")


asyncio.run(check_unreadies())


# --- RDM-CHECK-ABORT ------------------------------------------------------------------------------------------------------------
class Chat:
    """Telegram as the bot sees it: every message kept as (chat, thread, text). A send whose text starts with one of ``refuse``
    is refused once per listing (the RemoteError Telegram.send raises on a 429); ``down`` refuses every send."""
    def __init__(self, refuse=(), down=False):
        self.sent, self.tried, self.refuse, self.down = [], [], list(refuse), down

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.tried.append((chat, thread, text))
        hit = next((p for p in self.refuse if text.startswith(p)), None)
        if self.down or hit is not None:
            if hit is not None:
                self.refuse.remove(hit)
            raise m.RemoteError("Telegram: Too Many Requests: retry after 1", 1)
        self.sent.append((chat, thread, text))


ADMIN = 4242


def dm(text):
    """The administrator's private message ``text`` as Telegram delivers it."""
    return {"message_id": 1, "date": int(time.time()), "chat": {"id": ADMIN, "type": "private"}, "from": {"id": ADMIN, "is_bot": False}, "text": text}


async def in_background(bot, text):
    """``text`` sent by the administrator while the bot's loops run (reference_tasks): the command's own background task and the
    deliveries awaited — every text that reached the chat (bot.telegram, a Chat)."""
    idle = asyncio.create_task(asyncio.sleep(3600))
    bot.reference_tasks = [idle]
    before = asyncio.all_tasks()
    try:
        await bot.process_message(dm(text))
        for task in asyncio.all_tasks() - before:
            if task.get_name().startswith("live-"):
                await task
        await bot.drain_deliveries()
    finally:
        idle.cancel()
        bot.reference_tasks = []
    return [t for _, _, t in bot.telegram.sent]


async def check_abort():
    """RDM-CHECK-ABORT: /live redeem check built its lines (the switches, the last round, the signer's BNB read on the chain)
    and then ran the dry run with nothing round it: a positions read refused by the key's 20 s rate-limit cooldown (shared with
    the pre-open mode's orders and cancels), a 5xx, or any failure inside the pass went out of the function, and the owner got
    the one line 「/live redeem 失败：…」 — reading like a failed redeem, the ⛽ line that mattered thrown away. The check now
    answers with what it has and why it could not look; nothing written, nothing announced, the lock released."""
    bot = await ready_bot(ADMIN_USER_ID=str(ADMIN))
    fake, chain = bot.live.api, bot.live.chain
    chain.bnb = 10 ** 13  # 0.00001 BNB: under the 0.0005 floor (read on the chain: nothing asked of Predict)
    last = {"at": NOW - 2 * MIN, "counts": {"claimable": 16, "open": 29, "unread": 3}, "low_gas": True, "error": ""}
    bot.live_redeem_last = dict(last)
    sent = notices(bot)
    errors, failed, gas = list(bot.live_errors), dict(bot.live_redeem_failed), bot.live_gas_noted
    plain = fake.positions

    async def cooling():
        raise m.RemoteError("Predict 接口限流冷却中（20 秒后重试）", 20)

    async def down():
        raise m.RemoteError("HTTP 500: Internal Server Error")

    def broken(row):
        return 1 // 0

    cases = [(cooling, None, "这次读不了持仓：Predict 接口限流冷却中（20 秒后重试）。限流冷却过了再发一次 /live redeem check"),
             (down, None, "这次读不了持仓：HTTP 500: Internal Server Error。稍后再发一次 /live redeem check；一直这样就把这条发我"),
             (plain, broken, "这次查看持仓时出错：integer division or modulo by zero。稍后再发一次 /live redeem check")]
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    for read, sort_key, why in cases:
        fake.positions = read
        if sort_key:
            bot.position_time = sort_key  # (a failure inside the pass itself)
        report = await bot.live_action("redeem", ["check"], NOW)  # (before: raised — the command answered 「/live redeem 失败：…」)
        lines = report.split("\n")
        assert lines[0].startswith("🔎 自动领取自检") and lines[1] == "开关：自动领取 开｜LIVE=on｜已就绪", report
        assert "自动领取：开｜上一轮 2 分钟前：持仓 48 个：可领取 16，未结算 29，没读到市场 3；签名钱包 BNB 不足，领取交易发不出去" in report, report
        assert f"签名钱包 {bot.live.wallet.signer}（付 gas）：BNB 0.00001｜⛽ 不足 0.0005，领取交易发不出去" in report, report
        assert lines[-1].startswith("结论：" + why) and f"另外签名钱包的 BNB 不够付 gas，有可领取的也发不出领取交易：往 {bot.live.wallet.signer}" in lines[-1], lines[-1]
        assert not bot.redeem_lock().locked() and "失败" not in lines[0]  # (the page reads a first line with 失败 as a failed action)
        assert (bot.live_redeem_last, bot.live_errors, bot.live_redeem_failed, bot.live_gas_noted, sent) == (last, errors, failed, gas, []), "read-only"
        bot.__dict__.pop("position_time", None)
    # as the owner sends it, through Telegram: the placeholder, then the report — not 「/live redeem 失败：…」
    fake.positions = down
    bot.telegram = Chat()
    texts = await in_background(bot, "/live redeem check")
    assert len(texts) == 2 and texts[0] == "领取自检中，结果随后发来" and texts[1].startswith("🔎 自动领取自检"), texts
    assert "结论：这次读不了持仓：HTTP 500: Internal Server Error" in texts[1] and "⛽ 不足 0.0005" in texts[1], texts
    # unchanged: a real /live redeem that cannot read the list still says so; the list readable again: the whole report
    bot.telegram = Chat()
    assert await in_background(bot, "/live redeem") == ["领取中，结果随后发来", "/live redeem 失败：HTTP 500: Internal Server Error"]
    fake.positions = plain
    report = await bot.live_action("redeem", ["check"], NOW)
    assert "持仓 1 个：可领取 1" in report and "结论：签名钱包的 BNB 不够付 gas" in report and "读不了持仓" not in report, report
    print("RDM_CHECK_ABORT_OK")


asyncio.run(check_abort())


# --- RDM-CHECK-FORGETS-FAILURE --------------------------------------------------------------------------------------------------
async def check_forgets_failure():
    """RDM-CHECK-FORGETS-FAILURE: a position whose redeem fails every round (the estimate reverts: nothing sent, five minutes'
    back-off) was 可领取 in the dry run once its back-off was over, and /live redeem check concluded 有 1 个可领取 … 下一轮自动领取
    会领 — half of every ten minutes for a position that is never redeemed. The remembered reason now goes with the row and the
    conclusion follows it; the check stays read-only, a winner that never failed reads as before, the gas still comes first."""
    bot = await ready_bot()
    fake, chain, key = bot.live.api, bot.live.chain, "live:redeemed:500:1"
    fake.positions_rows, fake.markets["500"] = [held(500, shares=60)], mk(500, won=1)
    chain.fail_unsent = "RPC 错误：execution reverted"
    assert await bot.live_redeem(NOW) == [] and bot.live_redeem_last["counts"] == {"failed": 1}
    report = await bot.live_redeem_report(NOW + MIN)  # inside the back-off: as before
    assert "持仓 1 个：失败等重试 1" in report and "结论：链上领取失败：RPC 错误：execution reverted；到时自动再试" in report, report
    bot.live_redeem_failed[key] -= 360  # its five minutes over, the next round not come yet
    state = lambda: (dict(bot.live_redeem_failed), dict(bot.live_redeem_errors), bot.store.get(key), list(chain.redeemed), dict(bot.live_redeem_last))
    before = state()
    report = await bot.live_action("redeem", ["check"], NOW + 6 * MIN)
    verdict = next(line for line in report.split("\n") if line.startswith("结论："))
    assert verdict.startswith("结论：链上领取失败：RPC 错误：execution reverted；到时自动再试") and "下一轮自动领取会领" not in verdict, report  # (before: 有 1 个可领取…会领)
    assert "持仓 1 个：可领取 1" in report and "window 500 / Up 60 份，约 $60.00｜上次领取失败：RPC 错误：execution reverted（下一轮自动再试）" in report, report
    assert state() == before, "the check writes nothing"
    # it goes out at last: redeemed, the reason forgotten
    chain.fail_unsent = ""
    assert len(await bot.live_redeem(NOW + 10 * MIN)) == 1 and key not in bot.live_redeem_errors
    fake.positions_rows = [held(501)]  # (500 redeemed: Predict lists it no more)
    fake.markets["501"] = mk(501, won=1)
    report = await bot.live_redeem_report(NOW + 11 * MIN)  # a winner that never failed: word for word as before
    assert "结论：有 1 个可领取（约 $10.00），下一轮自动领取会领；急用就发 /live redeem" in report and "上次领取失败" not in report, report
    bot.live_redeem_errors["live:redeemed:501:1"] = "RPC 错误：execution reverted"
    chain.bnb = 10 ** 13  # a remembered failure under the gas floor: the gas first, as before
    report = await bot.live_redeem_report(NOW + 12 * MIN)
    assert "结论：签名钱包的 BNB 不够付 gas" in report and "上次领取失败：RPC 错误：execution reverted" in report, report
    print("RDM_CHECK_FORGETS_FAILURE_OK")


asyncio.run(check_forgets_failure())


# --- RDM-MANUAL-BACKOFF ---------------------------------------------------------------------------------------------------------
def req(*args):
    """The administrator's /live command with ``args`` (answered inline: no background loops here)."""
    return m.Request("/live", list(args), ADMIN, 0, ADMIN)


class Picky(T["FakeChain"]):
    """test_trading's FakeChain whose redeem of a condition in ``refuse`` fails: ("unsent", text) never left (TxNotSent: five
    minutes), ("sent", text) was mined and reverted (the hour). Every attempt is counted (asked)."""
    def __init__(self, refuse=None):
        super().__init__()
        self.refuse, self.asked = dict(refuse or {}), []

    async def redeem(self, cid, index_set, amount, neg, yb):
        self.asked.append(cid)
        how, text = self.refuse.get(cid, ("", ""))
        if how == "unsent":
            raise L.TxNotSent(text)
        if how == "sent":
            raise m.RemoteError(text)
        return await super().redeem(cid, index_set, amount, neg, yb)


async def manual_backoff():
    """RDM-MANUAL-BACKOFF: /live redeem (and the page's 领取已结算, the same action) obeyed the failure back-off — after the
    cause was gone (BNB topped up, the RPC back) it sent nothing for up to an hour and answered 没有可领取的已结算持仓, the same
    wrong head for 领取失败 / 缺字段; and a reply with a 💵 line hid the failures beside it. The command now tries a position in
    back-off once (one attempt per position per command; the automatic rounds keep their wait), says 这次没有领取 when something
    claimable was not claimed, 读到的持仓里没有可领取的 when a market was not read, and the rest of the round after 💵 lines.
    Never beside a transaction still out, never under the gas floor."""
    # (a) a redeem that failed (mined and reverted: the hour), the cause gone: the round still waits, the command redeems at once
    bot = await ready_bot()
    fake, key = bot.live.api, "live:redeemed:500:1"
    chain = bot.live.chain = Picky({cond(500): ("sent", "交易失败（已回滚）：0xbad")})
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    assert await bot.live_redeem(NOW) == [] and chain.asked == [cond(500)]
    chain.refuse.clear()
    assert await bot.live_redeem(NOW + MIN) == [] and bot.live_redeem_last["counts"] == {"waiting": 1} and len(chain.asked) == 1, "the round keeps its hour"
    answer = await bot.cmd_live(req("redeem"))  # (before: 没有可领取的已结算持仓：持仓 1 个：失败等重试 1 — nothing sent)
    assert answer == "💵 已领取 window 500 Up 10 份：0xredeem" and bot.store.get(key)["tx"] == "0xredeem" and key not in bot.live_redeem_errors, answer
    assert (await bot.cmd_live(req("redeem"))).startswith("没有可领取的已结算持仓：持仓 1 个：已领仍列着 1") and len(chain.asked) == 2, "once: the mark stands"
    # (b) still failing: one attempt per command, said as such, and its wait afresh for the automatic round
    bot = await ready_bot()
    fake = bot.live.api
    chain = bot.live.chain = Picky({cond(500): ("sent", "交易失败（已回滚）：0xbad")})
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    await bot.live_redeem(NOW)
    bot.live_redeem_failed[key] -= 600  # ten minutes into its hour
    answer = await bot.cmd_live(req("redeem"))
    assert answer == "这次没有领取：持仓 1 个：领取失败 1。/live redeem check 看原因" and len(chain.asked) == 2, answer  # (before: 没有可领取的…)
    assert bot.LIVE_REDEEM_RETRY_SECONDS - (time.monotonic() - bot.live_redeem_failed[key]) > bot.LIVE_REDEEM_RETRY_SECONDS - 5, "its hour afresh"
    assert await bot.live_redeem(NOW + 2 * MIN) == [] and bot.live_redeem_last["counts"] == {"waiting": 1} and len(chain.asked) == 2
    report = await bot.live_redeem_report(NOW + 3 * MIN)
    assert "领取失败、等重试：" in report and "交易失败（已回滚）：0xbad（59 分钟后再试）" in report, report  # the check is no command: not forced
    # (c) some redeemed, some not: the 💵 lines and the rest of the round
    bot = await ready_bot()
    fake = bot.live.api
    chain = bot.live.chain = Picky({cond(502): ("sent", "交易失败（已回滚）：0xb2"), cond(503): ("unsent", "RPC 错误：execution reverted")})
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})
    answer = await bot.cmd_live(req("redeem"))
    assert answer.split("\n") == ["💵 已领取 window 501 Up 10 份：0xredeem",
                                  "另有 2 个这次没领：持仓 3 个：领了 1，领取失败 2。/live redeem check 看原因"], answer  # (before: the 💵 line alone)
    # (d) as before: nothing resolved in the bot's favour; the gas floor (nothing sent, no wait started); a market not read
    bot = await ready_bot()
    fake = bot.live.api
    chain = bot.live.chain = Picky()
    fake.positions_rows, fake.markets["600"] = [held(600)], mk(600)
    assert await bot.cmd_live(req("redeem")) == "没有可领取的已结算持仓：持仓 1 个：未结算 1。/live redeem check 看原因"
    fake.markets["600"] = mk(600, won=1)
    chain.bnb = 10 ** 13
    await bot.live.refresh_balance()
    answer = await bot.cmd_live(req("redeem"))
    assert answer.startswith("这次没有领取：持仓 1 个：可领取 1；签名钱包 BNB 不足") and chain.asked == [] and bot.live_redeem_failed == {}, answer
    chain.bnb = 10 ** 17
    await bot.live.refresh_balance()
    fake.positions_rows = [held(601)]  # (its market cannot be read)
    answer = await bot.cmd_live(req("redeem"))
    assert answer == "读到的持仓里没有可领取的：持仓 1 个：没读到市场 1。/live redeem check 看原因", answer  # (before: 没有可领取的已结算持仓)
    # (e) never beside a transaction still out: the sent note comes first, forced or not
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["910"] = [held(910)], mk(910, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_getTransactionReceipt=None) as node:
        assert await bot.live_redeem(NOW) == []  # sent, no receipt in time: failed, its note kept
        answer = await bot.cmd_live(req("redeem"))
    assert node.methods().count("eth_sendRawTransaction") == 1 and "已发出待确认 1" in answer, (answer, node.methods())
    print("RDM_MANUAL_BACKOFF_OK")


asyncio.run(manual_backoff())


# --- RDM-CHECK-VERDICT ----------------------------------------------------------------------------------------------------------
def verdict_of(report):
    """The check's conclusion: its 结论 line, and the 另外 lines after it (without the word)."""
    lines = report.split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith("结论："))
    return lines[at], [line.removeprefix("另外：") for line in lines[at + 1:] if line.startswith("另外：")]


async def check_verdict():
    """RDM-CHECK-VERDICT: /live redeem check's conclusion was ONE reason by a fixed order — one row Predict still lists after its
    redeem, or one five-minute retry, took it from 缺字段 (money the bot can never claim), from the claimable and from the markets
    not read; its 自动 promises (到时自动再试, 结算后自动领取, the ⚠️ push's 自动再试) were made with the switch off; and /live
    positions headed an account of 48 with 持仓 30 个. Every kind found now has its clause (结论, then 另外 lines), each in the
    switch's words; a single kind reads as before."""
    # (a) the owner's mix: a row still listed after its redeem, a winner without conditionId, three claimable, a market not read
    bot = await ready_bot()
    fake = bot.live.api
    fake.markets.update({"101": mk(101, won=1), "102": {**mk(102, won=1), "conditionId": ""}, **{str(mid): mk(mid, won=1) for mid in (103, 104, 105)}})
    fake.positions_rows = [held(mid) for mid in (101, 102, 103, 104, 105, 106)]  # (106: its market cannot be read)
    bot.store.put("live:redeemed:101:1", {"at": NOW - MIN, "tx": "0x" + "7a" * 32, "amount": str(10 * WEI), "title": "window 101"})
    report = await bot.live_redeem_report(NOW)
    head, more = verdict_of(report)
    assert "持仓 6 个：可领取 3，缺字段 1，已领仍列着 1，没读到市场 1" in report, report
    assert head.startswith("结论：") and "缺字段" in head, report  # (before: 结论：有持仓已经发过领取交易并上链… — and nothing else)
    assert more[0] == "有 3 个可领取（约 $30.00），下一轮自动领取会领；急用就发 /live redeem", more
    assert more[1] == "有市场这次没读到（限流或一轮读满），下一轮继续看" and more[2].startswith("有持仓已经发过领取交易并上链，Predict 还列着"), more
    # (b) a failure waiting for its retry beside a 缺字段 winner and a claimable one: the failure first, the others still said
    bot = await ready_bot()
    fake = bot.live.api
    bot.live.chain = Picky({cond(201): ("sent", "交易失败（已回滚）：0xbad")})
    fake.markets.update({"201": mk(201, won=1), "202": {**mk(202, won=1), "conditionId": ""}, "203": mk(203, won=1)})
    fake.positions_rows = [held(201), held(202)]
    await bot.live_redeem(NOW)
    fake.positions_rows.append(held(203))
    head, more = verdict_of(await bot.live_redeem_report(NOW + MIN))
    assert head == "结论：链上领取失败：交易失败（已回滚）：0xbad；到时自动再试，一直失败就把这条发我", head  # word for word as before
    assert len(more) == 2 and "缺字段" in more[0] and more[1].startswith("有 1 个可领取（约 $10.00）"), more  # (before: unsaid)
    # (c) the switch off: no 自动 promise — the open positions, the ⚠️ push after a manual /live redeem, the failure in the check
    bot = await ready_bot(LIVE_AUTO_REDEEM="off")
    fake = bot.live.api
    fake.positions_rows, fake.markets["301"] = [held(301)], mk(301)
    head, _ = verdict_of(await bot.live_redeem_report(NOW))
    assert head == "结论：现在没有可领取的：赢的都领完了，剩下的还没结算，结算后发 /live redeem 手动领（自动领取关着）", head  # (before: 结算后自动领取)
    sent = notices(bot)
    bot.live.chain = Picky({cond(302): ("sent", "交易失败（已回滚）：0xbad")})
    fake.positions_rows, fake.markets["302"] = [held(302)], mk(302, won=1)
    assert (await bot.cmd_live(req("redeem"))).startswith("这次没有领取：持仓 1 个：领取失败 1")
    assert [k for k, _ in sent] == ["redeem:fail"] and "自动再试" not in sent[0][1] and "自动领取关着，不会自己再试：发 /live redeem 再领" in sent[0][1], sent
    report = await bot.live_redeem_report(NOW + MIN)
    head, _ = verdict_of(report)
    assert head == "结论：链上领取失败：交易失败（已回滚）：0xbad；自动领取关着，不会自己再试：发 /live redeem 再试一次，一直失败就把这条发我", report
    assert "自动再试" not in report and "window 302 / Up 10 份：交易失败（已回滚）：0xbad（自动领取关着：发 /live redeem 再试）" in report, report
    # (d) single kinds as before: claimable alone, a market not read alone
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["401"] = [held(401)], mk(401, won=1)
    assert verdict_of(await bot.live_redeem_report(NOW)) == ("结论：有 1 个可领取（约 $10.00），下一轮自动领取会领；急用就发 /live redeem", [])
    fake.positions_rows = [held(402)]
    assert verdict_of(await bot.live_redeem_report(NOW)) == ("结论：有市场这次没读到（限流或一轮读满），下一轮继续看", [])
    # (e) /live positions names the whole count, not the thirty it lists
    fake.positions_rows = [held(800 + i) for i in range(48)]
    text = await bot.cmd_live(req("positions"))
    assert text.startswith("Predict 上的持仓共 48 个，只列出并核对前 30 个：") and text.count("\n") == 30, text.split("\n")[0]  # (before: 持仓 30 个)
    fake.positions_rows = [held(800 + i) for i in range(3)]
    assert (await bot.cmd_live(req("positions"))).startswith("Predict 上的持仓 3 个：")
    print("RDM_CHECK_VERDICT_OK")


asyncio.run(check_verdict())


# --- RDM-NOTIFY-GATES -----------------------------------------------------------------------------------------------------------
SUB7 = {"7:0": {"chat": 7, "thread": 0, "active": True}}


async def told_bot(subs, chain=None, low=False, **env):
    """A ready bot with Telegram (a Chat) and the subscriptions ``subs``, one winner on market 500 — and the signer's BNB under
    the floor when ``low``."""
    bot = await ready_bot(**{"ADMIN_USER_ID": str(ADMIN), **env})
    if chain is not None:
        bot.live.chain = chain
    fake = bot.live.api
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    bot.live.chain.bnb = 10 ** 13 if low else 10 ** 17
    await bot.live.refresh_balance()
    bot.telegram = Chat()
    bot.store.put("subscriptions", subs)
    return bot


async def told_round(bot, at, start="⛽"):
    """One redeem round and its deliveries: the chats a notice starting with ``start`` reached, in order."""
    await bot.live_redeem(at)
    await bot.drain_deliveries()
    return [chat for chat, _, text in bot.telegram.sent if text.startswith(start)]


async def notify_gates():
    """RDM-NOTIFY-GATES: the ⛽ no-gas and ⚠️ failed-redeem notices — the only pushes saying the redeem needs the owner — vanished
    with LIVE_NOTIFY=off (the orders' notices), after /pause, without /subscribe, or on one refused sendMessage, and their hour
    was used up anyway. They now pass LIVE_NOTIFY, fall back to the administrator's private chat, try each send up to three
    times, and start their clock only once a chat was given them (giving it back when none took them). The orders' notices and
    every other keyed notice as before; at most one ⛽ an hour while delivery works."""
    # (1) LIVE_NOTIFY=off, a chat subscribed: the ⛽ still reaches it — hourly; the orders' notices stay off
    bot = await told_bot(SUB7, LIVE_NOTIFY="off", low=True)
    assert await told_round(bot, NOW) == [7]  # (before: nothing, and the hour used up)
    assert await told_round(bot, NOW + 10 * MIN) == [7], "hourly"
    bot.live_noted["redeem:gas"] -= 3601
    assert await told_round(bot, NOW + 61 * MIN) == [7, 7]
    assert sum("⛽" in text for text in bot.live_errors) == 1, "the line in /live: on its own hourly clock, as before"
    assert bot.live_notify("📤 an order") is False and bot.live_notify("🔐 signed in", key="signin") is False
    await bot.drain_deliveries()
    assert len(bot.telegram.sent) == 2, bot.telegram.sent
    # (2) no chat subscribed — never, or /pause'd: the administrator's private chat
    for subs in ({}, {f"{ADMIN}:0": {"chat": ADMIN, "thread": 0, "active": False}}):
        bot = await told_bot(subs, low=True)
        assert await told_round(bot, NOW) == [ADMIN], subs
    # (3) one sendMessage refused: sent again at once, the notice arrives in that round, once
    bot = await told_bot(SUB7, low=True)
    bot.telegram = Chat(refuse=["⛽"])
    assert await told_round(bot, NOW) == [7] and len(bot.telegram.tried) == 2, bot.telegram.tried
    # (4) no chat took it (three sends refused): the clock given back — the next round says it, not an hour on
    bot = await told_bot(SUB7, low=True)
    bot.telegram = Chat(down=True)
    assert await told_round(bot, NOW) == [] and len(bot.telegram.tried) == 3 and "redeem:gas" not in bot.live_noted
    bot.telegram.down = False
    assert await told_round(bot, NOW + 10 * MIN) == [7]  # (before: an hour on)
    # (5) no administrator and no chat: nothing sent and no clock — the first round after a /subscribe says it
    bot = await told_bot({}, ADMIN_USER_ID="0", low=True)
    assert await told_round(bot, NOW) == [] and "redeem:gas" not in bot.live_noted
    bot.store.put("subscriptions", SUB7)
    assert await told_round(bot, NOW + 10 * MIN) == [7]
    # (6) the ⚠️ failed redeem: LIVE_NOTIFY=off, no chat — the administrator; a round no chat took is told by the next failing one
    bot = await told_bot({}, chain=Picky({cond(500): ("unsent", "RPC 错误：execution reverted")}), LIVE_NOTIFY="off")
    bot.telegram = Chat(down=True)
    assert await told_round(bot, NOW, "⚠️") == [] and len(bot.telegram.tried) == 3
    bot.telegram.down = False
    bot.live_redeem_failed.clear()  # (its five minutes over)
    assert await told_round(bot, NOW + 6 * MIN, "⚠️ 自动领取：1 个已结算的持仓没领成") == [ADMIN]  # (before: nothing — and an hour on)
    bot.live_redeem_failed.clear()
    assert await told_round(bot, NOW + 12 * MIN, "⚠️") == [ADMIN], "hourly: still the one notice"
    # the control page's hint of the switch says what 关 still sends
    hint = next(h for k, _, h in m.CONTROL_KEYS if k == "LIVE_NOTIFY")
    assert "关了、发过 /pause 或没有订阅，这些大事也照样私聊管理员：" in hint and "⛽ 签名钱包没 gas、⚠️ 领取没领成、缺字段领不了、" in hint, hint  # (1.155.50: the stops too)
    print("RDM_NOTIFY_GATES_OK")


asyncio.run(notify_gates())


# --- RDM-NOTE-THROTTLE ----------------------------------------------------------------------------------------------------------
async def note_throttle():
    """RDM-NOTE-THROTTLE: one hourly clock for every failed redeem, and the ⚠️ named the first alone: a harmless never-sent
    failure took the hour, and a redeem SENT and failed minutes later (its gas spent) was never pushed; two failures in a round
    were told with the first's retry time. And the check's 最近的领取问题 came from live_errors — ten lines shared with every order
    failure — so ten unfilled orders pushed it out, and an old failure stayed listed after its position was redeemed. A sent
    failure is now told at the next notice (one every ten minutes at most), the never-sent ones keep their hour, each item its
    own retry; the redeem keeps its own problem lines, gone once their cause is."""
    chain = Picky({cond(501): ("unsent", "RPC 错误：execution reverted")})
    bot = await told_bot({}, chain=chain)  # (the administrator's chat: no subscription)
    fake = bot.live.api
    fake.positions_rows = [held(501)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in range(501, 507)})
    warned = lambda: [text for _, _, text in bot.telegram.sent if text.startswith("⚠️ 自动领取")]

    async def round_at(minutes):
        bot.live_noted["redeem:fail"] = bot.live_noted.get("redeem:fail", -1e9) - 601  # (ten minutes pass for the notice's own clock)
        await told_round(bot, NOW + minutes * MIN)
        return warned()
    # (1) a redeem that never left: told, its retry (its first such try: the next round after a minute)
    assert await round_at(0) == ["⚠️ 自动领取：1 个已结算的持仓没领成（window 501：RPC 错误：execution reverted），1～11 分钟后的下一轮自动再试。/live redeem check 查看原因"]
    # (2) ten minutes on: 501 goes out; 502 is SENT and fails — told, though a never-sent one took the hour
    chain.refuse = {cond(502): ("sent", "交易失败（已回滚）：0xbad")}
    bot.live_redeem_failed.clear()
    fake.positions_rows.append(held(502))
    assert (await round_at(10))[1:] == ["⚠️ 自动领取：1 个已结算的持仓没领成（window 502：交易失败（已回滚）：0xbad），一小时后自动再试。/live redeem check 查看原因"]  # (before: none)
    # (3) more never-sent failures within the hour: their hour holds, nothing more
    chain.refuse[cond(503)] = ("unsent", "RPC 错误：execution reverted")
    fake.positions_rows.append(held(503))
    assert len(await round_at(20)) == 2
    # (4) a never-sent and a sent failure in one round: both named, each with its own retry
    chain.refuse.update({cond(504): ("unsent", "RPC 错误：execution reverted"), cond(505): ("sent", "交易失败（已回滚）：0xe5")})
    fake.positions_rows += [held(504), held(505)]
    last = (await round_at(30))[2:]
    assert last == ["⚠️ 自动领取：2 个已结算的持仓没领成（window 505：交易失败（已回滚）：0xe5，一小时后自动再试；"
                    "window 504：RPC 错误：execution reverted，1～11 分钟后的下一轮自动再试）。/live redeem check 查看原因"], last
    # (5) the check's problem lines: kept through ten order failures; gone once the positions are redeemed
    for k in range(10):
        bot.live_note_error(f"吃涨 {k} 吃单未成交（不在盘口）")
    report = await bot.live_redeem_report(NOW + 31 * MIN)
    assert "最近的领取问题：" in report and "领取 window 505 失败：交易失败（已回滚）：0xe5（一小时后再试）" in report, report  # (before: pushed out)
    chain.refuse.clear()
    bot.live_redeem_failed.clear()
    assert len(await bot.live_redeem(NOW + 40 * MIN)) == 4  # 502…505
    report = await bot.live_redeem_report(NOW + 41 * MIN)
    assert "最近的领取问题" not in report and "领取 window 50" not in report, report  # (before: the old failures, still listed)
    assert bot.live_redeem_untold == {} and bot.live_redeem_notes == {}, (bot.live_redeem_untold, bot.live_redeem_notes)
    print("RDM_NOTE_THROTTLE_OK")


asyncio.run(note_throttle())


# --- RDM-FIELDS-SILENT ----------------------------------------------------------------------------------------------------------
async def fields_silent():
    """RDM-FIELDS-SILENT: a position the bot can never redeem (缺字段: no indexSet on the row, no conditionId on a resolved
    winner's market) was never pushed and never written to /live's 最近错误 — looked at every round for good, in silence, and the
    check concluded 有已结算的持仓缺字段 even for a row whose market was never read. Each such position is now told once (to the
    administrator when no chat is subscribed, whatever LIVE_NOTIFY says), a newcomer at the next hourly gate; /live gets the line;
    the check stays silent; nothing is marked, sent or backed off."""
    def setup(bot):
        fake = bot.live.api
        fake.markets.update({"701": {**mk(701, won=1), "conditionId": ""}, "702": mk(702)})
        fake.positions_rows = [held(701), {**held(702), "outcome": {"name": "Up"}}]  # (702: no indexSet on the row)
        return fake
    # the dry run says it, and tells nobody
    bot = await told_bot({}, LIVE_NOTIFY="off")
    setup(bot)
    errors = list(bot.live_errors)
    head, _ = verdict_of(await bot.live_redeem_report(NOW))
    await bot.drain_deliveries()
    assert head == "结论：有持仓缺字段，机器人领不了（见上，有的还分不出是否结算、输赢）：到 Predict 网站看一下，结算赢了的手动领取，并把这条发我", head
    assert bot.telegram.sent == [] and bot.live_errors == errors, "the check announces nothing"
    # a round: told once — on Telegram (the administrator: no chat subscribed, LIVE_NOTIFY off) and in /live
    fake = setup(bot)
    said = lambda: [text for _, _, text in bot.telegram.sent if "缺字段" in text]
    assert await bot.live_redeem(NOW) == [] and bot.live_redeem_last["counts"] == {"fields": 2}, bot.live_redeem_last
    await bot.drain_deliveries()
    assert said() == ["⚠️ 自动领取：2 个持仓缺字段，机器人领不了（window 701：市场没写 conditionId，领取交易填不出来）："
                      "到 Predict 网站看一下，结算赢了的手动领取；/live redeem check 查看，并把它的回答发我"], bot.telegram.sent  # (before: nothing)
    assert bot.telegram.sent[0][0] == ADMIN and "缺字段" in bot.live_errors[-1], bot.live_errors[-1:]
    assert bot.live.chain.redeemed == [] and not bot.store.items("live:redeemed:") and bot.live_redeem_failed == {}, "no mark, no transaction, no back-off"
    # the same positions again: nothing more
    n = len(bot.live_errors)
    await bot.live_redeem(NOW + 10 * MIN)
    await bot.drain_deliveries()
    assert len(said()) == 1 and len(bot.live_errors) == n
    # a newcomer: told at the next hourly gate, not before
    fake.markets["703"] = {**mk(703, won=1), "conditionId": ""}
    fake.positions_rows.append(held(703))
    await bot.live_redeem(NOW + 20 * MIN)
    await bot.drain_deliveries()
    assert len(said()) == 1, "within the hour"
    bot.live_noted["redeem:fields"] -= 3601
    bot.live_redeem_fields_noted -= 3601
    await bot.live_redeem(NOW + 61 * MIN)
    await bot.drain_deliveries()
    assert len(said()) == 2 and said()[1].startswith("⚠️ 自动领取：3 个持仓缺字段，机器人领不了（window 703：") and "缺字段" in bot.live_errors[-1], said()
    assert (await bot.cmd_live(req("redeem"))).startswith("这次没有领取：持仓 3 个：缺字段 3")
    print("RDM_FIELDS_SILENT_OK")


asyncio.run(fields_silent())


# --- RDM-PAGE-REDEEM ------------------------------------------------------------------------------------------------------------
PAGE_KEY, PAGE_TOKEN = "page-key-123456", "p" * 20


async def page_post(port, body):
    """POST /p/<token>/control on the bot's own web server (loopback): (HTTP status, the JSON answer or the raw body)."""
    raw = json.dumps({"key": PAGE_KEY, **body}, ensure_ascii=False).encode("utf-8")
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"POST /p/{PAGE_TOKEN}/control HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw)
    await writer.drain()
    data = await reader.read()
    writer.close()
    head, _, out = data.partition(b"\r\n\r\n")
    try:
        return int(head.split(b" ")[1]), json.loads(out)
    except ValueError:
        return int(head.split(b" ")[1]), {"raw": out.decode(errors="replace")}


async def page_redeem():
    """RDM-PAGE-REDEEM: the control page's 领取已结算 gave a GREEN toast when nothing was sent for lack of gas (the answer 这次没有
    领取… is no failure word the page knew), and when the positions could not be read (Predict 5xx, the key's 429 cooldown) the
    action raised into the web server's catch-all: HTTP 500 and a toast saying only 「HTTP 500」, the reason in the log alone.
    Now 这次没有领取 is not ok (400: the red toast) and a raising action answers 操作失败：<the reason>; nothing held is still ok."""
    bot = await ready_bot(WEB_CONTROL_KEY=PAGE_KEY)
    fake, chain = bot.live.api, bot.live.chain
    web = m.WebServer(bot, 0, PAGE_TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        # nothing held: ok, as before
        assert await page_post(port, {"action": "redeem"}) == (200, {"ok": True, "message": "没有可领取的已结算持仓：持仓 0 个。/live redeem check 看原因"})
        # a winner, the signer's BNB under the floor: nothing sent — not ok (before: 200, ok, the green toast)
        fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
        chain.bnb = 10 ** 13
        await bot.live.refresh_balance()
        st, j = await page_post(port, {"action": "redeem"})
        assert st == 400 and j["ok"] is False and j["message"].startswith("这次没有领取：持仓 1 个：可领取 1；签名钱包 BNB 不足") and chain.redeemed == [], (st, j)
        # the positions list failing / the key cooling: the reason, not 「HTTP 500」 (before: 500, body "error")
        for trouble in (m.RemoteError("HTTP 500: Internal Server Error"), m.RemoteError("Predict 接口限流冷却中（20 秒后重试）", 20)):
            async def refused(trouble=trouble):
                raise trouble
            fake.positions = refused
            for action in ("redeem", "positions"):
                st, j = await page_post(port, {"action": action})
                assert st == 400 and j == {"ok": False, "message": f"操作失败：{trouble}"}, (action, st, j)
        # redeemed: ok, as before
        del fake.positions
        chain.bnb = 10 ** 17
        await bot.live.refresh_balance()
        st, j = await page_post(port, {"action": "redeem"})
        assert st == 200 and j["ok"] and j["message"].startswith("💵 已领取 window 500 Up 10 份") and len(chain.redeemed) == 1, (st, j)
    finally:
        await web.stop()
    print("RDM_PAGE_REDEEM_OK")


asyncio.run(page_redeem())


# --- RDM-STATUS-LINE ------------------------------------------------------------------------------------------------------------
async def status_line():
    """RDM-STATUS-LINE: every non-dry pass writes the round /live shows as 上一轮 — the owner's /live redeem (and the page's
    领取已结算) too — and the line said 上一轮 0 分钟前 of it as of an automatic round: with the automatic rounds stopped, each
    manual command made them look alive. A manual round is now said as such, beside the last automatic round's time. (The
    running round's start and the LIVE=off wording came with RDM-ROUND-LOCK-STALL and RDM-OFF-NO-SIGNIN.)"""
    line = lambda bot: next(l for l in bot.live_text(bot.market.now_ms()).split("\n") if l.startswith("自动领取"))
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500, won=1)
    # a manual round before any automatic one
    bot.market.now = NOW
    await bot.live_action("redeem", [], NOW)
    assert line(bot) == "自动领取：开｜上一轮（手动）0 分钟前：持仓 1 个：领了 1｜自动的本次启动后还没跑过｜/live redeem check 查原因", line(bot)
    # an automatic round: the usual words
    await auto_round(bot)
    assert line(bot) == "自动领取：开｜上一轮 0 分钟前：持仓 1 个：已领仍列着 1｜/live redeem check 查原因", line(bot)
    # three minutes on, the owner's /live redeem: said as his, the automatic round's time beside it (before: 上一轮 0 分钟前, no word)
    bot.market.now = NOW + 3 * MIN
    await bot.live_action("redeem", [], NOW + 3 * MIN)
    assert line(bot) == "自动领取：开｜上一轮（手动）0 分钟前：持仓 1 个：已领仍列着 1｜自动的上一轮 3 分钟前｜/live redeem check 查原因", line(bot)
    await bot.live_action("redeem", ["check"], NOW + 3 * MIN)  # the check (a dry run) writes nothing
    assert "上一轮（手动）0 分钟前" in line(bot)
    bot.market.now = NOW + 4 * MIN
    await auto_round(bot)  # the next automatic round: as before
    assert line(bot) == "自动领取：开｜上一轮 0 分钟前：持仓 1 个：已领仍列着 1｜/live redeem check 查原因", line(bot)
    print("RDM_STATUS_LINE_OK")


asyncio.run(status_line())


# --- RDM-ANSWER-LOST ------------------------------------------------------------------------------------------------------------
class Poll(Chat):
    """Telegram with getUpdates: ``updates`` once, then none — and the bot stopping (the end of commands_loop)."""
    def __init__(self, bot, updates):
        super().__init__()
        self.bot, self.updates = bot, list(updates)

    async def call(self, method, payload=None, timeout=None):
        if method == "getUpdates":
            updates, self.updates = self.updates, []
            if not updates:
                self.bot.stopping.set()
            return updates
        return {}


async def answer_lost():
    """RDM-ANSWER-LOST: the answer a background /live command promised (「…结果随后发来」) went out once — Telegram refusing that
    one message (a 429, a network blip) left the owner with the placeholder alone; and an inline /live command cut at the
    command time limit got no reply at all, the cut in the log only. The answer is now sent once more (one retry, no loop), and
    a cut command is answered ⌛ … 已中止（可能只做了一部分）; another sender's message gets nothing. (A redeploy in the middle of
    a command still loses its answer: report-only.)"""
    bot = await ready_bot(ADMIN_USER_ID=str(ADMIN))
    fake = bot.live.api
    fake.positions_rows, fake.markets["500"] = [held(500)], mk(500)
    # (a) the result refused once: sent again, it arrives (before: the placeholder alone)
    bot.telegram = Chat(refuse=["🔎 自动领取自检"])
    texts = await in_background(bot, "/live redeem check")
    assert len(texts) == 2 and texts[0] == "领取自检中，结果随后发来" and texts[1].startswith("🔎 自动领取自检"), texts
    assert sum(t.startswith("🔎") for _, _, t in bot.telegram.tried) == 2
    # (b) refused twice: no third try
    bot.telegram = Chat(refuse=["🔎 自动领取自检", "🔎 自动领取自检"])
    assert await in_background(bot, "/live redeem check") == ["领取自检中，结果随后发来"]
    assert sum(t.startswith("🔎") for _, _, t in bot.telegram.tried) == 2
    # (c) an inline /live command past the time limit (here 0.2 s): answered ⌛, the next update read (before: nothing at all)
    async def slow():
        await asyncio.sleep(2)
        return []
    fake.positions = slow
    bot.COMMAND_TIMEOUT_S, bot.telegram_ok = 0.2, True
    bot.telegram = Poll(bot, [{"update_id": 10, "message": dm("/live positions")}])
    await asyncio.wait_for(bot.commands_loop(), 10)
    assert [(chat, text) for chat, _, text in bot.telegram.sent] == [
        (ADMIN, "⌛ /live positions 处理超过 0.2 秒，已中止（可能只做了一部分）。请稍后重发；真实交易的状态先用 /live 看。")], bot.telegram.sent
    assert bot.store.get("telegram_offset") == 11
    # another sender, a button tap, not a command: nothing
    bot.telegram = Chat()
    for update in ({"update_id": 12, "message": {**dm("/live positions"), "from": {"id": 99, "is_bot": False}}},
                   {"update_id": 13, "callback_query": {"id": "q"}}, {"update_id": 14, "message": dm("hello")}):
        await bot.command_cut(update)
    assert bot.telegram.sent == []
    print("RDM_ANSWER_LOST_OK")


asyncio.run(answer_lost())


# --- GAS-MIN-VALUE --------------------------------------------------------------------------------------------------------------
def split_mk(mid):
    """A two-outcome market resolved 50/50 (both outcomes WON): a share of either side pays half."""
    raw = mk(mid, status="RESOLVED")
    raw["outcomes"] = [{**o, "status": "WON"} for o in raw["outcomes"]]
    return raw


def reads_of(fake) -> list:
    """The market ids ``fake`` (a FakeApi) is asked for from now on, in order."""
    asked, plain = [], fake.market

    async def market(mid):
        asked.append(str(mid))
        return await plain(mid)
    fake.market = market
    return asked


async def gas_min_value():
    """GAS-MIN-VALUE (the owner: how much gas a day, how to spend less): LIVE_REDEEM_MIN_USD — 0 by default (off: every winner
    redeemed as before), on the control page like the other LIVE_* settings. Above 0, a resolved winner worth less (shares × the
    payout per share) is not redeemed by the automatic round nor by /live redeem, never marked and never claimable (no ⛽ for it):
    /live redeem check lists it as 小额暂不领 with its count and total. Later rounds judge it without reading its market again;
    once the setting is cleared (or the position grows past it) the next round redeems it — once."""
    # (a) the setting: off by default, 0～1000, offered and saved on the control page
    base = T["base"]
    assert m.Config.from_env(base).live_redeem_min_usd == 0 and m.Config.from_env({**base, "LIVE_REDEEM_MIN_USD": "1.5"}).live_redeem_min_usd == 1.5
    for bad in ("-1", "1001", "abc"):
        try:
            m.Config.from_env({**base, "LIVE_REDEEM_MIN_USD": bad})
            assert False, bad
        except ValueError as error:
            assert "LIVE_REDEEM_MIN_USD" in str(error), error
    assert "LIVE_REDEEM_MIN_USD" in m.CONTROL_KEY_SET and m.CONTROL_FORMS["LIVE_REDEEM_MIN_USD"]["kind"] == "number"
    bot = await ready_bot()
    assert bot.control_value("LIVE_REDEEM_MIN_USD") == "0"
    result = bot.control_set({"LIVE_REDEEM_MIN_USD": "5"})
    assert result["ok"] and bot.config.live_redeem_min_usd == 5 and bot.store.get("control:env") == {"LIVE_REDEEM_MIN_USD": "5"}, result
    # (b) a $5 floor: the $3 winner and the 50/50 one (8 shares, $4) are left — no transaction, no mark; the $10 winner redeemed
    fake = bot.live.api
    fake.positions_rows = [held(701, shares=3), held(702, shares=10), held(703, index_set=2, shares=8)]
    fake.markets.update({"701": mk(701, won=1), "702": mk(702, won=1), "703": split_mk(703)})
    sent = notices(bot)
    done = await bot.live_redeem(NOW)
    assert len(done) == 1 and "window 702" in done[0] and [cid for cid, *_ in bot.live.chain.redeemed] == [cond(702)], done  # (before: all three)
    assert bot.live_redeem_last["counts"] == {"redeemed": 1, "small": 2}, bot.live_redeem_last
    assert bot.store.get("live:redeemed:701:1") is None and bot.store.get("live:redeemed:703:2") is None, "never marked"
    assert bot.live_redeem_small == {"live:redeemed:701:1": 1.0, "live:redeemed:703:2": 0.5}, bot.live_redeem_small
    assert bot.live_redeem_summary(bot.live_redeem_last) == "持仓 3 个：领了 1，小额暂不领 2"
    # (c) the rounds after judge them with no market read; /live redeem leaves them as well
    fake.positions_rows = [held(701, shares=3), held(703, index_set=2, shares=8)]  # (702 redeemed: no longer listed)
    asked = reads_of(fake)
    assert await bot.live_redeem(NOW + 10 * MIN) == [] and asked == [], asked
    answer = await bot.live_action("redeem", [], NOW + 11 * MIN)
    assert answer == "没有可领取的已结算持仓：持仓 2 个：小额暂不领 2。/live redeem check 看原因" and asked == [], (answer, asked)
    assert len(bot.live.chain.redeemed) == 1 and bot.live_redeem_last["counts"] == {"small": 2}
    # (d) the check: their own kind with the count and the total — never 可领取, never a plain 赢的都领完了
    report = await bot.live_redeem_report(NOW + 12 * MIN)
    assert "持仓 2 个：小额暂不领 2" in report and "小额暂不领（低于 $5，LIVE_REDEEM_MIN_USD；2 个共约 $7.00）：" in report, report
    assert "  · window 701 / Up 3 份，约 $3.00" in report and "  · window 703 / Down 8 份，约 $4.00" in report, report
    assert "可领取：" not in report and "下一轮自动领取会领" not in report and asked == [], report
    assert verdict_of(report) == ("结论：现在没有可领取的：赢的除小额暂不领的（见下）以外都领完了",
                                  ["有 2 个赢了的持仓价值低于 $5（共约 $7.00），按 LIVE_REDEEM_MIN_USD 暂不领取、不花 gas；"
                                   "没有记成已领或输掉：这项调低或清零后下一轮自动领取就领"]), report
    # (e) no BNB: no ⛽ for small winners alone; with a claimable one beside them, the ⛽ counts that one alone
    bot.live.chain.bnb = 10 ** 13
    await bot.live.refresh_balance()
    assert await bot.live_redeem(NOW + 20 * MIN) == [] and not [k for k, _ in sent if k == "redeem:gas"], sent
    fake.positions_rows.append(held(704, shares=20))
    fake.markets["704"] = mk(704, won=1)
    assert await bot.live_redeem(NOW + 30 * MIN) == []
    gas = [text for k, text in sent if k == "redeem:gas"]
    assert len(gas) == 1 and "，1 个已结算的持仓（约 $20.00）等着领取" in gas[0], gas
    report = await bot.live_redeem_report(NOW + 31 * MIN)
    assert verdict_of(report)[0].startswith("结论：签名钱包的 BNB 不够付 gas") and "可领取：\n  · window 704 / Up 20 份，约 $20.00\n" in report, report
    # (f) a position grown past the floor is read again and redeemed (704, left for want of BNB, is known: 1.155.51); the setting cleared,
    # the last one is — each once
    bot.live.chain.bnb = 10 ** 17
    await bot.live.refresh_balance()
    fake.positions_rows = [held(701, shares=6), held(703, index_set=2, shares=8), held(704, shares=20)]
    asked.clear()
    assert len(await bot.live_redeem(NOW + 40 * MIN)) == 2 and asked == ["701"], asked  # (703: 8 × ½ = $4, still small)
    assert sorted(cid for cid, *_ in bot.live.chain.redeemed) == sorted([cond(702), cond(701), cond(704)])
    assert bot.live_redeem_last["counts"] == {"redeemed": 2, "small": 1} and bot.live_redeem_small == {"live:redeemed:703:2": 0.5}
    assert bot.control_set({"LIVE_REDEEM_MIN_USD": None})["ok"] and bot.config.live_redeem_min_usd == 0 and bot.store.get("control:env") == {}
    fake.positions_rows = [held(703, index_set=2, shares=8)]
    asked.clear()
    done = await bot.live_redeem(NOW + 50 * MIN)
    assert len(done) == 1 and "已领取 window 703 Down 8 份" in done[0] and asked == ["703"] and bot.live_redeem_small == {}, (done, asked)
    assert bot.live.chain.redeemed[-1][:2] == (cond(703), 2) and bot.store.get("live:redeemed:703:2")["tx"] == "0xredeem"
    assert await bot.live_redeem(NOW + 60 * MIN) == [] and len(bot.live.chain.redeemed) == 4, "never twice"
    # (g) 0 (the default): the same positions redeemed as before, no 小额 words anywhere
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows = [held(711, shares=3), held(713, index_set=2, shares=8)]
    fake.markets.update({"711": mk(711, won=1), "713": split_mk(713)})
    assert len(await bot.live_redeem(NOW)) == 2 and bot.live_redeem_last["counts"] == {"redeemed": 2} and bot.live_redeem_small == {}
    assert "小额" not in await bot.live_redeem_report(NOW + MIN)
    print("GAS_MIN_VALUE_OK")


asyncio.run(gas_min_value())


# --- GAS-STATS ------------------------------------------------------------------------------------------------------------------
GWEI = 10 ** 9


def receipt_of(gas_used, price=None, status="0x1"):
    """A mined receipt stating its gasUsed and (unless None) its effectiveGasPrice."""
    return {"blockNumber": "0x10", "status": status, "logs": [], "gasUsed": hex(gas_used), **({"effectiveGasPrice": hex(price)} if price is not None else {})}


async def gas_stats():
    """GAS-STATS (the owner: how much gas a day, how long the signer's BNB lasts): nothing kept what a redeem cost. Each redeem
    transaction's fee — its receipt's gasUsed × effectiveGasPrice (× the price it was signed with where the receipt states none),
    read off the receipt the redeem fetches anyway, not one request more — goes on the position's mark (fee_wei) and into a
    rolling 24-hour record, a reverted one's too (its gas spent all the same). /live redeem check says 近 24 小时领取 N 笔，gas
    共 X BNB（每笔平均 Y BNB）；签名钱包 BNB 余额约够 Z 笔 and the ⛽ notice names the average. Nothing on record: no line, the
    texts as before."""
    # (a) the fee off a receipt: never a guess
    fee = L.Chain.receipt_fee
    assert fee(receipt_of(200_000, GWEI)) == 200_000 * GWEI and fee(receipt_of(150_000), 2 * GWEI) == 300_000 * GWEI
    assert fee(receipt_of(150_000)) is None and fee(MINED, GWEI) is None and fee(None, GWEI) is None
    assert fee({"gasUsed": "21000", "effectiveGasPrice": "0x1"}) is None and fee({"gasUsed": "0x5208", "effectiveGasPrice": True}) is None
    # (b) two redeems through the REAL Chain: each fee on its mark and in the record — the same requests as ever
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows = [held(821), held(822)]
    fake.markets.update({"821": mk(821, won=1), "822": mk(822, won=1)})
    bot.live.chain = QuickChain(bot.live.wallet)
    bot.live.balance = (1000 * WEI, 10 ** 17, time.time())
    with node_for(eth_getTransactionReceipt=receipt_of(200_000, GWEI)) as node:
        assert len(await bot.live_redeem(NOW)) == 2
    assert node.methods() == ["eth_getTransactionCount", "eth_gasPrice", "eth_estimateGas", "eth_sendRawTransaction", "eth_getTransactionReceipt"] * 2, node.methods()
    assert bot.store.get("live:redeemed:821:1")["fee_wei"] == bot.store.get("live:redeemed:822:1")["fee_wei"] == str(200_000 * GWEI)  # (before: no fee)
    assert bot.live_redeem_fees(NOW) == [[NOW, 200_000 * GWEI, 0]] * 2, bot.live_redeem_fees(NOW)
    # (c) a receipt stating no effectiveGasPrice: the price the transaction was signed with (eth_gasPrice's answer)
    fake.positions_rows, fake.markets["823"] = [held(823)], mk(823, won=1)
    with node_for(eth_gasPrice=hex(2 * GWEI), eth_getTransactionReceipt=receipt_of(150_000)):
        assert len(await bot.live_redeem(NOW + 10 * MIN)) == 1
    assert bot.store.get("live:redeemed:823:1")["fee_wei"] == str(300_000 * GWEI)
    # (d) a receipt that came after the wait (the sent note, RDM-RECEIPT-POLL): booked by the next round with its fee — the note
    #     keeping the price it was signed with, for a receipt that states none
    fake.positions_rows, fake.markets["824"] = [held(824)], mk(824, won=1)
    with node_for(eth_getTransactionReceipt=None):
        assert await bot.live_redeem(NOW + 20 * MIN) == []
    assert bot.store.get("live:redeem-sent:824:1")["gas_price"] == GWEI
    with node_for(eth_getTransactionReceipt=receipt_of(100_000)) as node:
        assert len(await bot.live_redeem(NOW + 30 * MIN)) == 1 and "eth_sendRawTransaction" not in node.methods()
    assert bot.store.get("live:redeemed:824:1")["fee_wei"] == str(100_000 * GWEI)
    # (e) reverted — seen by the wait, and by a note's receipt: no mark, the gas counted all the same (as reverted)
    fake.positions_rows, fake.markets["825"] = [held(825)], mk(825, won=1)
    with node_for(eth_getTransactionReceipt=receipt_of(50_000, GWEI, status="0x0")):
        assert await bot.live_redeem(NOW + 40 * MIN) == []
    assert bot.store.get("live:redeemed:825:1") is None and bot.live_redeem_last["counts"] == {"failed": 1}
    fake.positions_rows, fake.markets["826"] = [held(826)], mk(826, won=1)
    with node_for(eth_getTransactionReceipt=None):
        await bot.live_redeem(NOW + 50 * MIN)
    with node_for(eth_getTransactionReceipt=receipt_of(60_000, GWEI, status="0x0")):
        assert await bot.live_redeem(NOW + 60 * MIN) == []
    assert bot.store.get("live:redeem-sent:826:1") is None and bot.store.get("live:redeemed:826:1") is None
    assert [f[1:] for f in bot.live_redeem_fees(NOW + 60 * MIN)] == [[200_000 * GWEI, 0]] * 2 + [
        [300_000 * GWEI, 0], [100_000 * GWEI, 0], [50_000 * GWEI, 1], [60_000 * GWEI, 1]], bot.live_redeem_fees(NOW + 60 * MIN)
    # (f) the texts: the check's line under the signer's BNB (0.1 BNB: 656 more at the average before it is down to the 0.0005 under
    #     which no redeem goes out — GAS-STATS follow-up: it said 659, the whole balance's); the ⛽ notice with the average
    with node_for():
        report = await bot.live_redeem_report(NOW + 70 * MIN)
    lines = report.split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith("近 24 小时"))
    assert lines[at] == ("近 24 小时领取 6 笔（其中 2 笔回滚，gas 照付），gas 共 0.00091 BNB（每笔平均 0.0001517 BNB）；"
                         "签名钱包 BNB 余额降到 0.0005（低于它机器人不发领取交易）前约够 656 笔"), lines[at]
    assert lines[at - 1].startswith("签名钱包 ") and "BNB 0.10000｜够付 gas" in lines[at - 1], lines[at - 1]
    sent = notices(bot)
    bot.live.balance = (1000 * WEI, 10 ** 13, time.time())
    fake.positions_rows, fake.markets["827"] = [held(827)], mk(827, won=1)
    with node_for(eth_getBalance=hex(10 ** 13)):  # (1.155.51: a low reading is read again before it counts)
        assert await bot.live_redeem(NOW + 80 * MIN) == []
    assert [text for k, text in sent if k == "redeem:gas"] == [
        "⛽ 签名钱包的 BNB 不足 0.0005，1 个已结算的持仓（约 $10.00）等着领取：暂不自动领取（近 24 小时每笔领取平均 gas 0.0001517 BNB）。"
        f"往 {bot.live.wallet.signer} 转一点 BNB（BNB 链）后自动恢复"], sent
    # (g) the last 24 hours only — a day on, the older fees leave the line, and the record at its next write; at most REDEEM_GAS_KEPT
    assert bot.live_redeem_gas_day(NOW + 24 * 60 * MIN + 15 * MIN) == (3, 210_000 * GWEI, 2)
    later = NOW + 2 * 24 * 60 * MIN
    assert bot.live_redeem_gas_day(later) == (0, 0, 0)
    bot.live.balance = (1000 * WEI, 10 ** 17, time.time())
    with node_for(eth_getTransactionReceipt=receipt_of(100_000, GWEI)):
        assert len(await bot.live_redeem(later)) == 1
    assert bot.store.get(L.LiveBot.REDEEM_GAS) == {"fees": [[later, 100_000 * GWEI, 0]]}, bot.store.get(L.LiveBot.REDEEM_GAS)
    bot.REDEEM_GAS_KEPT = 3
    for i in range(4):
        bot.store.put(*bot.live_redeem_fee_pair(i + 1, later + i))
    assert [f[1] for f in bot.live_redeem_fees(later + 5)] == [2, 3, 4]
    bot.store.put(L.LiveBot.REDEEM_GAS, {"fees": [["x", 1], [later, True], 5, [later]]})  # (an unreadable record: passed over)
    assert bot.live_redeem_fees(later) == [] and bot.live_redeem_gas_day(later) == (0, 0, 0)
    # (h) nothing on record (a stand-in chain, a receipt that does not say): no mark field, no record, no line, the ⛽ as before
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["831"] = [held(831)], mk(831, won=1)
    assert len(await bot.live_redeem(NOW)) == 1 and "fee_wei" not in bot.store.get("live:redeemed:831:1")
    assert bot.store.get(L.LiveBot.REDEEM_GAS) is None and "近 24 小时" not in await bot.live_redeem_report(NOW + MIN)
    sent = notices(bot)
    bot.live.chain.bnb = 10 ** 13
    await bot.live.refresh_balance()
    fake.positions_rows, fake.markets["832"] = [held(832)], mk(832, won=1)
    assert await bot.live_redeem(NOW + 10 * MIN) == []
    assert [text for k, text in sent if k == "redeem:gas"] == [
        f"⛽ 签名钱包的 BNB 不足 0.0005，1 个已结算的持仓（约 $10.00）等着领取：暂不自动领取。往 {bot.live.wallet.signer} 转一点 BNB（BNB 链）后自动恢复"], sent
    print("GAS_STATS_OK")


asyncio.run(gas_stats())


# --- RDM-ROUND-LOCK-STALL (follow-up: what the check says of a round that is still reading) ------------------------------------
async def lock_while_reading():
    """RDM-ROUND-LOCK-STALL with RDM-POSITIONS-CUT: the redeem's own read of the positions goes up to LIVE_REDEEM_PAGES pages, and
    a round holds the redeem lock through it (and through its market reads) before anything is sent. A check that gave up waiting
    said 「它把领取交易逐个发出、每个等上链（最多 120 秒）后才结束」 of a round that had sent nothing — still reading. It now says
    what a round does in either phase: it reads the positions (many pages when they are many) and the markets, then sends."""
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["560"] = [held(560)], mk(560, won=1)
    pages, plain = asyncio.Event(), fake.positions

    async def long_list():  # (a list of many pages: the read not done yet)
        await pages.wait()
        return await plain()
    fake.positions = long_list
    bot.live_last_redeem = -1e9
    bot.live_redeem_tick()
    while not bot.redeem_lock().locked():
        await asyncio.sleep(0)
    bot.REDEEM_CHECK_WAIT_SECONDS = 0
    report = await asyncio.wait_for(bot.live_redeem_report(NOW + MIN), 2)
    verdict = next(line for line in report.split("\n") if line.startswith("结论："))
    assert verdict.startswith("结论：有一轮领取正在进行（10-05 10:00 起，已 0 分钟）：它要读完持仓（持仓多时要读很多页）和市场，再把领取交易逐个发出"), verdict
    assert bot.live.chain.redeemed == [], "nothing sent yet: the round is reading"
    pages.set()
    await bot.live_redeem_task
    assert [cid for cid, *_ in bot.live.chain.redeemed] == [cond(560)], "then redeemed, once"
    print("RDM_LOCK_WHILE_READING_OK")


asyncio.run(lock_while_reading())


# --- RDM-MANUAL-BACKOFF (follow-up: a position listed twice in one read) --------------------------------------------------------
async def manual_backoff_twice_listed():
    """RDM-MANUAL-BACKOFF: Predict's list can name a position twice in one read (it shifts while it is paged; the pages are not
    de-duplicated), and the sent notes are read once, before the rows. Forced past the back-off by the owner's /live redeem, the
    second row of a position whose redeem had just failed in the same pass was redeemed again: after an answer to the raw
    transaction lost on the way (the node may have taken it) a second raw transaction went out, its note over the first one's —
    that hash never looked up again, the second paying nothing; after a mined revert, a second revert's gas. A position tried in
    a pass now keeps the wait it set, as in the automatic round: one attempt per position per command (the next command: once more)."""
    sends = lambda node: [keccak_of(p[0]) for meth, p in node.log if meth == "eth_sendRawTransaction"]
    # (a) the answer to the raw transaction lost on the way: one transaction, its note kept — the next round books THAT hash
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["910"] = [held(910), held(910)], mk(910, won=1)  # (the same row twice in one read)
    bot.live.chain = QuickChain(bot.live.wallet)
    raws = []

    def raw(params):
        raws.append(params[0])
        return m.RemoteError("网络错误 (TimeoutError: timed out)") if len(raws) == 1 else keccak_of(params[0])
    with node_for(eth_sendRawTransaction=raw) as node:
        answer = await bot.cmd_live(req("redeem"))
    assert len(sends(node)) == 1, (answer, node.methods())  # (before: 2 — the first one's note overwritten, 💵 for the second)
    assert answer == "这次没有领取：持仓 2 个：领取失败 1，失败等重试 1。/live redeem check 看原因", answer
    assert bot.store.get("live:redeem-sent:910:1")["tx"] == sends(node)[0] and bot.store.get("live:redeemed:910:1") is None
    paid = {**MINED, "logs": [payout_log(L.ADDRESSES[56]["CONDITIONAL_TOKENS"], bot.live.wallet.maker, 10 * WEI, cond(910))]}
    with node_for(eth_getTransactionReceipt=paid) as later:
        done = await bot.live_redeem(NOW + 10 * MIN)
    assert done == [f"💵 已领取 window 910 Up 10 份，到账 $10.00：{sends(node)[0]}"] and sends(later) == [], done
    # (b) mined and reverted: one revert's gas, not two; the next command tries it once more; the automatic round waits, as ever
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["911"] = [held(911), held(911)], mk(911, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x0"}) as node:
        answer = await bot.cmd_live(req("redeem"))
        assert len(sends(node)) == 1 and answer.startswith("这次没有领取：持仓 2 个：领取失败 1，失败等重试 1"), (answer, node.methods())  # (before: 2)
        await bot.cmd_live(req("redeem"))
        assert len(sends(node)) == 2, node.methods()
        assert await bot.live_redeem(NOW + MIN) == [] and len(sends(node)) == 2 and bot.live_redeem_last["counts"] == {"waiting": 2}
    assert bot.store.get("live:redeem-sent:911:1") is None and bot.store.get("live:redeemed:911:1") is None
    print("RDM_MANUAL_BACKOFF_TWICE_LISTED_OK")


asyncio.run(manual_backoff_twice_listed())


# --- RDM-FIELDS-SILENT (follow-up: a round that did not judge it) ---------------------------------------------------------------
async def fields_told_unread():
    """RDM-FIELDS-SILENT: a told 缺字段 position was forgotten by every round that did not find it 缺字段 — also by one that did
    not get to judge it: its market not read (the read cap's rotation over more markets than LIVE_REDEEM_READS, a rate limit, a
    failed read) or its row past a cut list. Such a winner was announced afresh at every hourly gate — a must-notice LIVE_NOTIFY
    cannot silence — with a /live line each time. It is now forgotten only once judged otherwise or, the list read whole, no
    longer listed (then told again if it comes back, as before)."""
    bot = await told_bot({}, LIVE_NOTIFY="off")  # (the administrator's chat)
    fake = bot.live.api
    fake.markets["701"] = {**mk(701, won=1), "conditionId": ""}
    fake.positions_rows = [held(701)] + [held(1000 + i) for i in range(3 * L.LiveBot.LIVE_REDEEM_READS)]
    fake.markets.update({str(1000 + i): mk(1000 + i) for i in range(3 * L.LiveBot.LIVE_REDEEM_READS)})
    said = lambda: [text for _, _, text in bot.telegram.sent if "缺字段" in text]

    async def round_at(minutes):
        # (an hour on for the notice's own clock and the /live line's: every round may tell a newcomer)
        bot.live_noted["redeem:fields"] = bot.live_noted.get("redeem:fields", -1e9) - 3601
        bot.live_redeem_fields_noted = getattr(bot, "live_redeem_fields_noted", -1e9) - 3601
        await bot.live_redeem(NOW + minutes * MIN)
        await bot.drain_deliveries()
        return bot.live_redeem_last["counts"]
    # (a) the rotation: judged 缺字段 and told; its market not read the next two rounds; read again — nothing more
    assert (await round_at(0)).get("fields") == 1 and len(said()) == 1
    errors = len(bot.live_errors)
    assert "fields" not in await round_at(10) and "fields" not in await round_at(20)  # (unread: the reads went to the others)
    assert (await round_at(30)).get("fields") == 1
    assert len(said()) == 1 and len(bot.live_errors) == errors, said()  # (before: told again, a /live line again — each hourly gate)
    # (b) its market's read failing one round (unread): still told
    fake.positions_rows, raw = [held(701)], fake.markets.pop("701")
    assert await round_at(40) == {"unread": 1}
    fake.markets["701"] = raw
    assert await round_at(50) == {"fields": 1} and len(said()) == 1, said()  # (before: told again)
    # (c) a list cut before its row: still told
    fake.positions_rows, fake.positions_complete = [held(1000)], False
    await round_at(60)
    fake.positions_rows, fake.positions_complete = [held(701)], True
    assert await round_at(70) == {"fields": 1} and len(said()) == 1, said()  # (before: told again)
    # (d) as before: no longer listed by a whole list — forgotten; listed again, told again at the next hourly gate
    fake.positions_rows = [held(1000)]
    await round_at(80)
    fake.positions_rows = [held(701)]
    assert await round_at(90) == {"fields": 1} and len(said()) == 2, said()
    # (e) judged otherwise by a round (its market open again), then 缺字段 once more: told again
    fake.markets["701"] = mk(701)
    assert await round_at(100) == {"open": 1} and len(said()) == 2, said()
    fake.markets["701"] = raw
    assert await round_at(110) == {"fields": 1} and len(said()) == 3, said()
    assert bot.live.chain.redeemed == [] and bot.store.get("live:redeemed:701:1") is None and bot.live_redeem_failed == {}
    print("RDM_FIELDS_TOLD_UNREAD_OK")


asyncio.run(fields_told_unread())


# --- GAS-STATS (follow-up: how far the signer's BNB goes, counted down to the 0.0005 floor) ------------------------------------
async def gas_stats_floor():
    """GAS-STATS follow-up: 签名钱包 BNB 余额约够 Z 笔 was the whole balance ÷ the average fee, but under LIVE_REDEEM_MIN_BNB_WEI
    (0.0005) live_redeem_pass sends no redeem at all. Under the floor the check said ⛽ 不足 0.0005，领取交易发不出去 and right below
    it 约够 24 笔 (0.00049 BNB, 200k gas × 0.1 gwei a redeem: the owner's state); over it, it overstated by 0.0005 ÷ the average
    (50 at 0.001 BNB, of which 25 go out). Now counted down to the floor, and left out under it."""
    bot = await ready_bot()
    for i in range(3):  # three redeems in the last day, 0.00002 BNB each
        bot.store.put(*bot.live_redeem_fee_pair(200_000 * GWEI // 10, NOW - (3 - i) * MIN))
    head = f"签名钱包 {bot.live.wallet.signer}（付 gas）：BNB "
    day = "近 24 小时领取 3 笔，gas 共 0.00006 BNB（每笔平均 0.00002 BNB）"
    for bnb, signer, count in ((10 ** 15, "0.00100｜够付 gas", "；签名钱包 BNB 余额降到 0.0005（低于它机器人不发领取交易）前约够 25 笔"),  # (before: 约够 50 笔)
                               (49 * 10 ** 13, "0.00049｜⛽ 不足 0.0005，领取交易发不出去", ""),  # (before: 约够 24 笔, right under 发不出去)
                               (5 * 10 ** 14, "0.00050｜够付 gas", "；签名钱包 BNB 余额降到 0.0005（低于它机器人不发领取交易）前约够 0 笔")):
        bot.live.chain.bnb = bnb
        lines = (await bot.live_redeem_report(NOW)).split("\n")
        at = next(i for i, line in enumerate(lines) if line.startswith("近 24 小时"))
        assert lines[at - 1:at + 1] == [head + signer, day + count], (bnb, lines[at - 1:at + 1])
    print("GAS_STATS_FLOOR_OK")


asyncio.run(gas_stats_floor())


# --- GAS-MIN-VALUE (follow-up: what lowering the setting does with no gas to send on) ------------------------------------------
async def gas_min_value_no_gas():
    """GAS-MIN-VALUE follow-up: the check's 另外 line for the winners left under LIVE_REDEEM_MIN_USD promised 这项调低或清零后下一轮
    自动领取就领 (发 /live redeem 就领 with the switch off) whatever the gas. With the signer under the 0.0005 floor — the owner's
    state — clearing the setting sends nothing: the next round leaves the winner 可领取 under the ⛽ note. The BNB is said first
    now, in the words the claimable ones get (到账后下一轮自动领取 / 到账后发 /live redeem 领取); with gas, word for word as before."""
    said = "有 1 个赢了的持仓价值低于 $5（共约 $3.00），按 LIVE_REDEEM_MIN_USD 暂不领取、不花 gas；没有记成已领或输掉：这项调低或清零后"
    bots = {}
    for auto, then in ((True, "到账后下一轮自动领取"), (False, "到账后发 /live redeem 领取（自动领取关着）")):
        bot = bots[auto] = await ready_bot(LIVE_AUTO_REDEEM="on" if auto else "off")
        assert bot.control_set({"LIVE_REDEEM_MIN_USD": "5"})["ok"]
        fake = bot.live.api
        fake.positions_rows, fake.markets["741"] = [held(741, shares=3)], mk(741, won=1)
        bot.live.chain.bnb = 10 ** 13  # 0.00001 BNB: under the floor
        await bot.live.refresh_balance()
        report = await bot.live_redeem_report(NOW)
        assert verdict_of(report) == ("结论：现在没有可领取的：赢的除小额暂不领的（见下）以外都领完了",
                                      [said + f"，签名钱包还要先有够付 gas 的 BNB（现在不足 0.0005），{then}"]), report  # (before: 下一轮自动领取就领)
    # what the bot does: cleared under the floor, the round sends nothing (可领取, the ⛽ note); topped up, the next round redeems it, once
    bot = bots[True]
    sent = notices(bot)
    assert bot.control_set({"LIVE_REDEEM_MIN_USD": None})["ok"] and bot.config.live_redeem_min_usd == 0
    assert await bot.live_redeem(NOW + 10 * MIN) == [] and bot.live_redeem_last["counts"] == {"claimable": 1} and bot.live.chain.redeemed == []
    assert [k for k, _ in sent if k == "redeem:gas"] == ["redeem:gas"], sent
    bot.live.chain.bnb = 10 ** 17
    await bot.live.refresh_balance()
    assert len(await bot.live_redeem(NOW + 20 * MIN)) == 1 and [cid for cid, *_ in bot.live.chain.redeemed] == [cond(741)]
    assert await bot.live_redeem(NOW + 30 * MIN) == [] and len(bot.live.chain.redeemed) == 1
    # the node refusing the last round's redeem for its gas (the BNB over the floor): the same words, with that reason
    bot = await ready_bot()
    assert bot.control_set({"LIVE_REDEEM_MIN_USD": "5"})["ok"]
    fake = bot.live.api
    fake.positions_rows = [held(741, shares=3), held(742, shares=20)]
    fake.markets.update({"741": mk(741, won=1), "742": mk(742, won=1)})
    bot.live.chain.fail_unsent = "insufficient funds for gas * price + value: have 600000000000000 want 900000000000000"
    notices(bot)
    assert await bot.live_redeem(NOW) == [] and bot.live_redeem_last["gas_refused"] and bot.live_redeem_last["counts"] == {"claimable": 1, "small": 1}
    head, more = verdict_of(await bot.live_redeem_report(NOW + MIN))
    assert head.startswith("结论：上一轮节点以 gas 不够拒收了领取交易") and more == [
        said + "，签名钱包还要先有够付 gas 的 BNB（上一轮节点以 gas 不够拒收了领取交易），到账后下一轮自动领取"], (head, more)
    # with gas: as before
    bot.live.chain.fail_unsent = ""
    assert len(await bot.live_redeem(NOW + 10 * MIN)) == 1 and not bot.live_redeem_last["gas_refused"]
    fake.positions_rows = [held(741, shares=3)]  # (742 redeemed: no longer listed)
    assert verdict_of(await bot.live_redeem_report(NOW + 11 * MIN))[1] == [said + "下一轮自动领取就领"]
    print("GAS_MIN_VALUE_NO_GAS_OK")


asyncio.run(gas_min_value_no_gas())


print("AUDIT_REDEEM_OK")
