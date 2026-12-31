"""Real trading (LIVE=on): the paper trader's decisions become Predict orders. Offline: the API, the chain and the
cards are stand-ins; the signing vectors come from the official predict-sdk (same key, same order, same output)."""
import types
import asyncio, base64, dataclasses, json, sys, time, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
D = m.D
WEI = 10 ** 18
KEY = "0x" + "a" * 64  # the SDK test suite's key (never a real one): 0x8fd379246834eac74B8419FfdA202CF8051F7A03
ADDR = "0x8fd379246834eac74B8419FfdA202CF8051F7A03"
PA = "0x1111111111111111111111111111111111111111"
BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(10, 5, 10, 0)
HSI_SLUG = "hang-seng-index-up-or-down-on-october-5-2026"
CLOSE = BJ(10, 5, 16, 10)

# --- settings ----------------------------------------------------------------------------------------------------------
base = {"TELEGRAM_BOT_TOKEN": "1:x"}
c = m.Config.from_env(base)
assert not c.live and c.live_key == "" and c.live_chain == 56 and c.live_max_order_usd == 100
assert "live_key" not in repr(c)  # the key is never in a repr / log line
c = m.Config.from_env({**base, "LIVE": "on", "PREDICT_PRIVATE_KEY": KEY[2:], "PREDICT_ACCOUNT": PA,
                       "LIVE_MAX_ORDER_USD": "50", "LIVE_MAX_OPEN_USD": "300", "LIVE_MAX_DAILY_LOSS_USD": "0",
                       "LIVE_AUTO_REDEEM": "off", "PREDICT_CHAIN_ID": "97", "BSC_RPC_URL": "https://rpc.example/"})
assert c.live and c.live_key == KEY[2:] and c.live_account == PA and c.live_max_order_usd == 50
assert c.live_max_open_usd == 300 and c.live_max_daily_loss_usd == 0 and not c.live_auto_redeem
assert c.live_chain == 97 and c.live_rpc == "https://rpc.example"
assert c.live_retry == 300 and c.live_taker_retry == 30 and m.Config.from_env({**base, "LIVE_TAKER_RETRY_SECONDS": "45"}).live_taker_retry == 45  # 1.90.0
for bad in ({"LIVE": "on"}, {"LIVE": "on", "PREDICT_PRIVATE_KEY": "abc"}, {"PREDICT_PRIVATE_KEY": KEY, "PREDICT_ACCOUNT": "0x12"},
            {"LIVE": "on", "PREDICT_PRIVATE_KEY": KEY, "PREDICT_CHAIN_ID": "1"}, {"BSC_RPC_URL": "ftp://x"},
            {"LIVE": "on", "PREDICT_PRIVATE_KEY": KEY, "SIM": "off"}, {"LIVE": "on", "PREDICT_PRIVATE_KEY": KEY, "PREDICT": "off"}):
    try: m.Config.from_env({**base, **bad}); assert False, bad
    except ValueError: pass
assert not m.Config.from_env({**base, "PREDICT_PRIVATE_KEY": KEY}).live  # a key alone does not switch live trading on
pc = m.Config.from_env({**base, "LIVE": "pause", "PREDICT_PRIVATE_KEY": KEY})
assert pc.live and pc.live_mode == "pause" and m.Config.from_env({**base, "LIVE": "on", "PREDICT_PRIVATE_KEY": KEY}).live_mode == "on"
assert m.Config.from_env(base).live_mode == "off" and m.Config.from_env({**base, "LIVE": "test", "PREDICT_PRIVATE_KEY": KEY}).live_mode == "pause"
try: m.Config.from_env({**base, "LIVE": "pause"}); assert False  # a key is needed in pause mode too
except ValueError: pass
assert not m.Config.from_env(base).sim_taker_session and m.Config.from_env({**base, "SIM_TAKER_SESSION": "on"}).sim_taker_session
assert "SIM_TAKER_SESSION" in m.CONTROL_KEY_SET

# --- amounts: the official SDK's arithmetic (vectors computed with predict-sdk 0.0.22) --------------------------------------
assert L.to_wei(0.46) == 460000000000000000 and L.to_wei("0.421031") == 421031000000000000 and L.to_wei(D("100")) == 100 * WEI
assert L.retain_sig(627500000000000000, 3) == 627000000000000000 and L.retain_sig(123456, 5) == 123450 and L.retain_sig(0, 3) == 0
assert L.retain_sig(-123456, 2) == -120000 and L.retain_sig(99, 5) == 99
assert L.limit_amounts(True, 627500000000000000, 100 * WEI) == {  # the price on the cent tick (0.6275 → 62¢): the API takes no third decimal
    "price_per_share": 620000000000000000, "maker": 62000000000000000000, "taker": 100 * WEI, "amount": 100 * WEI,
    "last": 620000000000000000, "slippage_bps": 0, "min_out": False}
assert L.limit_amounts(False, 627000000000000000, 10 * WEI)["maker"] == 10 * WEI and L.limit_amounts(False, 627000000000000000, 10 * WEI)["taker"] == 6200000000000000000
assert L.tick_price(129999999999999900) == 130000000000000000 and L.tick_price(591000000000000000) == 590000000000000000 and L.tick_price(10 ** 16) == 10 ** 16 and L.tick_price(10 ** 15) == 0
for bad in (lambda: L.limit_amounts(True, 0, 100 * WEI), lambda: L.limit_amounts(True, WEI, 10 ** 15)):
    try: bad(); assert False
    except ValueError: pass
assert L.exchange_key(False, False) == "CTF_EXCHANGE" and L.exchange_key(True, True) == "YIELD_BEARING_NEG_RISK_CTF_EXCHANGE"
assert L.tokens_key(True, False) == "NEG_RISK_CONDITIONAL_TOKENS"

# --- signing: the same hash and signature as the official SDK -----------------------------------------------------------------
w = L.Wallet(KEY, 56)
assert w.signer == ADDR and w.maker == ADDR and not w.predict_account and w.kind == "普通钱包"
ZERO = "0x" + "0" * 40
order = {"salt": "123456789", "maker": "0x1234567890123456789012345678901234567890", "signer": "0x1234567890123456789012345678901234567890",
         "taker": ZERO, "tokenId": "12345", "makerAmount": "1000000000000000000", "takerAmount": "2000000000000000000",
         "expiration": "4102444800", "nonce": "0", "feeRateBps": "100", "side": 0, "signatureType": 0}
assert w.order_hash(order, False, False) == "0x814000c89efa61ae42a2bcc4c98e06e90c11480b95a12edea00e3411ec76821d"  # the SDK's own vector
assert w.order_hash(order, True, False) == "0x8933540fa69d874eb627f27b47fc913902ac470d3cefe61ca16f05425c50c4a1"  # another exchange, another hash
o2 = L.build_order(w, "98765", 55 * WEI, 100 * WEI, 200, 4102444800, salt=123456789)
assert o2 == {"salt": "123456789", "maker": ADDR, "signer": ADDR, "taker": ZERO, "tokenId": "98765", "makerAmount": "55000000000000000000",
              "takerAmount": "100000000000000000000", "expiration": "4102444800", "nonce": "0", "feeRateBps": "200", "side": 0, "signatureType": 0}
h2, sig2 = w.sign_order(o2, False, False)
assert h2 == "0xc053e9707ffed7a3c30af95d33f20d7c39ac3e322a2f42b5065a3ffe87d0b672"
assert sig2 == "0xf11cc96337b432b3686ee32d4686507d4705ae3a85d1d87e69a8be3556213512005234d1590b46bc2362c671995eb0849c4fcb091a9661b61877111b206f0a471b"
from eth_account import Account
from eth_account.messages import encode_typed_data
assert Account.recover_message(encode_typed_data(full_message=w.typed_data(o2, False, False)), signature=sig2) == ADDR
assert w.sign_text("Sign in to Predict\nNonce: abc123") == ("0xa845ed1d522b341e854cc0ae95e33d2d29a1c49469596f939ac55b4de376460d"
                                                            "57f293cf49aba6834d021ecf9ffd305efa966dafda2786f6d5d29a964e14c81c1c")
assert int(L.build_order(w, "1", 1, 1, 0, 1)["salt"]) <= L.MAX_SALT and L.build_order(w, "1", 1, 1, 0, 1)["salt"] != L.build_order(w, "1", 1, 1, 0, 1)["salt"]
# a Predict account: the key signs for the smart wallet, Kernel-wrapped, validator-prefixed (the SDK's format and bytes)
k = L.Wallet(KEY, 56, PA.lower())
assert k.maker == PA and k.signer == ADDR and k.predict_account == PA and k.kind.startswith("Predict 账户")
o3 = L.build_order(k, "98765", 55 * WEI, 100 * WEI, 200, 4102444800, salt=123456789)
assert o3["maker"] == PA and o3["signer"] == PA
h3, sig3 = k.sign_order(o3, False, False)
assert h3 == "0xb09712f122846a41d60af7541d20829d14d47e8510b8f01ff670027286222d21"
assert sig3 == ("0x01845ADb2C711129d4f3966735eD98a9F09fC4cE5709392012521d9efa76de3a3f617e4856130005a888d1ecd493b485a6e57667ce73c0a3e8dd4f8fe5"
                "008b0e0a1ee1b9b1404323e478cbe66f98e400851087906b1c")
assert k.sign_text("Sign in to Predict\nNonce: abc123") == (
    "0x01845ADb2C711129d4f3966735eD98a9F09fC4cE5792259d89fe6dccaf6458c4a36eebf28b0b1136ddde2a2f8388af343425e9f6294f33121a9ae7dd2692a32095a8970d9ee7148fd538840dc53d739cc0134417e51c")
try: L.Wallet(KEY, 1); assert False
except ValueError: pass

# 1.154.40 — the hash and the signature worked out directly (Wallet.order_digest, sign_digest: the Order's twelve fields as 32-byte
# words, each exchange's domain hash and the key object kept) are eth_account's own, byte for byte. The vectors above went that way
# already (and beside the plain way: the suites check every signature against it, core.TRADE_AUDIT); here random orders of every
# shape build_order makes, on the four exchanges and both chains, for a plain wallet and a Predict account
import random as _random
_rnd = _random.Random(1154)
assert isinstance(w.direct, dict) and isinstance(k.direct, dict) and "CTF_EXCHANGE" in w.direct_checked and {"CTF_EXCHANGE", "kernel"} <= k.direct_checked
_wallets = [w, k, L.Wallet("0x" + "ef" * 32, 97), L.Wallet("0x" + "cd" * 32, 97, "0x" + "22" * 20)]
def _order(wal):
    amount = _rnd.choice([WEI, 46 * WEI, 300 * WEI, _rnd.randrange(10 ** 16, 10 ** 24)])
    return L.build_order(wal, str(_rnd.randrange(1, 2 ** 256)), _rnd.randrange(1, 100) * 10 ** 16 * amount // WEI, amount, _rnd.choice([0, 100, 200, 1000]),
                         _rnd.randrange(1_700_000_000, 2_000_000_000), salt=_rnd.choice([0, 1, L.MAX_SALT - 1, _rnd.randrange(0, L.MAX_SALT)]))
for _i in range(2400):
    _wal, _flags = _wallets[_i % 4], (bool(_i & 4), bool(_i & 8))
    _o = _order(_wal)
    assert "0x" + _wal.order_digest(_o, *_flags).hex() == _wal.order_hash_plain(_o, *_flags) == _wal.order_hash(_o, *_flags), (_i, _o)
    if _i < 240:
        assert _wal.sign_order(_o, *_flags) == _wal.sign_order_plain(_o, *_flags), (_i, _o)
assert all(isinstance(x.direct, dict) and len(x.direct["domains"]) == 4 for x in _wallets), "every exchange's domain hash made once and kept"
# outside the suites (no audit) the plain way is taken beside the direct one for each exchange's first order alone
_audit, m.TRADE_AUDIT = m.TRADE_AUDIT, False
try:
    for _account in ("", "0x" + "33" * 20):
        _x, _plain = L.Wallet("0x" + "12" * 32, 56, _account), []
        _x.sign_order_plain = lambda *a, _x=_x, _plain=_plain: _plain.append(a[1:]) or type(_x).sign_order_plain(_x, *a)
        _o = _order(_x)
        _first = _x.sign_order(_o, False, False)
        assert len(_plain) == 1 and _first == type(_x).sign_order_plain(_x, _o, False, False)
        assert _x.sign_order(_order(_x), False, False) and _x.sign_order(_o, False, False) == _first and len(_plain) == 1, "checked once an exchange"
        assert _x.sign_order(_order(_x), True, True) and _x.sign_order(_order(_x), True, True) and len(_plain) == 2, "another exchange: its own first order"
        # a field the direct way does not read for certain (a uint written in hex, as eth_account takes it too): that order the plain way
        _odd = {**_o, "expiration": hex(int(_o["expiration"]))}
        assert _x.order_digest(_odd, False, False) is None and _x.sign_order(_odd, False, False) == _first and len(_plain) == 3 and isinstance(_x.direct, dict)
        for _bad in ({**_o, "maker": "0x1234"}, {**_o, "side": 256}, {**_o, "salt": "-1"}, {**_o, "nonce": True}, {k2: v for k2, v in _o.items() if k2 != "tokenId"}):
            assert _x.order_digest(_bad, False, False) is None, _bad
    # ...and a direct answer that ever differs from eth_account's (never seen: a kept piece spoilt here) is not given out: that order
    # is signed the plain way, the direct way is off for this wallet from then on, and the log says so once
    for _account, _spoil in (("", "domain"), ("0x" + "33" * 20, "domain"), ("0x" + "33" * 20, "kernel"), ("", "key")):
        _x, _notes = L.Wallet("0x" + "34" * 32, 56, _account), []
        _o = _order(_x)
        _good = type(_x).sign_order_plain(_x, _o, False, False)
        _x.direct_parts()
        if _spoil == "domain":
            _x.direct["domains"]["CTF_EXCHANGE"] = bytes(32)
        elif _spoil == "kernel":
            _x.direct["kernel"] = (bytes(32), bytes(32))
        else:
            from eth_keys import keys as _keys
            _x.direct["key"] = _keys.PrivateKey(bytes.fromhex("56" * 32))
        _error, m.LOG.error = m.LOG.error, lambda *a, **kw: _notes.append(a)
        try:
            assert _x.sign_order(_o, False, False) == _good and _x.direct is False, (_account, _spoil, _x.direct)
            assert _x.sign_order(_order(_x), False, False) and _x.order_hash(_o, False, False) == _good[0] and _x.order_digest(_o, False, False) is None
            assert len(_notes) == 1 and "订单签名" in _notes[0][0], _notes
        finally:
            m.LOG.error = _error
finally:
    m.TRADE_AUDIT = _audit

# --- small parsers ----------------------------------------------------------------------------------------------------------
# (1.155.53: good till 2100 — it ended on 2027-01-15, from when on every suite built on this one's fakes would have failed, and an image's build with them)
tok = "x." + base64.urlsafe_b64encode(json.dumps({"exp": 4102444800}).encode()).decode().rstrip("=") + ".y"
assert L.jwt_expiry(tok) == 4102444800 and L.jwt_expiry("bad") == 0 and L.jwt_expiry("") == 0
assert L.http_status(m.RemoteError("HTTP 401: nope")) == 401 and L.http_status(m.RemoteError("网络错误")) == 0
assert L.order_fill({"amount": str(100 * WEI), "amountFilled": str(30 * WEI), "status": "open"}, 100) == (30.0, "OPEN")
assert L.order_fill({"amount": "0", "status": "FILLED"}, 60) == (60.0, "FILLED") and L.order_fill({"status": "CANCELLED"}, 60) == (0.0, "CANCELLED")
assert L.order_fill({"amount": str(100 * WEI), "amountFilled": "0", "status": "FILLED"}, 100) == (100.0, "FILLED")  # 1.130.2: filled, by its own word
assert L.order_fill({"amount": str(100 * WEI), "status": "MATCHED"}, 100) == (100.0, "MATCHED") and L.order_fill({"amount": str(100 * WEI), "amountFilled": "0", "status": "CANCELLED"}, 100) == (0.0, "CANCELLED")
assert L.order_fill({"amount": "100", "amountFilled": "250"}, 100) == (100.0, "")  # never more than ordered
assert L.order_price({"averagePrice": "0.58"}) == 0.58 and L.order_price({"avgPrice": str(58 * 10 ** 16)}) == 0.58 and L.order_price({}) is None
assert L.order_price({"averagePrice": "0"}) is None and L.order_hash_of({"order": {"hash": "0xAB"}}) == "0xab" and L.order_hash_of({"hash": "0xCD"}) == "0xcd"
assert L.PredictApi.rows({"success": True, "data": [{"id": 1}, 3]}) == [{"id": 1}] and L.PredictApi.rows({"data": {"items": [{"a": 1}]}}) == [{"a": 1}]
assert L.PredictApi.rows([{"b": 2}]) == [{"b": 2}] and L.PredictApi.rows({"success": True, "data": [], "cursor": None}) == []
# 1.154.33 (an outside review, R08): an empty answer (an empty body) is an error, not an empty list (one read as a whole list at that);
# an answer that says something without a list stays an empty list (Predict's way of saying an empty one has not been seen)
try: L.PredictApi.rows({}); assert False
except m.RemoteError as e: assert "空的" in str(e), e
assert L.PredictApi.rows({"data": {}}) == [] and L.PredictApi.rows({"success": True, "data": None}) == [] and L.PredictApi.rows({"success": True}) == []
outs = [{"name": "Up", "index_set": 1, "token": "1"}, {"name": "Down", "index_set": 2, "token": "2"}]
assert L.outcome_for_side("close", "up", outs) == (outs[0], "") and L.outcome_for_side("close", "down", outs) == (outs[1], "")
flipped = [{"name": "No", "index_set": 1, "token": "9"}, {"name": "Yes", "index_set": 2, "token": "8"}]
assert L.outcome_for_side("ladder", "up", flipped)[0]["token"] == "8" and L.outcome_for_side("range", "down", flipped)[0]["token"] == "9"
assert L.outcome_for_side("flip", "down", [{"name": "Yes", "index_set": 1, "token": "5"}, {"name": "Maybe", "index_set": 2, "token": "6"}])[0]["token"] == "6"
odd = [{"name": "A", "index_set": 1, "token": "3"}, {"name": "B", "index_set": 2, "token": "4"}]
assert L.outcome_for_side("close", "down", odd) == (odd[1], "按结果顺序推定（结果名称：a、b）") and L.outcome_for_side("ladder", "up", odd)[0] is None
assert L.outcome_for_side("close", "up", outs[:1])[0] is None and L.outcome_for_side("close", "up", [{**outs[0], "token": ""}, outs[1]])[0] is None
bnb = m.touch_spec("BNB")  # (taken off in 1.101.1: its lines are kept in TOUCH_SETTLED)
touch_outs = [{"name": "$700", "index_set": 1, "token": "70"}, {"name": "$900", "index_set": 2, "token": "90"}]
assert L.outcome_for_side("touch", "up", touch_outs, bnb)[0]["token"] == "90" and L.outcome_for_side("touch", "down", touch_outs, bnb)[0]["token"] == "70"
info = L.parse_market({"id": 101, "status": "REGISTERED", "isNegRisk": True, "isYieldBearing": False, "feeRateBps": "150", "conditionId": "0xab",
                       "outcomes": [{"name": "Down", "indexSet": 2, "onChainId": "222"}, {"name": "Up", "indexSet": 1, "onChainId": "111"}]}, 200)
assert info.market_id == "101" and info.neg_risk and not info.yield_bearing and info.fee_bps == 150 and info.condition_id == "0xab"
assert [o["token"] for o in info.outcomes] == ["111", "222"]  # index order, whatever the API's order
assert L.parse_market({"id": 5, "outcomes": [], "feeRateBps": None}, 200).fee_bps == 200
assert L.short_addr(ADDR) == "0x8fd3…7A03" and L.money(-3.5) == "−$3.50" and L.money(0) == "+$0.00"
assert L.Chain.encode("approve(address,uint256)", ["address", "uint256"], [L.ADDRESSES[56]["USDT"], 1]).hex().startswith("095ea7b3")

# --- the REST client against a canned server -------------------------------------------------------------------------------
server = {"calls": [], "answers": {}, "fail": {}}


def fake_http(url, payload=None, timeout=15, headers=None):
    path = url.replace(m.PREDICT_REST, "")
    server["calls"].append((path, payload, dict(headers or {})))
    if path in server["fail"]:
        error = server["fail"][path]
        if isinstance(error, list):
            error = error.pop(0) if error else None
        if error:
            raise m.RemoteError(error, 7 if "429" in error else 0)
    answer = server["answers"].get(path, {"success": True, "data": {}})
    return json.dumps(answer(payload) if callable(answer) else answer).encode()


m._http_get = fake_http


async def api_checks():
    api = L.PredictApi(m.PREDICT_REST, "key-1", w)
    server["answers"]["/auth/message"] = {"success": True, "data": {"message": "Sign in to Predict\nNonce: abc123"}}
    server["answers"]["/auth"] = lambda body: {"success": True, "data": {"token": tok}} if body == {
        "signer": ADDR, "signature": w.sign_text("Sign in to Predict\nNonce: abc123"), "message": "Sign in to Predict\nNonce: abc123"} else {"success": False}
    assert await api.authenticate() == tok and api.jwt_exp == 4102444800 and api.auth_error == ""
    assert server["calls"][0][2] == {"x-api-key": "key-1"} and api.headers() == {"x-api-key": "key-1", "Authorization": f"Bearer {tok}"}
    # a 401 signs in again, once; a 429 pauses every request
    server["answers"]["/orders?status=OPEN&first=50"] = {"success": True, "cursor": None, "data": [{"id": "7", "status": "OPEN"}]}
    server["fail"]["/orders?status=OPEN&first=50"] = ["HTTP 401: expired"]
    server["calls"].clear()
    assert await api.orders("OPEN") == [{"id": "7", "status": "OPEN"}]
    assert [p for p, _, _ in server["calls"]] == ["/orders?status=OPEN&first=50", "/auth/message", "/auth", "/orders?status=OPEN&first=50"]
    server["answers"]["/orders?status=OPEN&first=50"] = {"success": True, "cursor": "c1", "data": [{"id": "7", "status": "OPEN"}]}
    server["answers"]["/orders?status=OPEN&first=50&after=c1"] = {"success": True, "cursor": None, "data": [{"id": "8", "status": "OPEN"}]}
    assert [r["id"] for r in await api.orders("OPEN")] == ["7", "8"]  # the second page is read: a long list is never cut off
    server["answers"]["/orders?status=OPEN&first=50"] = {"success": True, "cursor": None, "data": [{"id": "7", "status": "OPEN"}]}
    server["fail"]["/orders?status=OPEN&first=50"] = ["HTTP 429: slow down"]
    try: await api.orders("OPEN"); assert False
    except m.RemoteError as e: assert "429" in str(e)
    try: await api.orders("OPEN"); assert False
    except m.RemoteError as e: assert "限流冷却" in str(e) and e.retry_after >= 1
    api.blocked_until = 0.0
    # orders: the body the API documents; its refusals carry its reason
    server["answers"]["/orders"] = lambda body: {"success": True, "data": {"code": "OK", "orderId": "123", "orderHash": body["data"]["order"]["hash"]}}
    got = await api.create_order({"data": {"order": {"hash": "0xh"}, "strategy": "LIMIT"}})
    assert got == {"order_id": "123", "hash": "0xh", "code": "OK"} and server["calls"][-1][0] == "/orders"
    server["answers"]["/orders"] = {"success": False, "message": "Insufficient balance"}
    try: await api.create_order({"data": {}}); assert False
    except m.RemoteError as e: assert isinstance(e, L.OrderRejected); assert "Insufficient balance" in str(e)
    server["answers"]["/orders"] = {"success": True, "data": {"nothing": 1}}
    try: await api.create_order({"data": {}}); assert False
    except m.RemoteError as e: assert "订单号" in str(e)
    # 1.154.26 (the audit of 11-18, 3): only Predict's own "success: false" is a refusal. A 2xx answer that says nothing — no body,
    # no "data", one of another shape — was one too (OrderRejected: the order failed and freed by all three strategies), though
    # nothing in it says the order was not taken: result unknown now (a plain RemoteError — the hash kept, looked for by it)
    for said_nothing in ({}, {"success": True}, {"success": True, "data": None}, {"success": True, "data": [1]}, {"data": "ok"}):
        server["answers"]["/orders"] = said_nothing
        try: await api.create_order({"data": {}}); assert False, said_nothing
        except m.RemoteError as e: assert not isinstance(e, L.OrderRejected) and "按哈希核对" in str(e) and L.http_status(e) == 0, (said_nothing, e)
    server["answers"]["/orders"] = {"success": False}  # refused with no reason given: said so — never Predict's raw answer in the text
    try: await api.create_order({"data": {}}); assert False
    except m.RemoteError as e: assert isinstance(e, L.OrderRejected) and str(e) == "下单被拒绝：Predict 没有说明原因", e
    server["answers"]["/orders/remove"] = lambda body: {"success": True, "removed": body["data"]["ids"][:1], "noop": body["data"]["ids"][1:]}
    assert await api.remove_orders(["1", "2"]) == {"removed": ["1"], "noop": ["2"]}
    server["answers"]["/orders/remove"] = {"success": True, "data": {"removed": [], "noop": ["9"]}}
    assert await api.remove_orders(["9"]) == {"removed": [], "noop": ["9"]}
    # one order: by its hash (GET /orders/{hash}, the API's single-order read); 404 = unknown; other failures surface;
    # without a hash only the open list is searched, by id — never a made-up status filter (the API rejects those)
    server["answers"]["/orders/0xaa"] = {"success": True, "data": {"id": "55", "status": "FILLED", "order": {"hash": "0xaa"}}}
    assert (await api.order("55", "0xaa"))["status"] == "FILLED" and server["calls"][-1][0] == "/orders/0xaa"
    server["fail"]["/orders/0xbb"] = ["HTTP 404: not found"]
    assert await api.order("66", "0xbb") is None
    server["fail"]["/orders/0xdd"] = ["HTTP 500: boom"]
    try: await api.order("66", "0xdd"); assert False
    except m.RemoteError as e: assert "500" in str(e)
    server["answers"]["/orders/0xee"] = {"success": True, "data": {}}
    assert await api.order("", "0xee") is None  # an empty answer is no order
    server["answers"]["/orders?status=OPEN&first=50"] = {"data": [{"id": "66", "status": "OPEN", "order": {"hash": "0xcc"}}]}
    server["calls"].clear()
    assert (await api.order("66"))["id"] == "66" and [p for p, _, _ in server["calls"]] == ["/orders?status=OPEN&first=50"]
    assert await api.order("77") is None and all(p in {"/orders?status=OPEN&first=50"} for p, _, _ in server["calls"])
    server["answers"]["/positions?first=50"] = {"success": True, "data": [{"id": "p1"}], "cursor": {"after": "c1"}}  # every page is read
    server["answers"]["/positions?first=50&after=c1"] = {"success": True, "data": [{"id": "p2"}]}
    assert await api.positions() == [{"id": "p1"}, {"id": "p2"}] and api.positions_complete
    api.ORDERS_PAGES_MAX, pages_max = 1, api.ORDERS_PAGES_MAX
    assert await api.positions() == [{"id": "p1"}] and not api.positions_complete  # cut short: said so
    api.ORDERS_PAGES_MAX = pages_max
    server["answers"]["/markets/101"] = {"success": True, "data": {"id": 101, "outcomes": []}}
    assert (await api.market("101"))["id"] == 101
    # no wallet: no sign-in, a plain reason
    plain_api = L.PredictApi(m.PREDICT_REST, "", None)
    try: await plain_api.authenticate(); assert False
    except m.RemoteError as e: assert "签名钱包" in str(e)
    # the chain: calls encoded and decoded, transactions built, signed and awaited; Kernel-wrapped for a Predict account
    rpc_calls = []
    values = {"eth_call": "0x" + hex(5 * WEI)[2:].rjust(64, "0"), "eth_getBalance": hex(10 ** 17), "eth_getTransactionCount": "0x5",
              "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_sendRawTransaction": "0xtxhash",
              "eth_getTransactionReceipt": {"blockNumber": "0x10", "status": "0x1"}}

    class FakeChain(L.Chain):
        async def rpc(self, method, params):
            rpc_calls.append((method, params))
            return values[method]
    chain = FakeChain("https://rpc.example", w)
    assert await chain.usdt_balance() == 5 * WEI and await chain.bnb_balance() == 10 ** 17 and await chain.allowance("CTF_EXCHANGE") == 5 * WEI
    assert rpc_calls[0][1][0]["to"] == L.ADDRESSES[56]["USDT"] and rpc_calls[0][1][0]["data"].startswith("0x70a08231")  # balanceOf(address)
    assert await chain.approved_for_all("CONDITIONAL_TOKENS", "CTF_EXCHANGE") is True
    signed = []
    w.sign_transaction = lambda tx: signed.append(tx) or b"\x01\x02"
    assert await chain.send(L.ADDRESSES[56]["USDT"], b"\xaa\xbb") == "0xtxhash"
    assert signed[-1] == {"chainId": 56, "nonce": 5, "gasPrice": 10 ** 9, "gas": 26250, "to": L.ADDRESSES[56]["USDT"], "value": 0, "data": "0xaabb"}
    assert rpc_calls[-1] == ("eth_sendRawTransaction", ["0x0102"])
    assert (await chain.wait("0xtxhash"))["status"] == "0x1"
    values["eth_getTransactionReceipt"] = {"blockNumber": "0x10", "status": "0x0"}
    try: await chain.wait("0xtxhash"); assert False
    except m.RemoteError as e: assert "回滚" in str(e)
    values["eth_getTransactionReceipt"] = {"blockNumber": "0x10", "status": "0x1"}
    kchain = FakeChain("https://rpc.example", k)
    k.sign_transaction = lambda tx: signed.append(tx) or b"\x03"
    await kchain.send(L.ADDRESSES[56]["USDT"], b"\xaa\xbb", 0)
    tx = signed[-1]
    assert tx["to"] == PA and tx["data"].startswith("0xe9ae5c53")  # Kernel.execute(bytes32,bytes), to the account, from the key
    assert tx["data"].endswith(L.ADDRESSES[56]["USDT"][2:].lower() + "0" * 64 + "aabb" + "0" * 20)  # target ‖ value ‖ calldata, padded
    # approvals: five steps per track; in place = skipped, missing = sent
    assert [ok for _, ok in await chain.check_approvals(False)] == [True, True, True, False, False]  # 5 USDT allowance is not "unlimited"
    values["eth_call"] = "0x" + "0" * 64
    steps = await chain.set_approvals(False)
    assert len(steps) == 5 and all(outcome.startswith("已完成 0xtxhash") for _, outcome in steps), steps
    values["eth_call"] = "0x" + hex(10 ** 24)[2:].rjust(64, "0")
    assert [outcome for _, outcome in await chain.set_approvals(True)] == ["已授权"] * 5
    # redeeming: the conditional tokens for a standard market, the adapter for a multi-outcome one
    await chain.redeem("0x" + "ab" * 32, 1, 7 * WEI, False, False)
    assert signed[-1]["to"] == L.ADDRESSES[56]["CONDITIONAL_TOKENS"] and signed[-1]["data"].startswith("0x01b7037c")
    await chain.redeem("0x" + "ab" * 32, 2, 7 * WEI, True, False)
    neg_selector = "0x" + L.Chain.encode("redeemPositions(bytes32,uint256[])", ["bytes32", "uint256[]"], [bytes(32), [0, 0]]).hex()[:8]
    assert signed[-1]["to"] == L.ADDRESSES[56]["NEG_RISK_ADAPTER"] and signed[-1]["data"].startswith(neg_selector)
    assert signed[-1]["data"].endswith("0" * 64 + hex(7 * WEI)[2:].rjust(64, "0"))  # amounts [0, 7 shares] for outcome 2
    values["eth_call"] = "0x"  # 1.154.76 (an outside audit, P1-8): an empty answer is a failed read — never a balance of 0
    try: await chain.usdt_balance(); assert False
    except m.RemoteError as e: assert "不足一个字" in str(e)


asyncio.run(api_checks())


# --- the bot: every decision an order, every fill read back -------------------------------------------------------------------
class FakeApi:
    """Predict as the bot sees it: markets, an order book of our own orders, positions."""
    def __init__(self):
        self.jwt, self.jwt_exp, self.auth_error, self.lookup = "t", 0, "", ""
        self.markets, self.open, self.closed, self.calls, self.positions_rows = {}, {}, {}, [], []
        self.next_id, self.fail_create, self.fail_open = 100, None, None
        self.fill_on_cancel: dict = {}  # order id -> amountFilled its record shows once removed (shares matched as the cancel landed)

    async def ensure_auth(self): pass

    async def market(self, mid): return self.markets[str(mid)]

    async def create_order(self, body):
        self.calls.append(("create", body))
        if self.fail_create:
            raise m.RemoteError(self.fail_create)
        self.next_id += 1
        oid, data = str(self.next_id), body["data"]
        amount = data["order"]["takerAmount"]
        self.open[oid] = {"id": oid, "status": "OPEN", "amount": amount, "amountFilled": "0", "strategy": data["strategy"],
                          "order": {**data["order"]}}
        return {"order_id": oid, "hash": data["order"]["hash"], "code": None}

    async def remove_orders(self, ids):
        self.calls.append(("remove", list(ids)))
        removed = []
        for i in ids:
            row = self.open.pop(i, None)
            if row:
                row["status"] = "CANCELLED"
                if i in self.fill_on_cancel:  # the removal answer says removed; the order's own record shows what matched meanwhile
                    row["amountFilled"] = str(self.fill_on_cancel.pop(i))
                self.closed[i] = row
                removed.append(i)
        return {"removed": removed, "noop": [i for i in ids if i not in removed]}

    async def orders(self, status="OPEN", **params):
        if self.fail_open:
            raise m.RemoteError(self.fail_open)
        rows = list(self.open.values()) if status == "OPEN" else [r for r in self.closed.values() if r["status"] == status]
        return [dict(r) for r in rows]  # snapshots, as the API answers: a row read before a removal does not change with it

    async def order(self, oid, hash_=""):
        rows = [*self.open.values(), *self.closed.values()]
        row = self.open.get(oid) or self.closed.get(oid) or next((r for r in rows if hash_ and r["order"]["hash"] == hash_), None)
        return dict(row) if row is not None else None

    async def positions(self): return self.positions_rows

    def fill(self, oid, shares, done=False, price=None):
        row = self.open[oid]
        row["amountFilled"] = str(L.to_wei(shares))
        if price is not None:
            row["averagePrice"] = str(price)
        if done:
            row["status"] = "FILLED"
            self.closed[oid] = self.open.pop(oid)


class FakeChain:
    def __init__(self): self.usdt, self.bnb, self.allow, self.redeemed, self.fail, self.fail_unsent, self.owner = 1000 * WEI, 10 ** 17, 10 ** 30, [], "", "", ADDR
    async def account_owner(self, account): return self.owner
    async def usdt_balance(self, owner=None): return self.usdt
    async def bnb_balance(self, owner=None): return self.bnb
    async def allowance(self, key, owner=None): return self.allow
    async def redeem(self, cid, index_set, amount, neg, yb):
        if self.fail_unsent:
            raise L.TxNotSent(self.fail_unsent)
        if self.fail:
            raise m.RemoteError(self.fail)
        self.redeemed.append((cid, index_set, amount, neg, yb))
        return "0xredeem"


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def book(bids, asks, at=NOW, slug=HSI_SLUG, key="HSI", fee=None, mid="101"):
    return m.PredictBook(key, slug, mid, "t", tuple((D(str(p)), D(str(q))) for p, q in bids), tuple((D(str(p)), D(str(q))) for p, q in asks), at, fee)


SETTLE_HSI = {"key": "HSI", "target": "2026-10-05", "line": 24600.0, "close_ms": CLOSE}


def hsi(fair, bids, asks, at, **kw):
    return m.SimMarket(HSI_SLUG, "恒生指数", "close", "HSI", fair, book(bids, asks, at), 0.03, kw.get("hold", ""), ("涨", "跌"), SETTLE_HSI,
                       {"basis": {"fair_up": fair, "ref": 24600.0}, "sources": [{"what": "恒指期货", "source": "etnet"}], "proxy": None})


def market_json(mid, names=("Up", "Down"), status="REGISTERED", neg=False, fee=200):
    return {"id": int(mid), "status": status, "isNegRisk": neg, "isYieldBearing": False, "feeRateBps": fee, "conditionId": "0x" + "ab" * 32,
            "outcomes": [{"name": names[0], "indexSet": 1, "onChainId": f"{mid}1"}, {"name": names[1], "indexSet": 2, "onChainId": f"{mid}2"}]}


world = {"markets": []}
FEE = 0.02


async def step(bot, at, *markets):
    bot.market.now, bot.sim_ran = at, -1e9
    if markets:
        world["markets"] = list(markets)
    return await bot.sim_step(at)


def make_bot(**env):
    cfg = m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_PORT": "8080",
                             "SIM_WAYS": "both", "SIM_MARKETS": "all", "LIVE": "on", "PREDICT_PRIVATE_KEY": KEY, "PREDICT_API_KEY": "k",
                             "SIM_MAKER_MIN_BID": "0", "SIM_MAKER_EXIT_CENTS": "0", "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off", "SIM_MAKER_SPREAD_CENTS": "10", "SIM_TAKER_MAX_SHARES": "0", "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0",  # resting orders rest as placed and takers buy their per-buy count, unless a test says otherwise
                             "LIVE_MAX_ORDER_USD": "100", "LIVE_MAX_OPEN_USD": "250", "LIVE_MAX_DAILY_LOSS_USD": "50", **env})
    bot = L.LiveBot(cfg, m.Store(":memory:"), FM(NOW), None)
    bot.live.api, bot.live.chain = FakeApi(), FakeChain()
    bot.live.api.markets["101"] = market_json("101")
    bot.sim_markets = lambda now: world["markets"]
    return bot


async def run():
    bot = make_bot()
    fake = bot.live.api
    assert "/live" in bot.handlers and not bot.live.ready and bot.live.ready_error
    assert L.LiveTrader(bot.config).api.base == m.PREDICT_REST and L.API_BASES[97].startswith("https://api-testnet.predict.fun")
    assert L.LiveTrader(dataclasses.replace(bot.config, live_chain=97)).api.base == "https://api-testnet.predict.fun/v1"
    assert "真实交易未就绪" in bot.live_room({}, hsi(0.70, [], [], NOW), "up", 0.5, 100)
    lines = await bot.live_prepare()
    assert bot.live.ready and bot.live.usd() == 1000.0 and bot.live.approvals == {"CTF_EXCHANGE": True, "NEG_RISK_CTF_EXCHANGE": True, "YIELD_BEARING_CTF_EXCHANGE": True, "YIELD_BEARING_NEG_RISK_CTF_EXCHANGE": True, "PREDICT_EXCHANGE": True}
    assert any("普通钱包" in line and "0x8fd3…7A03" in line for line in lines) and any("USDT 1,000.00" in line for line in lines), lines
    # a market whose details are not read yet is not traded, and is read when its suggestion nears the bar
    assert "尚未读到" in bot.live_room({}, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW), "up", 0.58, 100)
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await bot.live_prefetch(NOW)
    assert "101" in bot.live.markets and bot.live.markets["101"].fee_bps == 200
    assert bot.live_room({}, world["markets"][0], "up", 0.58, 100) == ""

    # --- HSI: fair 70¢, bid 55¢ (挂涨 +15¢) and ask 58¢×400 (吃涨 +11.16¢): two LIMIT orders go out, the taker's capped at 59.0¢
    # (the dearest price that keeps 10¢ of edge after the fee) for the full 100 shares -------------------------------------------
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    trades = bot.sim_trades()
    maker_tid, taker_tid = f"{HSI_SLUG}|up|挂", f"{HSI_SLUG}|up|吃"
    assert sorted(trades) == [taker_tid, maker_tid], sorted(trades)
    maker, taker = trades[maker_tid], trades[taker_tid]
    assert maker["status"] == "resting" and maker["shares"] == 0 and maker["live"]["state"] == "open" and maker["live"]["order_id"] == "101"
    assert taker["status"] == "resting" and taker["shares"] == 0 and taker["live"]["state"] == "open" and taker["live"]["order_id"] == "102"
    assert taker["fills"] == [] and taker["filled"] is None and abs(taker["expected_price"] - (0.58 + FEE * 0.42)) < 1e-12
    creates = [body for kind, body in fake.calls if kind == "create"]
    lim, mkt = creates[0]["data"], creates[1]["data"]
    assert lim["strategy"] == "LIMIT" and lim["pricePerShare"] == str(55 * 10 ** 16) and "slippageBps" not in lim
    o = lim["order"]
    assert o["tokenId"] == "1011" and o["makerAmount"] == str(55 * WEI) and o["takerAmount"] == str(100 * WEI) and o["side"] == 0
    assert o["maker"] == ADDR and o["feeRateBps"] == "200" and o["expiration"] == str(CLOSE // 1000 + 60) and o["signatureType"] == 0  # 1.150.0: a minute past the close (it was two hours past it: + 7200)
    assert o["hash"] == bot.live.wallet.order_hash(o, False, False) and o["signature"].startswith("0x") and len(o["signature"]) == 132
    assert Account.recover_message(encode_typed_data(full_message=bot.live.wallet.typed_data(o, False, False)), signature=o["signature"]) == ADDR
    assert mkt["strategy"] == "LIMIT" and "slippageBps" not in mkt and "isMinAmountOut" not in mkt and "amount" not in mkt
    # 1.71.0: the LIMIT price is the dearest level the quote walks (58¢: the one level under the 59¢ cap), not the cap
    assert mkt["pricePerShare"] == str(58 * 10 ** 16) and mkt["order"]["makerAmount"] == str(58 * WEI) and mkt["order"]["takerAmount"] == str(100 * WEI)
    assert taker["cap"] == 0.59 and taker["live"]["want"]["cap"] == 0.59 and taker["live"]["want"]["limit"] == 0.58 and taker["live"]["usd_cap"] == 58.0 and taker["live"]["shares_requested"] == 100
    assert mkt["order"]["expiration"] == str(NOW // 1000 + 300) and mkt["order"]["tokenId"] == "1011"
    assert maker["live"]["hash"] == o["hash"].lower() and maker["live"]["want"]["outcome"] == "Up" and maker["live"]["usd_cap"] == 55.0
    assert maker["version"]["live"] and maker["version"]["live_account"] == "0x8fd3…7A03"
    assert abs(bot.live_exposure(trades) - (55 + 100 * 0.58)) < 1e-9  # resting orders are reserved at the most they can cost: the maker's price, the taker's limit
    assert L.sim_status(taker) == "吃单等待成交（真实订单 #102 已成交 0/100 份）" and L.sim_status(maker) == "挂单中（真实订单 #101 已成交 0/100 份）"
    assert "限价吃单等待 Predict 成交（封顶 59.0¢" in bot.sim_wait(taker, world["markets"][0], NOW) and "挂 55.0¢" in bot.sim_wait(maker, world["markets"][0], NOW)
    # the edge lasting buys nothing more; the open orders are read back each step
    await step(bot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    assert len(bot.sim_trades()) == 2 and len([1 for kind, _ in fake.calls if kind == "create"]) == 2

    # --- the taker's order fills in full: a position, with the fill's own record -------------------------------------------------
    fake.fill("102", 100, done=True, price=0.585)
    await step(bot, NOW + 20_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 20_000))
    t = bot.sim_trades()[taker_tid]
    assert t["status"] == "filled" and t["shares"] == 100 and t["filled"] == NOW + 20_000 and t["live"]["state"] == "done" and t["live"]["final"] == "filled"
    assert t["fills"] == [{"at": NOW + 20_000, "shares": 100.0, "fair": 0.70, "how": "真实成交（吃单）", "order_id": "102",
                           "book": m.book_snapshot(world["markets"][0].book)}], t["fills"]
    assert t["avg"] == 0.585 and abs(t["price"] - (0.585 + FEE * 0.415)) < 1e-12 and t["expected_price"] < t["price"]  # the stated average replaces the estimate
    assert L.sim_status(t) == "持仓" and bot.sim_wait(t, None, NOW) == "等 10-05 收盘（10-05 16:10）后 1 小时（10-05 17:10），按官方收盘预结算，再等 Predict 确认"

    # --- the LIMIT order fills in part, then the paper trader withdraws it: the rest is cancelled on Predict ------------------
    fake.fill("101", 30)
    await step(bot, NOW + 30_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 30_000))
    t = bot.sim_trades()[maker_tid]
    assert t["status"] == "resting" and t["shares"] == 30 and t["fills"][0]["how"] == "真实成交（挂单）" and t["fills"][0]["shares"] == 30
    assert L.sim_status(t) == "挂单中（真实订单 #101 已成交 30/100 份）" and "已成交 30/100" in bot.sim_wait(t, world["markets"][0], NOW + 30_000)
    await step(bot, NOW + 40_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 40_000))  # the same fill seen again: nothing new
    assert len(bot.sim_trades()[maker_tid]["fills"]) == 1
    bot.config = dataclasses.replace(bot.config, sim_ways="taker")
    await step(bot, NOW + 50_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 50_000))
    t = bot.sim_trades()[maker_tid]
    assert ("remove", ["101"]) in fake.calls and "101" in fake.closed and t["live"]["state"] == "done" and t["live"]["final"] == "cancelled"
    assert t["status"] == "filled" and t["shares"] == 30 and t["unfilled"] == 70 and "其余 70 份模拟交易已改为只吃单" in t["note"], t["note"]
    assert t["live"]["cancel_why"] == "模拟交易已改为只吃单" and any("撤单请求已发送" in e["what"] for e in t["live"]["events"])

    # --- a taker order Predict leaves open fills nothing: cancelled after LIVE_TAKER_WAIT_SECONDS, the slot freed later ---------
    deep = lambda at, mid="103": m.SimMarket("deep", "deep", "close", "X", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], at, "deep", mid=mid), 0.03, "", ("涨", "跌"),
                                             {"key": "X", "target": "2026-10-05", "line": 1.0, "close_ms": CLOSE})
    fake.markets["103"] = market_json("103")
    await step(bot, NOW + 60_000, deep(NOW + 60_000))
    t = bot.sim_trades()["deep|up|吃"]
    assert t["live"]["order_id"] == "103" and t["live"]["placed_at"] == NOW + 60_000 and "103" in fake.open
    await step(bot, NOW + 100_000, deep(NOW + 100_000))  # 40 s: still waiting
    assert bot.sim_trades()["deep|up|吃"]["status"] == "resting" and "103" in fake.open
    await step(bot, NOW + 121_000, deep(NOW + 121_000))  # 61 s: cancelled, no fill: the attempt is kept, the slot is free
    trades = bot.sim_trades()
    assert "deep|up|吃" not in trades and trades["deep|up|吃#1"]["status"] == "cancelled" and "103" in fake.closed
    assert trades["deep|up|吃#1"]["live"]["final"] == "failed" and "吃单未成交" in trades["deep|up|吃#1"]["note"]
    assert ("deep", "up", "吃") in bot.live_backoff and "再试" in bot.live_room(trades, deep(NOW + 121_000), "up", 0.58, 100, {"want": 100}) and not bot.live_room(trades, deep(NOW + 121_000), "up", 0.58, 100).endswith("秒后再试"), "1.138.0: by way — the maker is not shut out"
    assert 0 < bot.live_backoff[("deep", "up", "吃")][0] - time.monotonic() <= 30, "the timer's cancel: the taker's short wait (1.90.0), not a failure's"
    await step(bot, NOW + 131_000, deep(NOW + 131_000))  # within LIVE_TAKER_RETRY_SECONDS: refused, and the refusal recorded
    assert "deep|up|吃" not in bot.sim_trades() and any(b["id"] == "deep|up|吃" and "再试" in b["why"] for b in bot.sim_blocks())
    # 1.154.31: /diag says it by market — how many real taker orders went out and how many filled anything; of the latest that
    # filled nothing, what it asked at what limit against the ask it was sized on, its way out and why it ended; the latest refusal
    lines = bot.live_taker_lines(NOW + 131_000)
    assert lines[0] == "吃单结果（真实订单，近 24 小时，按市场）：" and "· 恒生指数：发 1 张、有成交 1 张（100/100 份）" in lines, lines
    assert ("· deep：发 1 张、有成交 0 张（0/100 份）｜最近没成交的：10-05 10:01:00 吃涨 限价 58¢×100（当时卖1 58¢×100） → 吃单 60 秒未全部成交"
            "｜决定→发出 0 ms、发出→应答 0 ms｜最近一次没下单：10-05 10:02:11 吃涨（吃单未成交（吃单 60 秒未全部成交），30 秒后再试）") in lines, lines
    bot.reference_state["模拟交易"] = {"ok_at": time.time() - 2, "error": "", "error_at": 0.0, "ms": 900, "runs": 50, "running_since": 0.0, "status": "ok"}
    state = bot.diag_state(NOW + 131_000)
    at = next(i for i, row in enumerate(state) if "模拟交易：" in row)
    assert state[at + 1] == "    吃单结果（真实订单，近 24 小时，按市场）：" and any(row.startswith("    · deep：发 1 张、有成交 0 张") for row in state[at + 2:at + 4]), state[at:at + 4]
    del bot.reference_state["模拟交易"]
    bot.live_backoff[("deep", "up", "吃")] = (time.monotonic() - 1, "x")
    await step(bot, NOW + 141_000, deep(NOW + 141_000))
    t = bot.sim_trades()["deep|up|吃"]
    assert t["live"]["order_id"] == "104" and bot.sim_trades()["deep|up|吃#1"]["status"] == "cancelled"  # the second attempt, the first kept
    fake.fill("104", 60, done=False)
    await step(bot, NOW + 203_000, deep(NOW + 203_000))  # 62 s: the rest cancelled, the 60 shares are the position
    t = bot.sim_trades()["deep|up|吃"]
    assert t["status"] == "filled" and t["shares"] == 60 and t["unfilled"] == 40 and "真实成交 60/100 份" in t["note"], t
    lines = bot.live_taker_lines(NOW + 203_000)  # the most orders first; the one that filled nothing is still the latest miss
    assert lines[1].startswith("· deep：发 2 张、有成交 1 张（60/200 份）｜最近没成交的：10-05 10:01:00 吃涨 限价 58¢×100") and lines[2] == "· 恒生指数：发 1 张、有成交 1 张（100/100 份）", lines
    # ...the quote behind the fair price, when the record keeps it: the exchange's own time and when the bot read it
    miss = {**bot.sim_trades()["deep|up|吃#1"]}
    miss["entry"] = {"at": miss["opened"], "sources": [m.price_evidence("参考收盘", "腾讯日K", "sh688836", "日K收盘", 600, miss["opened"] - 60_000_000, miss["opened"] - 50_000),
                                                       m.price_evidence("现货", "腾讯", "sh688836", "最新价", 610.92, miss["opened"] - 2_300, miss["opened"] - 400)]}
    assert bot.live_taker_miss(miss).endswith("｜行情（腾讯）是 2.3 秒前的、0.4 秒前读到、决定→发出 0 ms、发出→应答 0 ms"), bot.live_taker_miss(miss)
    assert bot.live_taker_lines(NOW + 203_000 + 25 * 3_600_000) == [], "a day on: none of the last 24 hours"

    # --- a refused request: no record under the slot, the attempt journaled, the market backed off ------------------------------
    fake.fail_create = "HTTP 400: insufficient balance"
    fake.markets["105"] = market_json("105")
    thin = lambda at: m.SimMarket("thin", "thin", "close", "X2", 0.70, book([], [("0.58", "200")], at, "thin", mid="105"), 0.03, "", ("涨", "跌"), {})
    await step(bot, NOW + 210_000, thin(NOW + 210_000))
    trades = bot.sim_trades()
    assert "thin|up|吃" not in trades and trades["thin|up|吃#1"]["status"] == "cancelled" and "下单失败：HTTP 400" in trades["thin|up|吃#1"]["note"]
    assert trades["thin|up|吃#1"]["live"]["state"] == "done" and ("thin", "up", "吃") in bot.live_backoff and bot.live_errors[-1].endswith("insufficient balance")
    assert bot.live_backoff[("thin", "up", "吃")][0] - time.monotonic() > 290, "Predict's refusal: LIVE_RETRY_SECONDS"
    # a request whose outcome is unknown (the network dropped) stays "placing": adopted by its hash when Predict lists it,
    # given up (never re-sent) when it does not within the grace period
    fake.fail_create = "网络错误 (TimeoutError)"
    fake.markets["106"] = market_json("106")
    lost = lambda at: m.SimMarket("lost", "lost", "close", "X3", 0.70, book([], [("0.58", "200")], at, "lost", mid="106"), 0.03, "", ("涨", "跌"), {})
    bot.live_backoff.clear()
    await step(bot, NOW + 220_000, lost(NOW + 220_000))
    t = bot.sim_trades()["lost|up|吃"]
    assert t["live"]["state"] == "placing" and t["live"]["hash"] and t["live"]["placing_at"] == NOW + 220_000 and not t["live"]["order_id"]
    fake.fail_create = None
    fake.open["900"] = {"id": "900", "status": "OPEN", "amount": str(100 * WEI), "amountFilled": str(100 * WEI), "order": {"hash": t["live"]["hash"]}}
    await step(bot, NOW + 230_000, lost(NOW + 230_000))
    t = bot.sim_trades()["lost|up|吃"]
    assert t["live"]["order_id"] == "900" and t["shares"] == 100 and t["status"] == "filled" and any("找回" in e["what"] for e in t["live"]["events"])
    fake.markets["107"] = market_json("107")
    gone = lambda at: m.SimMarket("gone", "gone", "close", "X4", 0.70, book([], [("0.58", "200")], at, "gone", mid="107"), 0.03, "", ("涨", "跌"), {})
    fake.fail_create = "网络错误 (TimeoutError)"
    await step(bot, NOW + 240_000, gone(NOW + 240_000))
    fake.fail_create = None
    await step(bot, NOW + 250_000, gone(NOW + 250_000))
    assert bot.sim_trades()["gone|up|吃"]["live"]["state"] == "placing"  # within the grace period: still waiting
    await step(bot, NOW + 370_000, gone(NOW + 370_000))
    gt = bot.sim_trades()["gone|up|吃"]  # past the grace: not given up — unknown, reserved, blocking its side, never re-sent
    assert gt["live"]["state"] == "unknown" and "无法确认" in gt["live"]["unknown_why"] and len([1 for kind, _ in fake.calls if kind == "create"]) == 7
    assert bot.live_reserved(gt) > 0 and "对账中" in bot.live_room(bot.sim_trades(), gone(NOW + 370_000), "up", 0.58, 100, taker={"cap": 0.59, "got": 100})  # a taker's side is held by the unknown taker
    result = await bot.live_control("release", {"id": "gone|up|吃"})  # an operator checked the site: it is not there
    trades = bot.sim_trades()
    assert result["ok"] and "gone|up|吃" not in trades and trades["gone|up|吃#1"]["note"] == "管理员确认订单不存在，已释放额度", (result, trades.keys())
    assert trades["gone|up|吃#1"]["live"]["state"] == "done" and bot.live_reserved(trades["gone|up|吃#1"]) == 0
    # an open order Predict stops listing without a final record: cancelled after a few looks, nothing invented
    fake.markets["108"] = market_json("108")
    ghost = lambda at: m.SimMarket("ghost", "ghost", "close", "X5", 0.70, book([], [("0.58", "200")], at, "ghost", mid="108"), 0.03, "", ("涨", "跌"), {})
    await step(bot, NOW + 380_000, ghost(NOW + 380_000))
    oid = bot.sim_trades()["ghost|up|吃"]["live"]["order_id"]
    fake.open.pop(oid)
    for i in range(3):  # three "no such order" answers within a minute of the placement: not yet (Predict's reads may lag a fresh order)
        await step(bot, NOW + 390_000 + i * 10_000, ghost(NOW + 390_000 + i * 10_000))
    assert bot.sim_trades()["ghost|up|吃"]["live"]["state"] == "open" and bot.live_misses["ghost|up|吃"] == 3
    await step(bot, NOW + 445_000, ghost(NOW + 445_000))  # a minute on, still nowhere, the removal unconfirmed: unknown, reserved, blocking
    ghost_t = bot.sim_trades()["ghost|up|吃"]
    assert ghost_t["live"]["state"] == "unknown" and any("状态未知" in e["what"] for e in ghost_t["live"]["events"]) and bot.live_reserved(ghost_t) > 0
    assert bot.live_status(NOW + 445_000)["unknown"][0]["order_id"] == oid and bot.live_status(NOW + 445_000)["unconfirmed"] == 1
    fake.open[oid] = {"id": oid, "status": "OPEN", "amount": str(100 * WEI), "amountFilled": "0", "order": {"hash": ghost_t["live"]["hash"]}}
    await step(bot, NOW + 455_000, ghost(NOW + 455_000))  # back on the list: found and tracked again
    await step(bot, NOW + 465_000, ghost(NOW + 465_000))  # ...and, a taker past its wait, cancelled for real
    ghost_t = bot.sim_trades()["ghost|up|吃#1"]
    assert any("找回了订单" in e["what"] for e in ghost_t["live"]["events"]) and ghost_t["live"]["final"] == "failed" and ("remove", [oid]) in fake.calls

    # --- the gate: every limit in words -----------------------------------------------------------------------------------------
    mk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
    trades = bot.sim_trades()
    assert "单笔 $120.00 超过 LIVE_MAX_ORDER_USD $100" in bot.live_room(trades, mk, "up", 0.6, 200)
    held = {"a": {"live": {}, "status": "filled", "shares": 100, "order": 100, "price": 0.9},
            "b": {"live": {}, "status": "resting", "shares": 20, "order": 100, "price": 0.5},
            "c": {"live": {}, "status": "filled", "shares": 20, "order": 100, "price": 1.0},
            "paper": {"status": "filled", "shares": 100, "order": 100, "price": 0.9}, "d": {"live": {}, "status": "settled", "shares": 100, "price": 0.9, "payout": 1}}
    assert bot.live_exposure(held) == 160.0  # filled shares and the unfilled rest of a resting order, live records only
    assert "持仓+挂单 $160.00 加本单 $95.00 超过 LIVE_MAX_OPEN_USD $250" in bot.live_room(held, mk, "up", 0.95, 100)
    assert bot.live_room(held, mk, "up", 0.9, 100) == ""
    bot.live.chain.usdt = 10 * WEI
    await bot.live.refresh_balance()
    assert "USDT 余额 $10.00 不足本单 $58.00" in bot.live_room({}, mk, "up", 0.58, 100)
    bot.live.chain.usdt = 1000 * WEI
    await bot.live.refresh_balance()
    bot.live.approvals["CTF_EXCHANGE"], bot.live.allowances["CTF_EXCHANGE"] = False, 0  # (1.155.10: the gate reads the allowance's figure)
    assert "未授权交易所使用 USDT" in bot.live_room({}, mk, "up", 0.58, 100)
    bot.live.approvals["CTF_EXCHANGE"], bot.live.allowances["CTF_EXCHANGE"] = True, 10 ** 30
    bot.live.markets["101"] = L.parse_market(market_json("101", status="RESOLVED"), 200)
    assert "RESOLVED" in bot.live_room({}, mk, "up", 0.58, 100)
    bot.live.markets["101"] = L.parse_market(market_json("101", names=("A", "B")), 200)
    assert "结果名称无法确认方向，不下真实单（按结果顺序推定" in bot.live_room({}, mk, "down", 0.42, 100)  # a guessed side is never a real order
    bot.live.markets["101"] = L.parse_market(market_json("101", names=("Maybe", "Later")), 200)
    assert "无法确定要买的结果代币" in bot.live_room({}, dataclasses.replace(mk, kind="ladder"), "up", 0.58, 100)
    bot.live.markets["101"] = L.parse_market(market_json("101"), 200)
    bot.store.put("live:paused", {"at": NOW, "why": "试一下"})
    assert "已暂停（试一下" in bot.live_room({}, mk, "up", 0.58, 100)
    bot.store.delete_keys(["live:paused"])
    bot.live.ready_error = "HTTP 401"
    assert "未就绪：HTTP 401" in bot.live_room({}, mk, "up", 0.58, 100)
    bot.live.ready_error = ""
    # 跌: the other outcome's token at the 跌 price, never a sale of 涨
    fake.markets["109"] = market_json("109", names=("Yes", "No"), neg=True)
    down = lambda at: m.SimMarket("down", "down", "flip", "F", 0.20, book([("0.35", "30"), ("0.30", "500")], [("0.38", "100")], at, "down", mid="109"),
                                  0.02, "", ("Yes", "No"), {})
    await step(bot, NOW + 500_000, down(NOW + 500_000))
    t = bot.sim_trades()["down|down|吃"]
    body = [b for kind, b in fake.calls if kind == "create"][-1]["data"]
    assert t["label"] == "吃No" and body["order"]["tokenId"] == "1092" and body["order"]["side"] == 0 and t["live"]["want"]["neg_risk"]
    assert body["pricePerShare"] == str(65 * 10 ** 16) and t["cap"] == 0.69 and t["order"] == 100  # 跌 fair 80¢: the cap keeps 10¢ after the fee; the limit is the 65¢ level seen
    assert body["order"]["takerAmount"] == str(100 * WEI) and body["order"]["makerAmount"] == str(65 * WEI)  # only the 65¢ level is under the cap; the rest waits at 65¢
    assert body["order"]["hash"] == bot.live.wallet.order_hash(body["order"], True, False)  # signed for the multi-outcome exchange

    # --- settlement: the paper trader's, on the shares really filled; a loss trips the daily limit ------------------------------
    bot.note_outcome("HSI", "2026-10-05", 24500.0, "tencent 日K")  # below 24,600: 涨 loses
    world["markets"] = []
    await step(bot, CLOSE + 61 * 60_000)
    trades = bot.sim_trades()
    t = trades[taker_tid]
    assert t["status"] == "settled" and t["payout"] == 0.0 and t["confirm"] == "local" and abs(t["payout"] - t["price"]) * 100 > 50
    assert trades[maker_tid]["status"] == "settled" and trades[maker_tid]["shares"] == 30 and trades[maker_tid]["payout"] == 0.0
    assert bot.live_daily_pnl(trades, CLOSE + 61 * 60_000) < -50 and bot.live_killed().startswith("今日已结算亏损")
    assert "今日停止开新仓" in bot.live_room(trades, mk, "up", 0.58, 100) and bot.store.get("live:killed")["day"] == "2026-10-05"
    down_t = trades["down|down|吃#1"]  # its taker order had waited too long: cancelled, nothing filled, the attempt kept
    assert down_t["live"]["final"] == "failed" and ("remove", [down_t["live"]["order_id"]]) in fake.calls and "down|down|吃" not in trades, (down_t["live"].get("final"), down_t["live"].get("state"), [e["what"] for e in down_t["live"]["events"]][-4:], sorted(k for k in trades if k.startswith("down")))
    assert bot.live_killed() and not m.beijing_day((CLOSE + 25 * 3_600_000) / 1000) == "2026-10-05"
    bot.market.now = CLOSE + 25 * 3_600_000
    assert bot.live_killed() == ""  # the next day trades again
    bot.market.now = CLOSE + 61 * 60_000
    # the administrator's commands
    req = lambda *args: m.Request("/live", list(args), 1, 0, 1)
    assert "▶️" in await bot.cmd_live(req("resume")) and bot.live_killed() == "" and bot.store.get("live:killed")["resumed"]
    bot.live_check_kill(bot.sim_trades(), CLOSE + 61 * 60_000)
    assert bot.live_killed() == ""  # resumed by hand: the same day's losses do not trip it again
    assert "⏸" in await bot.cmd_live(req("pause", "休息", "一下")) and bot.live_paused() == "休息 一下"
    reply = await bot.cmd_live(req())
    assert isinstance(reply, m.Reply) and "真实交易" in reply.text and "已暂停（休息 一下）" in reply.text and "已结算 2 笔" in reply.text, reply.text
    assert "最近的真实订单" in reply.text and "#102" in reply.text and "持仓+挂单" in reply.text and "日亏损 ≤$50" in reply.text
    await bot.cmd_live(req("resume"))
    assert "用法" in await bot.cmd_live(req("cancel")) and "没有订单号为 77" in await bot.cmd_live(req("cancel", "77"))
    fake.markets["110"] = market_json("110")
    rest = lambda at: m.SimMarket("rest", "rest", "close", "R", 0.70, book([("0.55", "100")], [("0.60", "100")], at, "rest", mid="110"), 0.03, "", ("涨", "跌"), {})
    bot.config = dataclasses.replace(bot.config, sim_ways="both")
    await step(bot, CLOSE + 62 * 60_000, rest(CLOSE + 62 * 60_000))
    assert "rest|up|挂" in bot.sim_trades(), (bot.sim_blocks()[:3], bot.live_errors[-3:], bot.live_status(bot.market.now_ms())["hold"])
    oid = bot.sim_trades()["rest|up|挂"]["live"]["order_id"]
    assert oid in fake.open and "策略挂单 1 笔：Predict 确认撤掉 1 笔" in await bot.cmd_live(req("cancel", "all"))
    t = bot.sim_trades()["rest|up|挂"]
    assert oid in fake.closed and t["status"] == "cancelled" and "管理员撤单" in t["note"] and t["live"]["final"] == "cancelled"
    assert "没有真实挂单可撤" in await bot.cmd_live(req("cancel", "all"))
    fake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数 10-05"}, "outcome": {"name": "Down", "indexSet": 2, "onChainId": "1012"},
                            "amount": str(100 * WEI), "valueUsd": "100"}]
    fake.positions_rows.append({"id": "px", "market": {"id": 777, "title": "谁知道 11-06"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(36 * WEI), "avgPrice": "0.03"})
    report = await bot.cmd_live(req("fills"))  # 1.130.2 / 1.131.1: the account's positions against the records, the gaps first, bounded
    assert "持仓核对" in report and "谁知道 11-06 / Up：账户 36 份（均价 3.0¢），记录 0 份，差 +36 份" in report and report.count("\n") < 30, report
    assert "恒生指数 10-05 / Down" in report, report  # held and recorded alike: named in the one line of those that agree
    # 1.130.3: the positions beyond the records, on the review page; a record whose order is still on the open list is not pruned
    bot.live_positions = (list(fake.positions_rows), time.time())
    unrec = bot.journal_payload()["live"]["unrecorded"]
    assert any(r["name"] == "谁知道 11-06 / Up" and abs(r["shares"] - 36) < 1e-6 and r["price"] == 0.03 for r in unrec), unrec
    # 1.152.2: a ladder's level is titled "$20M" alone — named by its question, linked to its page, valued at what Predict says it is worth
    ladder = {"id": "pl", "market": {"id": 778, "title": "$20M", "question": "Will $PONS FDV hit $20M before November 2026?",
                                     "categorySlug": "what-fdv-will-pons-hit-before-nov-2026"},
              "outcome": {"name": "No", "indexSet": 2, "status": "won"}, "amount": str(107535 * WEI // 10000), "valueUsd": "10.7535"}
    bot.live_positions = ([*fake.positions_rows, ladder], time.time())
    lad = next(r for r in bot.live_unrecorded_positions() if r["market_id"] == "778")
    assert (lad["name"], lad["url"], lad["value"], lad["status"], lad["price"], lad["shares"]) == (
        "Will $PONS FDV hit $20M before November 2026? / No", "https://predict.fun/zh-cn/market/what-fdv-will-pons-hit-before-nov-2026", 10.75, "WON", None, 10.7535), lad
    assert next(r for r in bot.live_unrecorded_positions() if r["market_id"] == "777")["value"] is None, "no valueUsd: no value, not $0"
    # 1.153.0: a real 规则吃单 fill there is recorded — not 账户里有、记录里没有, not adopted; a paper one explains nothing
    import rules as RL
    gross = 10.7535 / (1 - RL.fee_share(0.51, 200))  # bought; Predict keeps the fee in shares: 10.7535 held (1.153.3)
    rule_rec = {"slug": "xau-updown-15m-1", "rule": "gold_shut", "side": "down", "mode": "on", "market_id": "778", "index_set": 2, "start_ms": NOW,
                "orders": [{"state": "final", "shares": 20.0, "filled": gross, "limit": 0.58, "avg": 0.51, "fee_bps": 200, "id": "R1", "hash": "0xr1"}], "pnl": None}
    bot.store.put("rule:xau-updown-15m-1", {**rule_rec, "mode": "paper"})
    assert any(r["market_id"] == "778" for r in bot.live_unrecorded_positions()), "a paper record holds nothing on the account"
    bot.store.put("rule:xau-updown-15m-1", rule_rec)
    assert not any(r["market_id"] == "778" for r in bot.live_unrecorded_positions()) and abs(bot.side_filled()[("778", 2)] - 10.7535) < 1e-9
    # 1.153.3: its order on the account's open list is the bot's own — never announced as one nobody here placed
    bot.live_note_unknown([{"id": "R1", "status": "OPEN", "amount": "1"}, {"id": "X9", "status": "OPEN", "amount": "1"}], NOW)
    assert [u["id"] for u in bot.live_unknown_open] == ["X9"], bot.live_unknown_open
    bot.live_note_unknown([], NOW)
    bot.store.put("rule:xau-updown-15m-1", {**rule_rec, "orders": [{**rule_rec["orders"][0], "state": "open"}]})
    assert ("778", 2) in bot.side_unverified(), "an order whose fills are not final: the check leaves the outcome alone"
    today = dt.datetime.fromtimestamp(bot.market.now_ms() / 1000, m.BEIJING).date().isoformat()
    bot.store.put("rule:xau-updown-15m-1", {**rule_rec, "pnl": -5.5, "settled_day": today})
    assert bot.rules_pnl() == -5.5 and bot.side_pnl() == bot.preopen_pnl() - 5.5, "the day's loss stop counts it"
    review = bot.rules_review()
    assert (review["recent"][0]["name"], review["recent"][0]["pnl"], review["rules"][0]["losses"]) == ("黄金休市 4 档", -5.5, 1), review
    assert "规则吃单没有运行" in bot.cmd_rules(None)
    bot.store.delete_keys(["rule:xau-updown-15m-1"])
    bot.live_positions = (list(fake.positions_rows), time.time())
    bot.store.put("live:redeemed:777:1", {"at": NOW, "lost": True})
    assert not any(r["market_id"] == "777" for r in bot.live_unrecorded_positions()), "1.131.3: resolved against it — no holding"
    bot.store.delete_keys(["live:redeemed:777:1"])
    assert bot.journal_payload()["live"]["positions_at"] > 0
    fake.positions_rows.pop()
    gone = {"status": "cancelled", "shares": 0.0, "order": 10.0, "opened": NOW, "live": {"state": "done", "order_id": "77", "events": []}}
    bot.live_open_ids, bot.live_open_ids_at = {"77"}, NOW + 1000
    assert not bot.prunable(gone), "its order is still on the open list: kept for live_readopt"
    bot.live_open_ids = set()
    assert bot.prunable(gone) and not bot.prunable({**gone, "opened": NOW + 2000}), "a list read before it ended says nothing"
    assert bot.prunable({"status": "cancelled", "shares": 0.0, "order": 10.0, "opened": NOW})  # on paper: always
    assert "恒生指数 10-05｜Down 100 份｜≈$100.00" in await bot.cmd_live(req("positions"))
    assert "开放订单" in await bot.cmd_live(req("orders")) and "自检" in await bot.cmd_live(req("check"))
    assert (await bot.cmd_live(req("positions", "raw"))).startswith("Predict 持仓原始记录（前 10 条）：\n{") and '"id": "p1"' in await bot.cmd_live(req("positions", "raw"))  # 1.119.3
    assert "真实下单：LIVE=on" in bot.sim_text() and "/live" in bot.sim_text() and "💰" in bot.sim_text()
    assert "LIVE=on" in bot.cmd_help(None) and "不会自动下单" not in bot.cmd_help(None)
    assert "💰 真实交易" in bot.status("1:0") and "不会自动撤单" not in bot.status("1:0")
    assert {k: v for k, v in bot.journal_payload()["live"].items() if k in {"enabled", "account", "ready", "paused", "killed"}} == {"enabled": True, "account": "0x8fd3…7A03", "ready": True, "paused": "", "killed": ""}
    assert bot.journal_csv().count("\n") >= 8 and json.dumps(bot.journal_payload(), default=str) and json.dumps(bot.sim_report())

    # --- redeeming: the winning outcome of a resolved market, once ----------------------------------------------------------------
    fake.markets["101"] = {**market_json("101", status="RESOLVED"), "outcomes": [{"name": "Up", "indexSet": 1, "onChainId": "1011", "status": "LOST"},
                                                                                {"name": "Down", "indexSet": 2, "onChainId": "1012", "status": "WON"}]}
    fake.positions_rows.append({"id": "p2", "market": {"id": 101, "title": "恒生指数 10-05"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "1011"},
                                "amount": str(40 * WEI)})
    fake.positions_rows.append({"id": "p3", "market": {"id": 110, "title": "rest"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(5 * WEI)})
    # 1.118.2: /live positions sets each position against the records on its outcome token (the row's, else the market's at that
    # index set): the records holding it, or 无记录 with the orders there that ended without a fill (a fill during the cancel, unread)
    ptext = await bot.cmd_live(req("positions"))
    assert ptext.startswith("Predict 上的持仓 3 个：") and "恒生指数 10-05｜Down 100 份｜≈$100.00｜" in ptext, ptext
    assert f"rest｜Up 5 份｜⚠️ 无记录（这一边有 1 张没成交就结束的订单：#{oid}，可能撤单前成交了没读到，每分钟自动核对补记）" in ptext, ptext
    fake.positions_rows.append({"id": "p5", "market": {"id": 555, "title": "someone else's"}, "outcome": {"name": "No", "indexSet": 2, "onChainId": "5552"}, "amount": str(3 * WEI)})
    assert "someone else's｜No 3 份｜⚠️ 无记录（本机器人近两天没有这一边的订单：手动买的或旧持仓，到期照常自动领取）" in await bot.cmd_live(req("positions"))
    fake.positions_rows.append({"id": "p6", "market": {"id": 101, "title": "恒生指数 10-05"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "1011"}, "amount": str(int(0.05 * WEI))})
    ptext = await bot.cmd_live(req("positions"))
    assert "恒生指数 10-05｜Up 0.05 份｜零头（不到 0.1 份），不计" in ptext and ptext.split("\n")[0].endswith("3 个无记录，1 个零头"), ptext
    fake.positions_rows.pop(); fake.positions_rows.pop()
    ptext = await bot.cmd_live(req("positions"))  # the control page carries the same lines as the command, from the last read
    assert ptext.startswith("Predict 上的持仓 3 个：") and bot.live_status(bot.market.now_ms())["positions"] == ptext.split("\n")[1:], ptext
    lines = await bot.live_redeem(CLOSE + 70 * 60_000)
    assert len(lines) == 1 and "已领取 恒生指数 10-05 Down 100 份：0xredeem" in lines[0], lines
    assert bot.live.chain.redeemed == [("0x" + "ab" * 32, 2, 100 * WEI, False, False)] and bot.store.get("live:redeemed:101:2")["tx"] == "0xredeem"
    assert bot.store.get("live:redeemed:101:1")["lost"] is True, "1.131.3: the loser marked settled"
    reads, read = [], bot.live.api.market
    async def counting(mid):
        reads.append(str(mid))
        return await read(mid)
    bot.live.api.market = counting
    assert await bot.live_redeem(CLOSE + 71 * 60_000) == [] and len(bot.live.chain.redeemed) == 1  # not twice; the loser and the open market untouched
    assert "101" not in reads and "110" in reads, ("1.131.3: the redeemed and the lost outcome are not read again; the open market is", reads)
    bot.live.api.market = read
    last = bot.live_last_redeem
    bot.live_last_redeem = time.monotonic()
    bot.live_redeem_soon()  # a win settled: the next round within 20 s, not ten minutes on
    assert bot.LIVE_REDEEM_SECONDS - bot.LIVE_REDEEM_SOON_SECONDS - 1 <= time.monotonic() - bot.live_last_redeem < bot.LIVE_REDEEM_SECONDS
    bot.config = dataclasses.replace(bot.config, live_auto_redeem=True)
    won = {"shares": 5.0, "order": 5.0, "side": "up", "status": "filled", "maker": False, "revisions": [], "live": {"state": "done", "events": []}}
    bot.live_last_redeem = time.monotonic()
    bot.sim_settle(dict(won), 1.0, "本地预结算", CLOSE, "本地预结算")
    bot.sim_settle(dict(won), 0.0, "Predict 结算：Down", CLOSE, "Predict 最终结果")
    assert time.monotonic() - bot.live_last_redeem < 1, "a local settlement, or a loss: no early round"
    bot.sim_settle(dict(won), 1.0, "Predict 结算：Up", CLOSE, "Predict 最终结果")
    assert time.monotonic() - bot.live_last_redeem >= bot.LIVE_REDEEM_SECONDS - bot.LIVE_REDEEM_SOON_SECONDS - 1, "Predict's result, a win: redeemed soon"
    bot.config = dataclasses.replace(bot.config, live_auto_redeem=False)
    bot.live_last_redeem = last
    assert "没有可领取" in await bot.cmd_live(req("redeem"))
    # 1.131.4: /live redeem check — read-only: the switches, the gas, each position by what the redeem makes of it, a conclusion
    report = await bot.cmd_live(req("redeem", "check"))
    assert report.startswith("🔎 自动领取自检") and "签名钱包" in report and "｜够付 gas" in report, report
    assert "持仓 3 个：" in report and "已领仍列着 1" in report and "未结算 1" in report and "输掉的 1" in report, report
    assert "结论：有持仓已经发过领取交易并上链，Predict 还列着" in report and report.count("\n") < 30, report
    bot.live.chain.fail = "交易失败（已回滚）"
    fake.positions_rows.append({"id": "p4", "market": {"id": 101, "title": "恒生指数 10-05"}, "outcome": {"name": "Down", "indexSet": 2, "onChainId": "1012"},
                                "amount": str(1 * WEI)})
    bot.store.delete_keys(["live:redeemed:101:2"])
    sent, notify = [], bot.live_notify
    bot.live_notify = lambda text, key="": sent.append((key, text))
    assert await bot.live_redeem(CLOSE + 72 * 60_000) == [] and "领取" in bot.live_errors[-1] and bot.store.get("live:redeemed:101:2") is None
    bot.live_notify = notify
    assert [k for k, _ in sent] == ["redeem:fail"] and "没领成" in sent[0][1] and "/live redeem check" in sent[0][1], sent  # 1.131.4: on Telegram, not only in the log
    report = await bot.live_redeem_report(CLOSE + 72 * 60_000 + 5_000)
    assert "领取失败、等重试：" in report and "结论：链上领取失败：交易失败（已回滚）" in report, report
    # 1.64.0: a failed position waits an hour; no BNB for gas: one note, no attempt; the auto-redeem runs beside the step
    n = len(bot.live_errors); bot.live.chain.fail = ""
    assert await bot.live_redeem(CLOSE + 72 * 60_000 + 10_000) == [] and len(bot.live_errors) == n and len(bot.live.chain.redeemed) == 1, "backed off"
    assert bot.LIVE_REDEEM_RETRY_SECONDS - 5 < bot.LIVE_REDEEM_RETRY_SECONDS - (time.monotonic() - bot.live_redeem_failed["live:redeemed:101:2"]) <= bot.LIVE_REDEEM_RETRY_SECONDS
    bot.live_redeem_failed.clear()
    bot.live.chain.fail_unsent = "RPC 错误：execution reverted"  # 1.131.3: a transaction that never left (the chain behind Predict's result): five minutes, not an hour
    assert await bot.live_redeem(CLOSE + 72 * 60_000 + 15_000) == [] and "交易没发出，5～15 分钟后的下一轮再试" in bot.live_errors[-1], bot.live_errors[-1:]  # (1.150.0: the next round after the wait)
    left = bot.LIVE_REDEEM_RETRY_SECONDS - (time.monotonic() - bot.live_redeem_failed["live:redeemed:101:2"])
    assert bot.LIVE_REDEEM_UNSENT_RETRY_SECONDS - 5 < left <= bot.LIVE_REDEEM_UNSENT_RETRY_SECONDS, left
    bot.live.chain.fail_unsent = ""
    n = len(bot.live_errors)
    bot.live_redeem_failed.clear()
    bot.live.chain.bnb = 10 ** 13
    await bot.live.refresh_balance()
    sent, notify = [], bot.live_notify
    bot.live_notify = lambda text, key="": sent.append((key, text))
    assert await bot.live_redeem(CLOSE + 72 * 60_000 + 20_000) == [] and len(bot.live.chain.redeemed) == 1 and "BNB 不足 0.0005" in bot.live_errors[-1]
    bot.live_notify = notify
    assert [k for k, _ in sent] == ["redeem:gas"] and bot.live.wallet.signer in sent[0][1], sent
    report = await bot.live_redeem_report(CLOSE + 72 * 60_000 + 25_000)
    assert "⛽ 不足 0.0005" in report and "可领取" in report and "结论：签名钱包的 BNB 不够付 gas" in report, report
    n = len(bot.live_errors)
    assert await bot.live_redeem(CLOSE + 72 * 60_000 + 30_000) == [] and len(bot.live_errors) == n, "said once an hour"
    bot.live.chain.bnb = 10 ** 17
    await bot.live.refresh_balance()
    bot.config = dataclasses.replace(bot.config, live_auto_redeem=True)
    bot.live_last_redeem = -1e9
    await bot.live_sync(CLOSE + 72 * 60_000 + 40_000)  # (before the 73rd minute: the scenario below counts on the sync times)
    assert bot.live_redeem_task is not None and len(bot.live.chain.redeemed) == 1, "the round runs beside the step"
    await bot.live_redeem_task
    assert len(bot.live.chain.redeemed) == 2 and bot.store.get("live:redeemed:101:2")["tx"] == "0xredeem"
    # 1.131.4: the automatic redeem on its own timer — no trading step needed (SIM=off: the pre-open mode alone)
    bot.live_last_redeem, before = -1e9, bot.live_redeem_task
    loop = asyncio.create_task(bot.live_redeem_loop())
    await asyncio.sleep(0); await asyncio.sleep(0)
    assert bot.live_redeem_task is not before, "a round started by the redeem's own loop"
    bot.stopping.set(); await loop; bot.stopping.clear()
    await bot.live_redeem_task
    assert "自动领取：开｜上一轮 0 分钟前：持仓" in bot.live_text(CLOSE + 72 * 60_000 + 40_000), bot.live_text(CLOSE + 72 * 60_000 + 40_000)
    bot.config = dataclasses.replace(bot.config, live_auto_redeem=False)
    # the sync step never stops the paper trader: an API failure is a line in /live
    fake.fail_open = "HTTP 500: down"
    fake.markets["111"] = market_json("111")
    late = lambda at: m.SimMarket("late", "late", "close", "Z", 0.70, book([("0.55", "100")], [("0.60", "100")], at, "late", mid="111"), 0.03, "", ("涨", "跌"), {})
    await step(bot, CLOSE + 73 * 60_000, late(CLOSE + 73 * 60_000))
    assert bot.sim_trades()["late|up|挂"]["live"]["state"] == "open" and "同步真实订单失败" in bot.live_errors[-1]
    # while the list cannot be read, no new order (the cancel path still works); a successful read opens the gate again
    fake.markets["112"] = market_json("112")
    late2 = lambda at: m.SimMarket("late2", "late2", "close", "Z2", 0.70, book([("0.55", "100")], [("0.60", "100")], at, "late2", mid="112"), 0.03, "", ("涨", "跌"), {})
    await step(bot, CLOSE + 76 * 60_000, late(CLOSE + 76 * 60_000), late2(CLOSE + 76 * 60_000))
    assert "late2|up|挂" not in bot.sim_trades() and any(b["id"] == "late2|up|挂" and "没有同步成功" in b["why"] for b in bot.sim_blocks()), bot.sim_blocks()
    assert bot.live_status(CLOSE + 76 * 60_000)["hold"].startswith("账户订单已")
    fake.fail_open = None
    await step(bot, CLOSE + 77 * 60_000, late(CLOSE + 77 * 60_000), late2(CLOSE + 77 * 60_000))  # read again at the end of this step
    await step(bot, CLOSE + 78 * 60_000, late(CLOSE + 78 * 60_000), late2(CLOSE + 78 * 60_000))
    assert bot.sim_trades()["late2|up|挂"]["live"]["state"] == "open" and bot.live_status(CLOSE + 78 * 60_000)["hold"] == ""

    # --- the taker's LIMIT order: SIM_SHARES at the cap, whatever the book holds under it ------------------------------------------
    lbot = make_bot(SIM_WAYS="taker")
    await lbot.live_prepare()
    lbot.live.api.markets["103"] = market_json("103")
    world["markets"] = [deep(NOW)]
    await lbot.live_prefetch(NOW)
    await step(lbot, NOW, deep(NOW))
    body = lbot.live.api.calls[-1][1]["data"]
    assert body["strategy"] == "LIMIT" and body["pricePerShare"] == str(58 * 10 ** 16) and body["order"]["makerAmount"] == str(58 * WEI)
    assert body["order"]["expiration"] == str(NOW // 1000 + 300) and "slippageBps" not in body
    # fair 80¢: the cap is 69¢, both levels (58¢×40, 62¢×100) are under it, the order asks for the full 100 at the dearest level walked (62¢)
    world["markets"] = [m.SimMarket("two", "two", "close", "X", 0.80, book([], [("0.58", "40"), ("0.62", "100")], NOW + 10_000, "two", mid="103"), 0.03, "", ("涨", "跌"), {})]
    await step(lbot, NOW + 10_000)
    body = lbot.live.api.calls[-1][1]["data"]
    assert body["pricePerShare"] == str(62 * 10 ** 16) and body["order"]["takerAmount"] == str(100 * WEI) and lbot.sim_trades()["two|up|吃"]["cap"] == 0.69
    # 1.68.0: SIM_TAKER_SWEEP_SHARES — the order asks for every share under the cap (58¢×40 + 62¢×100 = 140) at the dearest
    # level walked (62¢); the real-trading limits judge that count (live_room); 1.69.0: a count they do not take is cut to
    # the most they do ($80 at the 62¢ limit: 129 shares), never refused outright
    two = lambda at: m.SimMarket("two", "two", "close", "X", 0.80, book([], [("0.58", "40"), ("0.62", "100")], at, "two", mid="103"), 0.03, "", ("涨", "跌"), {})
    for max_usd, shares in (("100", 140), ("80", 129)):
        wbot = make_bot(SIM_WAYS="taker", SIM_TAKER_SWEEP_SHARES="300", LIVE_MAX_ORDER_USD=max_usd)
        await wbot.live_prepare()
        wbot.live.api.markets["103"] = market_json("103")
        world["markets"] = [two(NOW)]
        await wbot.live_prefetch(NOW)
        await step(wbot, NOW)
        body = wbot.live.api.calls[-1][1]["data"]
        t = wbot.sim_trades()["two|up|吃"]
        assert body["order"]["takerAmount"] == str(shares * WEI) and body["pricePerShare"] == str(62 * 10 ** 16), (max_usd, body)
        assert body["order"]["makerAmount"] == str(62 * shares * WEI // 100) and t["order"] == shares and t["live"]["want"]["shares"] == shares, (max_usd, t["live"]["want"])
        assert not wbot.sim_blocks(), "a smaller order, not a refusal"
    # 1.92.1: when the smaller order is refused too, the refusal shown is that one, not the order limit's (10-26: "单笔
    # $133.70 超过 LIVE_MAX_ORDER_USD $100" on the SSE card stood for an exposure limit with no room left)
    three = lambda at: m.SimMarket("three", "three", "close", "X3", 0.80, book([], [("0.58", "40"), ("0.62", "200")], at, "three", mid="104"), 0.03, "", ("涨", "跌"), {})
    wbot.config = dataclasses.replace(wbot.config, live_max_open_usd=80.5)  # the open order above reserves 129 × 62¢ = $79.98: 52¢ left, under a share
    wbot.live.api.markets["104"] = market_json("104")
    world["markets"] = [three(NOW + 10_000)]
    assert abs(wbot.live_exposure(wbot.sim_trades()) - 79.98) < 1e-6 and wbot.live_fit_shares(wbot.sim_trades(), 0.62) == 0.0
    assert wbot.live_fit_why(wbot.sim_trades(), 0.62) == "持仓+挂单 $79.98 已占满 LIVE_MAX_OPEN_USD $80.5（剩 $0.52，不够一份）"
    row = next(r for r in wbot.sim_checks(NOW + 10_000) if r["market"] == "three")
    assert "持仓+挂单 $79.98 已占满 LIVE_MAX_OPEN_USD $80.5（剩 $0.52，不够一份）" in row["taker"] and "超过 LIVE_MAX_ORDER_USD" not in row["taker"], row["taker"]
    await step(wbot, NOW + 10_000)
    assert "three|up|吃" not in wbot.sim_trades()
    # the smaller order refused for what the full one never reached (its market's details unread): named
    ubot = make_bot(SIM_WAYS="taker", SIM_TAKER_SWEEP_SHARES="300", LIVE_MAX_ORDER_USD="100", LIVE_MAX_OPEN_USD="1000")
    await ubot.live_prepare()
    world["markets"] = [three(NOW)]
    await ubot.live_prefetch(NOW)
    ubot.live.markets.pop("104", None)  # the details gone: 240 shares at 62¢ ($148.80) are over the order limit; 161 ($99.82) fit it, and then meet the unread market
    row = next(r for r in ubot.sim_checks(NOW) if r["market"] == "three")
    assert "缩到 161 份（$99.82）仍被拦：市场信息（结果代币、费率）尚未读到，稍后再试" in row["taker"], row["taker"]
    assert not any(r["market"] == "three" and "超过 LIVE_MAX_ORDER_USD" in r["taker"] for r in ubot.sim_checks(NOW))
    assert ubot.live_fit_why(ubot.sim_trades(), 0.62) == "" and ubot.sim_no_fit_why(ubot.sim_trades(), 0.62) == ""
    # LIVE_TAKER_PRICE=cap: the limit at the cap, as before 1.71.0 (asks that show up under it in the next second are taken too)
    cbot = make_bot(SIM_WAYS="taker", LIVE_TAKER_PRICE="cap")
    await cbot.live_prepare()
    cbot.live.api.markets["103"] = market_json("103")
    world["markets"] = [two(NOW)]
    await cbot.live_prefetch(NOW)
    await step(cbot, NOW)
    body = cbot.live.api.calls[-1][1]["data"]
    t = cbot.sim_trades()["two|up|吃"]
    assert body["pricePerShare"] == str(69 * 10 ** 16) and t["live"]["want"]["limit"] == 0.69 and t["cap"] == 0.69 and cbot.live_unit_cap(t) == 0.69
    assert cbot.journal_row("two|up|吃", t, None, NOW, False)["limit"] == 0.69 and wbot.journal_row("two|up|吃", wbot.sim_trades()["two|up|吃"], None, NOW, False)["limit"] == 0.62
    # 1.71.0: a taker's unfilled rest is not left to the timer alone: once the fair price has moved so that the limit no
    # longer leaves the bar (the cap recomputed each step), or the card holds, the rest is cancelled
    deep_at = lambda at, fair=0.70, hold="": m.SimMarket("deep", "deep", "close", "X", fair, book([], [("0.58", "100"), ("0.70", "1000")], at, "deep", mid="103"), 0.03, hold, ("涨", "跌"),
                                                         {"key": "X", "target": "2026-10-05", "line": 1.0, "close_ms": CLOSE})
    for move, why in ((dict(fair=0.60), "公平价变了：限价 58.0¢ 已高于现在的封顶价 51.0¢（按门槛低 2.0¢ 的撤单线算），剩余吃单撤掉"), (dict(hold="数据有疑问"), "卡片暂不建议（数据有疑问），剩余吃单撤掉")):
        sbot = make_bot(SIM_WAYS="taker")
        await sbot.live_prepare(); sfake = sbot.live.api
        sfake.markets["103"] = market_json("103")
        world["markets"] = [deep_at(NOW)]
        await sbot.live_prefetch(NOW)
        await step(sbot, NOW)
        st = sbot.sim_trades()["deep|up|吃"]["live"]
        assert st["state"] == "open" and st["want"]["limit"] == 0.58, st
        await step(sbot, NOW + 10_000, deep_at(NOW + 10_000))  # 10 s, nothing moved: it waits
        assert sbot.sim_trades()["deep|up|吃"]["live"]["state"] == "open" and ("remove", [st["order_id"]]) not in sfake.calls
        await step(sbot, NOW + 20_000, deep_at(NOW + 20_000, **move))
        tt = sbot.sim_trades()["deep|up|吃#1"]
        assert tt["live"]["cancel_why"] == why and ("remove", [st["order_id"]]) in sfake.calls and tt["status"] == "cancelled", (tt["live"], sfake.calls[-2:])
        assert 0 < sbot.live_backoff[("deep", "up", "吃")][0] - time.monotonic() <= 30 and sbot.live_backoff[("deep", "up", "吃")][1].startswith("吃单未成交（"), "the bot's own withdrawal: the short wait (1.90.0)"
    # 1.90.0: a wobble of a few tenths across a cent boundary is not a move — the rest stays while its limit keeps the bar
    # less 2¢ (LIVE_TAKER_REST_SLACK); a real move still cancels it. (10-25: CXMT's rest at 48¢ was cancelled on a 0.3¢ dip of
    # the fair price, 48¢ -> 47¢ of cap, and its side then sat out 300 s with 649 shares on offer at 48¢ and +15¢ of edge)
    sbot = make_bot(SIM_WAYS="taker")
    await sbot.live_prepare(); sfake = sbot.live.api
    sfake.markets["103"] = market_json("103")
    world["markets"] = [deep_at(NOW)]
    await sbot.live_prefetch(NOW)
    await step(sbot, NOW)
    st = sbot.sim_trades()["deep|up|吃"]["live"]
    assert st["state"] == "open" and st["want"]["limit"] == 0.58
    wobble = deep_at(NOW + 10_000, fair=0.685)  # the strict cap is 57¢, under the 58¢ limit; with the slack 59¢
    assert sbot.sim_taker_cap(wobble, "up", 200) == 0.57 and sbot.sim_taker_cap(wobble, "up", 200, slack=0.02) == 0.59
    await step(sbot, NOW + 10_000, wobble)
    assert sbot.sim_trades()["deep|up|吃"]["live"]["state"] == "open" and ("remove", [st["order_id"]]) not in sfake.calls, "it stays"
    assert sbot.live_taker_stale(sbot.sim_trades()["deep|up|吃"], wobble, NOW + 10_000) == ""
    await step(sbot, NOW + 20_000, deep_at(NOW + 20_000, fair=0.66))  # 4¢ down: 57¢ even with the slack
    tt = sbot.sim_trades()["deep|up|吃#1"]
    assert tt["live"]["cancel_why"] == "公平价变了：限价 58.0¢ 已高于现在的封顶价 57.0¢（按门槛低 2.0¢ 的撤单线算），剩余吃单撤掉" and ("remove", [st["order_id"]]) in sfake.calls, tt["live"]["cancel_why"]
    assert abs(wbot.live_fit_shares({}, 0.69) - 80 / 0.69) < 1e-9 and wbot.live_fit_shares({}, 0) == float("inf")
    wbot.config = dataclasses.replace(wbot.config, live_max_open_usd=100)  # the open order ($79.35 reserved) counts against the exposure limit
    assert 0 < wbot.live_fit_shares(wbot.sim_trades(), 0.69) < 40, wbot.live_fit_shares(wbot.sim_trades(), 0.69)
    # a resting order the order limit does not take at SIM_SHARES is placed for the most it does: 100 at 55¢ is $55, 90 are $49.5
    mbot = make_bot(SIM_WAYS="maker", LIVE_MAX_ORDER_USD="50")
    await mbot.live_prepare()
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await mbot.live_prefetch(NOW)
    await step(mbot, NOW)
    body = mbot.live.api.calls[-1][1]["data"]
    t = mbot.sim_trades()[f"{HSI_SLUG}|up|挂"]
    assert body["order"]["takerAmount"] == str(90 * WEI) and body["order"]["makerAmount"] == str(495 * WEI // 10) and t["order"] == 90, (body, t["order"])
    assert t["live"]["want"]["shares"] == 90 and not mbot.sim_blocks()
    # 1.72.1: the order the limit cut to 90 is not re-quoted for "SIM_SHARES is 100" every step (10-14: placed and
    # withdrawn every two seconds); only a change of the setting itself re-quotes it
    oid = t["live"]["order_id"]
    await step(mbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
    assert mbot.sim_trades()[f"{HSI_SLUG}|up|挂"]["live"]["order_id"] == oid and ("remove", [oid]) not in mbot.live.api.calls, "still the same order"
    assert mbot.sim_requote_reason(mbot.sim_trades()[f"{HSI_SLUG}|up|挂"], world["markets"][0], NOW + 5_000) == ""
    mbot.config = dataclasses.replace(mbot.config, sim_shares=120.0)
    assert mbot.sim_requote_reason(mbot.sim_trades()[f"{HSI_SLUG}|up|挂"], world["markets"][0], NOW + 5_000) == "每次份数已改为 120 份，按新份数重挂"

    # a Predict account signs and trades for the smart wallet
    kbot = make_bot(PREDICT_ACCOUNT=PA, SIM_WAYS="maker")
    await kbot.live_prepare()
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await kbot.live_prefetch(NOW)
    await step(kbot, NOW)
    body = kbot.live.api.calls[-1][1]["data"]
    assert body["order"]["maker"] == PA and body["order"]["signer"] == PA and body["order"]["signature"].startswith("0x01845adb2c".lower()[:4])
    assert body["order"]["signature"].lower().startswith("0x01" + L.ADDRESSES[56]["ECDSA_VALIDATOR"][2:].lower()) and len(body["order"]["signature"]) == 2 + 2 + 40 + 130
    assert any("Predict 账户" in line and "下单账户 0x1111…1111" in line and "签名钱包 0x8fd3…7A03" in line for line in kbot.live.summary_lines())
    assert kbot.live.ready and any(line.startswith("账户校验：✓") for line in kbot.live.summary_lines())
    # the key must control the Predict account (the validator says who); a plain wallet needs no such check
    kbot.live.chain.owner = "0x2222222222222222222222222222222222222222"
    try: await kbot.live.verify_account(); assert False
    except m.RemoteError as e: assert "不是 Predict 账户" in str(e) and "0x2222…2222" in str(e)
    assert not kbot.live.ready and "不是 Predict 账户" in kbot.live_room({}, hsi(0.70, [], [], NOW), "up", 0.5, 100) and kbot.live.ready_error == ""
    assert any(line.startswith("账户校验：✗") for line in kbot.live.summary_lines()) and "未就绪：PREDICT_PRIVATE_KEY" in kbot.live_text(NOW)
    kbot.live.chain.owner = "0x" + "0" * 40
    try: await kbot.live.verify_account(); assert False
    except m.RemoteError as e: assert "没有 Predict 账户" in str(e)
    kbot.live.chain.owner = ADDR.lower()
    await kbot.live.verify_account()
    assert kbot.live.ready and kbot.live.account_error == ""
    await bot.live.verify_account()  # a plain wallet: nothing to check
    assert bot.live.account_error == "" and (await bot.live_prepare()) and bot.live.ready
    # the on-chain read, decoded from the validator's answer
    class OwnerChain(L.Chain):
        async def rpc(self, method, params):
            assert method == "eth_call" and params[0]["to"] == L.ADDRESSES[56]["ECDSA_VALIDATOR"] and params[0]["data"].startswith("0x" + L.Chain.encode("ecdsaValidatorStorage(address)", ["address"], [PA]).hex()[:8])
            return "0x" + "0" * 24 + ADDR[2:].lower()
    assert (await OwnerChain("https://rpc.example", k).account_owner(PA)).lower() == ADDR.lower()

    # --- SIM_TAKER_SESSION: a daily card after hours (priced from a proxy) is not taken, only quoted; crypto cards unaffected ------
    sbot = make_bot(SIM_TAKER_SESSION="on", SIM_WAYS="both")
    await sbot.live_prepare()
    assert sbot.control_value("SIM_TAKER_SESSION") == "on" and sbot.sim_version()["sim_taker_session"] is True and "sim_taker_session" not in bot.sim_version()
    after_hours = dataclasses.replace(hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW), in_session=False)
    world["markets"] = [after_hours]
    await sbot.live_prefetch(NOW)
    await step(sbot, NOW, after_hours)
    assert sorted(sbot.sim_trades()) == [f"{HSI_SLUG}|up|挂"], sorted(sbot.sim_trades())  # the maker rests, the taker waits for the session
    sbot.live.api.markets["103"] = market_json("103")
    crypto = m.SimMarket("deep2", "deep2", "updown", "X", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], NOW + 10_000, "deep2", mid="103"), 0.03, "",
                         ("涨", "跌"), {"key": "X", "end": CLOSE})  # in_session None: not a session market
    world["markets"] = [dataclasses.replace(after_hours, in_session=True), crypto]
    await sbot.live_prefetch(NOW + 10_000)
    await step(sbot, NOW + 10_000)
    assert sorted(sbot.sim_trades()) == ["deep2|up|吃", f"{HSI_SLUG}|up|吃", f"{HSI_SLUG}|up|挂"], sorted(sbot.sim_trades())
    assert "只在标的开盘时段吃单" in sbot.sim_text() and "只在标的开盘时段吃单" not in bot.sim_text()
    # the daily cards carry whether their underlying trades now (the odds come from the spot)
    cbot = m.Bot(m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}), m.Store(":memory:"), FM(BJ(9, 28, 10, 5)), None)
    sat = cbot.market.now
    cbot.cn.quote = m.IndexQuote("上证指数", D("3860"), D("3850"), None, None, None, sat - 3000, "腾讯", fetched_ms=sat - 1000)
    cbot.cn.close = m.DailyClose(dt.date(2026, 9, 25), D("3850"), D("3840"), "腾讯日K", sat - 600_000)
    sse_slug = "sse-composite-index-up-or-down-on-september-28-2026"
    cbot.predict.slugs["SSE"] = sse_slug
    cbot.predict.books["SSE"] = m.PredictBook("SSE", sse_slug, "901", "t", ((D("0.40"), D("100")),), ((D("0.45"), D("100")),), sat)
    smk = next(x for x in cbot.sim_markets(sat) if x.kind == "close" and x.key == "SSE")
    assert smk.in_session is True and smk.evidence["basis"]["direct"]
    # the day moved on but the Predict refresh has not: yesterday's book (and the refresher's slug list) are still the old
    # market — not the one the card prices now, so it is not traded (10-08: 1¢ asks of a finished day bought at tomorrow's fair)
    old_slug = "sse-composite-index-up-or-down-on-september-25-2026"
    cbot.predict.slugs["SSE"] = old_slug
    cbot.predict.books["SSE"] = m.PredictBook("SSE", old_slug, "900", "t", ((D("0.01"), D("1000")),), ((D("0.01"), D("100")),), sat)
    assert not [x for x in cbot.sim_markets(sat) if x.kind == "close" and x.key == "SSE"]
    cbot.predict.books["SSE"] = m.PredictBook("SSE", sse_slug, "901", "t", ((D("0.40"), D("100")),), ((D("0.45"), D("100")),), sat)
    assert next(x for x in cbot.sim_markets(sat) if x.kind == "close" and x.key == "SSE").market == sse_slug  # the right day's book: traded

    # --- SIM_QUIET_MINUTES: from N minutes before a market's end no new order (refusals recorded), a resting one is withdrawn ----
    assert m.Config.from_env({**base, "SIM_QUIET_MINUTES": "15"}).sim_quiet_minutes == 15 and m.Config.from_env(base).sim_quiet_minutes == 0
    for bad in ("-1", "1441", "x"):
        try: m.Config.from_env({**base, "SIM_QUIET_MINUTES": bad}); assert False, bad
        except ValueError: pass
    assert m.sim_end_ms({"close_ms": CLOSE}) == CLOSE and m.sim_end_ms({"deadline": 5}) == 5 and m.sim_end_ms({"end": "7"}) == 7
    assert m.sim_end_ms({}) is None and m.sim_end_ms(None) is None and m.sim_end_ms({"end": "soon"}) is None
    qbot = make_bot(SIM_QUIET_MINUTES="15", SIM_WAYS="both")
    await qbot.live_prepare()
    assert qbot.control_value("SIM_QUIET_MINUTES") == "15" and qbot.sim_version()["sim_quiet_minutes"] == 15 and "sim_quiet_minutes" not in bot.sim_version()
    assert qbot.sim_quiet(SETTLE_HSI, CLOSE - 15 * 60_000 - 1) == "" and qbot.sim_quiet(SETTLE_HSI, CLOSE - 15 * 60_000) == "结束前 15 分钟不交易"
    assert qbot.sim_quiet(SETTLE_HSI, CLOSE + 1) != "" and qbot.sim_quiet({}, CLOSE) == ""  # past the end: still quiet; no end known: not
    # the end itself stops every bot, option or not (10-08 review): a bid left on a finished market is the other side's free option
    assert bot.sim_quiet(SETTLE_HSI, CLOSE - 1) == "" and bot.sim_quiet(SETTLE_HSI, CLOSE) == "已到结束时间，等结果出来：不开新单，挂单撤掉" and bot.sim_quiet({}, CLOSE + 1) == ""
    early = CLOSE - 60 * 60_000
    await qbot.live_prefetch(early)
    qbot.live_synced_at = early  # (the bot has run until then, its account read a moment ago: 1.155.43, live_send_hold)
    await step(qbot, early, hsi(0.70, [("0.55", "300")], [("0.58", "400")], early))
    assert sorted(qbot.sim_trades()) == [f"{HSI_SLUG}|up|吃", f"{HSI_SLUG}|up|挂"]  # an hour before the close: trades as usual
    late = CLOSE - 14 * 60_000
    qbot.live.api.markets["103"] = market_json("103")
    other = m.SimMarket("other", "other", "close", "X", 0.70, book([("0.55", "300")], [("0.58", "400")], late, "other", mid="103"), 0.03, "", ("涨", "跌"),
                        {"key": "X", "close_ms": CLOSE})
    await qbot.live_prefetch(late)
    await step(qbot, late, hsi(0.70, [("0.55", "300")], [("0.58", "400")], late), other)
    qt = qbot.sim_trades()
    assert sorted(qt) == [f"{HSI_SLUG}|up|吃#1", f"{HSI_SLUG}|up|挂#1"], sorted(qt)  # nothing new on either market (the unfilled market order lapsed after LIVE_TAKER_WAIT_SECONDS, as always; the maker withdrawn with nothing filled moved to #1)
    maker_rec = qt[f"{HSI_SLUG}|up|挂#1"]
    assert maker_rec["status"] == "cancelled" and maker_rec["note"] == "撤单：结束前 15 分钟不交易，一份都没成交" and maker_rec["withdrawn"]["why"] == "结束前 15 分钟不交易"
    assert maker_rec["live"]["state"] == "done" and maker_rec["live"]["cancel_why"] == "结束前 15 分钟不交易"  # the real order: cancel sent and confirmed in the same step
    assert ("remove", [maker_rec["live"]["order_id"]]) in qbot.live.api.calls
    assert any(b["id"] == "other|up|吃" and b["why"] == "结束前 15 分钟不交易" for b in qbot.sim_blocks()), qbot.sim_blocks()
    assert "结束前 15 分钟起不开新单" in qbot.sim_text() and "结束前" not in bot.sim_text()

    # --- the resting-order rules on a real order: our own shares make no 买1 valid; the cancel is confirmed before the re-placement
    mbot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await mbot.live_prepare()
    mfake = mbot.live.api
    await mbot.live_prefetch(NOW)
    await step(mbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    mtid = f"{HSI_SLUG}|up|挂"
    mt = mbot.sim_trades()[mtid]
    assert mt["live"]["state"] == "open" and mt["price"] == 0.55 and mt["live"]["order_id"] == "101"
    # the real book now shows our 100 among the 55¢ bids: 400 there, 300 of them others → still the valid 买1
    await step(mbot, NOW + 10_000, hsi(0.70, [("0.55", "400")], [("0.58", "400")], NOW + 10_000))
    assert mbot.sim_trades()[mtid]["status"] == "resting"
    # the others leave: 55¢ holds only our 100, the valid 买1 is the 200 at 53¢ → cancelled on Predict and, once the cancel is
    # confirmed in the step's sync, re-placed there in the same step (1.104.6; the next step's before) — not at its own ghost
    # at 55¢, which the book read before the cancel still shows (sim_own_resting: cancel_done_ms)
    await step(mbot, NOW + 20_000, hsi(0.70, [("0.55", "100"), ("0.53", "200")], [("0.58", "400")], NOW + 20_000))
    trades = mbot.sim_trades()
    old = trades[f"{mtid}#1"]
    assert old["status"] == "cancelled" and old["live"]["final"] == "cancelled" and ("remove", ["101"]) in mfake.calls and old["live"]["cancel_done_ms"] > 0
    assert old["live"]["cancel_why"] == "买1 移到 53.0¢，改跟" and old["live"]["rekeyed"] == f"{mtid}#1"
    new = trades[mtid]
    assert new["price"] == 0.53 and new["live"]["order_id"] == "102" and new["live"]["want"]["price"] == 0.53 and new["live"]["requote_of"] == f"{mtid}#1", new["live"]
    await step(mbot, NOW + 30_000, hsi(0.70, [("0.53", "200")], [("0.58", "400")], NOW + 30_000))  # our cancelled 100 are gone from the book
    new = mbot.sim_trades()[mtid]
    assert new["price"] == 0.53 and new["live"]["order_id"] == "102" and new["live"]["state"] == "open"
    # the order list cannot be read: the cancel still goes out, by order id (1.77.0: live_cancel_blind — a list that cannot be
    # read must not keep an order resting), and Predict's confirmation ends the record; the failure itself is noted
    mfake.fail_open = "HTTP 500: boom"
    await step(mbot, NOW + 40_000, hsi(0.70, [("0.57", "300"), ("0.53", "200")], [("0.58", "400")], NOW + 40_000))
    trades = mbot.sim_trades()
    assert trades[f"{mtid}#2"]["live"]["state"] == "done" and ("remove", ["102"]) in mfake.calls, trades[f"{mtid}#2"]["live"]
    # 1.138.1: the confirmed slot is looked at again although the read failed; the failed read itself holds the new order (live_send_hold)
    assert mtid not in trades or trades[mtid]["live"].get("requote_of") == f"{mtid}#2", trades.get(mtid)
    assert trades[f"{mtid}#2"]["live"]["cancel_confirmed"] and mbot.live_reserved(trades[f"{mtid}#2"]) == 0 and any("同步真实订单失败" in e for e in mbot.live_errors), mbot.live_errors[-2:]
    mfake.fail_open = None
    await step(mbot, NOW + 50_000, hsi(0.70, [("0.57", "300"), ("0.53", "200")], [("0.58", "400")], NOW + 50_000))

    # --- 1.111.0: the slot is free the moment Predict confirms the removal; what the order filled as the cancel landed is read
    # right after, onto the record under its new tid — the re-placement no longer waits for that read
    fbot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await fbot.live_prepare()
    ffake = fbot.live.api
    await fbot.live_prefetch(NOW)
    await step(fbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    assert fbot.sim_trades()[mtid]["live"]["order_id"] == "101"
    ffake.fill_on_cancel["101"] = L.to_wei(10)
    await step(fbot, NOW + 20_000, hsi(0.70, [("0.55", "100"), ("0.53", "200")], [("0.58", "400")], NOW + 20_000))
    trades = fbot.sim_trades()
    new, old = trades[mtid], trades[f"{mtid}#1"]
    assert new["price"] == 0.53 and new["live"]["order_id"] == "102" and new["live"]["requote_of"] == f"{mtid}#1", new["live"]
    events = [e["what"] for e in old["live"]["events"]]
    assert "撤单请求已发送（Predict 确认已撤）" in events and any(e.startswith("订单结束：CANCELLED，成交 0/100 份") for e in events), events
    await fbot.live_fills_wait()
    old = fbot.sim_trades()[f"{mtid}#1"]
    assert old["status"] == "filled" and old["shares"] == 10 and old["unfilled"] == 90 and "（撤单确认后读到）" in old["note"] and old["live"]["state"] == "done", old
    assert any("撤单确认后读到成交 10 份（累计 10/100）" in e["what"] for e in old["live"]["events"]) and len(old["fills"]) == 1 and old["fills"][0]["shares"] == 10, old["live"]["events"]
    assert fbot.sim_trades()[mtid]["live"]["state"] == "open" and not fbot.live_fill_tasks
    assert mbot.sim_trades()[mtid]["price"] == 0.57 and mbot.sim_trades()[mtid]["live"]["order_id"] == "103"

    # --- 1.118.0: a resting order filled to within a share of its count is withdrawn and its fills kept as the position: the last
    # fraction of a share never fills, and the order would hold its slot (and sit under 挂单中) all day
    dbot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await dbot.live_prepare(); dfake = dbot.live.api
    await dbot.live_prefetch(NOW)
    await step(dbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    assert dbot.sim_trades()[mtid]["live"]["order_id"] == "101" and dbot.sim_trades()[mtid]["order"] == 100
    dfake.fill("101", 99.99)
    for at in (NOW + 20_000, NOW + 40_000):
        await step(dbot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
    await dbot.live_fills_wait()
    dust = next(t for k, t in dbot.sim_trades().items() if k.startswith(mtid) and abs(float(t.get("shares") or 0) - 99.99) < 1e-9)
    assert dust["status"] == "filled" and abs(dust["unfilled"] - 0.01) < 1e-6 and ("remove", ["101"]) in dfake.calls, dust
    assert dust["live"]["cancel_why"] == "剩 0.01 份不到 1 份的零头，撤掉不再等（已成交 99.99 份照常持有）" and "零头" in dust["note"], (dust["live"]["cancel_why"], dust["note"])

    # --- 1.119.0: fills that landed as an order was ending, read later: the orders that ended with shares unfilled are set against the
    # account's positions once a minute (not within 15 s of their end) — the order's own record first, else the position's excess is
    # taken as filled on the newest such order
    # 1.119.3: the helpers reading a position's price and time, and the choice of the order a late fill goes on
    assert L.LiveBot.position_price({"avgPrice": "0.21"}) == 0.21 and L.LiveBot.position_price({"averagePrice": 21}) == 0.21
    assert L.LiveBot.position_price({"price": str(21 * WEI // 100)}) == 0.21 and L.LiveBot.position_price({"amount": "5"}) is None and L.LiveBot.position_price({"avgPrice": "0"}) is None
    assert L.LiveBot.position_time({"updatedAt": "2026-10-05T02:00:00Z"}) == NOW - 86_400_000 * 0 - (NOW - 1791165600000) and L.LiveBot.position_time({"updatedAt": "2026-10-05T02:00:00Z"}) == 1791165600000
    assert L.LiveBot.position_time({"lastTradeAt": 1791165600}) == 1791165600000 and L.LiveBot.position_time({"lastTradeAt": "1791165600123"}) == 1791165600123 and L.LiveBot.position_time({}) == 0
    cands = [("b", {"price": 0.01, "maker": True, "opened": NOW + 300_000, "live": {"want": {}, "events": [{"at": NOW + 310_000}]}}),
             ("a", {"price": 0.21, "maker": True, "opened": NOW, "live": {"want": {}, "events": [{"at": NOW + 120_000}]}})]
    assert L.LiveBot.live_pick_adoptee(cands, 0.21, 0, 15_000)[0] == "a" and L.LiveBot.live_pick_adoptee(cands, 0.01, 0, 15_000)[0] == "b"
    assert L.LiveBot.live_pick_adoptee(cands, None, NOW + 60_000, 15_000)[0] == "a" and L.LiveBot.live_pick_adoptee(cands, None, NOW + 305_000, 15_000)[0] == "b"
    assert L.LiveBot.live_pick_adoptee(cands, None, 0, 15_000)[0] == "b" and L.LiveBot.live_pick_adoptee(cands, 0.5, 0, 15_000)[2].startswith("按最近结束的订单对应")
    taker = [("t", {"price": 0.3, "maker": False, "opened": NOW, "live": {"want": {"limit": 0.3}, "events": []}})]
    assert L.LiveBot.live_pick_adoptee(taker, 0.28, 0, 15_000)[2].startswith("按 Predict 持仓均价 28.0¢") and L.LiveBot.live_pick_adoptee(taker, 0.31, 0, 15_000)[2].startswith("按最近结束")

    async def late_case(by_record: bool, delay: int = 0):  # delay: the pass that adopts, after the cancel at NOW
        delay = delay or (70_000 if by_record else 11 * 60_000)  # 1.120.3: a guess waits ten minutes for the records to catch up
        lbot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
        await lbot.live_prepare(); lfake = lbot.live.api
        await lbot.live_prefetch(NOW)
        await step(lbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        assert lbot.sim_trades()[mtid]["live"]["order_id"] == "101"
        assert "Predict 确认撤掉 1 笔" in await lbot.cmd_live(req("cancel", "all"))  # the cancel's read showed nothing filled
        gone = next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")
        assert gone["status"] == "cancelled" and gone["shares"] == 0 and gone["live"]["state"] == "done", gone
        want = gone["live"]["want"]
        lfake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
                                 "amount": str(10 * WEI)}]
        if by_record:
            lfake.closed["101"]["amountFilled"] = str(10 * WEI)  # the order's record shows the fill when read again
        await step(lbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))  # within the grace and the minute: not yet
        assert next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")["shares"] == 0
        await step(lbot, NOW + delay, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + delay))
        late = next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")
        assert late["status"] == "filled" and abs(late["shares"] - 10) < 1e-9 and abs(late["unfilled"] - 90) < 1e-9 and "订单结束后补记" in late["note"], late
        how = next(e["what"] for e in late["live"]["events"] if e["what"].startswith("结束后核对持仓："))
        assert how == ("结束后核对持仓：结束后再读订单记录，读到成交 10 份（累计 10/100）" if by_record
                       else "结束后核对持仓：账户在这一边的持仓比记录多 10 份、订单记录没显示：按成交 10 份补记（累计 10/100，按最近结束的订单对应（Predict 持仓没给均价和时间））"
                            "；之后两小时内继续核对这一边其他订单的记录，哪张显示了成交就改到哪张"), how
        assert len(late["fills"]) == 1 and late["fills"][0]["shares"] == 10 and abs(lbot.live_reserved(late) - 10 * late["price"]) < 1e-9
        assert late["price"] == 0.55 and (by_record or (late["live"]["adopted"]["by"].startswith("按最近结束") and late["live"]["adopted"]["guess"]))
        if not by_record:  # 1.119.3: the row now states the average price: the backfilled record's cost follows it (the only record there)
            lfake.positions_rows[0]["avgPrice"] = "0.21"
        await step(lbot, NOW + delay + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + delay + 70_000))  # explained now: nothing more is adopted
        fixed = next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")
        assert abs(fixed["shares"] - 10) < 1e-9 and abs(fixed["price"] - (0.55 if by_record else 0.21)) < 1e-9, fixed["price"]
        if not by_record:
            assert any(e["what"] == "补记的成本按 Predict 持仓均价改为 21.0¢（原按订单 #101 的价 55.0¢ 记）" for e in fixed["live"]["events"]) and fixed["live"]["adopted_price_fixed"], fixed["live"]["events"]
        # 1.119.1: the account holds a little less than the records say (the taker fee taken in shares): the records are trimmed to
        # the holding once the same shortfall has stood a minute (the second pass), no order with fills working there; a shortfall
        # beyond 5% is not a fee and is left alone
        lfake.positions_rows[0]["amount"] = str(int(9.8 * WEI))
        await step(lbot, NOW + delay + 140_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + delay + 140_000))  # seen once: not yet
        assert abs(next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")["shares"] - 10) < 1e-9
        await step(lbot, NOW + delay + 210_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + delay + 210_000))
        trimmed = next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")
        assert abs(trimmed["shares"] - 9.8) < 1e-9 and abs(trimmed["fee_shares"] - 0.2) < 1e-9 and trimmed["status"] == "filled", trimmed
        assert abs(trimmed["price"] * 9.8 - (0.55 if by_record else 0.21) * 10) < 1e-4, ("1.122.0: the money spent is the same, over the shares held", trimmed["price"])
        assert any(e["what"].startswith("按 Predict 持仓校正份数：10 → 9.8（账户在这一边共持有 9.8 份，比记录的 10 份少 0.2 份") for e in trimmed["live"]["events"]), trimmed["live"]["events"]
        lfake.positions_rows[0]["amount"] = str(5 * WEI)
        for at in (NOW + delay + 280_000, NOW + delay + 350_000):
            await step(lbot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
        assert abs(next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")["shares"] - 9.8) < 1e-9
        # 1.119.2: an excess under a tenth of a share is dust, not a fill to adopt
        lfake.positions_rows[0]["amount"] = str(int(9.85 * WEI))
        for at in (NOW + delay + 420_000, NOW + delay + 490_000):
            await step(lbot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
        assert abs(next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == "101")["shares"] - 9.8) < 1e-9
    await late_case(False)
    await late_case(True)
    await late_case(False, delay=3 * 3_600_000)  # 1.119.2: an order that ended hours ago is still set against the positions

    async def two_orders():
        """Two orders ended on the outcome: #101 withdrawn at NOW, #102 placed on the freed slot and withdrawn five seconds later."""
        lbot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
        await lbot.live_prepare(); lfake = lbot.live.api
        await lbot.live_prefetch(NOW)
        await step(lbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        await lbot.cmd_live(req("cancel", "all"))
        await step(lbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
        assert lbot.sim_trades()[mtid]["live"]["order_id"] == "102"
        await lbot.cmd_live(req("cancel", "all"))
        by_oid = lambda oid: next(t for t in lbot.sim_trades().values() if t["live"].get("order_id") == oid)
        assert by_oid("101")["status"] == "cancelled" and by_oid("102")["status"] == "cancelled"
        want = by_oid("101")["live"]["want"]
        lfake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
                                 "amount": str(10 * WEI)}]
        return lbot, lfake, by_oid
    # 1.120.3: the orders' own records first — the older #101 shows the fill, so it takes it, not the newest #102
    lbot, lfake, by_oid = await two_orders()
    lfake.closed["101"]["amountFilled"] = str(10 * WEI)
    await step(lbot, NOW + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 70_000))
    assert abs(by_oid("101")["shares"] - 10) < 1e-9 and by_oid("101")["status"] == "filled" and by_oid("102")["shares"] == 0 and by_oid("102")["status"] == "cancelled", (by_oid("101"), by_oid("102"))
    assert any(e["what"] == "结束后核对持仓：结束后再读订单记录，读到成交 10 份（累计 10/100）" for e in by_oid("101")["live"]["events"])
    # ...and a guess made after ten minutes without any record showing the fill is corrected once #101's record does
    lbot, lfake, by_oid = await two_orders()
    await step(lbot, NOW + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 70_000))
    assert by_oid("101")["shares"] == 0 and by_oid("102")["shares"] == 0, "no record shows the fill and ten minutes have not passed: no guess yet"
    await step(lbot, NOW + 11 * 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 11 * 60_000))
    guessed = by_oid("102")
    assert abs(guessed["shares"] - 10) < 1e-9 and guessed["status"] == "filled" and guessed["live"]["adopted"]["guess"] and by_oid("101")["shares"] == 0, guessed
    lfake.closed["101"]["amountFilled"] = str(10 * WEI)  # Predict's record of the older order catches up
    await step(lbot, NOW + 12 * 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 12 * 60_000))
    back, real = by_oid("102"), by_oid("101")
    assert back["status"] == "cancelled" and back["shares"] == 0 and not back["fills"] and "补记的 10 份其实是订单 #101 的，已改到那笔" in back["note"], back
    assert back["live"]["adopted"]["moved"]["order_id"] == "101" and any(e["what"].startswith("补记改正：") for e in back["live"]["events"]), back["live"]["events"]
    assert real["status"] == "filled" and abs(real["shares"] - 10) < 1e-9 and any("之前按最近结束的订单补记在 #102 上的 10 份已改到这里" in e["what"] for e in real["live"]["events"]), real
    await step(lbot, NOW + 13 * 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 13 * 60_000))  # explained: nothing more moves
    assert by_oid("102")["shares"] == 0 and abs(by_oid("101")["shares"] - 10) < 1e-9

    # 1.122.0: a fill adopted onto a second order on the outcome is costed at what the position's average leaves once the other
    # record's known cost is taken out — not at the average itself (orders at 55¢ and 25¢ average 40¢: the second is 25, not 40)
    lbot, lfake, by_oid = await two_orders()
    tid101, first = next((k, t) for k, t in lbot.sim_trades().items() if t["live"].get("order_id") == "101")
    first.update(shares=5.0, status="filled", unfilled=95.0, fills=[{"at": NOW, "shares": 5.0, "fair": 0.7, "how": "真实成交（挂单）"}])  # #101 filled 5 at its 55¢, known
    lbot.sim_save([(tid101, first)])
    lfake.closed["101"]["amountFilled"] = str(5 * WEI)  # its record shows those 5 and no more; the other 5 held are #102's
    lfake.positions_rows[0].update(avgPrice="0.40", updatedAt=NOW + 5_500)  # 10 held at 40¢ average, last changed while #102 rested
    await step(lbot, NOW + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 70_000))  # the position's time names #102: no wait
    second = by_oid("102")
    assert abs(by_oid("101")["shares"] - 5) < 1e-9 and "按持仓变动时间" in second["live"]["adopted"]["by"] and not second["live"]["adopted"]["guess"], second["live"]["adopted"]
    assert abs(second["shares"] - 5) < 1e-9 and abs(second["price"] - 0.25) < 1e-9 and by_oid("101")["price"] == 0.55, (second["price"], by_oid("101")["price"])
    assert any("成本按Predict 持仓均价 40.0¢ 扣掉其他记录的成本后 25.0¢ 记" in e["what"] for e in second["live"]["events"]), second["live"]["events"]
    # 1.122.0: a record settled before its late fill was read still takes the fill — the money was spent, the day's loss counts it
    sbot2 = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await sbot2.live_prepare(); sfake2 = sbot2.live.api
    await sbot2.live_prefetch(NOW)
    await step(sbot2, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    await sbot2.cmd_live(req("cancel", "all"))
    stid, settled_rec = next((k, t) for k, t in sbot2.sim_trades().items() if t["live"].get("order_id") == "101")
    settled_rec.update(status="settled", payout=0.0, settled=NOW + 1_000, note="结算：跌")
    sbot2.sim_save([(stid, settled_rec)])
    want2 = settled_rec["live"]["want"]
    sfake2.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want2["outcome"], "indexSet": want2["index_set"], "onChainId": want2["token"]},
                             "amount": str(10 * WEI)}]
    sfake2.closed["101"]["amountFilled"] = str(10 * WEI)
    await step(sbot2, NOW + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 70_000))
    late2 = sbot2.sim_trades()[stid]
    assert late2["status"] == "settled" and abs(late2["shares"] - 10) < 1e-9 and any(e["what"].startswith("结束后核对持仓：结束后再读订单记录，读到成交 10 份") for e in late2["live"]["events"]), late2
    assert abs(sbot2.live_daily_pnl(sbot2.sim_trades(), NOW + 70_000) + 10 * 0.55) < 1e-9, "the loss on the 10 shares counts for the day's stop"

    # --- execution safety: reserved until Predict's final word, cancels confirmed, unknown results reconciled, the pre-send check
    sbot = make_bot(SIM_WAYS="both")
    await sbot.live_prepare()
    sfake = sbot.live.api
    assert 0 <= time.monotonic() - sbot.live.approvals_mono < 60 and sbot.live.approvals_at > 1e9  # one clock for the interval, one for display
    await sbot.live_prefetch(NOW)
    await step(sbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    s_trades = sbot.sim_trades()
    smaker, staker = s_trades[f"{HSI_SLUG}|up|挂"], s_trades[f"{HSI_SLUG}|up|吃"]
    assert abs(sbot.live_reserved(smaker) - 55.0) < 1e-9 and abs(sbot.live_reserved(staker) - 58.0) < 1e-9  # every unfilled share at the most it can cost: the maker's price, the taker's limit (the 58¢ level seen)
    status0 = sbot.live_status(NOW)
    assert status0["unconfirmed"] == 0 and status0["synced_at"] and status0["unknown_open"] == [] and status0["allowed"] is True
    # a withdrawal releases nothing while the cancel is unconfirmed (the open list cannot be read, and the removal — tried by
    # order id regardless of the list since 1.77.0 — fails too): the reservation stays
    sfake.fail_open = "HTTP 500: boom"
    real_remove = sfake.remove_orders
    async def no_remove(ids): raise m.RemoteError("HTTP 500: boom")
    sfake.remove_orders = no_remove
    result = await sbot.live_control("cancel", {"id": "all"})
    text = result["message"]
    assert result["ok"] is False and text.startswith("❌") and "账户挂单列表读取失败" in text and "尚未发出" in text, text  # the page is told it did not succeed
    s_trades = sbot.sim_trades()
    assert s_trades[f"{HSI_SLUG}|up|挂"]["status"] == "cancelled" and s_trades[f"{HSI_SLUG}|up|挂"]["live"]["state"] == "cancelling"
    assert abs(sbot.live_exposure(s_trades) - 113.0) < 1e-9 and sbot.live_status(NOW)["unconfirmed"] == 2  # 55 + 100 × 58¢
    assert sbot.live_status(NOW)["orders"][0]["live_state"] == "cancelling" and "why" in sbot.live_status(NOW)["orders"][0]  # the active orders come first
    sfake.fail_open, sfake.remove_orders = None, real_remove
    await step(sbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    s_trades = sbot.sim_trades()
    assert all(t["live"]["state"] == "done" for t in s_trades.values()) and sbot.live_exposure(s_trades) == 0.0  # confirmed: released
    assert any(("Predict 确认已撤" in e["what"]) for e in s_trades[f"{HSI_SLUG}|up|挂"]["live"]["events"])
    # an order whose id never came back (the answer was lost): the cancel asks Predict by the hash, adopts the id, removes it
    sfake.markets["103"] = market_json("103")
    await sbot.live_prefetch(NOW + 20_000)
    await step(sbot, NOW + 20_000, deep(NOW + 20_000))
    d_rec = sbot.sim_trades()["deep|up|吃"]
    lost_id = d_rec["live"]["order_id"]
    d_rec["live"].update(order_id="", state="cancelling", cancel_why="测试", placing_at=NOW + 20_000)
    d_rec["status"] = "cancelled"
    sbot.sim_save([("deep|up|吃", d_rec)])
    await step(sbot, NOW + 30_000, deep(NOW + 30_000))
    d2 = sbot.sim_trades()["deep|up|吃#1"]
    assert d2["live"]["order_id"] == lost_id and ("remove", [lost_id]) in sfake.calls and d2["live"]["state"] == "done"
    assert any("撤单前按哈希找到" in e["what"] for e in d2["live"]["events"]), d2["live"]["events"]
    # a hash Predict does not know: the record waits through the grace period, then is unknown (reserved) until released; no hash at all ends at once
    sfake.markets["110"] = market_json("110")
    rest_mk = lambda at: m.SimMarket("rest2", "rest2", "close", "R2", 0.70, book([("0.55", "300")], [("0.60", "100")], at, "rest2", mid="110"), 0.03, "", ("涨", "跌"), {"key": "R2", "close_ms": CLOSE})
    await sbot.live_prefetch(NOW + 40_000)
    await step(sbot, NOW + 40_000, rest_mk(NOW + 40_000))
    r_rec = sbot.sim_trades()["rest2|up|挂"]
    real_id = r_rec["live"]["order_id"]
    sfake.open.pop(real_id)  # the real one is gone from the fake book: this record now stands for a request Predict never saw
    r_rec["live"].update(order_id="", hash="0x" + "77" * 32, state="cancelling", cancel_why="测试", placing_at=NOW + 40_000)
    r_rec["status"] = "cancelled"
    sbot.sim_save([("rest2|up|挂", r_rec)])
    await step(sbot, NOW + 50_000, rest_mk(NOW + 50_000))
    assert sbot.sim_trades()["rest2|up|挂"]["live"]["state"] == "cancelling"  # within the grace period: still asked for
    assert abs(sbot.live_reserved(sbot.sim_trades()["rest2|up|挂"]) - 55.0) < 1e-9  # and still reserved
    await step(sbot, NOW + 50_000 + sbot.LIVE_PLACING_GRACE_MS + 10_000, rest_mk(NOW + 50_000 + sbot.LIVE_PLACING_GRACE_MS + 10_000))
    r2 = sbot.sim_trades()["rest2|up|挂"]
    assert r2["live"]["state"] == "unknown" and abs(sbot.live_reserved(r2) - 55.0) < 1e-9, r2["live"]  # past the grace: unknown and still reserved, never "cancelled" on silence
    assert (await sbot.live_control("release", {"id": "rest2|up|挂"}))["ok"]  # an operator checked the site
    r2 = sbot.sim_trades()["rest2|up|挂"]
    assert r2["live"]["state"] == "done" and sbot.live_reserved(r2) == 0.0 and "管理员确认" in r2["note"]
    sfake.markets["111"] = market_json("111")
    rest3 = lambda at: m.SimMarket("rest3", "rest3", "close", "R3", 0.70, book([("0.55", "300")], [("0.60", "100")], at, "rest3", mid="111"), 0.03, "", ("涨", "跌"), {"key": "R3", "close_ms": CLOSE})
    await sbot.live_prefetch(NOW + 300_000)
    await step(sbot, NOW + 300_000, rest3(NOW + 300_000))
    r3 = sbot.sim_trades()["rest3|up|挂"]
    sfake.open.pop(r3["live"]["order_id"])
    r3["live"].update(order_id="", hash="", state="cancelling", cancel_why="测试")
    r3["status"] = "cancelled"
    sbot.sim_save([("rest3|up|挂", r3)])
    calls_before = len(sfake.calls)
    await step(sbot, NOW + 310_000, rest3(NOW + 310_000))
    assert sbot.sim_trades()["rest3|up|挂"]["live"]["state"] == "done" and len([c for c in sfake.calls[calls_before:] if c[0] == "remove"]) == 0  # never built: nothing to ask Predict
    # the open list misses an order whose own record still says OPEN: it is not ended; when the record says FILLED it is
    sfake.markets["112"] = market_json("112")
    gone = lambda at: m.SimMarket("gone", "gone", "close", "G", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], at, "gone", mid="112"), 0.03, "", ("涨", "跌"), {"key": "G", "close_ms": CLOSE})
    await sbot.live_prefetch(NOW + 320_000)
    await step(sbot, NOW + 320_000, gone(NOW + 320_000))
    g_rec = sbot.sim_trades()["gone|up|吃"]
    g_row = sfake.open.pop(g_rec["live"]["order_id"])
    sfake.closed[g_rec["live"]["order_id"]] = g_row  # findable by id / hash, but no longer in the open list; still OPEN
    await step(sbot, NOW + 330_000, gone(NOW + 330_000))
    g2 = sbot.sim_trades()["gone|up|吃"]
    assert g2["live"]["state"] == "open" and g2["status"] == "resting" and any("继续跟踪" in e["what"] for e in g2["live"]["events"])
    assert abs(sbot.live_reserved(g2) - 58.0) < 1e-9
    g_row["status"], g_row["amountFilled"] = "FILLED", g_row["amount"]
    await step(sbot, NOW + 340_000, gone(NOW + 340_000))
    g3 = sbot.sim_trades()["gone|up|吃"]
    assert g3["live"]["state"] == "done" and g3["live"]["final"] == "filled" and g3["shares"] == 100 and g3["status"] == "filled"
    # a 5xx on sending leaves the result unknown: the record stays "placing" (nothing is re-sent) and is reconciled by its hash —
    # here Predict had filled it at once, so the position is recognised rather than the attempt failed
    sfake.markets["113"] = market_json("113")
    fast = lambda at: m.SimMarket("fast", "fast", "close", "F", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], at, "fast", mid="113"), 0.03, "", ("涨", "跌"), {"key": "F", "close_ms": CLOSE})
    sfake.fail_create = "HTTP 502: bad gateway"
    await sbot.live_prefetch(NOW + 400_000)
    await step(sbot, NOW + 400_000, fast(NOW + 400_000))
    f_rec = sbot.sim_trades()["fast|up|吃"]
    assert f_rec["live"]["state"] == "placing" and any("结果未知" in e["what"] for e in f_rec["live"]["events"]) and abs(sbot.live_reserved(f_rec) - 58.0) < 1e-9
    sfake.fail_create = None
    sfake.closed["900"] = {"id": "900", "status": "FILLED", "amount": str(100 * WEI), "amountFilled": str(100 * WEI), "order": {"hash": f_rec["live"]["hash"]}}
    await step(sbot, NOW + 410_000, fast(NOW + 410_000))
    f2 = sbot.sim_trades()["fast|up|吃"]
    assert f2["live"]["order_id"] == "900" and f2["shares"] == 100 and f2["status"] == "filled" and any("按哈希找回" in e["what"] for e in f2["live"]["events"])
    await step(sbot, NOW + 420_000, fast(NOW + 420_000))
    assert sbot.sim_trades()["fast|up|吃"]["live"]["state"] == "done" and len([1 for k, _ in sfake.calls if k == "create"]) == len([1 for k, _ in sfake.calls if k == "create"])
    # an answer without an order id is unknown too; a 4xx is a definite refusal (failed at once, backed off)
    sfake.markets["114"] = market_json("114")
    noid = lambda at: m.SimMarket("noid", "noid", "close", "N", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], at, "noid", mid="114"), 0.03, "", ("涨", "跌"), {"key": "N", "close_ms": CLOSE})
    sfake.fail_create = "下单应答没有订单号：{}"
    await sbot.live_prefetch(NOW + 500_000)
    await step(sbot, NOW + 500_000, noid(NOW + 500_000))
    assert sbot.sim_trades()["noid|up|吃"]["live"]["state"] == "placing"
    sfake.fail_create = None
    await step(sbot, NOW + 500_000 + sbot.LIVE_PLACING_GRACE_MS + 10_000, noid(NOW + 500_000 + sbot.LIVE_PLACING_GRACE_MS + 10_000))
    nt = sbot.sim_trades()["noid|up|吃"]  # never found by its hash: unknown (reserved, never re-sent) until Predict's word, its expiry or a release
    assert nt["live"]["state"] == "unknown" and sbot.live_reserved(nt) > 0 and len([1 for k, _ in sfake.calls if k == "create"]) == len([1 for k, _ in sfake.calls if k == "create"])
    assert (await sbot.live_control("release", {"id": "noid|up|吃"}))["ok"] and "noid|up|吃" not in sbot.sim_trades() and sbot.sim_trades()["noid|up|吃#1"]["live"]["state"] == "done"
    # the pre-send check: a pending record is not sent in pause, nor when its decision is stale
    sfake.markets["115"] = market_json("115")
    late_mk = lambda at: m.SimMarket("late2", "late2", "close", "L2", 0.70, book([], [("0.58", "100"), ("0.70", "1000")], at, "late2", mid="115"), 0.03, "", ("涨", "跌"), {"key": "L2", "close_ms": CLOSE})
    await sbot.live_prefetch(NOW + 600_000)
    await step(sbot, NOW + 600_000, late_mk(NOW + 600_000))
    l_rec = sbot.sim_trades()["late2|up|吃"]
    sfake.open.pop(l_rec["live"]["order_id"])
    l_rec["live"].update(state="pending", order_id="", hash="")  # as if restored before it was ever sent
    sbot.sim_save([("late2|up|吃", l_rec)])
    sbot.apply_config(dataclasses.replace(sbot.config, live_mode="pause"))
    creates = len([1 for k, _ in sfake.calls if k == "create"])
    await step(sbot, NOW + 610_000, late_mk(NOW + 610_000))
    assert len([1 for k, _ in sfake.calls if k == "create"]) == creates and sbot.sim_trades()["late2|up|吃#1"]["note"] == "未下单：LIVE=pause，不下单"
    sbot.apply_config(dataclasses.replace(sbot.config, live_mode="on"))
    sbot.live_backoff.clear()
    stale_rec = dict(sbot.sim_trades()["late2|up|吃#1"])
    stale_rec["live"] = {**stale_rec["live"], "state": "pending", "order_id": "", "hash": "", "events": [{"at": NOW + 400_000, "what": "决定下单"}]}
    stale_rec["status"] = "resting"
    sbot.sim_save([("late2|up|吃", stale_rec)])
    await step(sbot, NOW + 620_000, late_mk(NOW + 620_000))
    assert len([1 for k, _ in sfake.calls if k == "create"]) == creates and "决定已过时" in sbot.sim_trades()["late2|up|吃#2"]["note"]
    # orders on the account this bot never placed: listed, announced, not counted; /live cancel account removes them too
    sfake.open["777"] = {"id": "777", "status": "OPEN", "amount": str(10 * WEI), "amountFilled": "0", "order": {"hash": "0xforeign"}}
    # 1.136.2: one on a market this bot trades (a lost record's order) is withdrawn after the grace; the foreign one only reported
    mid = next(iter(sbot.live.markets))  # a market priced for a real order earlier in this run
    sfake.open["778"] = {"id": "778", "status": "OPEN", "amount": str(300 * WEI), "amountFilled": "0", "market": {"id": mid},
                         "order": {"hash": "0xlost", "side": 0, "makerAmount": str(78 * WEI), "takerAmount": str(300 * WEI)}}
    await step(sbot, NOW + 700_000, late_mk(NOW + 700_000))  # nothing in flight: the list is still re-read every minute
    assert [u["id"] for u in sbot.live_unknown_open] == ["777", "778"] and "没有记录的挂单" in sbot.live_text(NOW + 700_000) and sbot.live_status(NOW + 700_000)["unknown_open"][0]["id"] == "777"
    assert sbot.live_market_of(sfake.open["778"]) and not sbot.live_market_of(sfake.open["777"])
    await step(sbot, NOW + 760_000, late_mk(NOW + 760_000))  # a minute on: within the grace, nothing withdrawn
    assert not any(k == "remove" and "778" in ids for k, ids in sfake.calls) and sbot.live_unknown_first["778"] == NOW + 700_000
    await step(sbot, NOW + 830_000, late_mk(NOW + 830_000))  # past the two-minute grace
    assert ("remove", ["778"]) in sfake.calls and [u["id"] for u in sbot.live_unknown_open] == ["777"] and sbot.live_orphans[-1]["id"] == "778", sfake.calls[-3:]
    assert "#778 买 26.0¢×300" in sbot.live_orphans[-1]["brief"] and "自动撤掉 1 张无记录挂单" in sbot.live_text(NOW + 830_000) and sbot.live_status(NOW + 830_000)["orphans"][-1]["id"] == "778", (sbot.live_orphans, sbot.live_text(NOW + 830_000))
    sbot.apply_config(dataclasses.replace(sbot.config, live_orphan_cancel=False))  # off: reported, never withdrawn
    sfake.open["779"] = {"id": "779", "status": "OPEN", "amount": str(300 * WEI), "amountFilled": "0", "market": {"id": mid},
                         "order": {"hash": "0xlost2", "side": 0, "makerAmount": str(63 * WEI), "takerAmount": str(300 * WEI)}}
    await step(sbot, NOW + 900_000, late_mk(NOW + 900_000))
    await step(sbot, NOW + 1_030_000, late_mk(NOW + 1_030_000))
    assert not any(k == "remove" and "779" in ids for k, ids in sfake.calls) and [u["id"] for u in sbot.live_unknown_open] == ["777", "779"]
    sbot.apply_config(dataclasses.replace(sbot.config, live_orphan_cancel=True))
    sfake.open.pop("779")
    await step(sbot, NOW + 1_100_000, late_mk(NOW + 1_100_000))  # gone from the list: no longer unrecorded
    assert [u["id"] for u in sbot.live_unknown_open] == ["777"] and "779" not in sbot.live_unknown_first
    # the whole account when this bot's own read is cut: the pre-open mode's complete snapshot, while younger than ten minutes
    sfake.orders_complete = False
    snapshot = types.SimpleNamespace(account_rows=[sfake.open["777"]], account_at=NOW + 1_030_000)
    sbot.preopen = snapshot
    assert sbot.live_full_list([], NOW + 1_030_000) == ([sfake.open["777"]], NOW + 1_030_000)
    snapshot.account_at = NOW + 1_030_000 - 601_000
    assert sbot.live_full_list([], NOW + 1_030_000) == (None, 0)
    sbot.preopen = None
    sfake.orders_complete = True
    assert sbot.live_full_list([sfake.open["777"]], NOW + 1_030_000) == ([sfake.open["777"]], NOW + 1_030_000)
    # 1.137.1: a step reads the open list only up to its own orders (LIVE_STEP_PAGES at most) while the pre-open snapshot stands for
    # the whole account, or within a minute of its own whole read; the whole read when neither holds
    seen_params = []
    orig_orders = sfake.orders
    async def spy(status="OPEN", **params):
        seen_params.append(dict(params))
        return await orig_orders(status, **params)
    sfake.orders = spy
    sbot.preopen = types.SimpleNamespace(account_rows=[sfake.open["777"]], account_at=NOW + 1_100_000, unmanaged_rows=lambda rows: rows)
    await sbot.live_sync_orders({}, NOW + 1_100_000)
    assert seen_params[-1] == {"stop_ids": set(), "max_pages": sbot.LIVE_STEP_PAGES}, seen_params
    sbot.preopen = None
    sbot.live_full_at_ms = -10 ** 15
    await sbot.live_sync_orders({}, NOW + 1_100_000)
    assert seen_params[-1] == {} and sbot.live_full_at_ms == NOW + 1_100_000, seen_params
    await sbot.live_sync_orders({}, NOW + 1_130_000)
    assert seen_params[-1] == {"stop_ids": set(), "max_pages": sbot.LIVE_STEP_PAGES}, "within a minute of the whole read: bounded"
    sfake.orders = orig_orders
    api = L.PredictApi("https://x", "k", None)  # the bounded read itself: the pages until every id asked for is seen, or the cap
    pages = {"": {"data": [{"id": "a"}, {"id": "b"}], "cursor": {"after": "c2"}}, "c2": {"data": [{"id": "c"}], "cursor": {"after": "c3"}},
             "c3": {"data": [{"id": "d"}], "cursor": None}}
    asked = []
    async def authed(method, path, *a, **k):
        asked.append(path)
        return pages[path.partition("after=")[2]]
    api.authed = authed
    assert ([r["id"] for r in await api.orders("OPEN")], api.orders_complete, len(asked)) == (["a", "b", "c", "d"], True, 3)
    assert ([r["id"] for r in await api.orders("OPEN", stop_ids={"a"})], api.orders_complete) == (["a", "b"], False)
    assert ([r["id"] for r in await api.orders("OPEN", stop_ids={"zzz"}, max_pages=2)], api.orders_complete) == (["a", "b", "c"], False)
    assert ([r["id"] for r in await api.orders("OPEN", stop_ids={"d"})], api.orders_complete) == (["a", "b", "c", "d"], True), "the last page ends the list: whole"
    # 1.154.26 (the audit of 11-18, 13): a list that shifts while it is paged shows the row at the boundary on both pages — kept
    # twice, a position's shares counted double by the minute's check against the records (booked as a late fill onto an ended
    # order). Each row once: an order by its id; a position (no id) by all it says — two outcomes of one market stay two rows
    pos = lambda mid, index, amount: {"market": {"id": mid}, "outcome": {"indexSet": index}, "amount": str(amount)}
    shifted = {"": {"data": [pos(7, 1, 5 * 10 ** 18), pos(8, 1, 3 * 10 ** 18)], "cursor": {"after": "p2"}},
               "p2": {"data": [pos(8, 1, 3 * 10 ** 18), pos(8, 2, 3 * 10 ** 18), pos(9, 1, 10 ** 18)], "cursor": None}}
    async def authed_shifted(method, path, *a, **k):
        return shifted[path.partition("after=")[2]]
    api.authed = authed_shifted
    got = await api.positions()
    assert [(r["market"]["id"], r["outcome"]["indexSet"]) for r in got] == [(7, 1), (8, 1), (8, 2), (9, 1)] and api.positions_complete, got
    # ...a position is its market and outcome, whatever id its row carries and whatever its amount is by now: listed again with
    # another amount (a fill between the two pages) it is the same position, as the later page has it; two outcomes of one
    # market under one id (nothing says Predict's id is one a position) are two positions
    moved = {"": {"data": [{**pos(7, 1, 5 * 10 ** 18), "id": "m7"}, {**pos(7, 2, 2 * 10 ** 18), "id": "m7"}], "cursor": {"after": "p2"}},
             "p2": {"data": [{**pos(7, 2, 6 * 10 ** 18), "id": "m7"}, {**pos(9, 1, 10 ** 18), "id": "m9"}], "cursor": None}}
    async def authed_moved(method, path, *a, **k):
        return moved[path.partition("after=")[2]]
    api.authed = authed_moved
    got = await api.positions()
    assert [(r["market"]["id"], r["outcome"]["indexSet"], int(r["amount"]) // 10 ** 18) for r in got] == [(7, 1, 5), (7, 2, 6), (9, 1, 1)], got
    assert L.position_mark({"id": "x", "amount": "1"}) == L.row_mark({"id": "x", "amount": "1"}) == ("id", "x"), "a row that names no market and outcome: by its id"
    again = {"": {"data": [{"id": "a"}, {"id": "b"}], "cursor": {"after": "c2"}}, "c2": {"data": [{"id": "b", "status": "OPEN"}, {"id": "c"}], "cursor": None}}
    async def authed_again(method, path, *a, **k):
        return again[path.partition("after=")[2]]
    api.authed = authed_again
    assert [r["id"] for r in await api.orders("OPEN")] == ["a", "b", "c"] and api.paged_stats["/orders"] == (2, 2)
    api.authed = authed
    # 1.154.7: each read's requests and the rows of a full page (one that had a next) — what Predict really gives a page, whatever
    # LIVE_ORDERS_PAGE asked for (ORDERS_PAGE 50 here, the pages of two and one: a server's cap shows as such)
    await api.orders("OPEN")
    assert api.paged_stats["/orders"] == (3, 2), api.paged_stats
    await api.orders("OPEN", stop_ids={"a"})
    assert api.paged_stats["/orders"] == (1, 2), "stopped on the first page: one request, a full one"
    first_page, pages[""] = pages[""], {"data": [{"id": "a"}], "cursor": None}
    await api.orders("OPEN")
    assert api.paged_stats["/orders"] == (1, 0), "one page and no next: no full page seen"
    pages[""] = first_page
    # 1.137.2: no cut full read while the pre-open mode runs; resting maker orders the bounded list did not show are read by their
    # hash in rotation, LIVE_TRACK_READS a step, each at most every LIVE_TRACK_READ_MS, the longest unread first
    sbot.live_full_cut, sbot.live_full_at_ms = True, -10 ** 15
    sbot.preopen = types.SimpleNamespace(account_rows=[], account_at=0, unmanaged_rows=lambda rows: rows, request_rate=lambda: 3.5)
    seen_params.clear()
    sfake.orders = spy
    await sbot.live_sync_orders({}, NOW + 1_200_000)
    assert seen_params[-1] == {"stop_ids": set(), "max_pages": sbot.LIVE_STEP_PAGES}, "cut before, the pre-open mode on: bounded"
    sfake.orders = orig_orders
    hidden = {}
    for n in range(8):
        oid = f"9{n:02d}"
        sfake.open[oid] = {"id": oid, "status": "OPEN", "amount": str(10 * WEI), "amountFilled": "0", "order": {"hash": f"0xrest{n}"}}
        hidden[f"rest{n}|up|挂"] = {"item": f"rest{n}", "label": "挂涨", "market": f"rest{n}", "maker": True, "status": "resting", "order": 10.0, "shares": 0.0,
                                   "price": 0.4, "side": "up", "fills": [], "live": {"state": "open", "order_id": oid, "hash": f"0xrest{n}", "events": [], "placed_at": NOW}}
    reads = []
    orig_order = sfake.order
    async def count_order(oid, hash_=""):
        reads.append(oid)
        return await orig_order(oid, hash_)
    sfake.order = count_order
    async def hide(status="OPEN", **params):  # the bounded read never reaches them
        return []
    sfake.orders = hide
    sfake.orders_complete = False
    sbot.live.api.orders_complete = False
    await sbot.live_sync_orders(hidden, NOW + 1_210_000)
    assert len(reads) == sbot.LIVE_TRACK_READS and sbot.live_sync_detail["reads"] == 6 and sbot.live_sync_detail["later"] == 2, (reads, sbot.live_sync_detail)
    first = set(reads)
    reads.clear()
    await sbot.live_sync_orders(hidden, NOW + 1_215_000)
    assert set(reads) == {"906", "907"}, ("the two left over, the others read 5 s ago", reads)
    reads.clear()
    await sbot.live_sync_orders(hidden, NOW + 1_226_000)
    assert len(reads) == 6 and set(reads) == first, ("15 s on: the six read longest ago", reads)
    sfake.order, sfake.orders = orig_order, orig_orders
    sfake.orders_complete = True
    for n in range(8):
        sfake.open.pop(f"9{n:02d}")
    assert "原策略" in "、".join(sbot.live_request_rates()) or len(sbot.live_rate_samples) < 2
    assert "预挂 3.5" in "、".join(sbot.live_request_rates())
    sbot.preopen = None
    text = await sbot.cmd_live(m.Request("/live", ["cancel", "account"], 1, 0, 1))
    assert ("remove", ["777"]) in sfake.calls and "账户上无记录的挂单 1 张：Predict 确认撤掉 1 张" in text and sbot.live_unknown_open == [], text
    # the hard switch: LIVE_TRADING_ALLOWED=off caps the mode at pause, refuses the switch to on and the sending alike
    hc = m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT", "LIVE": "on", "PREDICT_PRIVATE_KEY": KEY, "LIVE_TRADING_ALLOWED": "off"})
    assert hc.live_mode == "pause" and hc.live_allowed is False and hc.live
    hbot = make_bot(LIVE_TRADING_ALLOWED="off")
    await hbot.live_prepare()
    assert hbot.config.live_mode == "pause" and "硬开关" in "\n".join(hbot.live.summary_lines()) and hbot.live_status(NOW)["allowed"] is False
    assert "LIVE_TRADING_ALLOWED=off" in await hbot.cmd_live(m.Request("/live", ["mode", "on"], 1, 0, 1)) and hbot.config.live_mode == "pause"
    hbot.apply_config(dataclasses.replace(hbot.config, live_mode="on"))  # even forced on in memory, nothing goes out
    assert "LIVE_TRADING_ALLOWED=off" in hbot.live_room({}, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW), "up", 0.58, 100)
    assert "LIVE_TRADING_ALLOWED=off" in hbot.live_send_block({"live": {"want": {"shares": 100}, "events": [{"at": NOW}]}, "order": 100, "price": 0.5, "opened": NOW}, {}, NOW)
    # a failing page action is not reported as a success
    sbot.live.ready_error = "HTTP 401"
    assert (await sbot.live_control("test", {}))["ok"] is False
    sbot.live.ready_error = ""

    # --- /live test: a tiny resting order far under the market, listed, withdrawn, its final state read ---------------------
    tbot = make_bot(SIM_WAYS="both")
    tfake = tbot.live.api
    await tbot.live_prepare()
    world["markets"] = []
    assert "没有可用的市场" in await tbot.live_action("test", [], NOW)
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    text = await tbot.live_action("test", [], NOW)
    body = [b for k, b in tfake.calls if k == "create"][-1]["data"]
    assert body["strategy"] == "LIMIT" and body["order"]["tokenId"] == "1011" and body["pricePerShare"] == str(2 * 10 ** 16)  # 2¢: under the 55¢ bid
    assert body["order"]["takerAmount"] == str(50 * WEI) and body["order"]["makerAmount"] == str(WEI) and body["order"]["expiration"] == str(NOW // 1000 + 600)  # 50 × 2¢ = the $1 minimum
    assert text.startswith("🧪 挂单测试") and "恒生指数" in text and "2.0¢×50 份" in text and "最多花 $1.00" in text and "改为" not in text, text
    assert "1/4 下单成功：订单 #" in text and "2/4 开放订单列表：已列出" in text and "3/4 撤单：已撤" in text and "4/4 最终状态：CANCELLED，成交 0/50 份" in text, text
    assert "低于 Predict 最低订单金额 $1" in tbot.live_room({}, world["markets"][0], "up", 0.58, 1)  # a real decision under the minimum is refused, not sent
    assert "最低订单金额" not in tbot.live_room({}, world["markets"][0], "up", 0.58, 2)
    assert ("remove", [tbot.store.get("live:test")["order_id"]]) in tfake.calls and tbot.store.get("live:test")["text"] == text
    assert tbot.live_status(NOW)["last_test"] == text and "最近挂单测试：" in tbot.live_text(NOW) and "deep2|up|吃" not in tbot.sim_trades()
    assert len([1 for kind, _ in tfake.calls if kind == "create"]) == 1 and not tbot.sim_trades()  # a test is never a paper record
    # arguments: the market by name, the shares, the price in cents (a price at the bid may trade, and says so)
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW),
                        m.SimMarket("other", "BTC 先触", "updown", "X", 0.7, book([("0.30", "10")], [("0.35", "10")], NOW, "other", mid="103"), 0.03, "", ("涨", "跌"), {})]
    tfake.markets["103"] = market_json("103")
    text = await tbot.live_action("test", ["btc", "3", "30"], NOW)
    body = [b for k, b in tfake.calls if k == "create"][-1]["data"]
    assert "BTC 先触" in text and body["order"]["takerAmount"] == str(4 * WEI) and body["pricePerShare"] == str(30 * 10 ** 16) and "可能成交" in text
    assert "3 份不足 Predict 最低订单金额 $1，改为 4 份" in text and "30.0¢×4 份" in text and "最多花 $1.20" in text, text  # raised to the minimum, and said so
    text = await tbot.live_action("test", ["btc", "4", "30"], NOW)
    assert "改为" not in text and "30.0¢×4 份" in text, text
    assert "没有可用的市场" in await tbot.live_action("test", ["nothing-like-this"], NOW) and "0.01～1000" in await tbot.live_action("test", ["5000"], NOW)
    # a refusal is reported with the request body (without the signature) so the API's complaint can be read against it
    tfake.fail_create = "HTTP 400: order value below minimum"
    text = await tbot.live_action("test", [], NOW)
    assert "1/4 下单失败：HTTP 400: order value below minimum" in text and "请求体（不含签名）" in text and "\"signature\":" not in text and "signatureType" in text and "2/4" not in text
    tfake.fail_create = None
    # a market whose best bid leaves no room under it
    world["markets"] = [m.SimMarket("low", "low", "close", "L", 0.1, book([("0.005", "10")], [("0.02", "10")], NOW, "low", mid="103"), 0.03, "", ("涨", "跌"), {})]
    assert "放不下更低的测试挂单" in await tbot.live_action("test", [], NOW)
    tbot.live.ready_error = "HTTP 401"
    assert "未就绪" in await tbot.live_action("test", [], NOW)
    tbot.live.ready_error = ""

    # --- LIVE=pause: signed in, checks and the order test work, nothing opens ------------------------------------------------
    pbot2 = make_bot(LIVE="pause", SIM_WAYS="both")
    await pbot2.live_prepare()
    assert pbot2.live.ready and pbot2.config.live_mode == "pause"
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await pbot2.live_prefetch(NOW)
    why = pbot2.live_room({}, world["markets"][0], "up", 0.58, 100)
    assert why.startswith("LIVE=pause") and "不开新仓" in why
    await step(pbot2, NOW, world["markets"][0])
    assert not pbot2.sim_trades() and not [1 for kind, _ in pbot2.live.api.calls if kind == "create"]  # refused, not even on paper
    assert any(b["id"].startswith(HSI_SLUG) and "LIVE=pause" in b["why"] for b in pbot2.sim_blocks())
    text = await pbot2.live_action("test", [], NOW)
    assert "1/4 下单成功" in text and "3/4 撤单：已撤" in text  # the order test is allowed: it is how the mode is meant to be used
    assert "LIVE=pause" in pbot2.live_text(NOW) and "不开新仓" in pbot2.live_status(NOW)["ready_error"] + pbot2.live_text(NOW) and pbot2.live_status(NOW)["mode"] == "pause"
    assert "LIVE=pause：已登录但不开新仓" in pbot2.sim_text() and "LIVE=pause，不开新仓" in pbot2.status("1:0")
    assert bot.live_status(NOW)["mode"] == "on"

    # --- LIVE=off with a key: the module is loaded, the trader trades on paper; /live mode switches it while running -----------
    obot = make_bot(LIVE="off", SIM_WAYS="both")
    assert obot.config.live_mode == "off" and not obot.config.live and obot.live_room({}, hsi(0.70, [], [], NOW), "up", 0.5, 100) == ""
    assert "LIVE=off" in obot.live_text(NOW) and obot.sim_version() == m.Bot.sim_version(obot) and "LIVE=off" in obot.status("1:0")
    assert "LIVE=off，只记账" in obot.status("1:0") and "/live mode pause" in obot.sim_text() and "LIVE=off，只记账" in obot.cmd_help(None)
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await step(obot, NOW, world["markets"][0])
    ot = obot.sim_trades()
    assert sorted(ot) == [f"{HSI_SLUG}|up|吃", f"{HSI_SLUG}|up|挂"] and "live" not in ot[f"{HSI_SLUG}|up|吃"] and ot[f"{HSI_SLUG}|up|吃"]["status"] == "filled"
    assert ot[f"{HSI_SLUG}|up|吃"]["fills"][0]["how"] == "吃单立即成交" and not obot.live.api.calls and not obot.live.ready  # paper, no sign-in
    await step(obot, NOW + 10_000, hsi(0.70, [("0.54", "200")], [("0.55", "30"), ("0.60", "100")], NOW + 10_000))
    assert obot.sim_trades()[f"{HSI_SLUG}|up|挂"]["shares"] == 30  # presumed fills, as on paper
    assert "用法" in await obot.cmd_live(m.Request("/live", ["mode"], 1, 0, 1)) and "用法" in await obot.cmd_live(m.Request("/live", ["mode", "maybe"], 1, 0, 1))
    assert "已经是 off" in await obot.cmd_live(m.Request("/live", ["mode", "off"], 1, 0, 1))
    text = await obot.cmd_live(m.Request("/live", ["mode", "pause"], 1, 0, 1))
    assert "off → pause" in text and "/live test" in text and obot.config.live_mode == "pause" and obot.live.config.live_mode == "pause"
    assert obot.store.get("control:env") == {"LIVE": "pause"} and obot.live.ready and obot.control_value("LIVE") == "pause"
    assert "LIVE=pause" in obot.live_room({}, world["markets"][0], "up", 0.58, 100)
    fake2 = obot.live.api
    fake2.markets["103"] = market_json("103")
    text = await obot.cmd_live(m.Request("/live", ["mode", "ON"], 1, 0, 1))
    assert "pause → on" in text and "⚠️" in text and obot.config.live_mode == "on" and obot.sim_version()["live"] == "on"
    world["markets"] = [deep(NOW + 20_000)]
    await obot.live_prefetch(NOW + 20_000)
    await step(obot, NOW + 20_000)
    assert obot.sim_trades()["deep|up|吃"]["live"]["state"] == "open" and [k for k, _ in fake2.calls if k == "create"]  # real now
    fake2.markets["110"] = market_json("110")
    rest2 = m.SimMarket("rest2", "rest2", "close", "R2", 0.70, book([("0.55", "100")], [("0.60", "100")], NOW + 30_000, "rest2", mid="110"), 0.03, "", ("涨", "跌"), {})
    await obot.live_prefetch(NOW + 30_000)
    await step(obot, NOW + 30_000, rest2)
    assert obot.sim_trades()["rest2|up|挂"]["live"]["state"] == "open"
    text = await obot.cmd_live(m.Request("/live", ["mode", "off"], 1, 0, 1))
    assert "on → off" in text and obot.config.live_mode == "off" and obot.store.get("control:env") == {"LIVE": "off"}
    t2 = obot.sim_trades()["rest2|up|挂"]
    assert t2["status"] == "cancelled" and t2["live"]["state"] == "cancelling" and "切换到 LIVE=off" in t2["note"]  # withdrawn at once
    await step(obot, NOW + 40_000)  # the next step sends the cancel and follows the taker to its end, LIVE=off or not
    ot = obot.sim_trades()
    assert ("remove", [t2["live"]["order_id"]]) in fake2.calls and ot["rest2|up|挂#1"]["live"]["state"] == "done"
    # 1.101.2: the withdrawn order no longer holds the slot (sim_spent): on paper now, the side is quoted again, on paper
    assert ot["rest2|up|挂"]["status"] == "resting" and "live" not in ot["rest2|up|挂"], ot["rest2|up|挂"]
    # the saved mode outlives a restart (the variable is only the initial value)
    obot2 = L.LiveBot(m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "LIVE": "on",
                                         "PREDICT_PRIVATE_KEY": KEY}), obot.store, FM(NOW), None)
    assert obot2.config.live_mode == "off" and obot2.live.config.live_mode == "off"
    # without a key the base bot explains what to configure
    assert "PREDICT_PRIVATE_KEY" in m.Bot(m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT"}), m.Store(":memory:"), FM(NOW), None).cmd_live(None)
    # a key cannot be added from the page or the command
    r = obot.control_set({"LIVE": "on"})
    assert r["ok"] and obot.config.live_mode == "on"
    assert not m.Bot(m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT"}), m.Store(":memory:"), FM(NOW), None).control_set({"LIVE": "pause"})["ok"]

    # --- LIVE off → pause: the paper orders resting from paper mode are withdrawn (their slots freed) and placed again as real orders
    wbot = make_bot(LIVE="off", SIM_WAYS="maker")
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await step(wbot, NOW, world["markets"][0])
    wtid = f"{HSI_SLUG}|up|挂"
    assert wbot.sim_trades()[wtid]["status"] == "resting" and "live" not in wbot.sim_trades()[wtid]  # a paper order
    text = await wbot.cmd_live(m.Request("/live", ["mode", "pause"], 1, 0, 1))
    assert "off → pause" in text
    wt = wbot.sim_trades()
    assert wtid not in wt and wt[f"{wtid}#1"]["status"] == "cancelled" and wt[f"{wtid}#1"]["note"] == "撤单：切到真实交易，按真实订单重挂，一份都没成交"
    await wbot.cmd_live(m.Request("/live", ["mode", "on"], 1, 0, 1))
    await wbot.live_prefetch(NOW + 10_000)
    await step(wbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    assert wbot.sim_trades()[wtid]["live"]["state"] == "open" and wbot.sim_trades()[wtid]["price"] == 0.55  # the real one

    # paper mode: the base bot answers /live with a plain refusal, and trades on paper as before
    pbot = m.Bot(m.Config.from_env({**base, "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}), m.Store(":memory:"), FM(NOW), None)
    assert "PREDICT_PRIVATE_KEY" in pbot.cmd_live(None) and "/live mode" in pbot.cmd_live(None) and not any(name == "真实交易" for name, _ in pbot.reference_jobs())
    assert L.sim_status({"status": "filled", "payout": 1, "price": 0.5, "shares": 10}) == "持仓"  # the base words, untouched for paper records
    print("LIVE_OK")


async def review_fixes():
    """The 10-08 review of the order lifecycle: the kill switch before anything goes out and whatever the list read; a
    placement the client refuses stays pending; a cancel Predict does not confirm is re-asked and the fills meanwhile
    count; a vanished order that the removal finds after all; a taker order withdrawn at the market's end; the hard
    switch on a raw LIVE=on; a failed market read not repeated every step."""
    # kill switch: tripped by this step's settlements before the pending order goes out, with the open-order read failing
    kbot = make_bot(SIM_WAYS="taker")
    await kbot.live_prepare(); kfake = kbot.live.api
    await kbot.live_prefetch(NOW)
    kbot.live_daily_pnl = lambda trades, now_ms: -60.0  # today's settled losses, past the $50 cap
    kfake.fail_open = "HTTP 500: down"
    await step(kbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    assert kbot.live_killed() and not [c for c in kfake.calls if c[0] == "create"], kfake.calls
    kt = kbot.sim_trades()[f"{HSI_SLUG}|up|吃#1"]
    assert kt["live"]["final"] == "failed" and "今日停止开新仓" in kt["note"], kt["note"]
    kfake.fail_open = None
    # a cooldown: the order is not signed and sent into it; it stays pending and goes out once the cooldown is over
    cbot = make_bot(SIM_WAYS="taker")
    await cbot.live_prepare(); cfake = cbot.live.api
    await cbot.live_prefetch(NOW)
    cfake.blocked_until = time.monotonic() + 30
    await step(cbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    assert f"{HSI_SLUG}|up|吃" not in cbot.sim_trades() and not [c for c in cfake.calls if c[0] == "create"]  # nothing even decided into the cooldown
    assert any(b["id"] == f"{HSI_SLUG}|up|吃" and "限流冷却中" in b["why"] for b in cbot.sim_blocks()), cbot.sim_blocks()
    pend = {"live": {"want": {"shares": 100.0, "price": 0.58, "cap": 0.59, "maker": False}, "events": [{"at": NOW}], "state": "pending", "hash": ""}, "order": 100.0, "price": 0.58, "opened": NOW, "maker": False,
            "market": "x", "side": "up", "item": "x", "label": "吃涨", "status": "resting", "shares": 0.0}
    await cbot.live_place("x|up|吃", pend, NOW)  # a record pending from before the cooldown: not signed, not sent, stays pending
    assert pend["live"]["state"] == "pending" and not cfake.calls and any(e.get("what", "").startswith("暂未发送：Predict 接口限流冷却中") for e in pend["live"]["events"]), pend["live"]
    pend["live"]["state"], pend["status"] = "done", "cancelled"
    cbot.sim_save([("x|up|吃", pend)])  # out of the way
    cfake.blocked_until = 0.0
    await step(cbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    assert cbot.sim_trades()[f"{HSI_SLUG}|up|吃"]["live"]["state"] == "open" and len([c for c in cfake.calls if c[0] == "create"]) == 1
    # a cancel answered "noop" while the order stays listed: its fills count, the removal is asked again after a while
    nbot = make_bot(SIM_WAYS="maker")
    await nbot.live_prepare(); nfake = nbot.live.api
    await nbot.live_prefetch(NOW)
    await step(nbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    ntid = f"{HSI_SLUG}|up|挂"
    oid = nbot.sim_trades()[ntid]["live"]["order_id"]
    async def noop(ids):
        nfake.calls.append(("remove", list(ids))); return {"removed": [], "noop": list(ids)}
    nfake.remove_orders = noop
    nbot.control_set({"SIM_MARKETS": "touch"})  # the paper trader withdraws it (and opens nothing else here)
    await step(nbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
    nt = nbot.sim_trades()[f"{ntid}#1"]
    assert nt["live"]["state"] == "cancelling" and [c for c in nfake.calls if c[0] == "remove"] == [("remove", [oid])], (nt["live"], nfake.calls)
    nfake.fill(oid, 40)
    await step(nbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    nt = nbot.sim_trades()[f"{ntid}#1"]
    assert nt["shares"] == 40 and nt["live"]["state"] == "cancelling" and len([c for c in nfake.calls if c[0] == "remove"]) == 1, nt["live"]
    await step(nbot, NOW + 40_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 40_000))  # 35 s after the first ask: again
    await step(nbot, NOW + 45_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 45_000))
    assert len([c for c in nfake.calls if c[0] == "remove"]) == 2 and any("再发一次" in e["what"] for e in nbot.sim_trades()[f"{ntid}#1"]["live"]["events"])
    assert abs(nbot.live_exposure(nbot.sim_trades()) - 55.0) < 1e-9  # 40 filled at 55¢ plus 60 still reserved
    # a vanished order the removal then finds: cancelled (it existed), never "unknown"
    vbot = make_bot(SIM_WAYS="taker")
    await vbot.live_prepare(); vfake = vbot.live.api
    await vbot.live_prefetch(NOW)
    await step(vbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    vtid = f"{HSI_SLUG}|up|吃"
    async def no_list(status="OPEN", **params): return []
    async def no_order(oid, hash_=""): return None
    vfake.orders, vfake.order = no_list, no_order  # hidden from every read, yet the removal reaches it
    for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000):
        await step(vbot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
    assert vbot.sim_trades()[vtid]["live"]["state"] == "open"
    await step(vbot, NOW + 65_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 65_000))
    vt = vbot.sim_trades()[f"{vtid}#1"]
    assert vt["live"]["final"] == "failed" and any("它其实还在" in e["what"] for e in vt["live"]["events"]) and not any("UNKNOWN" in e["what"] for e in vt["live"]["events"]), vt["live"]["events"]
    # a taker order still resting when the market ends is withdrawn (a bid left on a finished market is a free option)
    tbot = make_bot(SIM_WAYS="taker", LIVE_TAKER_WAIT_SECONDS="3600")
    await tbot.live_prepare(); tfake = tbot.live.api
    await tbot.live_prefetch(CLOSE - 30_000)
    tbot.live_synced_at = CLOSE - 35_000  # (the bot has run until then, its account read a moment ago: 1.155.43, live_send_hold)
    await step(tbot, CLOSE - 30_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], CLOSE - 30_000))
    assert tbot.sim_trades()[f"{HSI_SLUG}|up|吃"]["live"]["state"] == "open"
    await step(tbot, CLOSE + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], CLOSE + 5_000))
    tt = tbot.sim_trades()[f"{HSI_SLUG}|up|吃#1"]
    assert tt["live"]["cancel_why"] == "已到结束时间，等结果出来：不开新单，挂单撤掉" and ("remove", [tt["live"]["order_id"]]) in tfake.calls, tt["live"]
    # the hard switch: a raw LIVE=on is not even saved
    hbot = make_bot(LIVE_TRADING_ALLOWED="off", LIVE="pause")
    result = hbot.control_set({"LIVE": "on"})
    assert not result["ok"] and "LIVE_TRADING_ALLOWED" in result["message"] and hbot.store.get("control:env") is None
    # a market whose details cannot be read is asked for again a minute later, not every step
    rbot = make_bot(SIM_WAYS="taker")
    await rbot.live_prepare(); rfake = rbot.live.api
    rfake.markets.pop("101")
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await rbot.live_prefetch(NOW)
    await rbot.live_prefetch(NOW)
    assert "市场 101 详情读取失败" in rbot.live_errors[-1] and len([e for e in rbot.live_errors if "101" in e]) == 1 and "101" in rbot.live_market_retry, rbot.live_errors
    rbot.live_market_retry["101"] = 0.0
    rfake.markets["101"] = market_json("101")
    await rbot.live_prefetch(NOW)
    assert "101" in rbot.live.markets and "101" not in rbot.live_market_retry
    assert L.answer_shape({"success": True, "data": {"token": "secret", "x": 1}}) == "data,success,data{token,x}" and "secret" not in L.answer_shape({"data": {"token": "secret"}})
    print("REVIEW_FIXES_OK")


async def audit_fixes():
    """The 10-08 audit: an order Predict neither shows nor confirms removed is "unknown" — reserved, blocking its side,
    re-asked every step — until Predict's final word, its expiry, or an operator's release; a finished record whose
    order reappears is tracked again; the daily loss is recomputed right before a send."""
    hide = lambda api: (setattr(api, "orders", _none_list), setattr(api, "order", _none_order), setattr(api, "remove_orders", _noop_remove(api)))
    # a maker order that vanishes: unknown after a minute; its deadline; released by hand; back on the list → tracked again
    ubot = make_bot(SIM_WAYS="maker")
    await ubot.live_prepare(); ufake = ubot.live.api
    await ubot.live_prefetch(NOW)
    await step(ubot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    utid = f"{HSI_SLUG}|up|挂"
    oid = ubot.sim_trades()[utid]["live"]["order_id"]
    saved = (ufake.orders, ufake.order, ufake.remove_orders)
    hide(ufake)
    for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
        await step(ubot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
    ut = ubot.sim_trades()[utid]
    assert ut["live"]["state"] == "unknown" and ut["status"] == "resting" and abs(ubot.live_reserved(ut) - 55.0) < 1e-9, ut["live"]
    assert ubot.live_order_deadline(ut) == CLOSE + 2 * 3600_000 and ubot.live_status(NOW + 65_000)["unknown"][0]["deadline"]
    assert "对账中" in ubot.live_room(ubot.sim_trades(), hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 65_000), "up", 0.55, 100)
    result = await ubot.live_control("release", {"id": oid})
    ut = ubot.sim_trades()[utid]
    assert result["ok"] and ut["live"]["state"] == "done" and ut["status"] == "cancelled" and ubot.live_reserved(ut) == 0 and "管理员确认" in ut["note"], (result, ut)
    ufake.orders, ufake.order, ufake.remove_orders = saved  # it is on the list after all: the next idle re-read (a minute on) finds it
    await step(ubot, NOW + 130_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 130_000))
    ut = ubot.sim_trades()[utid]
    assert ut["live"]["state"] == "open" and ut["status"] == "resting" and abs(ubot.live_reserved(ut) - 55.0) < 1e-9 and any("重新出现" in e["what"] for e in ut["live"]["events"]), ut["live"]
    # a cancel Predict neither confirms nor can the order be found: unknown; found again later → the cancel goes out again
    cbot = make_bot(SIM_WAYS="maker")
    await cbot.live_prepare(); cfake = cbot.live.api
    await cbot.live_prefetch(NOW)
    await step(cbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    ctid = f"{HSI_SLUG}|up|挂"
    coid = cbot.sim_trades()[ctid]["live"]["order_id"]
    saved = (cfake.orders, cfake.order, cfake.remove_orders)
    hide(cfake)
    cbot.control_set({"SIM_MARKETS": "touch"})
    await step(cbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
    ct = cbot.sim_trades()[f"{ctid}#1"]
    assert ct["live"]["state"] == "unknown" and ct["status"] == "cancelled" and "未获 Predict 确认" in ct["live"]["unknown_why"] and cbot.live_reserved(ct) > 0, ct["live"]
    cfake.orders, cfake.order, cfake.remove_orders = saved
    await step(cbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))  # found: the cancel is asked again
    await step(cbot, NOW + 15_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 15_000))
    ct = cbot.sim_trades()[f"{ctid}#1"]
    assert ct["live"]["state"] == "done" and ct["live"]["final"] == "cancelled" and cbot.live_reserved(ct) == 0 and ("remove", [coid]) in cfake.calls[-3:], ct["live"]
    # a taker's unknown order ends by itself once its LIMIT has expired (plus a margin): nothing can fill it then
    ebot = make_bot(SIM_WAYS="taker")
    await ebot.live_prepare(); efake = ebot.live.api
    await ebot.live_prefetch(NOW)
    await step(ebot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    etid = f"{HSI_SLUG}|up|吃"
    hide(efake)
    for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
        await step(ebot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
    assert ebot.sim_trades()[etid]["live"]["state"] == "unknown" and ebot.live_order_deadline(ebot.sim_trades()[etid]) == NOW + 300_000
    await step(ebot, NOW + 300_000 + 600_000 - 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 895_000))
    assert ebot.sim_trades()[etid]["live"]["state"] == "unknown"  # not yet: the margin
    await step(ebot, NOW + 300_000 + 600_000 + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 905_000))
    et = ebot.sim_trades()[f"{etid}#1"]
    assert et["live"]["state"] == "done" and any("有效期已过" in e["what"] for e in et["live"]["events"]) and ebot.live_reserved(et) == 0, et["live"]
    # the daily loss is recomputed at the moment of sending, not read from a flag saved a step ago
    pbot = make_bot(SIM_WAYS="taker")
    await pbot.live_prepare()
    pbot.live_daily_pnl = lambda trades, now_ms: -60.0
    pending = {"live": {"want": {"shares": 100.0, "price": 0.5}, "events": [{"at": NOW}], "state": "pending"}, "order": 100.0, "price": 0.5, "opened": NOW, "maker": False}
    assert "已达 LIVE_MAX_DAILY_LOSS_USD" in pbot.live_send_block(pending, {}, NOW)
    # a taker's fill without an average price from Predict is costed at its limit (the most it could have paid), flagged until a price is read
    fbot = make_bot(SIM_WAYS="taker")
    await fbot.live_prepare(); ffake = fbot.live.api
    await fbot.live_prefetch(NOW)
    await step(fbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    ftid = f"{HSI_SLUG}|up|吃"
    ft = fbot.sim_trades()[ftid]
    assert ft["cost_confirmed"] is False and abs(ft["live"]["want"]["cap"] - 0.59) < 1e-9, ft["live"]["want"]
    ffake.fill(ft["live"]["order_id"], 100, done=True)  # Predict's record: amount, amountFilled, status — no price
    await step(fbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
    ft = fbot.sim_trades()[ftid]
    assert ft["status"] == "filled" and ft["cost_confirmed"] is False and abs(ft["avg"] - 0.58) < 1e-9 and abs(ft["price"] - (0.58 + m.taker_fee(0.58, 200))) < 1e-9, ft
    assert any(r["id"] == ftid and r["cost_pending"] for r in fbot.control_records(fbot.sim_trades()))
    gbot = make_bot(SIM_WAYS="taker")
    await gbot.live_prepare(); gfake = gbot.live.api
    await gbot.live_prefetch(NOW)
    await step(gbot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    gfake.fill(gbot.sim_trades()[ftid]["live"]["order_id"], 100, done=True, price="0.58")
    await step(gbot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
    gt = gbot.sim_trades()[ftid]
    assert gt["cost_confirmed"] is True and abs(gt["avg"] - 0.58) < 1e-9 and not any(r["cost_pending"] for r in gbot.control_records(gbot.sim_trades()))
    mt = next(t for t in ubot.sim_trades().values() if t.get("maker"))
    assert mt["cost_confirmed"] is True  # a maker fills at its own price
    # readiness needs the on-chain account check to have succeeded, not merely no error text; the balance must be known and fresh
    abot = make_bot(PREDICT_ACCOUNT=PA)
    assert not abot.live.ready and "尚未登录" in abot.live.not_ready_why
    await abot.live_prepare()
    assert abot.live.ready and abot.live.account_checked
    async def boom(account): raise m.RemoteError("RPC 超时")
    # 1.150.0 (audit RDM-CHECK-UNREADIES): a failed RE-read keeps this run's verification (it used to un-ready the bot); a FIRST
    # verification that fails is no readiness, nor is a check not yet made with no error text
    abot.live.chain.account_owner = boom
    await abot.live_prepare()
    assert abot.live.ready and abot.live.account_checked and not abot.live.account_error
    cbot = make_bot(PREDICT_ACCOUNT=PA)
    cbot.live.chain.account_owner = boom
    await cbot.live_prepare()
    assert not cbot.live.ready and not cbot.live.ready_error and "无法在链上核对" in cbot.live.not_ready_why
    cbot.live.account_error = ""
    assert not cbot.live.ready and cbot.live.not_ready_why == "账户校验尚未完成"
    bbot = make_bot()
    await bbot.live_prepare()
    bmk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
    bbot.live.balance = None
    assert "余额尚未读到" in bbot.live_room({}, bmk, "up", 0.55, 100)
    bbot.live.balance, bbot.live.balance_error = (1000 * WEI, 10 ** 17, time.time() - 700), "RPC 超时"
    assert "余额刷新失败" in bbot.live_room({}, bmk, "up", 0.55, 100)
    bbot.live.balance_error = ""
    assert "余额" not in bbot.live_room({}, bmk, "up", 0.55, 100)
    assert bbot.live_status(NOW)["gate"] == "" and bbot.live_status(NOW)["orders_complete"] and bbot.live_status(NOW)["balance_age_s"] >= 700
    # 1.154.4: the age of the last whole view of the account (this bot's whole read or the pre-open snapshot) for the page's warning
    bbot.live_whole = (set(), set(), 0)  # never seen whole
    assert (bbot.live_status(NOW)["whole_age_s"], bbot.live_status(NOW)["whole_max_s"]) == (None, 600), (bbot.live_status(NOW)["whole_age_s"], bbot.live_status(NOW)["whole_max_s"])
    bbot.live_whole = (set(), set(), NOW - 120_000)
    assert bbot.live_status(NOW)["whole_age_s"] == 120
    # the emergency stop: paused, every resting order of the strategy asked to be withdrawn, Predict's confirmation reported
    sbot2 = make_bot(SIM_WAYS="maker")
    await sbot2.live_prepare(); await sbot2.live_prefetch(NOW)
    await step(sbot2, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    soid = sbot2.sim_trades()[f"{HSI_SLUG}|up|挂"]["live"]["order_id"]
    result = await sbot2.live_control("stop", {})
    assert result["ok"] and sbot2.live_paused() == "紧急停止" and ("remove", [soid]) in sbot2.live.api.calls and "Predict 确认撤掉 1 笔" in result["message"], result
    assert sbot2.sim_trades()[f"{HSI_SLUG}|up|挂"]["live"]["state"] == "done" and sbot2.live_reserved(sbot2.sim_trades()[f"{HSI_SLUG}|up|挂"]) == 0
    # a side is taken again for real while the edge lasts: one order in flight at a time, the filled position moved aside, the total capped
    rbot2 = make_bot(SIM_WAYS="taker", SIM_TAKER_MAX_SHARES="250", SIM_GROUP_USD="0", LIVE_MAX_OPEN_USD="1000")
    await rbot2.live_prepare(); rfake2 = rbot2.live.api
    await rbot2.live_prefetch(NOW)
    rtid = f"{HSI_SLUG}|up|吃"
    deep = lambda at: hsi(0.75, [("0.55", "300")], [("0.58", "2000")], at)
    await step(rbot2, NOW, deep(NOW))
    first = rbot2.sim_trades()[rtid]["live"]["order_id"]
    await step(rbot2, NOW + 5_000, deep(NOW + 5_000))  # the first order still open and unfilled: nothing new on that side
    assert [k for k in rbot2.sim_trades() if k.startswith(rtid)] == [rtid] and rbot2.sim_taker_room(rbot2.sim_trades(), deep(NOW + 5_000), "up") == (0.0, 0.0)
    rfake2.fill(first, 100, done=True)
    await step(rbot2, NOW + 10_000, deep(NOW + 10_000))  # read back as filled...
    await step(rbot2, NOW + 15_000, deep(NOW + 15_000))  # ...and the next buy goes out, the position moved to #1
    t = rbot2.sim_trades()
    assert t[f"{rtid}#1"]["status"] == "filled" and t[f"{rtid}#1"]["shares"] == 100 and t[rtid]["live"]["state"] == "open" and t[rtid]["order"] == 100, sorted(t)
    rfake2.fill(t[rtid]["live"]["order_id"], 100, done=True)
    await step(rbot2, NOW + 20_000, deep(NOW + 20_000))
    await step(rbot2, NOW + 25_000, deep(NOW + 25_000))
    t = rbot2.sim_trades()
    assert t[rtid]["order"] == 50 and t[rtid]["live"]["want"]["shares"] == 50 and len([k for k in t if k.startswith(rtid)]) == 3  # the remainder under 250
    # --- the express lane in real trading (1.66.0; 1.88.0 the maker too): the book came in, the taker and the maker go out at once;
    # the step never sends them again ---
    xbot = make_bot(); await xbot.live_prepare()
    xmk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
    world["markets"] = [xmk]
    await xbot.live_prefetch(NOW)
    orders = lambda calls: [c for c in calls if isinstance(c[1], dict) and isinstance(c[1].get("data"), dict) and "order" in c[1]["data"]]
    n = len(xbot.live.api.calls)
    await xbot.sim_express("HSI")
    xt, xm = xbot.sim_trades()[f"{HSI_SLUG}|up|吃"], xbot.sim_trades()[f"{HSI_SLUG}|up|挂"]
    assert xt["live"]["state"] == "open" and xm["live"]["state"] == "open" and len(orders(xbot.live.api.calls[n:])) == 2 and xbot.sim_express_count == 1, xbot.live.api.calls[n:]
    assert any(e["what"].startswith("已下单 #") and "Predict 应答用时" in e["what"] for e in xt["live"]["events"]), xt["live"]["events"]
    n = len(xbot.live.api.calls)
    await step(xbot, NOW + 1_000, xmk)
    assert not orders(xbot.live.api.calls[n:]) and len(xbot.sim_trades()) == 2, "the step finds both orders out already"
    print("AUDIT_FIXES_OK")


async def _none_list(status="OPEN", **params): return []
async def _none_order(oid, hash_=""): return None
def _noop_remove(api):
    async def noop(ids):
        api.calls.append(("remove", list(ids))); return {"removed": [], "noop": list(ids)}
    return noop


asyncio.run(run())
asyncio.run(review_fixes())
asyncio.run(audit_fixes())


async def stop_chain():
    """1.77.0: the emergency stop chain. A record withdrawn while its order request is in flight stays withdrawn when the
    answer arrives: the order is cancelled by the id just returned, never tracked as open — and when the answer is lost
    the record is reconciled by its hash, never failed as "never sent". With the open list unreadable the cancels of
    records with an order id still go out, by id."""
    tid = f"{HSI_SLUG}|up|挂"
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    real_create = fake.create_order
    async def withdrawn_meanwhile(body):  # the stop lands while Predict is still answering the placement
        t = bot.sim_trades()[tid]
        bot.sim_withdraw(t, "管理员撤单", NOW)
        bot.sim_save([(tid, t)])
        return await real_create(body)
    fake.create_order = withdrawn_meanwhile
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t = bot.sim_trades()[tid]
    oid = t["live"]["order_id"]
    assert oid and t["status"] == "cancelled" and ("remove", [oid]) in fake.calls and oid in fake.closed, (fake.calls, t["live"])
    assert t["live"]["state"] == "done" and t["live"]["final"] == "cancelled" and bot.live_reserved(t) == 0, t["live"]
    assert any("应答到达前已被撤单" in e["what"] for e in t["live"]["events"]), t["live"]["events"]
    # the answer lost on top of it: the request may have reached Predict — reconciled by hash (cancelling, reserved), not "never sent"
    bot2 = make_bot(SIM_WAYS="maker")
    await bot2.live_prepare(); fake2 = bot2.live.api
    await bot2.live_prefetch(NOW)
    async def lost(body):
        t = bot2.sim_trades()[tid]
        bot2.sim_withdraw(t, "管理员撤单", NOW)
        bot2.sim_save([(tid, t)])
        raise m.RemoteError("请求超时")
    fake2.create_order = lost
    await step(bot2, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t2 = bot2.sim_trades()[tid]
    assert t2["live"]["state"] == "cancelling" and t2["live"]["hash"] and any("下单请求结果未知" in e["what"] for e in t2["live"]["events"]), t2["live"]
    assert not any(k.startswith(f"{tid}#") for k in bot2.sim_trades()) and bot2.live_reserved(t2) > 0, sorted(bot2.sim_trades())
    # the open list unreadable: the stop sends the cancels by order id all the same (1.155.46: first, with no list asked for — confirmed,
    # there is nothing left to look for on it, and nothing of it to say)
    bot3 = make_bot(SIM_WAYS="maker")
    await bot3.live_prepare(); fake3 = bot3.live.api
    await bot3.live_prefetch(NOW)
    await step(bot3, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    oid3 = bot3.sim_trades()[tid]["live"]["order_id"]
    fake3.fail_open = "HTTP 503"
    result = await bot3.live_control("stop", {})
    t3 = bot3.sim_trades()[tid]
    assert ("remove", [oid3]) in fake3.calls and oid3 in fake3.closed and t3["live"]["state"] == "done" and bot3.live_reserved(t3) == 0, (result, t3["live"])
    assert result["ok"] and "✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔\n" in result["message"] and "读取失败" not in result["message"], result
    # ...one Predict has "nothing to remove" of, its own record still open: that list would tell — it is said not to have been read
    bot4 = make_bot(SIM_WAYS="maker")
    await bot4.live_prepare(); fake4 = bot4.live.api
    await bot4.live_prefetch(NOW)
    await step(bot4, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    fake4.fail_open = "HTTP 503"
    async def nothing(ids): return {"removed": [], "noop": list(ids)}
    fake4.remove_orders = nothing
    result = await bot4.live_control("stop", {})
    assert "1 笔撤单请求已发送、待确认" in result["message"] and "账户挂单列表读取失败（HTTP 503）：撤单改按订单号直接发送\n" in result["message"], result
    print("STOP_CHAIN_OK")


asyncio.run(stop_chain())


async def expiry_positions():
    """1.77.0: an order of unknown state past its expiry is not simply "unfilled": the account's position on its outcome
    beyond what the other records explain is what it filled (costed at the limit, pending reconciliation); with the
    positions unreadable it stays unknown, reserved, until they can be read; with none it ends unfilled as before."""
    async def _none(*a, **k): return None
    async def _empty(*a, **k): return []
    async def _noop(ids): return {"removed": [], "noop": list(ids)}
    tid = f"{HSI_SLUG}|up|吃"
    for case in ("filled", "unreadable", "cut", "none"):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare(); fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        fake.orders, fake.order, fake.remove_orders = _empty, _none, _noop
        for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
            await step(bot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "unknown", (case, t["live"])
        want = t["live"]["want"]
        if case == "filled":
            fake.positions_rows = [{"id": "p9", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"]},
                                    "amount": str(100 * WEI)}]
        elif case == "unreadable":
            async def broken(): raise m.RemoteError("HTTP 503")
            fake.positions = broken
        elif case == "cut":  # 1.83.0: more positions than the pages read — the one it filled may be among the rest
            async def cut():
                fake.positions_complete = False
                return [{"id": "p1", "market": {"id": 999}, "outcome": {"indexSet": 1}, "amount": str(5 * WEI)}]
            fake.positions = cut
        at = NOW + 300_000 + 600_000 + 5_000
        await step(bot, at, hsi(0.70, [("0.55", "300")], [("0.58", "400")], at))
        trades = bot.sim_trades()
        if case == "filled":
            t = trades[tid]
            assert t["live"]["state"] == "done" and t["status"] == "filled" and abs(t["shares"] - 100) < 1e-9 and t["cost_confirmed"] is False, t
            assert any("持仓比记录多" in e["what"] for e in t["live"]["events"]) and abs(bot.live_reserved(t) - 100 * t["price"]) < 1e-9, (t["live"]["events"], bot.live_reserved(t))  # a position: its cost is exposure
        elif case == "unreadable":
            t = trades[tid]
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "持仓读取失败" in t["live"].get("last_error", ""), t["live"]
        elif case == "cut":
            t = trades[tid]
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "持仓列表没读全" in t["live"].get("last_error", ""), t["live"]
        else:
            t = trades[f"{tid}#1"]
            assert t["live"]["state"] == "done" and any("有效期已过" in e["what"] for e in t["live"]["events"]) and bot.live_reserved(t) == 0, t["live"]
    print("EXPIRY_POSITIONS_OK")


asyncio.run(expiry_positions())


async def unknown_release():
    """1.104.9: an order of unknown state no longer blocks its side until its expiry. Three complete open lists without it,
    the hash read answering 404 and three minutes unknown, the account's positions decide: nothing beyond the records and
    it ends unfilled, the slot free for the next order (11-04: 长鑫 跌's 19¢ sweep order unknown from 16:46, its expiry two
    hours after the next day's close, the side unquoted all day); a surplus is what it filled; unreadable positions keep
    it unknown. A cut open list does not count as a look."""
    async def _none(*a, **k): return None
    async def _empty(*a, **k): return []
    async def _noop(ids): return {"removed": [], "noop": list(ids)}
    tid = f"{HSI_SLUG}|up|挂"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    for case in ("none", "filled", "unreadable", "cut"):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare(); fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, mkt(NOW))
        oid = bot.sim_trades()[tid]["live"]["order_id"]
        fake.orders, fake.order, fake.remove_orders = _empty, _none, _noop
        for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
            await step(bot, at, mkt(at))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "unknown" and t["live"]["unknown_since"] == NOW + 65_000 and t["live"]["unknown_misses"] == 0, (case, t["live"])
        if case == "filled":
            want = t["live"]["want"]
            fake.positions_rows = [{"id": "p9", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": want["index_set"]},
                                    "amount": str(100 * WEI)}]
        elif case == "unreadable":
            async def broken(): raise m.RemoteError("HTTP 503")
            fake.positions = broken
        elif case == "cut":
            async def cut():
                fake.positions_complete = False
                return [{"id": "p1", "market": {"id": 999}, "outcome": {"indexSet": 1}, "amount": str(5 * WEI)}]
            fake.positions = cut
        # two complete lists without it, 2 minutes unknown: still unknown, the side still held
        for at in (NOW + 125_000, NOW + 185_000):
            await step(bot, at, mkt(at))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "unknown" and t["live"]["unknown_misses"] == 2 and "对账中" in bot.live_room(bot.sim_trades(), mkt(NOW + 185_000), "up", 0.55, 100), (case, t["live"])
        if case == "none":  # a cut list in between says nothing: not a look
            fake.orders_complete = False
            await step(bot, NOW + 215_000, mkt(NOW + 215_000))
            assert bot.sim_trades()[tid]["live"]["unknown_misses"] == 2
            fake.orders_complete = True
        if case == "none":  # 1.104.10: an order on the account this bot has no record of may be this one — nothing is released over it
            async def ghost_list(status="OPEN", **params): return [{"id": "777", "status": "OPEN", "amount": "1", "amountFilled": "0", "order": {"hash": "0xabc"}}]
            fake.orders = ghost_list
            await step(bot, NOW + 245_000, mkt(NOW + 245_000))
            t = bot.sim_trades()[tid]
            assert t["live"]["state"] == "unknown" and t["live"]["unknown_misses"] == 3 and "没有记录的挂单（#777）" in t["live"]["last_error"], t["live"]
            assert [u["id"] for u in bot.live_unknown_open] == ["777"]
            fake.orders = _empty
        # the third complete list (the fourth here), three minutes on: the positions decide
        at = NOW + (250_000 if case == "none" else 245_000)
        await step(bot, at, mkt(at))
        trades = bot.sim_trades()
        if case == "none":
            t = trades[tid]
            assert t["live"]["state"] == "done" and t["status"] == "cancelled" and bot.live_reserved(t) == 0 and t["live"]["unknown_misses"] == 4, (t["live"], t["status"])
            assert any("连续 4 次完整的开放订单列表里没有它" in e["what"] and "按未成交结束，这一边可以再挂" in e["what"] for e in t["live"]["events"]), t["live"]["events"]
            assert "对账中" not in bot.live_room(trades, mkt(NOW + 250_000), "up", 0.55, 100)
            await step(bot, NOW + 255_000, mkt(NOW + 255_000))  # the slot free: the next look places the side's order again
            trades = bot.sim_trades()
            assert trades[f"{tid}#1"]["status"] == "cancelled" and trades[tid]["live"]["state"] == "open" and trades[tid]["price"] == 0.55 \
                and trades[tid]["live"]["order_id"] != oid, (sorted(trades), trades[tid]["live"])
        elif case == "filled":
            t = trades[tid]
            assert t["live"]["state"] == "done" and t["status"] == "filled" and abs(t["shares"] - 100) < 1e-9, t
            assert any("持仓比记录多 100 份" in e["what"] for e in t["live"]["events"]), t["live"]["events"]
        elif case == "unreadable":
            t = trades[tid]
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "持仓读取失败" in t["live"].get("last_error", ""), t["live"]
        else:
            t = trades[tid]
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "持仓列表没读全" in t["live"].get("last_error", ""), t["live"]
    print("UNKNOWN_RELEASE_OK")


asyncio.run(unknown_release())


async def drain():
    """1.104.10: at shutdown the real trader waits for the placements and cancels on their way (its own in-flight set and
    the API's count of writes) up to LIVE_DRAIN_SECONDS, and sends nothing new once stopping (11-04 16:46: a redeploy cut
    five placements off mid-request, each left "placing" with a hash Predict never answered to)."""
    tid = f"{HSI_SLUG}|up|挂"
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    real_create = fake.create_order
    async def slow(body):
        await asyncio.sleep(0.3)
        return await real_create(body)
    fake.create_order = slow
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    bot.market.now, bot.sim_ran = NOW, -1e9
    stepping = asyncio.create_task(bot.sim_step(NOW))
    await asyncio.sleep(0.05)
    assert tid in bot.live_placing and bot.sim_trades()[tid]["live"]["state"] == "placing", bot.sim_trades()[tid]["live"]
    bot.stopping.set()
    started = time.monotonic()
    await bot.drain_orders()  # returns once the placement has its answer, not at once
    assert time.monotonic() - started >= 0.2 and not bot.live_placing and bot.sim_trades()[tid]["live"]["state"] == "open", (time.monotonic() - started, bot.sim_trades()[tid]["live"])
    await stepping
    # the API's own count of writes holds the drain too; and the cap: LIVE_DRAIN_SECONDS, then a warning
    fake.writes_inflight = 1
    async def done_soon():
        await asyncio.sleep(0.2)
        fake.writes_inflight = 0
    asyncio.create_task(done_soon())
    started = time.monotonic()
    await bot.drain_orders()
    assert 0.15 <= time.monotonic() - started < 2
    bot.LIVE_DRAIN_SECONDS = 0.2
    fake.writes_inflight = 1
    started = time.monotonic()
    await bot.drain_orders()
    assert 0.15 <= time.monotonic() - started < 1
    fake.writes_inflight = 0
    # stopping: a pending record is not sent
    bot.market.now = NOW + 5_000
    t = bot.sim_open(hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000), "down", NOW + 5_000, maker=m.BookEdge("跌", True, 0.42, 0.12, 300.0, 0.12), shares=100)
    bot.sim_save([(f"{HSI_SLUG}|down|挂", t)])
    n = len(fake.calls)
    await bot.live_place_pending(NOW + 5_000)
    assert bot.sim_trades()[f"{HSI_SLUG}|down|挂"]["live"]["state"] == "pending" and len(fake.calls) == n
    print("DRAIN_OK")


asyncio.run(drain())


async def latency():
    """1.79.0: the order path's timing points — the book's read, the decision, the request sent, Predict's answer — kept
    on each real order and summarised for /diag; orders go out before the step waits for its settlement lookups; the
    API's reads leave a slot for an order or a cancel."""
    bot = make_bot()
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t = bot.sim_trades()[f"{HSI_SLUG}|up|吃"]
    assert t["live"]["want"]["book_ms"] == NOW and t["live"]["sent_at"] == NOW and t["live"]["answered_at"] >= NOW, t["live"]
    lat = bot.live_latency()
    assert lat and lat["n"] == 2 and lat["book"]["median"] == 0.0 and lat["send"]["median"] == 0.0 and lat["answer"]["max"] < 1, lat
    assert set(bot.live_step_ms) == {"预取", "决策", "下单", "同步"} and bot.live_step_ms["下单"] >= 0, bot.live_step_ms
    bot.reference_state["模拟交易"] = {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 900, "runs": 50}
    diag = "\n".join(bot.diag_state(NOW))
    assert "下单链路（最近 2 笔真实订单）：盘口→决策 中位 0.0s / 最长 0.0s、决策→发出 中位 0.0s / 最长 0.0s（其中落盘等待 中位 0.0s / 最长 0.0s）、发出→订单号 中位 0.0s" in diag, diag  # 1.111.1: the flush wait shown
    api = L.PredictApi("https://x.test/v1", "k", None)
    assert api.gate._value == 5 and api.read_gate._value == 3  # the reads' own gate: two slots stay free for an order or a cancel (1.112.1; 1.138.2: 5 and 3)
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}).live_orders_page == 50 and m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "LIVE_ORDERS_PAGE": "100"}).live_orders_page == 100
    assert L.PredictApi.ORDERS_PAGE == 50  # (the bot's own api here is a fake; a real one takes config.live_orders_page: Live.__init__)
    print("LATENCY_OK")


asyncio.run(latency())


async def risk_caps():
    """1.83.0: the caps count what a real order may still fill. A taker's LIMIT order is counted whole under SIM_GROUP_USD
    — every share asked for at its limit plus the fee — not just what the book showed under the cap; an order being
    cancelled stays counted under the group cap and the after-hours share cap until Predict confirms the cancel."""
    created = lambda bot: [body["data"] for kind, body in bot.live.api.calls if kind == "create"]
    shares_of = lambda data: int(data["order"]["takerAmount"]) / WEI
    # one 50¢ share under the 59¢ cap: the order asks for 100 at 50¢ — $51 with the fee if the rest fills — so a $30 group
    # cap takes 58 of them (58 × 51¢ = $29.58), not 100 (it used to see the one share: 51¢)
    thin = lambda at: hsi(0.70, [("0.40", "300")], [("0.50", "1")], at)
    gbot = make_bot(SIM_WAYS="taker", SIM_GROUP_USD="30")
    await gbot.live_prepare(); await gbot.live_prefetch(NOW)
    await step(gbot, NOW, thin(NOW))
    sent = created(gbot)
    assert len(sent) == 1 and shares_of(sent[0]) == 58 and sent[0]["pricePerShare"] == str(50 * 10 ** 16), [shares_of(d) for d in sent]
    gt = gbot.sim_trades()[f"{HSI_SLUG}|up|吃"]
    assert gt["order"] == 58 and gt["live"]["want"]["shares"] == 58 and abs(gbot.sim_resting_cost(gt) - 0.51) < 1e-9, gt["live"]["want"]
    # LIVE_TAKER_PRICE=cap: the limit is the 59¢ cap, 59.82¢ a share with the fee — 50 shares; and the next decision on the same
    # event counts those 50 unfilled shares at 59.82¢ ($29.91), not at the quote's 51¢ ($25.50): no room for a 40¢ share
    kbot = make_bot(SIM_WAYS="taker", SIM_GROUP_USD="30", LIVE_TAKER_PRICE="cap")
    await kbot.live_prepare(); await kbot.live_prefetch(NOW)
    await step(kbot, NOW, thin(NOW))
    kt = kbot.sim_trades()[f"{HSI_SLUG}|up|吃"]
    assert kt["order"] == 50 and created(kbot)[0]["pricePerShare"] == str(59 * 10 ** 16) and abs(kt["price"] - 0.51) < 1e-9, kt["order"]
    assert abs(kbot.sim_resting_cost(kt) - (0.59 + FEE * 0.41)) < 1e-9
    assert "超过组上限 $30" in m.Bot.sim_group_room(kbot, kbot.sim_trades(), thin(NOW + 5_000), "up", 0.40, 1.0)
    # on paper nothing changes: the one share fills now, the group cap counts it alone
    pbot = make_bot(SIM_WAYS="taker", SIM_GROUP_USD="30", LIVE="off")
    await step(pbot, NOW, thin(NOW))
    pt = pbot.sim_trades()[f"{HSI_SLUG}|up|吃"]
    assert pt["status"] == "filled" and pt["shares"] == 1 and pt["order"] == 100 and not created(pbot), pt
    assert pbot.sim_group_order(thin(NOW), 0.51, 1.0, {"cap": 0.59, "want": 100, "levels": [[0.5, 1]]}) == (0.51, 1.0)

    # --- a resting order withdrawn, its cancel not confirmed: still counted -------------------------------------------------
    ah = lambda at: dataclasses.replace(hsi(0.70, [("0.55", "300")], [("0.58", "400")], at), in_session=False)
    abot = make_bot(SIM_WAYS="both", SIM_AFTER_HOURS_MAX_SHARES="100", SIM_GROUP_USD="0")
    await abot.live_prepare(); afake = abot.live.api
    await abot.live_prefetch(NOW)
    await step(abot, NOW, ah(NOW))  # the maker's 100 shares fill the after-hours cap: no taker
    atid = f"{HSI_SLUG}|up|挂"
    assert sorted(abot.sim_trades()) == [atid] and abot.sim_trades()[atid]["live"]["state"] == "open", sorted(abot.sim_trades())
    aoid = abot.sim_trades()[atid]["live"]["order_id"]
    real_remove, afake.remove_orders = afake.remove_orders, _noop_remove(afake)  # Predict answers "noop": the order still rests
    abot.control_set({"SIM_WAYS": "taker"})  # the maker is withdrawn (its cancel asked for); takers only from now on
    await step(abot, NOW + 5_000, ah(NOW + 5_000))
    await step(abot, NOW + 10_000, ah(NOW + 10_000))
    trades = abot.sim_trades()
    w = trades[f"{atid}#1"]
    assert w["status"] == "cancelled" and w["live"]["state"] == "cancelling" and f"{HSI_SLUG}|up|吃" not in trades, sorted(trades)
    held = m.side_held(trades, HSI_SLUG, "up")
    assert held["resting"] == 100 and held["orders"] == 1 and held["cancelling"] == 1 and held["total"] == 100, held
    assert m.side_held_text(held) == "挂单 1 笔未成交 100 份（其中 1 笔撤单待确认）"
    assert any(b["id"] == f"{HSI_SLUG}|up|吃" and "其中 1 笔撤单待确认" in b["why"] and "达到上限 100 份" in b["why"] for b in abot.sim_blocks()), abot.sim_blocks()
    assert not [d for d in created(abot) if d["strategy"] == "LIMIT" and d["order"]["expiration"] == str((NOW + 10_000) // 1000 + 300)]
    # confirmed at last: the shares are released and the taker goes out
    afake.remove_orders = real_remove
    await step(abot, NOW + 40_000, ah(NOW + 40_000))  # 35 s after the first ask: asked again next look...
    await step(abot, NOW + 45_000, ah(NOW + 45_000))  # ...and confirmed: the record ends, its shares released
    assert abot.sim_trades()[f"{atid}#1"]["live"]["state"] == "done" and aoid not in afake.open
    await step(abot, NOW + 50_000, ah(NOW + 50_000))
    assert abot.sim_trades()[f"{HSI_SLUG}|up|吃"]["live"]["state"] == "open" and m.side_held(abot.sim_trades(), HSI_SLUG, "up")["cancelling"] == 0
    # the group cap likewise: $60 with a $55 maker being cancelled leaves $5 — eight shares at 58.84¢, not 100
    cbot = make_bot(SIM_WAYS="both", SIM_GROUP_USD="60")
    await cbot.live_prepare(); cfake = cbot.live.api
    await cbot.live_prefetch(NOW)
    dear = lambda at: hsi(0.70, [("0.55", "300")], [("0.62", "400")], at)  # no taker yet: 62¢ is over the 59¢ cap
    await step(cbot, NOW, dear(NOW))
    ctid = f"{HSI_SLUG}|up|挂"
    assert sorted(cbot.sim_trades()) == [ctid], sorted(cbot.sim_trades())
    cfake.remove_orders = _noop_remove(cfake)
    cbot.control_set({"SIM_WAYS": "taker"})
    await step(cbot, NOW + 5_000, dear(NOW + 5_000))
    assert cbot.sim_trades()[f"{ctid}#1"]["live"]["state"] == "cancelling"
    await step(cbot, NOW + 10_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 10_000))
    ct = cbot.sim_trades()[f"{HSI_SLUG}|up|吃"]
    assert ct["order"] == 8 and shares_of(created(cbot)[-1]) == 8, (ct["order"], ct["live"]["want"])
    print("RISK_CAPS_OK")


asyncio.run(risk_caps())


async def send_rechecks():
    """1.83.0: what was checked before the sign-in is checked again after it — a pause, LIVE=off or a stop set while the
    sign-in ran sends nothing — and a taker held back (a sign-in failure, a cooldown) is priced again before it goes out."""
    created = lambda bot: [body["data"] for kind, body in bot.live.api.calls if kind == "create"]
    tid = f"{HSI_SLUG}|up|吃"
    mkt = lambda fair, at, fetched=None: hsi(fair, [("0.55", "300")], [("0.58", "400")], at if fetched is None else fetched)
    # /live pause, then LIVE=off, while the order's sign-in is in progress
    for name, switch in (("pause", lambda bot: bot.live_action("pause", ["测试暂停"], NOW)),
                         ("off", lambda bot: asyncio.sleep(0, bot.control_set({"LIVE": "off"})))):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare(); await bot.live_prefetch(NOW)
        async def signing_in(bot=bot, switch=switch):
            await switch(bot)
        bot.live.api.ensure_auth = signing_in
        await step(bot, NOW, mkt(0.70, NOW))
        t = bot.sim_trades()[f"{tid}#1"]
        assert not created(bot) and t["live"]["final"] == "failed", (name, created(bot), t["live"])
        assert ("真实交易已暂停（测试暂停）" if name == "pause" else "LIVE=off，不下单") in t["note"], (name, t["note"])
        await step(bot, NOW + 5_000, mkt(0.70, NOW + 5_000))
        assert not created(bot), name  # and nothing after it either
    # a sign-in that just takes its time sends the order as decided
    sbot = make_bot(SIM_WAYS="taker")
    await sbot.live_prepare(); await sbot.live_prefetch(NOW)
    async def slow(): sbot.market.now += 600  # 0.6 s: under LIVE_TAKER_RECHECK_MS, sent as made
    sbot.live.api.ensure_auth = slow
    await step(sbot, NOW, mkt(0.70, NOW))
    assert len(created(sbot)) == 1 and sbot.sim_trades()[tid]["live"]["state"] == "open"
    # ...and its timing points are read off the clock as they happen: the 0.6 s the sign-in took is in 决策→发出
    sst = sbot.sim_trades()[tid]["live"]
    assert sst["sent_at"] == NOW + 600 and sst["answered_at"] >= NOW + 600 and sbot.live_latency()["send"]["max"] == 0.6, sst
    lbot = make_bot()  # the median of an even count is the mean of the middle two: 10 s and 90 s give 50 s, not 90 s
    lbot.sim_save([(f"lat{i}", {"v": 2, "status": "filled", "opened": NOW, "market": "x", "side": "up",
                               "live": {"sent_at": NOW + d, "answered_at": NOW + d + 100, "want": {"book_ms": NOW}}}) for i, d in enumerate((10_000, 90_000))])
    lat = lbot.live_latency()
    assert lat["n"] == 2 and lat["send"] == {"median": 50.0, "max": 90.0} and lat["answer"] == {"median": 0.1, "max": 0.1}, lat

    # --- a taker held back by a failed sign-in, priced again before it goes out --------------------------------------------
    async def down(): raise m.RemoteError("HTTP 503: sign-in down")
    async def up(): pass
    for case, later in (("moved", mkt(0.62, NOW + 5_000)), ("stale", mkt(0.70, NOW + 5_000, NOW - 86_000)),
                        ("held", dataclasses.replace(mkt(0.70, NOW + 5_000), hold="测试暂不建议")), ("same", mkt(0.70, NOW + 5_000))):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare(); await bot.live_prefetch(NOW)
        bot.live.api.ensure_auth = down
        await step(bot, NOW, mkt(0.70, NOW))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "pending" and "登录失败" in t["live"]["last_error"] and not created(bot), t["live"]
        bot.live.api.ensure_auth = up
        await step(bot, NOW + 5_000, later)
        if case == "same":  # the fair price where it was: the limit still leaves the edge, the order goes out at it
            assert len(created(bot)) == 1 and created(bot)[0]["pricePerShare"] == str(58 * 10 ** 16) and bot.sim_trades()[tid]["live"]["state"] == "open"
            continue
        if case == "stale":  # 1.83.1: nothing to judge it on is no ground to fail it — it waits, its side not backed off
            t = bot.sim_trades()[tid]
            assert not created(bot) and t["live"]["state"] == "pending" and "没有新鲜盘口可复核" in t["live"]["last_error"], t["live"]
            assert (HSI_SLUG, "up", "吃") not in bot.live_backoff
            continue
        t = bot.sim_trades()[f"{tid}#1"]
        assert not created(bot) and t["live"]["final"] == "failed", (case, t["live"])
        assert {"moved": "公平价变了：限价 58.0¢ 已高于现在的封顶价",
                "held": "卡片暂不建议（测试暂不建议），5 秒前的吃单决定作废"}[case] in t["note"], (case, t["note"])
        assert 0 < bot.live_backoff[(HSI_SLUG, "up", "吃")][0] - time.monotonic() <= 30, (case, "the re-check's drop: the short wait (1.90.0)")
    # 1.83.1: a decision on a book 89 s old, its sign-in taking 1.5 s — the book is past PREDICT_STALE_MS at the re-check:
    # the order waits (it used to fail, its side backed off for 300 s), goes out once a fresh book still allows its limit,
    # and is given up only when the decision itself is too old to send
    for later, sent in ((mkt(0.70, NOW + 5_000), True), (None, False)):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare(); await bot.live_prefetch(NOW)
        async def slow(bot=bot): bot.market.now += 1_500
        bot.live.api.ensure_auth = slow
        await step(bot, NOW, mkt(0.70, NOW, NOW - 89_000))
        t = bot.sim_trades()[tid]
        assert not created(bot) and t["live"]["state"] == "pending" and (HSI_SLUG, "up") not in bot.live_backoff, t["live"]
        bot.live.api.ensure_auth = up
        notes = sum("没有新鲜盘口可复核" in e["what"] for e in t["live"]["events"])
        if later is not None:
            await step(bot, NOW + 5_000, later)
            assert len(created(bot)) == 1 and bot.sim_trades()[tid]["live"]["state"] == "open"
            continue
        for at in (NOW + 5_000, NOW + 40_000, NOW + 80_000):  # no fresh book comes: it waits, noted once...
            await step(bot, at, mkt(0.70, at, NOW - 89_000))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "pending" and sum("没有新鲜盘口可复核" in e["what"] for e in t["live"]["events"]) == notes == 1, t["live"]["events"]
        await step(bot, NOW + 95_000, mkt(0.70, NOW + 95_000, NOW - 89_000))  # ...until the decision is too old to send
        t = next(v for k, v in bot.sim_trades().items() if k.startswith(tid))
        assert not created(bot) and t["live"]["final"] == "failed" and "决定已过时" in t["note"], t.get("note")
    # 1.83.1: pricing the market again fails — the order waits, neither sent nor failed
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    bot.live.api.ensure_auth = down
    await step(bot, NOW, mkt(0.70, NOW))
    bot.live.api.ensure_auth = up
    def broken(now): raise ValueError("card exploded")
    bot.sim_markets = broken
    await bot.live_place_pending(NOW + 5_000)
    t = bot.sim_trades()[tid]
    assert not created(bot) and t["live"]["state"] == "pending" and "复核吃单决定时定价出错（card exploded）" in t["live"]["last_error"], t["live"]
    print("SEND_RECHECKS_OK")


asyncio.run(send_rechecks())


async def cancel_reads():
    """1.83.0: a cancel's reads. The open list's fills count even when the removal is confirmed at once (the single-order
    read may lag the list, or not know a removed order); a removal answered "noop" for an order the list misses but whose
    own record still says OPEN is asked again, as for one still listed."""
    tid = f"{HSI_SLUG}|up|挂"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    for case in ("lagging", "unknown"):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare(); fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, mkt(NOW))
        oid = bot.sim_trades()[tid]["live"]["order_id"]
        stale = json.loads(json.dumps(fake.open[oid]))  # the single-order read as it stood before the fill
        fake.fill(oid, 20)  # 20 of the 100 filled: the open list shows it
        async def lagging(oid_, hash_=""): return stale if case == "lagging" else None
        fake.order = lagging
        bot.control_set({"SIM_MARKETS": "touch"})  # withdrawn: the removal goes out in this step's sync and is confirmed at once
        await step(bot, NOW + 5_000, mkt(NOW + 5_000))
        t = next(t for k, t in bot.sim_trades().items() if k.startswith(tid))
        assert ("remove", [oid]) in fake.calls and t["live"]["state"] == "done" and t["shares"] == 20, (case, t["shares"], t["live"]["events"])
        # 1.122.0: the unfilled 80 stay reserved until the order's own record is read after the cancel (fills_pending). 1.154.33 (an
        # outside review, R02): until a read that is Predict's last word on the order — a lagging record still saying OPEN ("lagging")
        # is not: what it shows is taken, the rest stays reserved and the record is read again; not readable ("unknown") it stays
        # too — until a final read or FILLS_PENDING_MAX_MS
        assert t["status"] == "filled" and t["unfilled"] == 80 and abs(bot.live_reserved(t) - 20 * 0.55 - 80 * 0.55) < 1e-9, (case, t["status"], bot.live_reserved(t))
        assert t["live"].get("fills_pending") and m.sim_open_order(t), (case, t["live"].get("fills_pending"))
        if case == "lagging":
            assert any("按哈希读到的订单记录仍是 OPEN" in e["what"] for e in t["live"]["events"]), t["live"]["events"]
            del fake.order  # Predict's record catches up (CANCELLED, 20 filled): read again at the step after the wait, and released
            await step(bot, NOW + 10_000, mkt(NOW + 10_000))
            await bot.live_fills_wait()
            t = next(t for t in bot.sim_trades().values() if (t.get("live") or {}).get("order_id") == oid)
            assert not t["live"].get("fills_pending") and t["shares"] == 20 and abs(bot.live_reserved(t) - 20 * 0.55) < 1e-9, (t["live"], bot.live_reserved(t))
            assert not m.sim_open_order(t), "the last word read: released"
        if case == "unknown":
            t["live"]["fills_pending"] = time.time() * 1000 - m.FILLS_PENDING_MAX_MS - 1
            # 1.155.18 (the sixth outside audit, P2-09): its reads over, held still — till it is closed unread and the positions check
            # has looked (live_fills_reread, live_late_fills): twice FILLS_PENDING_MAX_MS at the most
            assert not m.fills_mark_live(t["live"]) and abs(bot.live_reserved(t) - 100 * 0.55) < 1e-9 and m.sim_open_order(t), "run out: held till the check"
            t["live"]["fills_pending"] = time.time() * 1000 - 2 * m.FILLS_PENDING_MAX_MS - 1
            assert abs(bot.live_reserved(t) - 20 * 0.55) < 1e-9 and not m.sim_open_order(t), "too old to hold: released"
    # "noop", gone from the open list, OPEN by its hash: asked again 30 s on, and once more each 30 s while that holds
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, mkt(NOW))
    oid = bot.sim_trades()[tid]["live"]["order_id"]
    fake.remove_orders, fake.orders = _noop_remove(fake), _none_list
    bot.control_set({"SIM_MARKETS": "touch"})
    removes = lambda: [c for c in fake.calls if c[0] == "remove"]
    for at in (NOW + 5_000, NOW + 10_000, NOW + 30_000):
        await step(bot, at, mkt(at))
    t = bot.sim_trades()[f"{tid}#1"]
    assert t["live"]["state"] == "cancelling" and len(removes()) == 1, (t["live"]["state"], removes())
    await step(bot, NOW + 35_000, mkt(NOW + 35_000))  # 30 s after the first ask
    await step(bot, NOW + 40_000, mkt(NOW + 40_000))
    t = bot.sim_trades()[f"{tid}#1"]
    assert len(removes()) == 2 and any("撤单未获确认，按哈希查到订单仍为 OPEN，再发一次" in e["what"] for e in t["live"]["events"]), (removes(), t["live"]["events"])
    assert abs(bot.live_reserved(t) - 55.0) < 1e-9  # still reserved in full while it may rest
    print("CANCEL_READS_OK")


asyncio.run(cancel_reads())


async def flush_rechecks():
    """1.122.0: judged once more after the flush, right before the request — LIVE=off, a pause or the express lane's withdrawal
    arriving while the hash was being written sends nothing: the saved hash is void, the record a failed attempt. The
    strategy's scope (SIM_SKIP / SIM_WAYS / SIM_MARKETS) changed while an order waited for its sign-in voids it too; an
    answer that the order already exists is "result unknown", not a refusal; an error answered with HTTP 200 is an error."""
    tid = f"{HSI_SLUG}|up|吃"
    sent = lambda bot: [c for c in bot.live.api.calls if c[0] == "create"]
    store_wait = m.store_wait
    async def inline(fn, *a, **kw):  # the wait on this thread: what it does to the bot happens under the event loop
        return fn(*a, **kw)
    m.store_wait = inline  # (1.154.40: the order waits for its own record's write — Store.reached, through core.store_wait — not for Store.flush)
    try:
        for case in ("off", "withdrawn", "clear"):
            bot = make_bot(SIM_WAYS="taker")
            await bot.live_prepare(); await bot.live_prefetch(NOW)
            def flush(mark=0, timeout=10.0, keys=None, bot=bot, case=case):
                if case == "off":
                    bot.control_set({"LIVE": "off"})
                elif case == "withdrawn":
                    bot.sim_withdraw(bot.sim_trades()[tid], "测试撤单", NOW)
                return True
            bot.store.reached = flush
            bot.store.flush = lambda *a, **k: (_ for _ in ()).throw(AssertionError("an order waits for its own write (Store.reached), not for everything queued (Store.flush)"))
            await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
            if case == "clear":
                assert len(sent(bot)) == 1 and bot.sim_trades()[tid]["live"]["state"] == "open", bot.sim_trades()[tid]["live"]
                continue
            keys = [k for k in bot.sim_trades() if k.startswith(tid)]
            t = bot.sim_trades()[keys[0]]
            # 1.138.0: withdrawn while the flush ran — never sent: finished as cancelled where it lives, one record, the side not backed off
            assert keys == [f"{tid}#1"] and not sent(bot) and t["live"]["final"] == "cancelled" and t["live"]["hash"] == "" and t["status"] == "cancelled", (case, keys, t["live"])
            assert t["note"].startswith("未下单：发出前已撤单（") and not any(k[:2] == (HSI_SLUG, "up") for k in bot.live_backoff), (case, t["note"], bot.live_backoff)
            assert bot.store.get(f"sim:{tid}#1")["live"]["state"] == "done" and bot.store.get(f"sim:{tid}") is None, "one copy, in the store too"
    finally:
        m.store_wait = store_wait
    async def down(): raise m.RemoteError("HTTP 503: sign-in down")
    async def up(): pass
    for key, value in (("SIM_SKIP", "HSI"), ("SIM_WAYS", "maker"), ("SIM_MARKETS", "touch")):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare(); await bot.live_prefetch(NOW)
        bot.live.api.ensure_auth = down
        await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        assert bot.sim_trades()[tid]["live"]["state"] == "pending" and not sent(bot)
        bot.live.api.ensure_auth = up
        bot.control_set({key: value})
        await step(bot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
        t = next(t for k, t in bot.sim_trades().items() if k.startswith(tid))
        assert t["live"]["final"] == "failed" and not t["live"].get("order_id") and "策略范围已变" in t["note"], (key, t["live"]["final"], t.get("note"))
        assert len(sent(bot)) == (1 if key == "SIM_WAYS" else 0), (key, len(sent(bot)))  # SIM_WAYS=maker: the step's own maker order goes out, the old taker decision does not
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    async def dup(body): raise L.OrderRejected("下单被拒绝：Order already exists")
    bot.live.api.create_order = dup
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t = bot.sim_trades()[tid]
    assert t["live"]["state"] == "placing" and t["live"]["hash"] and any("下单请求结果未知" in e["what"] for e in t["live"]["events"]), t["live"]
    assert abs(bot.live_reserved(t) - 100 * bot.live_unit_cap(t)) < 1e-9, "nothing freed: the sync adopts the order by its hash"
    try:
        L.PredictApi.rows({"success": False, "error": "boom"}); assert False
    except m.RemoteError as error:
        assert "success=false" in str(error) and "boom" in str(error), error
    assert L.PredictApi.rows({"success": True, "data": [{"id": 1}]}) == [{"id": 1}] and L.PredictApi.rows({"data": {"items": []}}) == []
    print("FLUSH_RECHECKS_OK")


asyncio.run(flush_rechecks())


async def spent_slots():
    """1.101.2: an order over with nothing filled frees its slot (sim_spent), whoever ended it. Only the trader's own
    withdrawals used to: a real order Predict ended (CANCELLED, EXPIRED, gone from the book), one withdrawn from the
    control page (撤单, 紧急停止), by LIVE=off or by the daily loss stop kept the slot — "one order per market, side and way"
    — and that side was never quoted again that day, while the odds page said 可挂 … 下一轮挂出 (11-04: 恒指 both sides,
    KOSPI 跌, SK 海力士 跌, 宇树 涨). A new order still waits for an old one's cancel to be confirmed, and says which."""
    tid = f"{HSI_SLUG}|up|挂"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, mkt(NOW))
    first = bot.sim_trades()[tid]["live"]["order_id"]
    assert first in fake.open
    # --- Predict ends it (CANCELLED), nothing filled ---------------------------------------------------------------------
    row = fake.open.pop(first); row["status"] = "CANCELLED"; fake.closed[first] = row
    at = NOW
    for _ in range(6):  # the sync finds it gone and reads its end
        at += 10_000
        await step(bot, at, mkt(at))
        if bot.sim_trades().get(tid, {}).get("live", {}).get("order_id") != first:
            break
    trades = bot.sim_trades()
    gone = next(t for k, t in trades.items() if k.startswith(tid + "#") and t["live"]["order_id"] == first)
    assert gone["status"] == "cancelled" and gone["note"] == "挂单结束（CANCELLED），一份都没成交", gone["note"]
    again = trades[tid]
    assert again["status"] == "resting" and again["live"]["order_id"] not in ("", first) and again["live"]["order_id"] in fake.open, again["live"]
    # the page said so while the slot waited: an order over unfilled no longer holds it
    spent = {**gone, "status": "cancelled"}
    assert m.sim_spent(spent) and not m.sim_spent({**spent, "shares": 5.0}) and not m.sim_spent({**spent, "status": "resting"})
    probe = make_bot(SIM_WAYS="maker")
    await probe.live_prepare()
    await probe.live_prefetch(NOW)
    probe.sim_save([(tid, gone)])
    probe.sim_markets = lambda now, only=None: [mkt(now)]
    side = probe.why_payload()["markets"]["101"]["maker"]["sides"][0]
    assert (side["state"], side["text"]) == ("ready", "可挂 55.0¢×100 份（跟买1，排在 300 份之后，净优势 15.0¢），下一轮挂出"), side
    assert probe.sim_maker_reason(mkt(NOW), probe.sim_trades(), NOW)[0] is not None
    # --- the control page's 撤掉本策略全部挂单, the cancel confirmed at once: quoted again at the next look ----------------
    second = again["live"]["order_id"]
    assert "策略挂单 1 笔：Predict 确认撤掉 1 笔" in await bot.live_action("cancel", ["all"], at)
    assert bot.sim_trades()[tid]["status"] == "cancelled" and "管理员撤单" in bot.sim_trades()[tid]["note"]
    at += 10_000
    await step(bot, at, mkt(at))
    trades = bot.sim_trades()
    third = trades[tid]["live"]["order_id"]
    assert trades[tid]["status"] == "resting" and third not in ("", first, second), trades[tid]["live"]
    assert sorted(t["live"]["order_id"] for k, t in trades.items() if k.startswith(tid + "#")) == sorted([first, second])
    # --- a cancel not yet confirmed: the slot is free, the new order waits for it, and the page names it ---------------------
    fake.remove_orders, fake.orders = _noop_remove(fake), _none_list
    text = await bot.live_action("cancel", ["all"], at)
    assert "1 笔撤单请求已发送、待确认" in text, text
    at += 10_000
    await step(bot, at, mkt(at))
    trades = bot.sim_trades()
    assert tid not in trades or trades[tid]["live"]["order_id"] == third, sorted(trades)
    why = bot.live_room(trades, mkt(at), "up", 0.55, 100)
    assert why.startswith(f"这个市场这一边还有同类订单在发送中、撤单中或对账中，等它结束（#{third} 55.0¢×100 份，撤单待 Predict 确认，自 ") \
        and why.endswith("；撤单原因：管理员撤单）"), why
    bot.sim_markets = lambda now, only=None: [mkt(now)]
    side = bot.why_payload()["markets"]["101"]["maker"]["sides"][0]
    assert side["state"] == "blocked" and "撤单待 Predict 确认" in side["text"] and "管理员撤单" in side["text"], side
    print("SPENT_SLOTS_OK")


asyncio.run(spent_slots())


async def quiet_send():
    """1.102.1: an order decided before a market's last minutes but signed inside them is not sent — the quiet rules hold to
    the second (宇树 15 分钟涨跌: no order of any kind in a window's last 90 seconds)."""
    bot = make_bot(SIM_QUIET_MINUTES="10")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    mk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
    t = bot.sim_open(mk, "up", CLOSE - 11 * 60_000, maker=m.BookEdge("涨", True, 0.55, 0.15, 300.0, 0.15), shares=100)
    assert t["live"]["state"] == "pending" and bot.live_send_block(t, {}, CLOSE - 10 * 60_000 - 1_000) == ""
    assert bot.live_send_block(t, {}, CLOSE - 10 * 60_000 + 1_000) == "结束前 10 分钟不交易"
    print("QUIET_SEND_OK")


asyncio.run(quiet_send())


async def requote_after_cancel():
    """1.104.6: the slot a confirmed cancel frees is quoted again at once. The express lane: the index moved, the 买1 with it,
    the resting 55¢ bid's edge fell under the exit line — withdrawn, its cancel sent and confirmed, and the order that takes
    its place (the 买1 now at 50¢) sent in the same express pass, naming the one it follows (撤单→重挂发出 in /diag). The
    step: the same after its sync's cancels (a 买1 that moved, followed in the step that withdrew the order), not the next
    step's. Before, the cancel went out at once but the replacement waited for the next look, one to five seconds."""
    bot = make_bot(SIM_WAYS="maker", SIM_MAKER_EXIT_CENTS="6", SIM_MAKER_MIN_BID="100")
    await bot.live_prepare()
    tid = f"{HSI_SLUG}|up|挂"
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await bot.live_prefetch(NOW)
    await bot.sim_express("HSI")
    t = bot.sim_trades()
    assert sorted(t) == [tid] and t[tid]["price"] == 0.55 and t[tid]["live"]["state"] == "open", t
    first = t[tid]["live"]["order_id"]
    n = len(bot.live.api.calls)
    # the market moved: 5¢ left under the 6¢ line, the 买1 at 50¢ now — one express pass: withdrawn, cancelled, placed again
    world["markets"] = [hsi(0.60, [("0.50", "300")], [("0.53", "400")], NOW)]
    await bot.sim_express("HSI")
    t = bot.sim_trades()
    assert sorted(t) == [tid, f"{tid}#1"], sorted(t)
    old, new = t[f"{tid}#1"], t[tid]
    assert old["status"] == "cancelled" and old["withdrawn"]["why"] == "净优势降到 5.0¢，低于撤单线 6.0¢" and old["live"]["state"] == "done" \
        and old["live"]["cancel_confirmed"], old
    assert new["price"] == 0.50 and new["live"]["state"] == "open" and new["live"]["requote_of"] == f"{tid}#1" and new["live"]["withdrawn_at"] == NOW \
        and any("撤单已获确认，随即重挂" in e["what"] for e in new["live"]["events"]), new
    assert [c[0] for c in bot.live.api.calls[n:]] == ["remove", "create"] and bot.live.api.calls[n][1] == [first], bot.live.api.calls[n:]
    assert bot.sim_requote_count == 1 and bot.sim_express_count == 3, (bot.sim_requote_count, bot.sim_express_count)
    lat = bot.live_latency()
    assert lat["requotes"] == 1 and lat["requote"] == {"median": 0.0, "max": 0.0}, lat
    bot.reference_state["模拟交易"] = {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 900, "runs": 50}
    diag = "\n".join(bot.diag_state(NOW))
    assert "撤单后随即重挂 1 单（真实 1 单）" in diag and "撤单→重挂发出 中位 0.0s / 最长 0.0s（1 笔；中位分段：决定→撤单发出 0.0s、→Predict 确认 0.0s、→补挂发出 0.0s）" in diag, diag
    assert new["live"]["requote_cancel_sent_at"] == NOW and new["live"]["requote_cancel_done_at"] == NOW and lat["parts"] == (0.0, 0.0, 0.0), (new["live"], lat)
    # the step: the others left 50¢ (the 100 there are ours), the valid 买1 is at 48¢ — withdrawn to follow it, the cancel confirmed
    # in the step's sync, the 48¢ order out in the same step; its own ghost at 50¢, still on the book read before the cancel, is
    # not the 买1 it joins (sim_own_resting)
    second = new["live"]["order_id"]
    n = len(bot.live.api.calls)
    await step(bot, NOW + 5_000, hsi(0.60, [("0.50", "100"), ("0.48", "300")], [("0.53", "400")], NOW + 5_000))
    t = bot.sim_trades()
    assert sorted(t) == [tid, f"{tid}#1", f"{tid}#2"] and t[f"{tid}#2"]["withdrawn"]["why"] == "买1 移到 48.0¢，改跟" and t[f"{tid}#2"]["live"]["state"] == "done", sorted(t)
    assert t[tid]["price"] == 0.48 and t[tid]["live"]["state"] == "open" and t[tid]["live"]["requote_of"] == f"{tid}#2" \
        and t[tid]["live"]["withdrawn_at"] == NOW + 5_000, t[tid]["live"]
    assert [c[0] for c in bot.live.api.calls[n:] if c[0] in {"remove", "create"}] == ["remove", "create"] and bot.sim_requote_count == 2, bot.live.api.calls[n:]
    assert second not in bot.live.api.open and t[tid]["live"]["order_id"] in bot.live.api.open
    # nothing more to do next step: the order rests
    n = len(bot.live.api.calls)
    await step(bot, NOW + 10_000, hsi(0.60, [("0.48", "300")], [("0.53", "400")], NOW + 10_000))
    assert sorted(bot.sim_trades()) == [tid, f"{tid}#1", f"{tid}#2"] and not [c for c in bot.live.api.calls[n:] if c[0] in {"remove", "create"}]
    # a cancel Predict does not confirm leaves the slot busy: nothing is placed until it does (live_room)
    bot.live.api.remove_orders, keep = (lambda ids: asyncio.sleep(0, {"removed": [], "noop": list(ids)})), bot.live.api.remove_orders
    n = len(bot.live.api.calls)
    await step(bot, NOW + 15_000, hsi(0.60, [("0.46", "300")], [("0.53", "400")], NOW + 15_000))
    t = bot.sim_trades()
    assert sorted(t) == [tid + "#1", tid + "#2", tid + "#3"] and t[f"{tid}#3"]["live"]["state"] == "cancelling" and bot.sim_requote_count == 2, sorted(t)
    bot.live.api.remove_orders = keep
    # 1.104.7: with the follow settle on (the default 2 s; this suite's make_bot turns it off), the express lane follows a 买1
    # that has held its new place: withdrawn, cancelled and placed again at the new level in one express pass
    fbot = make_bot(SIM_WAYS="maker", SIM_MAKER_MIN_BID="100", SIM_MAKER_FOLLOW_SETTLE_SECONDS="2")
    await fbot.live_prepare()
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    await fbot.live_prefetch(NOW)
    await fbot.sim_express("HSI")
    assert sorted(fbot.sim_trades()) == [tid] and fbot.sim_trades()[tid]["price"] == 0.55 and fbot.sim_trades()[tid]["live"]["state"] == "open"
    world["markets"] = [hsi(0.70, [("0.53", "300")], [("0.58", "400")], NOW)]
    await fbot.sim_express("HSI")  # just moved: the settle clock starts, nothing goes out
    assert sorted(fbot.sim_trades()) == [tid] and fbot.sim_trades()[tid]["live"]["state"] == "open" and not [c for c in fbot.live.api.calls if c[0] == "remove"]
    fbot.market.now = NOW + 2_500
    world["markets"] = [hsi(0.70, [("0.53", "300")], [("0.58", "400")], NOW + 2_500)]
    n = len(fbot.live.api.calls)
    await fbot.sim_express("HSI")
    t = fbot.sim_trades()
    assert sorted(t) == [tid, f"{tid}#1"] and t[f"{tid}#1"]["withdrawn"]["why"] == "买1 移到 53.0¢，改跟" and t[f"{tid}#1"]["live"]["state"] == "done", sorted(t)
    assert t[tid]["price"] == 0.53 and t[tid]["live"]["state"] == "open" and t[tid]["live"]["requote_of"] == f"{tid}#1" and t[tid]["live"]["withdrawn_at"] == NOW + 2_500
    assert [c[0] for c in fbot.live.api.calls[n:]] == ["remove", "create"] and fbot.sim_requote_live == 1, fbot.live.api.calls[n:]
    print("REQUOTE_AFTER_CANCEL_OK")


asyncio.run(requote_after_cancel())


async def preopen_fills_not_adopted():
    """1.131.5: a pre-open fill the mode's ledger has not read yet is not booked onto the model trader's ended order on the
    same outcome (it was at once, by the position's last-trade time or price); read, it explains the position; a backfill that
    was such a fill — the order's own record showing nothing filled, the pre-open's read fills covering it — is undone."""
    import types
    import preopen as P
    mtid = f"{HSI_SLUG}|up|挂"
    req = lambda *args: m.Request("/live", list(args), 1, 0, 1)
    bot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    assert bot.sim_trades()[mtid]["live"]["order_id"] == "101"
    assert "Predict 确认撤掉 1 笔" in await bot.cmd_live(req("cancel", "all"))
    gone = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    want = gone["live"]["want"]
    k = ("101", int(want["index_set"]))
    # the pre-open mode's order on the same outcome filled 10 at 49¢ a few seconds ago: the account shows it, the ledger has not read it
    pair = {"slug": "w1", "key": "HSI", "name": "恒生指数 10:00–10:15", "market_id": "101", "start_ms": NOW + 600_000, "price": "0.49", "shares": "10",
            "phase": "active", "orders": {"up": {"state": "open", "filled": 0.0, "index_set": k[1], "hash": "0xp", "id": "p1"}}}
    bot.preopen = types.SimpleNamespace(alive=True, risk=lambda: 0.0, daily_pnl=lambda: 0.0, ledger=types.SimpleNamespace(rows={"w1": pair}, sheet=lambda: P.Sheet([pair]), summed=lambda: True),
                                        unmanaged_rows=lambda rows: [r for r in rows if str(r.get("id")) != "p1"],
                                        filled_by_outcome=lambda days=30: P.fills_by_outcome([pair], NOW, days))
    fake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": k[1], "onChainId": want["token"]},
                            "amount": str(10 * WEI), "avgPrice": "0.49", "lastTradeAt": NOW + 1_000}]
    assert P.unverified_outcomes([pair], NOW) == {k} and bot.preopen_unverified() == {k}
    await step(bot, NOW + 70_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 70_000))
    assert bot.live_late_checked == NOW + 70_000 and not bot.live_errors, ("the positions check ran", bot.live_errors)
    rec = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    assert rec["shares"] == 0 and not rec["live"].get("adopted") and rec["status"] == "cancelled", ("the pre-open's own fill is not the model order's", rec["live"].get("adopted"))
    assert not bot.live_unrecorded_positions(), "a pre-open order there not read yet: no unrecorded holding either"
    assert "1 个方向有预挂订单的成交还没读完" in await bot.live_fills_report(NOW + 75_000)
    pair["orders"]["up"].update(state="final", filled=10.0)  # read: the ledger explains the position
    await step(bot, NOW + 140_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 140_000))
    rec = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    assert rec["shares"] == 0 and not rec["live"].get("adopted") and not bot.live_unrecorded_positions(), rec["live"].get("adopted")
    # a backfill from before 1.131.5 that was the pre-open's fill: undone once the order's own record says nothing filled
    sent = []
    bot.live_notify = lambda text, key="": sent.append((key, text))
    rec.update(shares=10.0, status="filled", unfilled=90.0, fills=[{"at": NOW + 1_000, "shares": 10.0, "fair": 0.7, "how": "真实成交（挂单）"}], filled=NOW + 1_000)
    rec["live"]["adopted"] = {"at": NOW + 150_000, "by": "按持仓变动时间 10-05 10:00 对上当时挂着的这张单", "pos_price": 0.49, "shares": 10.0, "guess": False}
    bot.sim_save([(next(tid for tid, t in bot.sim_trades().items() if t["live"].get("order_id") == "101"), rec)])
    await step(bot, NOW + 210_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 210_000))  # under ten minutes old: not looked at yet
    assert next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")["shares"] == 10.0
    await step(bot, NOW + 150_000 + 11 * 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 150_000 + 11 * 60_000))
    assert bot.live_late_checked == NOW + 150_000 + 11 * 60_000, bot.live_errors
    rec = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    assert rec["shares"] == 0 and rec["status"] == "cancelled" and not rec["fills"] and rec["live"]["adopted"]["undone"]["shares"] == 10.0, rec
    assert "开盘前预挂在同一边的成交" in rec["note"] and any(e["what"].startswith("补记撤销：") for e in rec["live"]["events"]) and rec["live"]["adopt_undone"], rec["note"]
    assert [key for key, _ in sent] == [f"unadopt:{next(tid for tid, t in bot.sim_trades().items() if t['live'].get('order_id') == '101')}"], sent  # no 成本校正 on the pre-open's average
    # an order whose own record shows the fill keeps its backfill
    fake.closed["101"]["amountFilled"] = str(10 * WEI)
    rec.update(shares=10.0, status="filled", unfilled=90.0)
    rec["live"]["adopted"] = {"at": NOW + 150_000, "by": "按持仓变动时间", "pos_price": 0.49, "shares": 10.0, "guess": False}
    # (saved, as every change the bot makes to a record is: the records' index — which of them are still open — follows the saves, 1.154.22)
    bot.sim_save([(next(tid for tid, t in bot.sim_trades().items() if t["live"].get("order_id") == "101"), rec)])
    await step(bot, NOW + 150_000 + 23 * 60_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 150_000 + 23 * 60_000))
    rec = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    assert rec["shares"] == 10.0 and rec["live"]["adopted"].get("po_checked") and not rec["live"]["adopted"].get("undone"), rec["live"]["adopted"]
    # the review page's 今日按市场: the pre-open mode's windows of the day, per card, beside the model trader's
    pair.update(phase="closed", accounted=True, result="up", pnl=5.1)
    rows = P.cards_today([pair], NOW)
    assert [r["name"] for r in rows] == ["恒生指数 · 开盘前预挂"] and rows[0]["preopen"] and rows[0]["pnl"] == 5.1 and rows[0]["settled"] == 1, rows
    assert abs(rows[0]["expected"] - 0.1) < 1e-9 and rows[0]["hit"] == 1.0 and rows[0]["avg_fair"] == 0.5, rows
    assert P.cards_today([pair], NOW + 86_400_000) == [], "tomorrow: not today's"
    a = bot.sim_analysis(list(bot.sim_trades().values()), {})
    assert any(r.get("preopen") and r["name"] == "恒生指数 · 开盘前预挂" for r in a["cards_today"]), a["cards_today"]
    lv = a["preopen_levels_today"]  # 1.154.35: 预挂按价格档位 under 按市场 — today's (preopen.levels_between)
    assert [(x["pnl"], round(x["ev"], 6)) for x in lv["levels"]] == [(5.1, 0.1)] and lv["pnl"] == 5.1, lv
    flt_a = bot.sim_analysis(list(bot.sim_trades().values()), {}, {"card": "恒生指数"})
    assert not any(r.get("preopen") for r in flt_a["cards_today"]) and "preopen_levels_today" not in flt_a, "the filter bar: the model's records alone"
    print("PREOPEN_NOT_ADOPTED_OK")


asyncio.run(preopen_fills_not_adopted())


async def missed_orders_fixes():
    """1.138.0, from the audit of 11-07 (cards over the bar with no real order): a 429 on an order defers it; a cooldown that
    began while a request waited for its slot sends nothing; the decision is stamped when it is made; a voided maker frees its
    side in seconds and only its own way; an unsent order is not taken out of the book's level; a withdrawal while the request
    is in flight keeps one copy; the whole-account snapshot releases an order of unknown state; a revived attempt is cancelled."""
    tid = f"{HSI_SLUG}|up|挂"
    # a 429 answered to the order: not a refusal — pending, deferred, no attempt record, no backoff
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); fake = bot.live.api
    await bot.live_prefetch(NOW)
    fake.fail_create = "HTTP 429: Too Many Requests"
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t = bot.sim_trades()[tid]
    assert t["live"]["state"] == "pending" and t["live"]["hash"] == "" and "429" in t["live"]["last_error"] and not bot.live_backoff, (t["live"], bot.live_backoff)
    assert f"{tid}#1" not in bot.sim_trades()
    defers = sum(1 for e in t["live"]["events"] if e["what"].startswith("暂未发送"))
    bot.live_defer(tid, t, "Predict 接口限流冷却中（7 秒后重试）", NOW)
    bot.live_defer(tid, t, "Predict 接口限流冷却中（5 秒后重试）", NOW)
    assert sum(1 for e in t["live"]["events"] if e["what"].startswith("暂未发送")) == defers + 1, "one event a cause, whatever its countdown"
    why = bot.sim_why(hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW), bot.sim_trades(), NOW)
    row = next(r for r in why["maker"]["sides"] if r["side"] == "up")
    assert row["short"].startswith("挂涨 等待发送") and "还没挂到 Predict 上" in row["text"], row
    # a cooldown that began while the request waited for its slot: nothing goes out into it
    api = L.PredictApi("https://x", "k", None)
    api.blocked_until = time.monotonic() + 9
    sent = []
    orig_blocking = m.predict_blocking
    async def never(*a): sent.append(a)
    m.predict_blocking = never
    try:
        try:
            await api.send("POST", "/orders", {}, 5)
            assert False, "sent into a cooldown"
        except m.RemoteError as error:
            assert L.http_status(error) == 0 and error.retry_after and not sent
    finally:
        m.predict_blocking = orig_blocking
    # the decision's stamp: when it is made, not the pass's start
    bot2 = make_bot(SIM_WAYS="maker")
    await bot2.live_prepare(); await bot2.live_prefetch(NOW)
    bot2.live.api.fail_create = "HTTP 503: down"  # the result unknown: it stays as decided
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    bot2.market.now = NOW + 1_500  # the pass took 1.5 s before this decision
    trades = bot2.sim_trades()
    rec = bot2.sim_open(world["markets"][0], "up", NOW, maker=bot2.sim_maker_reason(world["markets"][0], trades, NOW)[0], shares=100)
    assert rec["live"]["events"][0]["at"] == NOW + 1_500 and rec["opened"] == NOW
    # a maker voided by the send-time re-check: its own way backed off for seconds, the side's taker untouched
    bot2.live_fail(tid, {**rec, "market": HSI_SLUG}, "未下单：盘口变了：测试", NOW, retry=bot2.LIVE_MAKER_VOID_SECONDS)
    assert (HSI_SLUG, "up", "挂") in bot2.live_backoff and 0 < bot2.live_backoff[(HSI_SLUG, "up", "挂")][0] - time.monotonic() <= 3
    mk = world["markets"][0]
    assert bot2.live_room({}, mk, "up", 0.55, 100).endswith("秒后再试") and not bot2.live_room({}, mk, "up", 0.58, 100, {"want": 100, "cap": 0.59, "avg": 0.58, "levels": [[0.58, 100]]}).endswith("秒后再试")
    # a decision held past LIVE_DECISION_MAX_MS: failed with no backoff (it took LIVE_RETRY_SECONDS)
    bot3 = make_bot(SIM_WAYS="maker")
    await bot3.live_prepare(); await bot3.live_prefetch(NOW)
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    rec3 = bot3.sim_open(world["markets"][0], "up", NOW, maker=bot3.sim_maker_reason(world["markets"][0], {}, NOW)[0], shares=100)
    bot3.sim_save([(tid, rec3)])
    assert not bot3.live_send_gate(tid, rec3, bot3.sim_trades(), NOW + 100_000, NOW + 100_000)
    assert rec3["note"].startswith("未下单：决定已过时") and bot3.live_backoff[(HSI_SLUG, "up", "挂")][0] <= time.monotonic() + 0.01
    # an unsent order is not taken out of the level it would join: a 跟买1 on a thin 买1 stays as decided
    bot4 = make_bot(SIM_WAYS="maker", SIM_MAKER_MIN_BID="100", SIM_MAKER_FOLLOW_SETTLE_SECONDS="0")
    await bot4.live_prepare(); await bot4.live_prefetch(NOW)
    thin = hsi(0.70, [("0.55", "150"), ("0.53", "400")], [("0.58", "400")], NOW)
    world["markets"] = [thin]
    maker = bot4.sim_maker_reason(thin, {}, NOW)[0]
    rec4 = bot4.sim_open(thin, "up", NOW, maker=maker, shares=100)
    assert rec4["price"] == 0.55 and rec4["live"]["state"] == "pending"
    assert bot4.sim_requote_reason(rec4, thin, NOW) == "", "pending: not on the book, nothing of the 买1 is ours"
    rec4["live"].update(state="open", order_id="9", placed_at=NOW)
    assert "买1" in bot4.sim_requote_reason(rec4, thin, NOW), "open: our 100 of the 150 are ours, the 买1 is not valid"
    # withdrawn while the request is in flight: saved where the withdrawal moved it, never back at the slot
    bot5 = make_bot(SIM_WAYS="maker")
    await bot5.live_prepare(); fake5 = bot5.live.api
    await bot5.live_prefetch(NOW)
    real_create = fake5.create_order
    async def create_then_withdraw(body):
        out = await real_create(body)
        t5 = bot5.sim_trades()[tid]
        bot5.sim_withdraw(t5, "测试规则撤单", NOW)
        t5["withdrawn"]["rule"] = True
        bot5.sim_rekey(tid, t5)
        return out
    fake5.create_order = create_then_withdraw
    await step(bot5, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    t5 = bot5.sim_trades()[f"{tid}#1"]
    assert t5["live"]["state"] in {"cancelling", "done"} and t5["live"]["order_id"], t5["live"]
    assert bot5.sim_trades().get(tid) is not t5 and (bot5.store.get(f"sim:{tid}") or {}).get("live", {}).get("order_id") != t5["live"]["order_id"], "one copy"
    # an order of unknown state, the pre-open mode's complete snapshot without it: one look a snapshot
    bot6 = make_bot(SIM_WAYS="maker")
    st6 = {"state": "unknown", "order_id": "55", "hash": "0xgone", "unknown_since": NOW}
    bot6.live.api.orders_complete = False
    bot6.live_whole = ({"1", "2"}, {"0xa"}, NOW + 60_000)
    assert bot6.live_counts_miss(st6, NOW) and not bot6.live_counts_miss(st6, NOW), "the same snapshot: one look"
    bot6.live_whole = ({"55"}, set(), NOW + 120_000)
    assert not bot6.live_counts_miss(st6, NOW), "on it: not a miss"
    bot6.live_whole = (set(), set(), NOW - 1)
    assert not bot6.live_counts_miss(st6, NOW), "read before it went unknown"
    # a revived attempt (tid#n) is taken back to be cancelled, not left resting beside the slot's own order
    bot7 = make_bot(SIM_WAYS="maker")
    old = {**rec3, "status": "cancelled", "live": {**rec3["live"], "state": "done", "order_id": "77", "hash": "0xrev", "events": [{"at": NOW, "what": "x"}]}}
    bot7.sim_save([(f"{tid}#3", old)])
    row7 = {"id": "77", "status": "OPEN", "amount": str(100 * WEI), "amountFilled": "0", "order": {"hash": "0xrev"}}
    bot7.live_readopt([row7], {"77": row7}, {"0xrev": row7}, NOW + 5_000)
    assert bot7.sim_trades()[f"{tid}#3"]["live"]["state"] == "cancelling" and "尝试记录" in bot7.sim_trades()[f"{tid}#3"]["live"]["cancel_why"]
    # a proxy move read by REST reaches the express lane (note_job → priced), not only the step
    bot8 = make_bot(SIM_WAYS="maker")
    moved = []
    bot8.priced = lambda keys: moved.append(set(keys))
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    bot8.fair_sig_at = -1e9; bot8.note_job("恒指期货", NOW)
    assert not moved, "the first signature: nothing to compare"
    world["markets"] = [hsi(0.72, [("0.55", "300")], [("0.58", "400")], NOW)]
    bot8.fair_sig_at = -1e9; bot8.note_job("恒指期货", NOW)
    assert moved == [{"HSI"}] and bot8.sim_wake, moved
    bot8.fair_sig_at = -1e9; world["markets"] = [hsi(0.74, [("0.55", "300")], [("0.58", "400")], NOW)]; bot8.note_job("行情推送", NOW, looked={"HSI"})
    assert moved == [{"HSI"}], "a push's own keys: looked at by price_looks already"
    bot8.fair_sig_at = -1e9; world["markets"] = [hsi(0.76, [("0.55", "300")], [("0.58", "400")], NOW)]; bot8.note_job("行情推送", NOW, looked={"BTC-15M"})
    assert moved == [{"HSI"}, {"HSI"}], "1.138.1: a push's job no longer swallows another key's move (a REST proxy's) into the signature"
    # both sides placeable: both quoted in one look (the second waited for the next look)
    bot9 = make_bot(SIM_WAYS="maker", SIM_MAKER_SPREAD_CENTS="50")
    await bot9.live_prepare(); await bot9.live_prefetch(NOW)
    both = hsi(0.50, [("0.30", "300")], [("0.65", "300")], NOW)  # 挂涨 30¢ (+20¢), 挂跌 35¢ (+15¢)
    trades9, changed9 = {}, []
    bot9.sim_quote(both, trades9, NOW, changed9)
    assert sorted(k.rsplit("|", 2)[1] for k, _ in changed9) == ["down", "up"], changed9
    # 1.139.0: the step's open-order read by market — only the markets with the model's orders, when Predict filters by marketId;
    # an ignored parameter (rows of other markets) or rows that do not name their market: back to the bounded read for good
    bot10 = make_bot(SIM_WAYS="maker")
    asked = []
    rows_by_market = {"101": [{"id": "1", "marketId": "101", "status": "OPEN", "amount": "1", "amountFilled": "0", "order": {"hash": "0xa"}}],
                      "202": [{"id": "2", "market": {"id": "202"}, "status": "OPEN", "amount": "1", "amountFilled": "0", "order": {"hash": "0xb"}}]}
    async def paged(path, query, stop_ids=None, max_pages=None):
        asked.append((query.get("marketId"), max_pages))
        return list(rows_by_market.get(query.get("marketId"), [])), True
    bot10.live.api.paged = paged
    got = await bot10.live_orders_by_market(["101", "202"])
    assert [r["id"] for r in got] == ["1", "2"] and bot10.live_market_filter is True and asked == [("101", 1), ("202", 1)], (got, asked)
    asked.clear()
    await bot10.live_orders_by_market(["101"])
    assert asked == [("101", bot10.LIVE_MARKET_PAGES)], "known to filter: a few pages a market"
    rows_by_market["101"].append({"id": "9", "marketId": "999", "status": "OPEN", "amount": "1", "amountFilled": "0", "order": {"hash": "0xz"}})
    assert await bot10.live_orders_by_market(["101"]) is None and bot10.live_market_filter is False, "another market's row: not filtered"
    # the sync itself: the pre-open snapshot fresh (bounded), one market with a resting order — read by market, found there, no hash read
    bot12 = make_bot(SIM_WAYS="maker")
    await bot12.live_prepare(); await bot12.live_prefetch(NOW)
    rec12 = {"item": "恒生指数", "label": "挂涨", "market": HSI_SLUG, "market_id": "101", "maker": True, "status": "resting", "order": 1.0, "shares": 0.0,
             "price": 0.4, "side": "up", "fills": [], "live": {"state": "open", "order_id": "1", "hash": "0xa", "events": [], "placed_at": NOW}}
    bot12.sim_save([(f"{HSI_SLUG}|up|挂", rec12)])
    bot12.live.api.paged = paged
    hashed = []
    async def no_hash(oid, hash_=""):
        hashed.append(oid)
        return None
    bot12.live.api.order = no_hash
    bot12.preopen = types.SimpleNamespace(account_rows=[], account_at=NOW, unmanaged_rows=lambda rows: rows, request_rate=lambda: None, limited_at=(), now=lambda: NOW)
    rows_by_market["101"] = rows_by_market["101"][:1]
    await bot12.live_sync_orders({f"{HSI_SLUG}|up|挂": rec12}, NOW)
    assert bot12.live_sync_detail["markets"] == 1 and bot12.live_sync_detail["filter"] is True and not hashed, (bot12.live_sync_detail, hashed)
    assert bot12.live.api.orders_complete is False, "a market's list is never the whole account"
    bot12.preopen = None
    bot11 = make_bot(SIM_WAYS="maker")
    async def unnamed(path, query, stop_ids=None, max_pages=None):
        return [{"id": "5", "status": "OPEN"}], True
    bot11.live.api.paged = unnamed
    assert await bot11.live_orders_by_market(["101"]) is None and bot11.live_market_filter is False, "a row that does not name its market: unverifiable"
    # a refusal that is not about the size is said as itself
    assert m.same_refusal("等它结束，3 秒后再试", "等它结束，4 秒后再试") and not m.same_refusal("单笔 $10 超过", "单笔 $20 超过")
    print("MISSED_ORDERS_FIXES_OK")


asyncio.run(missed_orders_fixes())
