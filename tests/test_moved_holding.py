"""1.155.51 — a long-running market may move to Predict's new protocol before it resolves (its docs, "Migrated markets"): an account that
did not opt in keeps its shares on the legacy contracts, GET /positions lists them no longer, and they are redeemed there after the
result. Every redeem round went by that list, so such a win was never collected and nothing was said of it. The records say what was
bought, the chain what is still held and what it pays: told once, then redeemed on the legacy contracts.

Offline: the REAL Chain over a node in miniature that keeps balances and results. Run: python tests/test_moved_holding.py
"""
import asyncio
import dataclasses
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402

# test_trading's fakes (make_bot, FakeApi, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, market_json, step, hsi, NOW, WEI, SLUG = (T[name] for name in ("make_bot", "market_json", "step", "hsi", "NOW", "WEI", "HSI_SLUG"))
MIN, ADDR = 60_000, L.ADDRESSES[56]
COND = "0x" + "ab" * 32  # (market_json's)
NEW_COND = "0x00" + "cd" * 31  # the condition the moved market has on the new protocol...
NEW = str((int(NEW_COND, 16) << 8) | 1)  # ...and its first outcome's position there (positionId = conditionId << 8 | outcome)
KEY1 = "live:redeemed:101:1:1011"  # market 101, its first outcome, that outcome's legacy token
sel = lambda signature: "0x" + L.Chain.encode(signature, [], []).hex()[:8]
BALANCE, WHOLE, PART = sel("balanceOf(address,uint256)"), sel("payoutDenominator(bytes32)"), sel("payoutNumerators(bytes32,uint256)")
REDEEM, NEG_REDEEM = sel("redeemPositions(address,bytes32,bytes32,uint256[])"), sel("redeemPositions(bytes32,uint256[])")
word = lambda n: hex(n)[2:].rjust(64, "0")
word_at = lambda data, i: int(data[10 + 64 * i:74 + 64 * i], 16)


class Node:
    """A BNB node under the REAL Chain.rpc: ERC-1155 balances by (contract, token), a condition's payouts by (contract, condition), and
    a redeemPositions that pays them out (its receipt with the PayoutRedemption). ``down``: no eth_call is answered."""

    def __init__(self, wallet):
        self.balances, self.payouts, self.calls, self.sent, self.receipts, self.down, self.lose = {}, {}, [], [], {}, False, False
        self.bnb = 10 ** 17  # the signer's
        self.signed, self.conditions = [], {101: COND}  # (a market's number -> its condition; a token is that number and the index set)
        wallet.sign_transaction = lambda tx: self.signed.append(tx) or len(self.signed).to_bytes(4, "big")
        self.maker = wallet.maker

    def read(self, params):
        to, data = params[0]["to"], params[0]["data"]
        name = {BALANCE: "balance", WHOLE: "whole", PART: "part"}.get(data[:10])
        if name is None:
            return "0x" + word(10 ** 30)  # (an allowance, a USDT balance)
        self.calls.append((name, to))
        if self.down:
            raise m.RemoteError("HTTP 503: 节点没有应答")
        if name == "balance":
            assert word_at(data, 0) == int(self.maker, 16)
            return "0x" + word(self.balances.get((to, word_at(data, 1)), 0))
        parts = self.payouts.get((to, "0x" + word(word_at(data, 0))), [])
        return "0x" + word(sum(parts) if name == "whole" else parts[word_at(data, 1)])

    def send(self, params):
        tx = self.signed[int(params[0], 16) - 1]
        to, data, tx_hash = tx["to"], tx["data"], "0x" + L._eth()[5].keccak(bytes.fromhex(params[0][2:])).hex()  # (a node's: of the signed bytes)
        self.sent.append((to, data))
        neg = data[:10] == NEG_REDEEM
        assert neg or data[:10] == REDEEM, data[:10]
        condition = "0x" + word(word_at(data, 0 if neg else 2))
        tokens = to if not neg else {ADDR["NEG_RISK_ADAPTER"]: ADDR["NEG_RISK_CONDITIONAL_TOKENS"],
                                     ADDR["YIELD_BEARING_NEG_RISK_ADAPTER"]: ADDR["YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS"]}[to]
        parts, paid = self.payouts[(tokens, condition)], 0
        for (contract, token), amount in list(self.balances.items()):
            place = token % 10 - 1
            if self.conditions[token // 10] != condition:
                continue
            asked = word_at(data, 3 + place) if neg else amount if word_at(data, 5) == 1 << place else 0
            if contract == tokens and asked:
                assert asked <= amount, "more than is held: the adapter reverts"
                paid += asked * parts[place] // sum(parts)
                self.balances[(contract, token)] = amount - asked
        event = L.Chain.encode("x(uint256[],uint256)", ["uint256[]", "uint256"], [[1], paid])[4:] if neg else (
            L.Chain.encode("x(bytes32,uint256[],uint256)", ["bytes32", "uint256[]", "uint256"], [bytes(32), [1], paid])[4:])
        log = {"address": to, "topics": [L.PAYOUT_ADAPTER_TOPIC if neg else L.PAYOUT_TOKENS_TOPIC, "0x" + "0" * 24 + self.maker[2:].lower()], "data": "0x" + event.hex()}
        self.receipts[tx_hash] = {"blockNumber": "0x10", "status": "0x1", "logs": [log], "gasUsed": hex(100_000), "effectiveGasPrice": hex(10 ** 9)}
        return tx_hash

    def __call__(self, url, payload=None, timeout=15, headers=None):
        method, params = payload["method"], payload["params"]
        answer = {"eth_call": self.read, "eth_sendRawTransaction": self.send,
                  "eth_getTransactionReceipt": lambda p: None if self.lose else self.receipts.get(p[0])}.get(
                      method, lambda p: {"eth_getTransactionCount": "0x1", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x30d40",
                                         "eth_getBalance": hex(self.bnb), "eth_getTransactionByHash": None}[method])(params)
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": answer}).encode()

    def __enter__(self):
        self.plain, m._http_get = m._http_get, self
        return self

    def __exit__(self, *exc):
        m._http_get = self.plain


class Chat:
    """Telegram as the bot sees it: what it was given to send."""
    def __init__(self):
        self.sent = []

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.sent.append((chat, text))


ROW = {"id": "p1", "market": {"id": 101, "title": "HSI 10-05"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "1011"}, "amount": str(100 * WEI)}


async def bought(moved=True, store=None, **env):
    """A bot that bought 100 Up of market 101 (a taker's order, filled), Predict listing them; ``moved``: the market's category then says
    it trades on the new protocol, and the list has the shares no longer."""
    m.PROTOCOLS.clear()
    m.PROTOCOL_TOKENS.clear()
    m.PROTOCOL_SKIPS.clear()
    bot = make_bot(SIM_WAYS="taker", ADMIN_USER_ID="7", **env)
    await bot.live_prepare()
    assert bot.live.ready, bot.live.not_ready_why
    node = Node(bot.live.wallet)
    fake = bot.live.api
    market = hsi(0.70, [], [("0.58", "400")], NOW)
    T["world"]["markets"] = [market]
    await bot.live_prefetch(NOW)
    await step(bot, NOW, market)
    (tid, trade), = bot.sim_trades().items()
    fake.positions_rows = [dict(ROW)]
    fake.fill(trade["live"]["order_id"], 100, done=True, price=0.58)
    await step(bot, NOW + 20_000, hsi(0.70, [], [("0.58", "400")], NOW + 20_000))
    assert bot.sim_trades()[tid]["status"] == "filled" and bot.sim_trades()[tid]["shares"] == 100
    bot.config = dataclasses.replace(bot.config, sim_ways="maker")  # (no other order meanwhile)
    bot.live.chain = L.Chain("https://rpc.invalid", bot.live.wallet)
    node.balances[(ADDR["CONDITIONAL_TOKENS"], 1011)] = 100 * WEI
    bot.telegram = Chat()
    bot.store.put("subscriptions", {m.subscription_key(7, 0): {"chat": 7, "thread": 0, "active": True}})
    bot.live_late_checked = -1e15
    if moved:
        m.PROTOCOLS[SLUG] = m.PREDICT_PROTOCOL
        fake.positions_rows = []
    return bot, node


async def minute(bot, at):
    """The minute's check at ``at``, and what it asks the chain beside it."""
    bot.market.now = at
    await bot.live_late_fills(at)
    if bot.live_unlisted_task is not None:
        await bot.live_unlisted_task
    await bot.drain_deliveries()


said = lambda bot, words="": [text for _, text in bot.telegram.sent if words in text]


async def told_and_collected():
    bot, node = await bought()
    with node:
        # listed no longer: the chain is asked once that has lasted five minutes — a list lags, a fill takes a moment to be listed
        for i in range(1, 6):
            await minute(bot, NOW + i * MIN)
        assert not node.calls and not said(bot), (node.calls, said(bot))
        report = await bot.live_redeem_report(NOW + 3 * MIN)
        assert not node.calls and "赢的都领完了" in report, report
        await minute(bot, NOW + 7 * MIN)
        tokens = ADDR["CONDITIONAL_TOKENS"]
        assert node.calls == [("balance", tokens), ("whole", tokens)], node.calls
        text, = said(bot)
        assert text == ("📦 恒生指数｜涨 100 份：Predict 把这个市场搬到了新协议，这份持仓留在旧合约里，Predict 的持仓列表不再显示它。份数还在链上，没有丢；"
                        "结算后赢了，机器人会自动从旧合约领取。现在不用做什么，只是结算前不能再在 Predict 上卖它"), text
        note = bot.store.get("live:unlisted:101:1:1011")
        assert note["shares"] == 100 and note["told"] == NOW + 7 * MIN and note["moved"] and note["condition_id"] == COND, note
        # told once; the chain looked at again every ten minutes, not every one
        for i in range(8, 40):
            await minute(bot, NOW + i * MIN)
        assert len(said(bot)) == 1 and len(node.calls) == 2 * 4, (said(bot), len(node.calls))
        # in /live positions, /live fills, the control page and the check
        lines = bot.positions_text([], NOW + 40 * MIN).split("\n")
        assert lines == ["Predict 上的持仓：无", "📦 恒生指数｜涨 100 份｜市场搬到新协议后 Predict 不再列出，份数还在旧合约里；结算后赢了自动从那里领取"], lines
        assert bot.live_status(NOW + 40 * MIN)["positions"] == lines[1:]
        fills = await bot.live_fills_report(NOW + 40 * MIN)
        assert "对不上的 0 个方向，一致的 1 个" in fills and "恒生指数 / 涨（Predict 没列出，链上还在） 100 份" in fills, fills
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == {"open": 1}, bot.live_redeem_last
        report = await bot.live_redeem_report(NOW + 40 * MIN)
        assert "  · 恒生指数（旧合约） / 涨 100 份（链上还没结算）" in report and "剩下的还没结算，结算后自动领取" in report, report
        # the result on the legacy contracts: this side won — redeemed there, once, and said with what it paid
        node.payouts[(tokens, COND)] = [1, 0]
        report = await bot.live_redeem_report(NOW + 41 * MIN)
        assert "  · 恒生指数（旧合约） / 涨 100 份，约 $100.00" in report and "结论：有 1 个可领取（约 $100.00），下一轮自动领取会领" in report and not node.sent, report
        done = await bot.live_redeem(NOW + 42 * MIN)
        assert len(done) == 1 and done[0].startswith("💵 已领取 恒生指数（旧合约） 涨 100 份，到账 $100.00：0x"), done
        (to, data), = node.sent
        assert to == tokens and data[:10] == REDEEM and word_at(data, 2) == int(COND, 16) and word_at(data, 5) == 1, (to, data)  # USDT, no parent, the condition, [1]
        assert int(bot.store.get(KEY1)["paid"]) == 100 * WEI and bot.store.get("live:redeemed:101:1") is None
        assert bot.store.get("live:unlisted:101:1:1011") is None and bot.live_unlisted_lines() == []
        calls = len(node.calls)
        for i in range(43, 60):
            await minute(bot, NOW + i * MIN)
            assert await bot.live_redeem(NOW + i * MIN) == []
        assert len(node.sent) == 1 and len(node.calls) == calls and len(said(bot, "📦")) == 1, (node.sent, len(node.calls), calls)
        assert "赢的都领完了" in await bot.live_redeem_report(NOW + 60 * MIN)
        # Predict lists that very position again (its list behind): redeemed already, never a second transaction
        bot.live.api.positions_rows, bot.live.api.markets["101"] = [dict(ROW)], {**market_json("101", status="RESOLVED")}
        for o in bot.live.api.markets["101"]["outcomes"]:
            o["status"] = "WON" if o["indexSet"] == 1 else "LOST"
        assert await bot.live_redeem(NOW + 61 * MIN) == [] and len(node.sent) == 1 and bot.live_redeem_last["counts"] == {"kept": 1}, bot.live_redeem_last
        for names in (("onChainId",), ("positionId",), ("tokenId",)):  # (whichever way its row names the token)
            bot.live.api.positions_rows = [{**ROW, "outcome": {"name": "Up", "indexSet": 1, **dict.fromkeys(names, "1011")}}]
            assert await bot.live_redeem(NOW + 61 * MIN) == [] and len(node.sent) == 1 and bot.live_redeem_last["counts"] == {"kept": 1}, (names, bot.live_redeem_last)
        # ...while a position of the new protocol on that side is its own (its token another's): its Gateway's redeem as ever
        asked = []

        async def gateway(position_id, amount, sent=None):
            asked.append((position_id, amount))
            return L.Redeemed("0xgate", amount, None)
        bot.live_gateway_redeem = gateway
        bot.live.api.positions_rows = [{**ROW, "outcome": {**ROW["outcome"], "onChainId": NEW, "positionId": NEW}, "amount": str(7 * WEI)}]
        bot.live.api.markets["101"]["conditionId"] = NEW_COND
        done = await bot.live_redeem(NOW + 62 * MIN)
        assert asked == [(int(NEW), 7 * WEI)], (asked, bot.live_redeem_last)
        assert len(done) == 1 and "HSI 10-05" in done[0] and bot.store.get("live:redeemed:101:1")["tx"] == "0xgate", done


async def lost_or_split():
    bot, node = await bought()
    tokens = ADDR["CONDITIONAL_TOKENS"]
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert len(said(bot, "📦")) == 1
        node.payouts[(tokens, COND)] = [0, 1]  # the other side won: marked, nothing sent, never asked again
        report = await bot.live_redeem_report(NOW + 8 * MIN)  # (the check says so, and writes nothing)
        assert "持仓 1 个：输掉的 1\n" in report and bot.store.get(KEY1) is None and bot.store.get("live:unlisted:101:1:1011")["told"] and len(said(bot)) == 1, report
        assert await bot.live_redeem(NOW + 8 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == {"lost": 1}
        assert bot.store.get(KEY1)["lost"] is True and bot.store.get(KEY1)["how"] == "旧合约" and bot.store.get("live:unlisted:101:1:1011") is None
        calls = len(node.calls)
        assert await bot.live_redeem(NOW + 9 * MIN) == [] and bot.live_redeem_last["counts"] == {} and len(node.calls) == calls
        # the owner says it was judged wrong: judged afresh
        assert "已清除市场 101 的 1 条“输掉的”记录" in await bot.live_redeem_forget(["101"]) and bot.store.get(KEY1) is None
        node.payouts[(tokens, COND)] = [1, 0]
        assert len(await bot.live_redeem(NOW + 10 * MIN)) == len(node.sent) == 1
    bot, node = await bought()
    with node:
        node.payouts[(tokens, COND)] = [1, 1]  # each half
        done = await bot.live_redeem(NOW + 8 * MIN)  # (no notice yet, its record alone)
        assert len(done) == 1 and "涨 100 份，到账 $50.00" in done[0], done
    # resolved before it was ever told: nothing told, the redeem says it
    bot, node = await bought()
    with node:
        node.payouts[(tokens, COND)] = [1, 0]
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert not said(bot) and bot.store.get("live:unlisted:101:1:1011") is None and node.calls
        assert len(await bot.live_redeem(NOW + 8 * MIN)) == 1


async def its_end_is_told():
    """The owner was told of it whatever LIVE_NOTIFY says: how it ended is told so too — paid, or lost. One never told of: as any redeem."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    for parts, words in (([1, 0], "💵 已领取 恒生指数（旧合约） 涨 100 份，到账 $100.00：0x"),
                         ([0, 1], "📦 恒生指数｜涨 100 份：市场结算了，这一边没赢，旧合约里没有可领的")):
        for told in (True, False):
            bot, node = await bought(LIVE_NOTIFY="off")
            with node:
                if told:
                    await minute(bot, NOW + MIN)
                    await minute(bot, NOW + 7 * MIN)
                    assert len(said(bot)) == 1 and "旧合约" in said(bot)[0], said(bot)
                node.payouts[(tokens, COND)] = parts
                await bot.live_redeem(NOW + 8 * MIN)
                await bot.live_redeem(NOW + 9 * MIN)
                await bot.drain_deliveries()
                assert len(node.sent) == parts[0], node.sent
                assert [text[:len(words)] for text in said(bot)[1 if told else 0:]] == ([words] if told else []), (told, said(bot))


async def first_in_the_check():
    """The self-check names three unresolved positions and counts the rest: one Predict does not list is among the three."""
    bot, node = await bought()
    others = [{"id": f"p{i}", "market": {"id": 200 + i, "title": f"Other {i}"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": str(2001 + 10 * i)},
               "amount": str(9 * WEI)} for i in range(5)]
    for i in range(5):
        bot.live.api.markets[str(200 + i)] = market_json(str(200 + i))
    bot.live.api.positions_rows = others
    with node:
        report = (await bot.live_redeem_report(NOW + 8 * MIN)).split("\n")
        at = report.index("未结算：")
        assert report[at + 1:at + 5] == ["  · 恒生指数（旧合约） / 涨 100 份（链上还没结算）", "  · Other 0 / Up 9 份（市场状态 REGISTERED）",
                                          "  · Other 1 / Up 9 份（市场状态 REGISTERED）", "  …另有 3 个"], report[at:at + 6]


async def over_a_restart():
    bot, node = await bought()
    tokens = ADDR["CONDITIONAL_TOKENS"]
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert len(said(bot, "📦")) == 1
        # a new process over the same store, nothing read of the market's protocol, its record gone: told no second time, redeemed by its note
        again = make_bot(ADMIN_USER_ID="7")
        await again.live_prepare()
        again.store, again.telegram = bot.store, Chat()
        for key, _ in bot.store.items("sim:"):
            bot.store.delete_keys([key])
        again.sim_cache = None
        assert not again.sim_trades()
        node.maker = again.live.wallet.maker
        again.live.wallet.sign_transaction = bot.live.wallet.sign_transaction
        again.live.chain = L.Chain("https://rpc.invalid", again.live.wallet)
        m.PROTOCOLS.clear()
        assert "旧合约里" in again.positions_text([], NOW + 8 * MIN)
        assert await again.live_redeem(NOW + 8 * MIN) == [] and again.live_redeem_last["counts"] == {"open": 1}
        node.payouts[(tokens, COND)] = [1, 0]
        node.lose = True  # its receipt does not come in time: the transaction out, nothing else sent
        again.live.chain.RECEIPT_POLL_SECONDS = 0.01
        plain = again.live.chain.wait
        again.live.chain.wait = lambda tx, timeout=120.0: plain(tx, timeout=0.05)
        assert await again.live_redeem(NOW + 9 * MIN) == [] and len(node.sent) == 1, node.sent
        assert again.store.get("live:redeem-sent:101:1:1011")["amount"] == str(100 * WEI)
        calls = len(node.calls)
        assert await again.live_redeem(NOW + 10 * MIN) == [] and len(node.sent) == 1 and again.live_redeem_last["counts"] == {"sent": 1}, again.live_redeem_last
        assert len(node.calls) == calls, "its own transaction first: the chain is not asked what is held"
        report = await again.live_redeem_report(NOW + 10 * MIN)
        assert "恒生指数（旧合约） / 涨 100 份（交易 0x" in report and "赢的都领完了" not in report, report
        node.lose = False  # mined since: booked by its receipt, under the holding's own key
        done = await again.live_redeem(NOW + 11 * MIN)
        assert len(done) == 1 and "到账 $100.00" in done[0] and again.store.get(KEY1)["paid"] == str(100 * WEI), done
        assert again.store.get("live:unlisted:101:1:1011") is None and len(node.sent) == 1


async def not_moved():
    """Missing from the list with no word that its market moved: half an hour before the chain is asked, and told as what it is."""
    bot, node = await bought()
    m.PROTOCOLS.clear()
    with node:
        for i in range(1, 31):
            await minute(bot, NOW + i * MIN)
        assert not node.calls and not said(bot)
        await minute(bot, NOW + 32 * MIN)
        text, = said(bot)
        assert text == "⚠️ 恒生指数｜涨 100 份：Predict 的持仓列表里没有它了，链上还在，没有丢。结算后赢了，机器人会自动从旧合约领取。现在不用做什么", text
        assert bot.live_unlisted_lines() == ["📦 恒生指数｜涨 100 份｜Predict 的列表里没有，链上还在；结算后赢了自动从那里领取"]
        assert "恒生指数（Predict 没列出） / 涨" in await bot.live_redeem_report(NOW + 33 * MIN)
        # listed again: nothing more of it, and it is redeemed as any
        bot.live.api.positions_rows = [dict(ROW)]
        await minute(bot, NOW + 34 * MIN)
        assert bot.live_unlisted_lines() == [] and bot.store.get("live:unlisted:101:1:1011") is None
        calls = len(node.calls)
        assert await bot.live_redeem(NOW + 35 * MIN) == [] and len(node.calls) == calls and bot.live_redeem_last["counts"] == {"open": 1}
        assert "，一致" in bot.positions_text([dict(ROW)], NOW + 35 * MIN) and len(said(bot)) == 1
        # redeemed under the listed position's own key and gone from the list: done with, the chain not asked
        bot.store.put("live:redeemed:101:1", {"at": NOW, "tx": "0x1", "amount": str(100 * WEI)})
        bot.live.api.positions_rows = []
        for i in range(36, 80):
            await minute(bot, NOW + i * MIN)
        assert await bot.live_redeem(NOW + 80 * MIN) == [] and len(node.calls) == calls and bot.live_redeem_last["counts"] == {}
        # (once the market is known to have moved, that mark may be of the new protocol's position there: the chain says)
        m.PROTOCOLS[SLUG] = m.PREDICT_PROTOCOL
        assert await bot.live_redeem(NOW + 81 * MIN) == [] and len(node.calls) == calls + 2 and bot.live_redeem_last["counts"] == {"open": 1}


async def moved_along():
    """An account that opted in: the shares are listed on the new protocol, by the same market and side, under another token."""
    bot, node = await bought()
    node.balances.clear()
    bot.live.api.positions_rows = [{**ROW, "outcome": {**ROW["outcome"], "onChainId": NEW, "positionId": NEW}}]
    bot.live.api.markets["101"]["conditionId"] = NEW_COND
    with node:
        for i in range(1, 30):
            await minute(bot, NOW + i * MIN)
        assert not said(bot) and bot.live_unlisted_lines() == [] and node.calls == 2 * [("balance", ADDR["CONDITIONAL_TOKENS"])], node.calls  # (twice: nothing left there)
        assert bot.sim_trades()[f"{SLUG}|up|吃"]["shares"] == 100
        text = bot.positions_text(bot.live.api.positions_rows, NOW + 30 * MIN)
        assert "1 个与记录一致，0 个份数不符，0 个无记录" in text and "记录 1 笔 100 份（#101），一致" in text, text
        assert await bot.live_redeem(NOW + 30 * MIN) == [] and bot.live_redeem_last["counts"] == {"open": 1} and len(node.calls) == 2
    # (the legacy token still named on such a row beside the new one: the row is the new position's)
    bot, node = await bought()
    bot.live.api.positions_rows = [{**ROW, "outcome": {**ROW["outcome"], "positionId": NEW}, "amount": str(3 * WEI)}]
    with node:
        for i in range(1, 8):
            await minute(bot, NOW + i * MIN)
        assert len(said(bot, "涨 100 份：Predict 把这个市场搬到了新协议")) == 1
        # the records are not trimmed to what the list shows of the other position there
        bot.live.api.positions_rows[0]["amount"] = str(97 * WEI)
        for i in range(8, 14):
            await minute(bot, NOW + i * MIN)
        assert bot.sim_trades()[f"{SLUG}|up|吃"]["shares"] == 100 and not said(bot, "份数校正")


async def by_hand_or_new():
    # redeemed, sold or merged by hand: nothing on the chain, nothing told, asked until ten minutes have it so
    bot, node = await bought()
    node.balances.clear()
    with node:
        for i in range(1, 60):
            await minute(bot, NOW + i * MIN)
            if i % 10 == 0:
                assert await bot.live_redeem(NOW + i * MIN) == []
        assert not said(bot) and not node.sent and node.calls == 3 * [("balance", ADDR["CONDITIONAL_TOKENS"])], node.calls  # (minutes 6, 10 and 16)
        assert bot.live_redeem_last["counts"] == {}
        # bought more there since: asked again, twice as well
        bot.sim_trades()[f"{SLUG}|up|吃"]["shares"] = 150
        for i in (70, 75, 80, 90, 100):
            await bot.live_redeem(NOW + i * MIN)
        assert len(node.calls) == 3 + 3, len(node.calls)
    # told, then gone from the chain (moved along later): let go without a word
    bot, node = await bought()
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert bot.live_unlisted_lines()
        node.balances.clear()
        for i in range(8, 30):
            await minute(bot, NOW + i * MIN)
        assert not bot.live_unlisted_lines() and len(said(bot)) == 1 and bot.store.get("live:unlisted:101:1:1011") is None
    # a list cut at the page cap, or one that cannot be read, says nothing
    bot, node = await bought()
    bot.live.api.positions_complete = False
    bot.live.api.positions_rows = [{**ROW, "market": {"id": 600, "title": "another"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "6001"}}]
    bot.live.api.markets["600"] = market_json("600")
    with node:
        for i in range(1, 20):
            await minute(bot, NOW + i * MIN)
        assert await bot.live_redeem(NOW + 20 * MIN) == [] and not node.calls and not said(bot)
    # a loser by the bot's own settlement is not looked for; a winner's records, two weeks
    bot, node = await bought()
    trade = bot.sim_trades()[f"{SLUG}|up|吃"]
    with node:
        trade.update(status="settled", payout=0.0, settled=NOW + MIN)
        assert await bot.live_redeem(NOW + 20 * MIN) == [] and not node.calls
        trade.update(payout=1.0, settled=NOW + MIN)
        assert await bot.live_redeem(NOW + 15 * m.DAY_MS) == [] and not node.calls
        assert await bot.live_redeem(NOW + 13 * m.DAY_MS) == [] and len(node.calls) == 2
    # a row that names no token stands for its side of the market
    bot, node = await bought()
    bot.live.api.positions_rows = [{**ROW, "outcome": {"name": "Up", "indexSet": 1}}]
    with node:
        for i in range(1, 20):
            await minute(bot, NOW + i * MIN)
        assert not node.calls and not said(bot)


async def node_down():
    bot, node = await bought()
    node.down = True
    # beside it, a listed winner on another market: redeemed all the same
    bot.live.api.positions_rows = [{"id": "p2", "market": {"id": 500, "title": "window 500"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "5001"}, "amount": str(10 * WEI)}]
    won = market_json("500", status="RESOLVED")
    won["conditionId"] = "0x" + "cd" * 32
    won["outcomes"][0]["status"], won["outcomes"][1]["status"] = "WON", "LOST"
    bot.live.api.markets["500"], node.conditions[500] = won, won["conditionId"]
    node.balances[(ADDR["CONDITIONAL_TOKENS"], 5001)], node.payouts[(ADDR["CONDITIONAL_TOKENS"], won["conditionId"])] = 10 * WEI, [1, 0]
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert node.calls == [("balance", ADDR["CONDITIONAL_TOKENS"])] and not said(bot)
        done = await bot.live_redeem(NOW + 8 * MIN)
        assert len(done) == 1 and "window 500" in done[0] and bot.live_redeem_last["counts"] == {"redeemed": 1, "unread": 1}, (done, bot.live_redeem_last)
        report = await bot.live_redeem_report(NOW + 9 * MIN)
        assert "恒生指数（旧合约） / 涨 100 份：旧合约没读到（HTTP 503" in report and "赢的都领完了" not in report and "有市场这次没读到" in report, report
        node.down = False
        await minute(bot, NOW + 17 * MIN)
        assert len(said(bot, "📦")) == 1
    # two such holdings and a node that does not answer: one is asked for, both are said
    bot, node = await bought()
    other = {**bot.sim_trades()[f"{SLUG}|up|吃"]}
    other["live"] = {**other["live"], "want": {**other["live"]["want"], "token": "1021", "market_id": "102"}}
    bot.sim_save([("other|up|吃", other)])
    node.down = True
    with node:
        assert await bot.live_redeem(NOW + 8 * MIN) == [] and bot.live_redeem_last["counts"] == {"unread": 2} and len(node.calls) == 1


async def look(bot, at, rows=None):
    """The look itself at ``at`` (not held to one a minute), and what it asks the chain beside it."""
    bot.market.now = at
    bot.live_unlisted_look(bot.live.api.positions_rows if rows is None else rows, at)
    if bot.live_unlisted_task is not None:
        await bot.live_unlisted_task
    await bot.drain_deliveries()


async def exactly():
    """When the chain is asked, and which rows count as listed."""
    tokens, own = ADDR["CONDITIONAL_TOKENS"], f"{SLUG}|up|吃"
    for moved, wait in ((True, 5 * MIN), (False, 30 * MIN)):
        bot, node = await bought(moved=moved)
        bot.live.api.positions_rows = []
        first, asked = NOW + MIN, lambda: len(node.calls) // 2
        with node:
            for at, times in ((0, 0), (wait - 1, 0), (wait, 1), (wait + 10 * MIN - 1, 1), (wait + 10 * MIN, 2), (wait + 11 * MIN, 2)):
                await look(bot, first + at)
                assert asked() == times, (moved, at, node.calls)
            assert len(said(bot)) == 1
        # its records changed since (another fill there): from then on
        bot, node = await bought(moved=moved)
        with node:
            await look(bot, first, [])
            bot.sim_trades()[own]["live"]["events"].append({"at": first + 3 * MIN, "what": "又成交"})
            await look(bot, first + 3 * MIN + wait - 1, [])
            assert not node.calls
            await look(bot, first + 3 * MIN + wait, [])
            assert asked() == 1
        # a redeem round: as long after the last change, moved or not
        bot, node = await bought(moved=moved)
        bot.live.api.positions_rows = []
        changed = bot.live_updated(own, bot.sim_trades()[own])
        with node:
            await bot.live_redeem(changed + 5 * MIN - 1)
            assert not node.calls and bot.live_redeem_last["counts"] == {}
            await bot.live_redeem(changed + 5 * MIN)
            assert asked() == 1 and bot.live_redeem_last["counts"] == {"open": 1}
    # a settled winner's records: two weeks to the moment
    bot, node = await bought()
    bot.sim_trades()[own].update(status="settled", payout=1.0, settled=NOW + MIN)
    assert len(bot.live_unlisted_held([], NOW + MIN + 14 * m.DAY_MS)) == 1 and not bot.live_unlisted_held([], NOW + MIN + 14 * m.DAY_MS + 1)
    assert not bot.live_unlisted_held([], NOW + 2 * MIN, settled=False)  # (the minute's look: the open ones alone)
    # listed: by its token, or by its side of the market where the row names no token — and with something held, or an amount that cannot be read
    bot, node = await bought()
    named = lambda **row: [{**ROW, **row}]
    side = {"name": "Up", "indexSet": 1}
    for rows, listed in (([], False), (named(), True), (named(amount="0"), False), (named(amount="1"), True), (named(amount="?"), True), (named(amount=None), True),
                         (named(outcome=side), True), (named(outcome=side, amount="0"), False), (named(outcome={**side, "indexSet": 2}), False),
                         (named(outcome=side, market={"id": 102}), False), (named(outcome={**side, "tokenId": "1011"}), True), (named(outcome={**side, "tokenId": "1012"}), False),
                         (named(outcome={**side, "onChainId": "1011", "positionId": "1011"}), True), (named(outcome={**side, "onChainId": "1011", "positionId": NEW}), False),
                         (named(outcome={**side, "positionId": NEW}), False), (named(outcome={**side, "positionId": "1011"}), True),
                         (named(outcome={**side, "onChainId": None, "tokenId": None, "positionId": "1011"}), True), (named(outcome="Up"), False), (named(outcome=None), False)):
        assert bool(bot.live_unlisted_held(rows, NOW + MIN)) is not listed, (rows, listed)
    # one row of zero does not hide the one beside it
    assert not bot.live_unlisted_held([*named(amount="0"), *named()], NOW + MIN)
    # two records of one outcome are one holding, as fresh as the later; one of another outcome, another; the owner's notes beside them
    trades = bot.sim_trades()
    again, other = ({**trades[own], "shares": 40.0} for _ in range(2))
    again["live"] = {**trades[own]["live"], "events": [{"at": NOW + 9 * MIN, "what": "x"}]}
    other["live"] = {**trades[own]["live"], "want": {**trades[own]["live"]["want"], "token": "1012", "index_set": 2}}
    bot.sim_save([("again|up|吃", again), ("other|down|吃", other)])
    held = bot.live_unlisted_held([], NOW + 10 * MIN)
    assert {k: (h["shares"], h["index_set"]) for k, h in held.items()} == {KEY1: (140, 1), "live:redeemed:101:2:1012": (40, 2)}
    assert held[KEY1]["changed"] == NOW + 9 * MIN and held[KEY1]["title"] == "恒生指数" and held[KEY1]["outcome"] == "涨" and held[KEY1]["slug"] == SLUG
    # ...no record of one that never filled, was not real, lacks what a redeem needs, or is on the new protocol already
    for change in ({"shares": 0}, {"status": "cancelled"}, {"live": None}, *({"live": {**trades[own]["live"], "want": {**trades[own]["live"]["want"], **w}}} for w in (
            {"token": ""}, {"token": "abc"}, {"token": "0"}, {"condition_id": ""}, {"condition_id": "0xzz"}, {"condition_id": "0x" + "ab" * 31}, {"index_set": 0}, {"index_set": "x"},
            {"index_set": -1}, {"index_set": []}, {"token": NEW, "condition_id": NEW_COND}))):
        bot.sim_save([("again|up|吃", {**again, **change}), ("other|down|吃", {**other, "shares": 0}), (own, {**trades[own], "shares": 0})])
        assert not bot.live_unlisted_held([], NOW + 10 * MIN), change
    # a note that cannot be read is passed over, one lacking a field too
    bot, node = await bought()
    note = {"market_id": "300", "index_set": 1, "token": "3001", "condition_id": COND, "shares": 5.0, "title": "X", "outcome": "涨", "slug": "x", "told": 1,
            "moved": True, "neg_risk": False, "yield_bearing": False}
    for i, bad in enumerate(("note", None, 7, [], {**note, "token": ""}, *({k: v for k, v in note.items() if k != name} for name in note))):
        bot.store.put(f"live:unlisted:3{i + 1:02}:1:x", bad)
    bot.store.put("live:unlisted:300:1:3001", note)
    bot.__dict__.pop("live_unlisted_kept", None)  # (a new process: read from the store)
    assert bot.live_unlisted_notes() == {"live:redeemed:300:1:3001": note}
    assert "live:redeemed:300:1:3001" in bot.live_unlisted_held([], NOW) and "live:redeemed:300:1:3001" not in bot.live_unlisted_held(
        [{"market": {"id": 300}, "outcome": {"indexSet": 1, "onChainId": "3001"}, "amount": "5"}], NOW)


async def what_the_chain_says():
    """Its note follows the chain: half of it sold, the market moved since, dust left; a short answer is no answer."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    bot, node = await bought(moved=False)
    bot.live.api.positions_rows = []
    with node:
        await look(bot, NOW + MIN)
        await look(bot, NOW + 31 * MIN)
        assert said(bot)[0].startswith("⚠️ 恒生指数｜涨 100 份") and "Predict 的列表里没有" in bot.live_unlisted_lines()[0]
        m.PROTOCOLS[SLUG] = m.PREDICT_PROTOCOL
        await look(bot, NOW + 41 * MIN)
        assert "市场搬到新协议后" in bot.live_unlisted_lines()[0] and len(said(bot)) == 1  # told already: the line alone
        node.balances[(tokens, 1011)] = 60 * WEI
        await look(bot, NOW + 51 * MIN)
        assert "涨 60 份" in bot.live_unlisted_lines()[0] and len(said(bot)) == 1 and bot.store.get("live:unlisted:101:1:1011")["told"] == NOW + 31 * MIN
        node.balances[(tokens, 1011)] = 60 * WEI - WEI // 20  # (a twentieth of a share less: the same)
        await look(bot, NOW + 61 * MIN)
        assert bot.store.get("live:unlisted:101:1:1011")["shares"] == 60
        node.balances[(tokens, 1011)] = WEI // 10  # a tenth of a share: nothing — once a second look says so
        await look(bot, NOW + 71 * MIN)
        assert "涨 60 份" in bot.live_unlisted_lines()[0]
        await look(bot, NOW + 81 * MIN)
        assert not bot.live_unlisted_lines() and len(said(bot)) == 1
    bot, node = await bought()
    with node:
        await look(bot, NOW + MIN)
        plain, node.read = node.read, lambda params: "0x"
        await look(bot, NOW + 6 * MIN)
        assert not said(bot) and not bot.live_unlisted_lines()
        try:
            await bot.live_unlisted_read(bot.live_unlisted_held([], NOW)[KEY1])
        except m.RemoteError as error:
            assert "不足一个字" in str(error)
        else:
            raise AssertionError("an empty answer read as nothing held")
        node.read = plain
        await look(bot, NOW + 16 * MIN)
        assert len(said(bot)) == 1
        # let go by a redeem round before its turn came: not asked for
        held, calls = bot.live_unlisted_held([], NOW), len(node.calls)
        bot.live_unlisted_seen.clear()
        await bot.live_unlisted_ask(list(held.values()), NOW + 17 * MIN)
        assert len(node.calls) == calls and not bot.live_unlisted_seen


def more(bot, n, **fields):
    """``n`` more records like the first, each on a market of its own (1000, 1001, …), of a condition of its own."""
    first, out = bot.sim_trades()[f"{SLUG}|up|吃"], []
    for i in range(n):
        t = {**first, **fields}
        t["live"] = {**first["live"], "want": {**first["live"]["want"], "token": str(10001 + 10 * i), "market_id": str(1000 + i), "condition_id": "0x" + word(1000 + i)}}
        out.append((f"more{i}|up|吃", t))
    bot.sim_save(out)
    return [int(t["live"]["want"]["token"]) for _, t in out]


async def each_its_turn():
    asked = lambda node: sum(name == "balance" for name, _ in node.calls)
    # winners redeemed by hand (nothing left on the chain), an open position beside them: asked for twice, whatever the minute's check drops
    bot, node = await bought(moved=False)
    more(bot, 3, status="settled", payout=1.0, settled=NOW + MIN)
    with node:
        for i in range(10, 60):
            await minute(bot, NOW + i * MIN)
            if i % 10 == 0:
                assert await bot.live_redeem(NOW + i * MIN) == []
        assert asked(node) == 2 * 3 and not said(bot), node.calls
        # listed again, or its two weeks over: nothing of it is kept
        assert len(bot.live_unlisted_seen) == 3
        await bot.live_redeem(NOW + 20 * m.DAY_MS)
        assert not bot.live_unlisted_seen
    # the minute's look: ten of them, the others a minute later
    bot, node = await bought()
    more(bot, 11)
    for i, token in enumerate(range(10001, 10111, 10)):
        node.balances[(ADDR["CONDITIONAL_TOKENS"], token)] = 100 * WEI
    with node:
        await look(bot, NOW + MIN)
        for at, seen in ((6, 10), (7, 12), (8, 12)):
            await look(bot, NOW + at * MIN)
            assert asked(node) == seen and len(bot.live_unlisted_lines()) == seen, (at, asked(node))
        assert [text.count("📦") for text in said(bot)] == [10, 2]
    # thirty at a round, the told one among them each time; the next round goes on with the rest, and one with nothing left is done with at its second read
    bot, node = await bought()
    more(bot, 35, status="settled", payout=1.0, settled=NOW + MIN)
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert len(said(bot, "📦")) == 1 and asked(node) == 1
        for i, reads in enumerate((30, 30, 13, 1, 1), 1):  # 35 of them and the told one: 29 read; the other 6 and 23 again; the last 6 and 6 again
            before = asked(node)
            await bot.live_redeem(NOW + 10 * i * MIN)
            assert asked(node) - before == reads and bot.live_redeem_last["counts"] == {"open": 1}, (i, asked(node) - before, reads, bot.live_redeem_last)
    # forty still open on the chain, a winner anywhere among them: redeemed by the second round
    for place in (0, 39):
        bot, node = await bought(moved=False)
        tokens = more(bot, 40, status="settled", payout=1.0, settled=NOW + MIN)
        for i, token in enumerate(tokens):
            node.balances[(ADDR["CONDITIONAL_TOKENS"], token)], node.conditions[1000 + i] = 100 * WEI, "0x" + word(1000 + i)
        node.payouts[(ADDR["CONDITIONAL_TOKENS"], "0x" + word(1000 + place))] = [1, 0]
        with node:
            done = [line for i in (1, 2) for line in await bot.live_redeem(NOW + 10 * i * MIN)]
            assert len(done) == len(node.sent) == 1 and "已领取" in done[0] and bot.store.get(f"live:redeemed:{1000 + place}:1:{tokens[place]}")["paid"] == str(100 * WEI), done
    # the minute's check comes between the reads of a round: the round goes on
    bot, node = await bought(moved=False)
    more(bot, 4, status="settled", payout=1.0, settled=NOW + MIN)
    plain, looks = bot.live_unlisted_read, []

    async def slowly(h):
        looks.append(h["token"])
        bot.live_unlisted_look(bot.live.api.positions_rows, NOW + 10 * MIN)
        return await plain(h)
    bot.live_unlisted_read = slowly
    with node:
        assert await bot.live_redeem(NOW + 10 * MIN) == [] and len(looks) == 4 == len(set(looks))
        assert await bot.live_redeem(NOW + 20 * MIN) == [] and await bot.live_redeem(NOW + 30 * MIN) == []
        assert len(looks) == 2 * 4 and not said(bot), looks


async def no_step_waits():
    """The node takes its time: the minute's check does not wait for it, and one look runs at a time."""
    bot, node = await bought()
    gate, reads = asyncio.Event(), []

    async def slow(token, neg, yb, owner=None):
        reads.append(token)
        await gate.wait()
        return 100 * WEI
    with node:
        await minute(bot, NOW + MIN)
        bot.live.chain.outcome_balance = slow
        for i in range(7, 25):
            bot.market.now = NOW + i * MIN
            await asyncio.wait_for(bot.live_late_fills(NOW + i * MIN), 5)
            await asyncio.sleep(0)
        assert reads == ["1011"], reads
        gate.set()
        await bot.live_unlisted_task
        await bot.drain_deliveries()
        assert len(said(bot, "📦")) == 1
        # a stop does not wait for one either
        gate.clear()
        bot.live_unlisted_seen[KEY1]["next"] = 0
        await bot.live_late_fills(NOW + 60 * MIN)
        assert not bot.live_unlisted_task.done() and bot.live_unlisted_task in bot.loose_tasks()
        bot.live_unlisted_task.cancel()


async def the_gates():
    tokens = ADDR["CONDITIONAL_TOKENS"]
    # no BNB: can be claimed, waits under the ⛽ note
    bot, node = await bought()
    with node:
        node.payouts[(tokens, COND)] = [1, 0]
        node.bnb = 10 ** 13
        bot.live.balance = (1000 * WEI, node.bnb, time.time())
        assert await bot.live_redeem(NOW + 8 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == {"claimable": 1}
        await bot.drain_deliveries()
        assert len(said(bot, "⛽")) == 1 and "1 个已结算的持仓（约 $100.00）" in said(bot, "⛽")[0]
    # the owner's floor
    bot, node = await bought(LIVE_REDEEM_MIN_USD="150")
    with node:
        node.payouts[(tokens, COND)] = [1, 0]
        assert await bot.live_redeem(NOW + 8 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == {"small": 1}
        calls = len(node.calls)
        assert await bot.live_redeem(NOW + 9 * MIN) == [] and bot.live_redeem_last["counts"] == {"small": 1} and len(node.calls) >= calls
    # a multi-outcome market: its adapter, for what the chain holds; a yield-bearing one: its own contracts
    for neg, yb in ((True, False), (False, True), (True, True)):
        bot, node = await bought()
        want = bot.sim_trades()[f"{SLUG}|up|吃"]["live"]["want"]
        want.update(neg_risk=neg, yield_bearing=yb)
        node.balances = {(ADDR[L.tokens_key(neg, yb)], 1011): 99 * WEI}
        node.payouts = {(ADDR[L.tokens_key(neg, yb)], COND): [1, 0]}
        with node:
            done = await bot.live_redeem(NOW + 8 * MIN)
            assert len(done) == 1 and "涨 99 份，到账 $99.00" in done[0], done
            assert node.sent[0][0] == bot.live.chain.redeem_target(neg, yb) and {to for _, to in node.calls} == {ADDR[L.tokens_key(neg, yb)]}
    # refused by the node's estimate: nothing sent, its wait, its note — which goes once it is redeemed
    bot, node = await bought()
    with node:
        node.payouts[(tokens, COND)] = [1, 0]
        plain = bot.live.chain.redeem

        async def refuse(*a, **k):
            raise L.TxNotSent("RPC 错误：execution reverted")
        bot.live.chain.redeem = refuse
        assert await bot.live_redeem(NOW + 8 * MIN) == [] and bot.live_redeem_last["counts"] == {"failed": 1}
        assert list(bot.live_redeem_notes) == [KEY1] and "恒生指数（旧合约）" in bot.live_redeem_notes[KEY1] and bot.live_redeem_unsent == {KEY1: 1}
        assert await bot.live_redeem(NOW + 9 * MIN) == [] and bot.live_redeem_last["counts"] == {"waiting": 1} and bot.live_redeem_unsent == {KEY1: 1}
        bot.live.chain.redeem = plain
        assert len(await bot.live_redeem(NOW + 9 * MIN, manual=True)) == 1 and not bot.live_redeem_notes and len(node.sent) == 1
    # told whatever LIVE_NOTIFY and /pause say; with the automatic redeem off, how to collect it
    bot, node = await bought(LIVE_NOTIFY="off", LIVE_AUTO_REDEEM="off")
    bot.store.put("subscriptions", {})
    with node:
        await minute(bot, NOW + MIN)
        await minute(bot, NOW + 7 * MIN)
        assert len(said(bot, "发 /live redeem 从旧合约领取（自动领取关着）")) == 1 and "发 /live redeem 从那里领取" in bot.live_unlisted_lines()[0]
    # nobody to tell: told once there is somebody
    bot, node = await bought()
    chat, bot.telegram = bot.telegram, None
    with node:
        for i in (1, 7, 8, 9):
            bot.market.now = NOW + i * MIN
            await bot.live_late_fills(NOW + i * MIN)
            if bot.live_unlisted_task is not None:
                await bot.live_unlisted_task
        assert not bot.store.get("live:unlisted:101:1:1011")["told"]
        bot.telegram = chat
        await minute(bot, NOW + 10 * MIN)
        await minute(bot, NOW + 11 * MIN)
        assert len(said(bot, "📦")) == 1 and bot.store.get("live:unlisted:101:1:1011")["told"] == NOW + 10 * MIN
    # an order just filled whose row is not listed yet: not taken for one of these
    bot, node = await bought()
    m.PROTOCOLS.clear()
    with node:
        assert await bot.live_redeem(NOW + 2 * MIN) == [] and not node.calls
    # a stand-in chain that cannot say: as before
    bot, node = await bought()
    bot.live.chain = T["FakeChain"]()
    with node:
        for i in range(1, 20):
            await minute(bot, NOW + i * MIN)
        assert await bot.live_redeem(NOW + 20 * MIN) == [] and not node.calls and not said(bot)


WON = lambda which=1: {**market_json("101", status="RESOLVED"), "outcomes": [{**o, "status": "WON" if o["indexSet"] == which else "LOST"} for o in market_json("101")["outcomes"]]}
MOVED = lambda shares: {**ROW, "outcome": {**ROW["outcome"], "onChainId": NEW, "positionId": NEW}, "amount": str(shares * WEI)}  # (the new protocol's position there)


async def told(moved=True, **env):
    """...and told of, eight minutes on."""
    bot, node = await bought(moved=moved, **env)
    bot.live.api.positions_rows = []
    with node:
        await look(bot, NOW + MIN)
        await look(bot, NOW + (7 if moved else 32) * MIN)
        assert len(said(bot)) == 1 and bot.live_unlisted_lines()
    node.calls.clear()
    return bot, node


async def two_nodes():
    """The public node is a pool: one that has the result's block says how many parts it pays in all, one a block behind what the outcome's
    are — still 0. A winner is not lost by that: nothing written, nothing said, read again."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    for parts, behind, paid in (([1, 0], (0,), "$100.00"), ([1, 0], (0, 1), "$100.00"), ([1, 1], (0,), "$50.00"), ([1, 1], (1,), "$50.00")):
        bot, node = await told()
        node.payouts[(tokens, COND)] = parts
        plain = node.read
        node.read = lambda params: "0x" + word(0) if params[0]["data"][:10] == PART and word_at(params[0]["data"], 1) in behind else plain(params)
        with node:
            assert await bot.live_redeem(NOW + 8 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == {"unread": 1}, bot.live_redeem_last
            assert bot.store.get(KEY1) is None and bot.live_unlisted_lines() and len(said(bot)) == 1
            assert "旧合约没读到（节点的几次应答对不上（结果刚写上链），下一轮再读）" in await bot.live_redeem_report(NOW + 9 * MIN)
            node.read = plain
            done = await bot.live_redeem(NOW + 18 * MIN)
            assert len(done) == len(node.sent) == 1 and paid in done[0], done


async def by_any_name():
    """A position listed as any: whichever way its row names the token, it is that one — not missing, and redeemed once."""
    for names in (("onChainId", "positionId"), ("onChainId",), ("positionId",), ("tokenId",), ()):
        bot, node = await bought(moved=False)
        bot.live.api.positions_rows = [{**ROW, "outcome": {"name": "Up", "indexSet": 1, **dict.fromkeys(names, "1011")}}]
        with node:
            for i in range(1, 50):
                await look(bot, NOW + i * MIN)
            assert not said(bot) and not node.calls, (names, said(bot))
            bot.live.api.markets["101"], node.payouts[(ADDR["CONDITIONAL_TOKENS"], COND)] = WON(), [1, 0]
            for i in range(50, 54):
                await bot.live_redeem(NOW + i * MIN)
            assert len(node.sent) == 1 and [k for k, _ in bot.store.items("live:redeemed:")] == ["live:redeemed:101:1"], (names, len(node.sent))


async def one_zero():
    """A node behind the purchase says 0 of it: believed once a read ten minutes on, none between that found it, says so too."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    for ask in (lambda bot, at: bot.live_redeem(at), look):
        bot, node = await told()
        kept, node.balances = node.balances, {}
        with node:
            for at in (17, 19):
                await ask(bot, NOW + at * MIN)
            assert len(node.calls) == (2 if ask is not look else 1) and bot.live_unlisted_lines()  # (the look asks every ten minutes, a round each time)
            node.balances = kept
            await ask(bot, NOW + 27 * MIN)
            node.balances = {}
            await ask(bot, NOW + 37 * MIN)  # (the first again)
            assert bot.live_unlisted_lines()
            await ask(bot, NOW + 47 * MIN - 1)
            assert bot.live_unlisted_lines()
            await ask(bot, NOW + 47 * MIN)
            assert not bot.live_unlisted_lines() and bot.store.get("live:unlisted:101:1:1011") is None and len(said(bot)) == 1  # its note gone, by whichever found it so
            calls = len(node.calls)
            node.balances = kept
            for at in range(50, 80):
                await look(bot, NOW + at * MIN)
                assert await bot.live_redeem(NOW + at * MIN) == []
            assert len(node.calls) == calls
    # one wrong zero, then its win: collected
    for ask in (lambda bot, at: bot.live_redeem(at), look):
        bot, node = await told()
        kept, node.balances = node.balances, {}
        with node:
            await ask(bot, NOW + 17 * MIN)
            node.balances, node.payouts[(tokens, COND)] = kept, [1, 0]
            assert len(await bot.live_redeem(NOW + 20 * MIN)) == 1
    # the check asks and leaves no trace: not of a zero, not whose turn it is
    bot, node = await told()
    kept, node.balances = node.balances, {}
    before = json.dumps(bot.live_unlisted_seen)
    with node:
        for at in (17, 30, 45):
            assert "赢的都领完了" in await bot.live_redeem_report(NOW + at * MIN)
        assert len(node.calls) == 3 and json.dumps(bot.live_unlisted_seen) == before and bot.live_unlisted_lines()
        node.balances = kept
        assert "（链上还没结算）" in await bot.live_redeem_report(NOW + 46 * MIN) and json.dumps(bot.live_unlisted_seen) == before


async def two_on_one_side():
    """The legacy shares beside a position of the new protocol bought there since: each its own."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    # the listed one's settlement cannot be read, or its market lacks a field: told as ever
    for change, words, times in (({"conditionId": NEW_COND}, "结算读不出", 1), ({**WON(), "conditionId": ""}, "缺字段", 1)):
        bot, node = await told()
        type(bot).LIVE_REDEEM_UNCLEAR_SECONDS, unclear = 0.05, type(bot).LIVE_REDEEM_UNCLEAR_SECONDS
        type(bot).LIVE_NOTE_EVERY, every = {**type(bot).LIVE_NOTE_EVERY, "redeem:fields": 0}, type(bot).LIVE_NOTE_EVERY
        try:
            bot.live.api.positions_rows, bot.live.api.markets["101"] = [MOVED(30)], {**market_json("101", status="RESOLVED"), **change}
            with node:
                for i in range(8, 13):
                    await bot.live_redeem(NOW + i * MIN)
                    await asyncio.sleep(0.03)
                await bot.drain_deliveries()
            assert len(said(bot, words)) == times and bot.live_redeem_last["counts"]["open"] == 1, (words, said(bot), bot.live_redeem_last)
        finally:
            type(bot).LIVE_REDEEM_UNCLEAR_SECONDS, type(bot).LIVE_NOTE_EVERY = unclear, every
    # no BNB: the legacy one waits, its contracts have settled; the listed one's market has not yet at Predict. What Predict says of it then
    # is not kept with the one that waits: settled a round later, both are waiting and both are tried once there is BNB (the second read)
    bot, node = await told()
    api, node.payouts[(tokens, COND)], node.bnb, tried = bot.live.api, [1, 0], 10 ** 14, []
    api.positions_rows, api.markets["101"] = [MOVED(30)], {**market_json("101"), "conditionId": NEW_COND}

    async def gateway(position, amount, sent=None):
        tried.append(amount)
        raise L.TxNotSent("stub")
    bot.live_gateway_redeem = gateway
    with node:
        await bot.live.refresh_balance()
        await bot.live_redeem(NOW + 20 * MIN)
        assert bot.live_redeem_last["counts"] == {"open": 1, "claimable": 1} and bot.live_redeem_known == {}, bot.live_redeem_last
        api.markets["101"] = {**WON(), "conditionId": NEW_COND}
        for i in (3, 4):
            await bot.live_redeem(NOW + 10 * i * MIN)
            assert bot.live_redeem_last["counts"] == {"claimable": 2} and list(bot.live_redeem_known) == ["101"], (i, bot.live_redeem_last)
        node.bnb = 10 ** 17
        await bot.live_redeem(NOW + 50 * MIN)
        assert tried == [30 * WEI] and bot.live_redeem_last["counts"] == {"failed": 1, "redeemed": 1}, (tried, bot.live_redeem_last)
    # what is shown
    bot, node = await told()
    bot.live.api.positions_rows = rows = [MOVED(30)]
    bot.live_positions = (rows, time.time())
    with node:
        lines = bot.positions_text(rows, NOW + 9 * MIN).split("\n")
        assert lines[0].endswith("0 个与记录一致，0 个份数不符，1 个无记录") and lines[1].startswith("HSI 10-05｜Up 30 份｜⚠️ 无记录") and lines[2].startswith("📦 恒生指数｜涨 100 份"), lines
        fills = await bot.live_fills_report(NOW + 9 * MIN)
        assert "HSI 10-05 / Up（其中 100 份 Predict 没列出，链上还在）：账户 130 份，记录 100 份，差 +30 份" in fills, fills
        assert [(r["name"], r["shares"]) for r in bot.live_unrecorded_positions()] == [("HSI 10-05 / Up", 30)]
        bot.sim_trades()[f"{SLUG}|up|吃"]["shares"] = 40.0  # (fewer recorded than the chain has: not made up for by the listed ones)
        assert [r["shares"] for r in bot.live_unrecorded_positions()] == [30]
    # an order the move ended unfilled takes none of the listed ones as its late fill
    bot, node = await told()
    first = bot.sim_trades()[f"{SLUG}|up|吃"]
    ended = {**first, "status": "cancelled", "shares": 0.0, "order": 100.0, "unfilled": 100.0, "maker": True, "filled": None, "fills": [], "opened": NOW + MIN, "price": 0.55}
    ended["live"] = {**first["live"], "state": "done", "order_id": "777", "hash": "0x77", "final": "invalidated", "events": [{"at": NOW + 2 * MIN, "what": "订单结束"}]}
    bot.sim_save([(f"{SLUG}|up|挂", ended)])
    bot.live.api.positions_rows = [MOVED(130)]
    with node:
        for i in range(8, 40):
            await minute(bot, NOW + i * MIN)
        assert ended["shares"] == 0 and first["shares"] == 100 and not said(bot, "补记"), (ended["status"], said(bot))
    # the other side a little short of its records: its fee, not a merge with the shares the list does not have
    bot, node = await told()
    first = bot.sim_trades()[f"{SLUG}|up|吃"]
    down = {**first, "label": "跌", "outcome": "down"}
    down["live"] = {**first["live"], "order_id": "778", "want": {**first["live"]["want"], "token": "1012", "index_set": 2}}
    bot.sim_save([(f"{SLUG}|down|吃", down)])
    bot.live.api.positions_rows = rows = [{**ROW, "outcome": {"name": "Down", "indexSet": 2, "onChainId": "1012"}, "amount": str(98 * WEI + WEI // 2)}]
    line = bot.positions_text(rows, NOW + 9 * MIN).split("\n")[1]
    assert "比记录少 1.5 份" in line and "合并" not in line, line
    with node:
        for i in range(9, 13):
            await minute(bot, NOW + i * MIN)
        assert down["shares"] == 98.5 and first["shares"] == 100, (down["shares"], first["shares"])
    # a cost booked after the fact is put right by the average price of its own position, not of the other one there
    for beside in (False, True):
        bot, node = await told() if beside else await bought(moved=False)
        first = bot.sim_trades()[f"{SLUG}|up|吃"]
        first["live"]["events"].append({"at": NOW + MIN, "what": "结束后补记 100 份"})
        was = first["price"]
        bot.live.api.positions_rows = [{**(MOVED(100) if beside else ROW), "avgPrice": "0.20"}]
        with node:
            for i in range(8, 12):
                await minute(bot, NOW + i * MIN)
        assert (first["price"] == was) is beside and len(said(bot, "成本校正")) == (0 if beside else 1), (beside, first["price"], was)
    # an order nobody can find: what the chain has of its own token, not what the list has on that side
    bot, node = await told()
    first = bot.sim_trades()[f"{SLUG}|up|吃"]
    lost = {**first, "shares": 0.0, "live": {**first["live"], "order_id": "779"}}
    with node:
        node.balances[(tokens, 1011)] = 130 * WEI
        await look(bot, NOW + 17 * MIN)
        for rows in ([], [MOVED(150)]):
            bot.live.api.positions_rows = rows
            assert await bot.live_unexplained(lost) == 30, rows
        node.payouts[(tokens, COND)] = [1, 0]
        bot.live.api.positions_rows = []
        assert len(await bot.live_redeem(NOW + 18 * MIN)) == 1 and await bot.live_unexplained(lost) == 30


async def whose_mark():
    """A mark under the listed position's key says which protocol's position it is of: the legacy one's own, or not."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    # listed on the legacy side though its category says PREDICT by now: redeemed so; off the list next, and a node behind still has the balance
    for parts, kind in (([1, 0], "redeemed"), ([0, 1], "lost")):
        bot, node = await bought()
        bot.live.api.positions_rows, bot.live.api.markets["101"], node.payouts[(tokens, COND)] = [dict(ROW)], WON(1 if parts[0] else 2), parts
        with node:
            await bot.live_redeem(NOW + 10 * MIN)
            assert bot.live_redeem_last["counts"] == {kind: 1} and bot.store.get("live:redeemed:101:1")["predict"] is False
            bot.live.api.positions_rows, node.balances[(tokens, 1011)] = [], 100 * WEI
            for i in range(11, 40):
                await look(bot, NOW + i * MIN)
                assert await bot.live_redeem(NOW + i * MIN) == []
            assert len(node.sent) == parts[0] and not node.calls and not said(bot, "📦") and not said(bot, "⚠️"), (len(node.sent), node.calls, said(bot))
    # the new protocol's position there, paid by its Gateway or lost: the legacy shares are looked at, known to have moved or not
    for mark in ({"at": NOW, "tx": "0x1", "amount": "7", "predict": True}, {"at": NOW, "lost": True, "amount": "7", "predict": True}):
        for moved in (True, False):
            bot, node = await bought(moved=moved)
            bot.live.api.positions_rows, node.payouts[(tokens, COND)] = [], [1, 0]
            bot.store.put("live:redeemed:101:1", mark)
            with node:
                assert len(await bot.live_redeem(NOW + 10 * MIN)) == len(node.sent) == 1 and bot.store.get(KEY1)["predict"] is False
    # ...and that is what is written of it: redeemed, sent and booked by a later round, lost
    row, market = MOVED(7), {**WON(), "conditionId": NEW_COND}
    bot, node = await bought()
    bot.live.api.positions_rows, bot.live.api.markets["101"] = [row], market

    async def gateway(position_id, amount, sent=None):
        return L.Redeemed("0xgate", amount, None)
    bot.live_gateway_redeem = gateway
    with node:
        assert len(await bot.live_redeem(NOW + 2 * MIN)) == 1 and bot.store.get("live:redeemed:101:1")["predict"] is True
        for sent, flag in (({"predict": True}, True), ({}, False)):
            bot.store.delete_keys(["live:redeemed:101:1"])
            node.receipts["0x5"] = {"blockNumber": "0x10", "status": "0x1", "logs": [], "gasUsed": "0x1", "effectiveGasPrice": "0x1"}
            bot.store.put("live:redeem-sent:101:1", {"at": NOW, "tx": "0x5", "amount": "7", "title": "x", "outcome": "Up", **sent})
            assert len(await bot.live_redeem(NOW + 3 * MIN)) == 1 and bot.store.get("live:redeemed:101:1")["predict"] is flag
        bot.store.delete_keys(["live:redeemed:101:1"])
        bot.live.api.markets["101"] = {**WON(2), "conditionId": NEW_COND}
        assert await bot.live_redeem(NOW + 4 * MIN) == [] and bot.store.get("live:redeemed:101:1")["lost"] and bot.store.get("live:redeemed:101:1")["predict"] is True
        # (a row that names no token: not said whose)
        bot.store.delete_keys(["live:redeemed:101:1"])
        bot.live.api.positions_rows = [{**row, "outcome": {"name": "Up", "indexSet": 1}}]
        assert await bot.live_redeem(NOW + 5 * MIN) == [] and "predict" not in bot.store.get("live:redeemed:101:1")


async def its_failure_waits():
    """A redeem of the listed position that was mined and reverted has its hour; an empty page of the list meanwhile brings no second one."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    bot, node = await bought(moved=False)
    node.payouts[(tokens, COND)], bot.live.api.markets["101"] = [1, 0], WON()
    plain = node.send

    def reverted(params):
        kept = dict(node.balances)
        tx_hash = plain(params)
        node.balances = kept
        node.receipts[tx_hash].update(status="0x0", logs=[])
        return tx_hash
    node.send = reverted
    with node:
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and bot.live_redeem_last["counts"] == {"failed": 1} and len(node.sent) == 1
        bot.live.api.positions_rows = []
        assert await bot.live_redeem(NOW + 41 * MIN) == [] and len(node.sent) == 1 and not node.calls and bot.live_redeem_last["counts"] == {}
        # the owner's command tries it now
        node.send = plain
        assert len(await bot.live_redeem(NOW + 42 * MIN, manual=True)) == 1 and len(node.sent) == 2
        # its hour over: the next round does
        bot.store.delete_keys([KEY1])
        node.balances[(tokens, 1011)] = 100 * WEI
        bot.live_redeem_failed["live:redeemed:101:1"] = time.monotonic() - bot.LIVE_REDEEM_RETRY_SECONDS - 1
        assert len(await bot.live_redeem(NOW + 110 * MIN)) == 1
    # one of its own that waits, is out or was just booked: a row of it, the chain not asked
    bot, node = await told()
    with node:
        for down in (False, True):
            node.down = down
            (row,) = await bot.live_unlisted_rows([], NOW + 9 * MIN, {KEY1})
            assert row["amount"] == 100 * WEI and row["error"] == "这一轮没去读" and not node.calls, row
        assert await bot.live_unlisted_rows([], NOW + 9 * MIN, {"live:redeemed:101:1"}) == [] and not node.calls


async def another_redeem_fails():
    """The new protocol's position on that side, its redeem refused or reverted round after round: the legacy win is collected all the same."""
    tokens, listed = ADDR["CONDITIONAL_TOKENS"], "live:redeemed:101:1"

    async def both_there():
        bot, node = await told()
        bot.live.api.positions_rows, bot.live.api.markets["101"] = [MOVED(30)], {**WON(), "conditionId": NEW_COND}
        node.payouts[(tokens, COND)], bot.tries = [1, 0], 0
        return bot, node
    for error in (m.RemoteError("HTTP 403: 授权没拿到"), L.TxNotSent("refused"), L.TxReverted("0xdead")):
        bot, node = await both_there()

        async def gateway(position_id, amount, sent=None):
            bot.tries += 1
            raise error
        bot.live_gateway_redeem = gateway
        with node:
            done = await bot.live_redeem(NOW + 20 * MIN)
            assert len(done) == len(node.sent) == bot.tries == 1 and "恒生指数（旧合约） 涨 100 份" in done[0], (done, node.sent)
            assert bot.live_redeem_last["counts"] == {"failed": 1, "redeemed": 1} and bot.live_redeem_failed_new == {listed}
        # (an hour on, let go with its time)
        bot.live_redeem_failed[listed], bot.live_pruned_at = time.monotonic() - bot.LIVE_REDEEM_RETRY_SECONDS - 1, -1e18
        bot.live_prune_memory()
        assert not bot.live_redeem_failed and not bot.live_redeem_failed_new
    # it waits from an earlier round
    bot, node = await both_there()
    bot.live_redeem_failed[listed], bot.live_redeem_failed_new = time.monotonic(), {listed}
    with node:
        assert len(await bot.live_redeem(NOW + 20 * MIN)) == 1 and bot.live_redeem_last["counts"] == {"waiting": 1, "redeemed": 1}
    # sent by an earlier round, mined and reverted: found so by this one, the legacy win collected by the next. The legacy one's own keeps its hour
    for note, sent in (({"predict": True}, 1), ({}, 0)):
        bot, node = await both_there()
        node.receipts["0x5"] = {"blockNumber": "0x10", "status": "0x0", "logs": [], "gasUsed": "0x1", "effectiveGasPrice": "0x1"}
        bot.store.put("live:redeem-sent:101:1", {"at": NOW, "tx": "0x5", "amount": "7", "title": "x", "outcome": "Up", **note})
        with node:
            await bot.live_redeem(NOW + 20 * MIN)
            assert not node.sent and not node.calls and bot.live_redeem_failed_new == ({listed} if note else set()), node.calls
            await bot.live_redeem(NOW + 30 * MIN)
            assert len(node.sent) == sent and bool(node.calls) is bool(sent), (note, node.sent)
    # ...or out still: nothing is sent beside it, but the legacy win is seen and named
    for note, counts in (({"predict": True}, {"sent": 1, "claimable": 1}), ({}, {"sent": 1})):
        bot, node = await both_there()
        bot.store.put("live:redeem-sent:101:1", {"at": NOW + 19 * MIN, "tx": "0x5", "amount": "7", "title": "x", "outcome": "Up", **note})
        with node:
            assert await bot.live_redeem(NOW + 20 * MIN) == [] and not node.sent and bot.live_redeem_last["counts"] == counts, bot.live_redeem_last
    # a legacy one's failure after the new protocol's on the same key is the legacy one's again
    bot, node = await told(moved=False)
    bot.live.api.positions_rows, bot.live.api.markets["101"], bot.live_redeem_failed_new = [dict(ROW)], WON(), {listed}

    async def refused(*a, **k):
        raise L.TxNotSent("refused")
    bot.live.chain.redeem = refused
    with node:
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and bot.live_redeem_last["counts"] == {"failed": 1} and bot.live_redeem_failed_new == set()


async def listed_again():
    """Listed again: the list just read counts, not the note beside it — which stands until the next look."""
    own = f"{SLUG}|up|吃"
    bot, node = await told(moved=False)
    bot.live.api.positions_rows = [dict(ROW)]
    with node:
        assert bot.live_unlisted_notes() and bot.live_unlisted_lines() and len(bot.live_unlisted_lines([])) == 1 and bot.live_unlisted_lines([dict(ROW)]) == []
        # an order nobody can find, 30 of it filled there: the account has 130, the records 100
        lost = {**bot.sim_trades()[own], "shares": 0.0}
        lost["live"] = {**lost["live"], "order_id": "", "hash": "0x9", "state": "unknown"}
        bot.sim_save([("lost|up|吃", lost)])
        for shares, filled in ((130, 30), (100, 0)):
            bot.live.api.positions_rows = [{**ROW, "amount": str(shares * WEI)}]
            assert await bot.live_unexplained(lost) == filled and bot.live_unlisted_notes(), shares
        bot.sim_save([("lost|up|吃", {**lost, "status": "cancelled"})])
        # /live fills, /live positions, the review page: 100 held, 100 recorded, once
        bot.live_positions = ([dict(ROW)], time.time())
        report = await bot.live_fills_report(NOW + 33 * MIN)
        assert "对不上的 0 个方向，一致的 1 个" in report and "Predict 没列出" not in report, report
        assert bot.live_unrecorded_positions() == []
        for row in (dict(ROW), {**ROW, "outcome": {"name": "Up", "indexSet": 1}}):  # (a row that names no token: matched by its side)
            text = bot.positions_text([row], NOW + 33 * MIN)
            assert "1 个与记录一致" in text and "📦" not in text, text
            bot.live_positions = ([row], time.time())
            lines = bot.live_status(NOW + 33 * MIN)["positions"]
            assert len(lines) == 1 and "📦" not in lines[0], lines
        # (...where the market's own read names another token by now: the record of that side all the same)
        named = {**market_json("101"), "outcomes": [{**o, "onChainId": NEW if o["indexSet"] == 1 else "9"} for o in market_json("101")["outcomes"]]}
        was, bot.live.markets["101"] = bot.live.markets["101"], L.parse_market(named, bot.config.predict_fee_bps)
        text = bot.positions_text([row], NOW + 33 * MIN)
        assert bot.position_token(row) == NEW and "1 个与记录一致" in text and bot.live_unlisted_notes(), text
        bot.live.markets["101"] = was
        # (30 more than the records there: those)
        bot.live_positions = ([{**ROW, "amount": str(130 * WEI)}], time.time())
        assert [r["shares"] for r in bot.live_unrecorded_positions()] == [30]
        # by its side alone, where the row names no token; another token's row on that side is not it
        side = {"name": "Up", "indexSet": 1}
        for outcome, apart in ((side, 0), ({**side, "indexSet": 2}, 1), ({**side, "onChainId": NEW}, 1), ({**side, "onChainId": "1011"}, 0)):
            assert len(bot.live_unlisted_apart([{**ROW, "outcome": outcome}])) == apart, outcome
        assert len(bot.live_unlisted_apart([{**ROW, "amount": "0"}])) == 1


async def its_time_starts_anew():
    """One a redeem round has read, then listed again: missing for a minute later on, it is no news."""
    for row in (dict(ROW), {**ROW, "outcome": {"name": "Up", "indexSet": 1}}):
        bot, node = await bought(moved=False)
        with node:
            await look(bot, NOW + MIN, [])
            bot.live.api.positions_rows = []
            await bot.live_redeem(NOW + 10 * MIN)
            assert bot.live_unlisted_seen[KEY1]["read"] and not said(bot)
            await look(bot, NOW + 11 * MIN, [row])
            assert KEY1 not in bot.live_unlisted_seen
            for i in range(200, 229):
                await look(bot, NOW + i * MIN, [])
                assert not said(bot) and not bot.live_unlisted_lines(), i
            await look(bot, NOW + 230 * MIN, [])
            assert len(said(bot)) == 1
    # ...a settled winner's, still missing: the minute's look, which knows the open ones alone, leaves it its time
    bot, node = await bought(moved=False)
    bot.live.api.positions_rows = []
    bot.sim_trades()[f"{SLUG}|up|吃"].update(status="settled", payout=1.0, settled=NOW + MIN)
    with node:
        await bot.live_redeem(NOW + 10 * MIN)
        since = bot.live_unlisted_seen[KEY1]["since"]
        await look(bot, NOW + 11 * MIN, [])
        await look(bot, NOW + 12 * MIN, [{**ROW, "outcome": {"name": "Down", "indexSet": 2, "onChainId": "1012"}}])
        assert bot.live_unlisted_seen[KEY1]["since"] == since


async def rounds_alone():
    """No minute's look (no open record, or a list cut short): the redeem rounds tell of one, and let its note go, themselves."""
    bot, node = await bought()
    with node:
        for at in (10, 20, 30):
            assert await bot.live_redeem(NOW + at * MIN) == [] and bot.live_redeem_last["counts"] == {"open": 1}
            await bot.drain_deliveries()
        assert len(said(bot, "涨 100 份")) == len(said(bot)) == 1 and bot.live_unlisted_notes()[KEY1]["told"]
        # /live redeem check leaves no trace
        bot.live.api.positions_rows = [dict(ROW)]
        await bot.live_redeem_pass(NOW + 31 * MIN, dry_run=True)
        assert KEY1 in bot.live_unlisted_notes()
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and not bot.live_unlisted_notes() and not bot.store.items("live:unlisted:")
        # missing again within the day: not told anew
        bot.live.api.positions_rows = []
        for at in (50, 60, 70):
            await bot.live_redeem(NOW + at * MIN)
            await bot.drain_deliveries()
        assert len(said(bot)) == 1 and bot.live_unlisted_notes()
        # ...nor by another process (that limit was this one's memory alone): its note let go here, missing again there; past the day it is told
        when = bot.live_unlisted_notes()[KEY1]["told"]
        bot.live.api.positions_rows = [dict(ROW)]
        await bot.live_redeem(NOW + 71 * MIN)
        assert not bot.live_unlisted_notes() and bot.store.get(bot.UNLISTED_TOLD) == {KEY1: when}, bot.store.get(bot.UNLISTED_TOLD)
        for later, told_again in ((80, 0), (24 * 60 + 80, 1)):
            again = L.LiveBot(bot.config, bot.store, bot.market, Chat())
            assert again.live_unlisted_told == {KEY1: when}
            again.live, again.live.api.positions_rows, again.live_market_filter = bot.live, [], False
            for at in (0, 10, 20, 30, 40):
                await again.live_redeem(NOW + (later + at) * MIN)
                await again.drain_deliveries()
            assert len(said(again)) == told_again and again.live_unlisted_notes()[KEY1]["told"] == (NOW + (later + 10) * MIN if told_again else when), (later, said(again), again.live_unlisted_notes())
            again.live_unlisted_put(KEY1, None)
        # (a day's are kept: older ones go as the next is written; what does not read as one is left out)
        bot.market.now, was = bot.market.now + 3 * m.DAY_MS, bot.market.now
        bot.store.put(bot.UNLISTED_TOLD, {KEY1: when, "x": "y", "z": None})
        third = L.LiveBot(bot.config, bot.store, bot.market, Chat())
        assert third.live_unlisted_told == {KEY1: when}
        third.live_unlisted_notes()["k"] = {"told": bot.market.now}
        third.live_unlisted_put("k", None)
        assert bot.store.get(bot.UNLISTED_TOLD) == third.live_unlisted_told == {"k": bot.market.now}
        bot.store.put(bot.UNLISTED_TOLD, [1])
        assert L.LiveBot(bot.config, bot.store, bot.market, Chat()).live_unlisted_told == {}
        bot.market.now = was
        bot.store.delete_keys([bot.UNLISTED_TOLD])
        bot.live.api.positions_rows = []
        for at in (72, 82):
            await bot.live_redeem(NOW + at * MIN)
        assert bot.live_unlisted_notes()[KEY1]["told"] == when and len(said(bot)) == 1
        # no chat could be given it: the next round tries again
        bot.live_unlisted_put(KEY1, {**bot.live_unlisted_notes()[KEY1], "told": 0})
        plain, bot.live_notify = bot.live_notify, lambda *a, **k: False
        await bot.live_redeem(NOW + 80 * MIN)
        assert not bot.live_unlisted_notes()[KEY1]["told"]
        bot.live_notify, bot.live_noted = plain, {}
        await bot.live_redeem(NOW + 90 * MIN)
        await bot.drain_deliveries()
        assert len(said(bot)) == 2 and bot.live_unlisted_notes()[KEY1]["told"] == NOW + 90 * MIN


async def lost_meanwhile():
    """A loser found so while the list did not have it, and listed on after its record is gone: worth nothing, not 无记录."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    bot, node = await bought(moved=False)
    bot.live.api.positions_rows, node.payouts[(tokens, COND)] = [], [0, 1]
    with node:
        await bot.live_redeem(NOW + 40 * MIN)
    assert bot.live_redeem_last["counts"] == {"lost": 1} and bot.store.get(KEY1)["lost"] and not bot.store.get("live:redeemed:101:1")
    bot.sim_trades()[f"{SLUG}|up|吃"].update(status="cancelled", shares=0.0)
    bot.live_positions = ([dict(ROW)], time.time())
    assert bot.live_unrecorded_positions() == []
    # (a winner's mark there says nothing of that kind, nor does another market's or another side's)
    for key, mark, there in ((KEY1, {"at": NOW, "tx": "0x1"}, 1), ("live:redeemed:101:2:1012", {"at": NOW, "lost": True}, 1), ("live:redeemed:1011:1:7", {"at": NOW, "lost": True}, 1),
                             (KEY1, "lost", 1), (KEY1, {"at": NOW, "lost": True}, 0)):
        bot.store.delete_keys([k for k, _ in bot.store.items("live:redeemed:")])
        bot.store.put(key, mark)
        assert len(bot.live_unrecorded_positions()) == there, (key, mark)


async def its_own_key_goes_on():
    """What was begun while the list did not have it — a redeem out, one reverted, one booked — goes on when it is listed again."""
    tokens, sent = ADDR["CONDITIONAL_TOKENS"], "live:redeem-sent:101:1:1011"
    row = dict(ROW)

    async def back():
        bot, node = await told(moved=False)
        bot.live.api.markets["101"], node.payouts[(tokens, COND)] = WON(), [1, 0]
        return bot, node
    # reverted: its hour, and then once more under the same key
    bot, node = await back()
    plain = node.send

    def reverted(params):
        kept = dict(node.balances)
        tx_hash = plain(params)
        node.balances = kept
        node.receipts[tx_hash].update(status="0x0", logs=[])
        return tx_hash
    node.send = reverted
    with node:
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and list(bot.live_redeem_failed) == [KEY1] and len(node.sent) == 1
        node.send, bot.live.api.positions_rows = plain, [row]
        assert await bot.live_redeem(NOW + 41 * MIN) == [] and bot.live_redeem_last["counts"] == {"waiting": 1} and len(node.sent) == 1
        bot.live_redeem_failed[KEY1] -= bot.LIVE_REDEEM_RETRY_SECONDS + 1
        assert len(await bot.live_redeem(NOW + 110 * MIN)) == 1 and bot.store.get(KEY1) and not bot.store.get("live:redeemed:101:1") and len(node.sent) == 2
        assert await bot.live_redeem(NOW + 120 * MIN) == [] and bot.live_redeem_last["counts"] == {"kept": 1} and len(node.sent) == 2
    # out, no receipt yet: nothing beside it; then booked by its receipt, in the same round's words
    bot, node = await back()
    bot.store.put(sent, {"at": NOW + 39 * MIN, "tx": "0x5", "amount": str(100 * WEI), "title": "x", "outcome": "Up"})
    bot.live.api.positions_rows = [row]
    with node:
        assert await bot.live_redeem(NOW + 40 * MIN) == [] and bot.live_redeem_last["counts"] == {"sent": 1} and not node.sent
        node.receipts["0x5"] = {"blockNumber": "0x10", "status": "0x1", "logs": [], "gasUsed": "0x1", "effectiveGasPrice": "0x1"}
        assert len(await bot.live_redeem(NOW + 41 * MIN)) == 1 and bot.live_redeem_last["counts"] == {"redeemed": 1} and not node.sent
    # nothing of its own: the listed key, as ever — and where that has a mark, that mark
    bot, node = await back()
    bot.live.api.positions_rows = [row]
    with node:
        assert len(await bot.live_redeem(NOW + 40 * MIN)) == 1 and bot.store.get("live:redeemed:101:1") and not bot.store.get(KEY1)
        bot.live_redeem_failed[KEY1] = time.monotonic()
        assert await bot.live_redeem(NOW + 41 * MIN) == [] and bot.live_redeem_last["counts"] == {"kept": 1} and len(node.sent) == 1


async def none_holds_another():
    tokens = ADDR["CONDITIONAL_TOKENS"]
    # a look that raises: said once an hour; the listed winner is redeemed and the rest of the minute's check done all the same
    bot, node = await bought(moved=False)
    bot.live.api.markets["101"], node.payouts[(tokens, COND)] = WON(), [1, 0]

    def broken(*a, **k):
        raise KeyError("slug")
    bot.live_unlisted_held = broken
    with node:
        for i in range(40, 45):
            await minute(bot, NOW + i * MIN)
            await bot.live_redeem(NOW + i * MIN)
        assert len(node.sent) == 1 and bot.live_redeem_last["counts"] == {"kept": 1} and bot.live_positions[0] == [ROW] and bot.live_murky == {}
        assert [e.split(" ", 2)[2] for e in bot.live_errors] == ["核对 Predict 没列出的持仓出错，这次跳过：'slug'"], bot.live_errors
        bot.live_unlisted_noted -= 3601
        await minute(bot, NOW + 45 * MIN)
        assert len(bot.live_errors) == 2
        # ...by a redeem round as well, which goes on without it
        bot.live_unlisted_noted -= 3601
        assert await bot.live_redeem(NOW + 46 * MIN) == [] and bot.live_redeem_last["counts"] == {"kept": 1}, bot.live_redeem_last
        assert len(bot.live_errors) == 3 and bot.live_errors[-1].endswith("核对 Predict 没列出的持仓出错，这次跳过：'slug'"), bot.live_errors
        # ...the telling of them included: the round's own bookkeeping, behind it, is done
        del bot.live_unlisted_held
        bot.live_unlisted_tell, bot.live_unlisted_noted = broken, bot.live_unlisted_noted - 3601
        bot.live_redeem_last = {}
        assert await bot.live_redeem(NOW + 47 * MIN) == [] and bot.live_redeem_last["counts"] == {"kept": 1} and len(bot.live_errors) == 4, bot.live_errors
    # the listed ones first: their redeems wait for no question about these
    bot, node = await bought(moved=False)
    more(bot, 12, status="settled", payout=1.0, settled=NOW + MIN)
    bot.live.api.markets["101"], node.payouts[(tokens, COND)] = WON(), [1, 0]
    order, read, send = [], node.read, node.send
    node.read, node.send = (lambda params: order.append("read") or read(params)), (lambda params: order.append("sent") or send(params))
    with node:
        assert len(await bot.live_redeem(NOW + 40 * MIN)) == 1 and order[0] == "sent" and len(order) == 13, order
    # one whose read fails for good, told or not, and a winner after it: the winner's turn comes with the next round
    for first in (True, False):
        bot, node = await told()
        other, = more(bot, 1, status="settled", payout=1.0, settled=NOW + MIN)
        if not first:
            bot.live_unlisted_put(KEY1, None)
        node.balances[(tokens, other)], node.conditions[1000] = 100 * WEI, "0x" + word(1000)
        node.payouts[(tokens, "0x" + word(1000))] = [1, 0]
        plain = bot.live_unlisted_read

        async def fails(h):
            if h["key"] == KEY1:
                raise m.RemoteError("RPC 错误：execution reverted")
            return await plain(h)
        bot.live_unlisted_read = fails
        with node:
            done = [line for i in (1, 2, 3) for line in await bot.live_redeem(NOW + (20 + 10 * i) * MIN)]
            assert len(done) == 1 and bot.live_redeem_last["counts"] == {"unread": 1}, (done, bot.live_redeem_last)
    # ...the minute's look: the others a minute on
    bot, node = await bought()
    other, = more(bot, 1)
    node.balances[(tokens, other)] = 100 * WEI
    plain = bot.live_unlisted_read
    bot.live_unlisted_read = fails
    with node:
        for i in (1, 6, 7):
            await look(bot, NOW + i * MIN)
        assert len(said(bot, "📦")) == 1 and [k for k, _ in bot.store.items("live:unlisted:")] == [f"live:unlisted:1000:1:{other}"]


async def once_a_day():
    """Predict's list shows it for a minute now and then: told once, not each time it goes missing again; a day on, once more."""
    bot, node = await told()
    with node:
        for i in range(8, 24 * 60 + 7):
            await look(bot, NOW + i * MIN, [dict(ROW)] if i % 12 == 0 else [])
            assert bool(bot.live_unlisted_lines()) is (i % 12 == 0 and False or i % 12 >= 6 or i < 12), i
        assert len(said(bot)) == 1
        for i in range(24 * 60 + 7, 24 * 60 + 40):
            await look(bot, NOW + i * MIN, [dict(ROW)] if i % 12 == 0 else [])
        assert len(said(bot)) == 2, said(bot)


async def found_by_a_round():
    """A settled winner the list does not have, no result on the legacy contracts yet: told of as well, and kept past its record's two weeks."""
    tokens = ADDR["CONDITIONAL_TOKENS"]
    for moved, rounds in ((True, 1), (False, 3)):
        bot, node = await bought(moved=moved)
        bot.live.api.positions_rows = []
        bot.sim_trades()[f"{SLUG}|up|吃"].update(status="settled", payout=1.0, settled=NOW + MIN)
        with node:
            for at in range(10, 11 + 10 * rounds):  # (as long as for an open one; the minute's look, between the rounds, leaves it to them)
                if at % 10 == 0:
                    assert not bot.live_unlisted_lines() and await bot.live_redeem(NOW + at * MIN) == [] and bot.live_redeem_last["counts"] == {"open": 1}, at
                assert not said(bot)
                await look(bot, NOW + at * MIN)
            assert len(bot.live_unlisted_lines()) == len(said(bot, "涨 100 份")) == 1
            (key, note), = bot.live_unlisted_notes().items()
            bot.live_unlisted_put(key, {**note, "told": 0})  # (as while no chat could be given it) /live redeem check sends nothing
            assert "涨 100 份" in await bot.live_redeem_report(NOW + (12 + 10 * rounds) * MIN)
            await bot.drain_deliveries()
            assert len(said(bot)) == 1 and not bot.live_unlisted_notes()[key]["told"], said(bot)
            bot.live_unlisted_put(key, note)
            for at in (20 * m.DAY_MS, 20 * m.DAY_MS + MIN):
                await look(bot, NOW + at)
                assert await bot.live_redeem(NOW + at) == [] and bot.live_redeem_last["counts"] == {"open": 1}
            node.payouts[(tokens, COND)] = [1, 0]
            assert len(await bot.live_redeem(NOW + 20 * m.DAY_MS + 10 * MIN)) == 1


async def chain_word():
    """Chain.outcome_payout: nothing asked but the condition's own contract, a split outcome's parts added, the parts read until they are the
    whole; what does not add up and a short answer refused."""
    bot, node = await bought()
    chain, tokens = bot.live.chain, ADDR["YIELD_BEARING_NEG_RISK_CONDITIONAL_TOKENS"]

    async def says(index_set, parts=None, condition=COND):
        if parts is not None:
            node.payouts[(tokens, COND)] = parts
        node.calls.clear()
        answer = await chain.outcome_payout(condition, index_set, True, True)
        assert {to for _, to in node.calls} == {tokens} and node.calls[0][0] == "whole" and {name for name, _ in node.calls[1:]} <= {"part"}
        return answer, len(node.calls) - 1

    async def refused(words, parts, read):
        node.payouts[(tokens, COND)], plain, node.read = parts, node.read, read
        try:
            await chain.outcome_payout(COND, 1, True, True)
        except m.RemoteError as error:
            assert words in str(error), error
        else:
            raise AssertionError(words)
        finally:
            node.read = plain
    with node:
        assert await says(1) == ((0, 0), 0)
        assert await says(1, [3, 7]) == ((3, 10), 2) and await says(2, condition=COND[2:]) == ((7, 10), 2) and await says(3) == ((10, 10), 2)
        assert await says(1, [1, 0]) == ((1, 1), 1) and await says(2) == ((0, 1), 1)  # (the first part is the whole: the second is 0)
        assert await says(1, [0, 1]) == ((0, 1), 2) and await says(2) == ((1, 1), 2) and await says(4, [0, 0, 1]) == ((1, 1), 3)
        plain = node.read
        answer = lambda whole=None, part=None: lambda params: {WHOLE: whole, PART: part}[params[0]["data"][:10]] or plain(params)
        await refused("不足一个字", [1, 0], answer(whole="0x"))
        await refused("不足一个字", [1, 0], answer(part="0x"))
        await refused("对不上", [1, 0], answer(part="0x" + word(0)))
        await refused("对不上", [1, 0], answer(part="0x" + word(2)))  # (more than the whole)
        await refused("对不上", [0, 0, 1], answer(part="0x" + word(0)))


async def run():
    for check in (told_and_collected, exactly, what_the_chain_says, lost_or_split, its_end_is_told, first_in_the_check, over_a_restart, not_moved, moved_along, by_hand_or_new, node_down, each_its_turn, no_step_waits, the_gates, chain_word,
                  two_nodes, by_any_name, one_zero, two_on_one_side, whose_mark, its_failure_waits, another_redeem_fails, listed_again, its_time_starts_anew, rounds_alone, lost_meanwhile, its_own_key_goes_on, none_holds_another, once_a_day,
                  found_by_a_round):
        await check()
        print("ok", check.__name__)
    m.PROTOCOLS.clear()


asyncio.run(run())
print("MOVED_HOLDING_OK")
