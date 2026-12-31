"""1.155.34 — the ninth outside audit (12-17, on 1.155.33, security hardening): what was found true and fixed.

  * S-01: the etnet page's expressions linear — a run of digits in a futures block took cubic time (1,000: 3 s on the event loop,
    4,000: past the 180-s hang watch), many "<" without ">" or unclosed <script> quadratic;
  * S-02: an event stream's viewer sending bytes no longer spins the loop (one read of what came, then the rest of the second);
  * S-03: the sign-in message refused before it is signed when it is not a sign-in of Predict's: over 4 KB, a SIWE sign-in of
    another site, or (a plain wallet) exactly 32 bytes without the word — a hash someone chose;
  * S-04: no order signed with a fee rate over 10%, at a price of $1 or more, or for a market whose two outcomes are one token;
  * S-05: no transaction signed with a gas estimate over TX_GAS_MAX or a fee over TX_FEE_MAX_WEI; approvals capped like redeems;
  * S-06: the pre-open ledger never writes an order's signature (a record that held one is rewritten at the start without it);
  * S-07: a secret masked whole (a key with a comma), the page token the bot made itself, Basic / cookie headers; a relay's path
    out of /diag; the secrets registered before the settings are read;
  * S-08: a request target that is no path ("//host/…", "http://host/…") refused;
  * S-09: every value put in a Predict path escaped as one segment; /market takes a slug's shape alone;
  * S-10: Telegram's 409 (another program polling with the token) told, at most hourly;
  * S-12: the Telegram commands that change the trading kept in the change log beside the control page's, a refused change too;
    /live log reads them;
  * S-13: no peer, no proxy; a forwarded address's own characters alone;
  * S-14: the pages' scripts allowed by their hashes (no 'unsafe-inline'), HSTS; the tally kept by card and days, not spelling;
  * S-15: forwarded Telegram messages are no commands;
  * S-16: http(s) alone read (no file:, ftp:, data:), BINANCE_BASE_URL's password refused, plain ws:// relays named.

Offline. Run: python tests/test_audit12.py
"""
import asyncio
import base64
import hashlib
import inspect
import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import time
import types
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402
import test_preopen as TP  # noqa: E402
import test_share as TS  # noqa: E402  (its archivable records)

TOKEN, KEY, ADMIN = "k" * 24, "right-key-123456", 4242
WEI = 10 ** 18


class Clock:
    config = None

    def now_ms(self) -> int:
        return 1_795_000_000_000


def paper(**env) -> m.Bot:
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                    "WEB_CONTROL_KEY": KEY, "ADMIN_USER_ID": str(ADMIN), **env}), m.Store(":memory:"), Clock(), None)


def jwt(n: int) -> str:
    return "x." + base64.urlsafe_b64encode(json.dumps({"exp": 4102444800, "n": n}).encode()).decode().rstrip("=") + ".y"


def refused(call, *words: str) -> str:
    try:
        call()
    except (ValueError, m.RemoteError) as error:
        assert all(w in str(error) for w in words), (words, error)
        return str(error)
    raise AssertionError(f"not refused: {words}")


# --- S-03: the sign-in message ------------------------------------------------------------------------------------------------
async def sign_in() -> None:
    real = ("Please sign this message to log in. By signing, you accept the Predict Terms of Service, which you can find here: "
            "https://docs.predict.fun/terms-of-service Timestamp: 1797000000000")
    assert L.login_refusal(real, False) == "" and L.login_refusal(real, True) == ""
    assert "超过 4096" in L.login_refusal("p" * 4097, False) and L.login_refusal("predict " * 512, False) == ""
    other = "evil.example wants you to sign in with your Ethereum account:\n0xabc\n\nURI: https://evil.example\nNonce: 1"
    assert "evil.example" in L.login_refusal(other, False) and "evil.example" in L.login_refusal(other, True)
    for host in ("predict.fun", "app.predict.fun", "https://predict.fun", "predict.fun:443"):
        assert L.login_refusal(f"{host} wants you to sign in with your Ethereum account:\n0xabc", False) == "", host
    assert "predict.fun.evil.example" in L.login_refusal("predict.fun.evil.example wants you to sign in with your Ethereum account:", True)
    assert "evilpredict.fun" in L.login_refusal("evilpredict.fun wants you to sign in with your Ethereum account:", True)
    hashy = "\x19" + "h" * 31  # 32 bytes: personal_sign of it is eth_sign of a hash someone chose
    assert len(hashy.encode()) == 32 and "32 字节" in L.login_refusal(hashy, False)
    assert L.login_refusal(hashy, True) == "", "a Predict account signs through its Kernel wrapper: no raw hash"
    assert L.login_refusal("predict" + "p" * 25, False) == ""

    class Wallet:
        maker, predict_account = "0x" + "1" * 40, ""

        def __init__(self):
            self.signed: list[str] = []

        def sign_text(self, message: str) -> str:
            self.signed.append(message)
            return "0xsig"

    for message, signs in ((hashy, False), (other, False), ("x" * 5000, False), (real, True), ("Sign in\nNonce: 1", True)):
        wallet = Wallet()
        api = L.PredictApi(m.PREDICT_REST, "key-1", wallet)
        posted: list[str] = []

        async def send(method, path, payload, timeout, message=message, posted=posted):
            if path == "/auth/message":
                return json.dumps({"success": True, "data": {"message": message}}).encode()
            posted.append(path)
            return json.dumps({"success": True, "data": {"token": jwt(1)}}).encode()
        api.send = send
        try:
            await api.ensure_auth()
            assert signs, message[:40]
        except m.RemoteError as error:
            assert not signs and "不签" in str(error) and api.auth_error, (message[:40], error)
        assert (wallet.signed == [message]) == signs and (posted == ["/auth"]) == signs, (message[:40], wallet.signed, posted)
    print("SIGN_IN_OK")


# --- S-04: what an order is signed with ---------------------------------------------------------------------------------------
def order_guards() -> None:
    wallet = L.Wallet("a" * 64, 56)
    order = L.build_order(wallet, "123", 10 ** 18, 2 * 10 ** 18, 200, L.FAR_FUTURE)
    assert order["feeRateBps"] == "200", order
    assert L.build_order(wallet, "123", 1, 1, L.MAX_ORDER_FEE_BPS, L.FAR_FUTURE)["feeRateBps"] == "1000"
    for fee in (1001, 10_000, -1):
        refused(lambda fee=fee: L.build_order(wallet, "123", 1, 1, fee, L.FAR_FUTURE), "手续费率", "不下单")
    assert L.limit_amounts(True, 99 * WEI // 100, 10 * WEI)
    for price in (WEI, 2 * WEI):
        refused(lambda price=price: L.limit_amounts(True, price, 10 * WEI), "$1")
    same = [{"name": "Up", "indexSet": 1, "token": "7"}, {"name": "Down", "indexSet": 2, "token": "7"}]
    assert L.outcome_for_side("updown", "up", same) == (None, "两个结果指向同一个代币")
    two = [{"name": "Up", "indexSet": 1, "token": "7"}, {"name": "Down", "indexSet": 2, "token": "8"}]
    assert L.outcome_for_side("updown", "down", two)[0]["token"] == "8"
    print("ORDER_GUARDS_OK")


# --- S-05: what a transaction is signed with ----------------------------------------------------------------------------------
class Node:
    """A JSON-RPC node in miniature: answers by method (a value or a callable of the params); logs the methods asked."""
    def __init__(self, **answers):
        self.answers, self.log, self.plain = answers, [], None

    def __call__(self, url, payload=None, timeout=15, headers=None):
        method, params = payload["method"], payload["params"]
        self.log.append(method)
        answer = self.answers[method]
        answer = answer(params) if callable(answer) else answer
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": answer}).encode()

    def __enter__(self):
        self.plain, m._http_get = m._http_get, self
        return self

    def __exit__(self, *exc):
        m._http_get = self.plain


def node(**over) -> Node:
    answers = dict(eth_getTransactionCount="0x1", eth_gasPrice=hex(10 ** 9), eth_estimateGas=hex(200_000), eth_call="0x" + "0" * 64,
                   eth_sendRawTransaction=lambda params: "0x" + L._eth()[5].keccak(bytes.fromhex(params[0][2:])).hex(),
                   eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x1", "logs": []})
    answers.update(over)
    return Node(**answers)


async def gas_caps() -> None:
    chain = L.Chain("https://rpc.invalid", L.Wallet("a" * 64, 56))
    chain.RECEIPT_POLL_SECONDS = 0.01
    usdt = L.ADDRESSES[56]["USDT"]
    with node() as n:
        assert (await chain.send(usdt, b"\xaa\xbb")).startswith("0x") and "eth_sendRawTransaction" in n.log
    for over, words in (({"eth_estimateGas": hex(3_000_000)}, "3,750,000"),  # (the estimate × 1.25 over TX_GAS_MAX)
                        ({"eth_gasPrice": hex(100 * 10 ** 9)}, "100 gwei"),   # (250,000 gas × 100 gwei = 0.025 BNB over TX_FEE_MAX_WEI)
                        ({"eth_estimateGas": "0x0"}, "gas 0")):
        with node(**over) as n:
            try:
                await chain.send(usdt, b"\xaa\xbb")
                raise AssertionError(f"signed: {over}")
            except L.TxNotSent as error:
                assert words in str(error) and "交易没发出" in str(error), error
            assert "eth_sendRawTransaction" not in n.log, (over, n.log)
    assert L.TX_GAS_MAX * 10 ** 9 <= L.TX_FEE_MAX_WEI, "a full gas limit at 10 gwei (the redeems' default cap) still passes"
    # approvals: no longer at whatever price the node names — the redeems' cap, else APPROVE_MAX_GWEI
    with node(eth_gasPrice=hex(25 * 10 ** 9)) as n:
        out = await chain.set_approvals(False)
    assert len(out) == 1 and "授权交易的默认上限 20 gwei" in out[0][1] and out[0][1].startswith("失败"), out
    assert "eth_sendRawTransaction" not in n.log
    chain.redeem_max_gas = 30 * 10 ** 9
    with node(eth_gasPrice=hex(25 * 10 ** 9), eth_estimateGas=hex(60_000)) as n:
        out = await chain.set_approvals(False)
    assert out and all(o.startswith("已完成") for _, o in out) and n.log.count("eth_sendRawTransaction") == len(out), out
    chain.redeem_max_gas = 10 * 10 ** 9
    with node(eth_gasPrice=hex(25 * 10 ** 9)) as n:
        out = await chain.set_approvals(True)
    assert "LIVE_REDEEM_MAX_GWEI 10 gwei" in out[0][1], out
    chain.redeem_max_gas = 0
    granted = lambda params: "0x" + "0" * 63 + ("1" if params[0]["data"].startswith("0xe985e9c5") else "0")  # isApprovedForAll: yes; allowance: 0
    with node(eth_gasPrice=hex(25 * 10 ** 9), eth_call=granted) as n:
        out = await chain.set_approvals(False)
    assert [o for _, o in out][:3] == ["已授权"] * 3 and "授权交易的默认上限 20 gwei" in out[3][1] and "USDT" in out[3][0], out
    assert "eth_sendRawTransaction" not in n.log
    assert "trader.chain.redeem_max_gas = " in inspect.getsource(L.live_approve), "the command line's approvals under LIVE_REDEEM_MAX_GWEI too"
    print("GAS_CAPS_OK")


# --- S-06: no signature on disk -----------------------------------------------------------------------------------------------
async def ledger_unsigned() -> None:
    ctl, api, clock = TP.controller()
    seen: list[dict] = []

    async def at_send():  # (what the file holds as each order's request leaves)
        seen.append({slug: json.loads(body) for slug, body in ctl.ledger.conn.execute("SELECT slug, body FROM pairs")})
    api.before = at_send
    c = P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings)
    assert await ctl.place_pair(c) == ""
    assert len(api.sent) == 2 and all(body["data"]["order"]["signature"] for body in api.sent), "the requests signed"
    assert seen and all(o["hash"] and "signature" not in o["body"]["data"]["order"] for f in seen for o in f[c["slug"]]["orders"].values()), seen
    pair = ctl.ledger.rows[c["slug"]]
    for side in pair["orders"].values():  # a record that still holds them in memory (before its answers): written without them
        side["body"]["data"]["order"]["signature"] = "0x" + "ee" * 65
    ctl.ledger.save(pair)
    ctl.ledger.save_many([pair])
    disk = json.loads(ctl.ledger.conn.execute("SELECT body FROM pairs WHERE slug=?", (c["slug"],)).fetchone()[0])
    assert all("signature" not in o["body"]["data"]["order"] for o in disk["orders"].values()), disk
    assert all(o["body"]["data"]["order"]["signature"] == "0x" + "ee" * 65 for o in pair["orders"].values()), "memory keeps the request's"
    assert P.unsigned({"x": 1}) == {"x": 1} and P.stored({"slug": "s", "orders": None}) == json.dumps({"slug": "s", "orders": None})
    await TP.PreopenTests.finish(None, ctl)
    # an earlier version's file — a record written signed: read without it, and written again so
    with tempfile.TemporaryDirectory() as folder:
        path = f"{folder}/preopen.db"
        P.Ledger(path).close()
        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO pairs VALUES (?,?)", (pair["slug"], json.dumps(pair)))
        conn.execute("INSERT INTO pairs VALUES (?,?)", ("other", json.dumps({**pair, "slug": "other", "orders": {}})))
        conn.commit()
        conn.close()
        ledger = P.Ledger(path)
        try:
            row = ledger.rows[pair["slug"]]
            assert all("signature" not in o["body"]["data"]["order"] for o in row["orders"].values()), row
            text = ledger.conn.execute("SELECT body FROM pairs WHERE slug=?", (pair["slug"],)).fetchone()[0]
            assert '"signature":' not in text and "ee" * 65 not in text and '"signatureType":' in text, text[:300]
            assert ledger.rows["other"]["orders"] == {}
        finally:
            ledger.close()
    with tempfile.TemporaryDirectory() as folder:
        led, saved, _ = TS.build(pathlib.Path(folder) / "a.sqlite3", windows=2)
        signed = lambda row: {**row, "orders": {side: {**o, "body": {"data": {"order": {"salt": "1", "signature": "0x" + "dd" * 65}}}}
                                                 for side, o in row["orders"].items()}}
        moved = [json.loads(b) for (b,) in led.conn.execute("SELECT body FROM archive LIMIT 2")]
        assert len(moved) == 2
        with led.conn:
            led.conn.execute("DELETE FROM archive WHERE slug=?", (moved[0]["slug"],))
        for row in moved:  # one pass each: one going in anew (the INSERT), one the archive holds (the UPDATE)
            led.save(signed(row))
            assert led.archive_old(TS.NOW) == 1
            body = led.conn.execute("SELECT body FROM archive WHERE slug=?", (row["slug"],)).fetchone()[0]
            assert "dd" * 65 not in body and '"signature":' not in body, body[:200]
        young = [r for r in saved if r["phase"] == "active"][:3]
        for row in young:
            led.save(signed(row))
        led.rename(young[0]["slug"], young[0]["slug"] + "@x")
        led.rename_many([(young[1]["slug"], young[1]["slug"] + "@y"), (young[2]["slug"], young[2]["slug"] + "@z")])
        for slug in (young[0]["slug"] + "@x", young[1]["slug"] + "@y", young[2]["slug"] + "@z"):
            body = led.conn.execute("SELECT body FROM pairs WHERE slug=?", (slug,)).fetchone()[0]
            assert "dd" * 65 not in body and '"signature":' not in body, (slug, body[:200])
            assert led.rows[slug]["orders"]["up"]["body"]["data"]["order"]["signature"], "memory keeps them"
        led.close()
    print("LEDGER_UNSIGNED_OK")


# --- S-01: the etnet page's expressions --------------------------------------------------------------------------------------
def linear_expressions() -> None:
    def quick(call, limit: float = 1.5) -> None:
        t0 = time.perf_counter()
        try:
            call()
        except ValueError:
            pass
        took = time.perf_counter() - t0
        assert took < limit, took

    quick(lambda: m.parse_etnet_futures(("恒生指數期貨(10/2026) 日市 " + "1" * 3000).encode(), Clock().now_ms()))  # (was ~73 s)
    quick(lambda: m.parse_etnet_futures(("恒生指數期貨(10/2026) 日市 " + "1," * 1500).encode(), Clock().now_ms()))
    for raw in (b"<" * 200_000, b"<script " * 25_000, b"<style " * 25_000):  # (was 4–16 s each)
        quick(lambda raw=raw: m.page_text(raw))
        quick(lambda raw=raw: m.raw_snippet(raw))
    assert m.page_text(b"a<b>c</b>d<script>x()</script>e<style>y{}</style>f<script>never closed").strip() == "a c d e f"
    assert m.page_text(b"1 < 2 and <i>3</i>").strip() == "1 < 2 and 3", "a lone < is text, not the start of a tag to the next >"
    print("LINEAR_EXPRESSIONS_OK")


# --- the web server: S-02, S-08, S-13, S-14 -----------------------------------------------------------------------------------
class Peer:
    def __init__(self, ip: str):
        self.ip = ip

    def get_extra_info(self, name: str):
        return (self.ip, 40000) if name == "peername" else None


async def web() -> None:
    bot = paper()
    bot.live_payload = lambda: {"cards": [1, 2, 3], "server_ms": 0}  # quiet: nothing changes
    server = m.WebServer(bot, 0, TOKEN)
    port = await server.start()
    builds = [0]
    plain_body = server.live_body

    def counted():
        builds[0] += 1
        return plain_body()
    server.live_body = counted

    async def get(target: str) -> tuple[bytes, bytes]:
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"GET {target} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        await w.drain()
        raw = await asyncio.wait_for(r.read(), 10)
        w.close()
        head, _, body = raw.partition(b"\r\n\r\n")
        return head, body

    try:
        # S-08: a target that is no path
        for target in (f"//evil.example/p/{TOKEN}/control", f"http://evil.example/p/{TOKEN}/control", "evil", f"https://x/p/{TOKEN}"):
            head, _ = await get(target)
            assert head.startswith(b"HTTP/1.1 400"), (target, head[:60])
        head, page = await get(f"/p/{TOKEN}/control")
        assert head.startswith(b"HTTP/1.1 200"), head[:60]
        # S-14: the page's own scripts allowed by their hashes, nothing inline else; HTTPS kept
        headers = head.decode("latin-1")
        csp = re.search(r"(?im)^Content-Security-Policy: (.*)$", headers).group(1)
        script_src = re.search(r"script-src ([^;]*)", csp).group(1)
        assert "unsafe-inline" not in script_src and "'sha256-" in script_src, script_src
        if b"\x1f\x8b" == page[:2]:
            import gzip
            page = gzip.decompress(page)
        scripts = re.findall(r"(?s)<script>(.*?)</script>", page.decode("utf-8"))
        assert len(scripts) == 3, len(scripts)  # (the theme; 1.155.58: a remembered device's key card; the page's own)
        for s in scripts:
            assert "'sha256-" + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode() + "'" in script_src
        assert re.search(r"(?im)^Strict-Transport-Security: max-age=31536000\r?$", headers), headers
        for name in ("WEB_PAGE", "JOURNAL_PAGE", "CONTROL_PAGE"):
            assert not re.search(r"""<[^>]*\son[a-z]+\s*=""", getattr(m, name)), f"{name}: an inline handler (its hash would not allow it)"
        # S-02: a viewer sending bytes — the stream reads them and waits out the second, as a quiet one
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"GET /p/{TOKEN}/events HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        await w.drain()
        assert (await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)).startswith(b"HTTP/1.1 200")
        builds[0] = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0:  # (50 KB in all: what one read takes — no back-pressure on the sender)
            w.write(b"x" * 512)
            await w.drain()
            await asyncio.sleep(0.02)
        assert builds[0] <= 6, builds[0]  # (was a pass for every byte: tens of thousands)
        assert server.streams == 1, "bytes from a viewer do not end its stream"
        w.close()
        t0 = time.monotonic()
        while server.streams and time.monotonic() - t0 < 3:
            await asyncio.sleep(0.01)
        assert server.streams == 0
    finally:
        await server.stop()
    # S-13: no peer known — no proxy; a forwarded address's own characters
    head = "X-Forwarded-For: 198.51.100.7\r\n"
    assert m.WebServer.client_of(head, None) == "-" and m.WebServer.client_of(head, Peer("127.0.0.1")) == "198.51.100.7"
    odd = m.WebServer.client_of("X-Forwarded-For: <b>evil</b> words, 203.0.113.9<script>\r\n", Peer("127.0.0.1"))
    assert odd == "203.0.113.9script" and not re.search(r"[<>\s/]", odd), odd
    for kept in ("2001:db8::1", "[2001:db8::1]:443", "203.0.113.9:5555", "fe80::1%eth0"):
        assert m.WebServer.client_of(f"X-Forwarded-For: {kept}\r\n", Peer("127.0.0.1")) == kept, kept
    # S-14: the tally kept by the card and the days it is for
    bot = paper()
    name = bot.tally_cache_name
    assert name("BTC-5M") == name("") == name("no-such-card") == name("BTC-5M", "", "", "nonsense") != name("BTC-5M", "", "", "7d")
    assert name("BTC-5M", "", "", "today") == name("BTC-5M") and "&card=BTC-5M&from=" in name("BTC-5M")
    server = m.WebServer(bot, 0, TOKEN)
    asked: list[tuple] = []
    bot.tally_payload = lambda *a: asked.append(a) or {"ready": True, "rows": []}
    for query in ("tally=BTC-5M&range=7d", "tally=BTC-5M&range=7d&from=2026-12-01", "tally=no-such-card&range=7d", "tally=%20BTC-5M%20&range=7d&x=1"):
        assert server.journal_json(query)[0] == 200
    assert len(asked) == 1, asked  # (the same card and days, spelt four ways: one build)
    today = m.dt.datetime.fromtimestamp(Clock().now_ms() / 1000, m.BEIJING).date().isoformat()
    for query in ("tally=BTC-5M&range=today", f"tally=BTC-5M&from={today}", f"tally=BTC-5M&from={today}&to={today}"):
        server.journal_json(query)
    assert len(asked) == 2, asked
    print("WEB_OK")


# --- S-07: secrets ------------------------------------------------------------------------------------------------------------
def secrets_masked() -> None:
    try:
        m.register_secrets({"PREDICT_API_KEY": "my,semi;key1234"})
        assert m.redact_secrets("key my,semi;key1234 end") == "key [SECRET] end", m.redact_secrets("key my,semi;key1234 end")
        m.add_secret("short")  # (under SECRET_MIN_LENGTH: never)
        m.add_secret("made-by-the-bot-token-1")
        assert m.redact_secrets("t made-by-the-bot-token-1 / my,semi;key1234 / short") == "t [SECRET] / [SECRET] / short"
        m.register_secrets({})  # the settings again: what the bot made stays masked
        assert m.redact_secrets("made-by-the-bot-token-1") == "[SECRET]" and m.redact_secrets("my,semi;key1234") == "my,semi;key1234"
        bot = paper(WEB_PORT="8080")
        assert len(bot.web_token) >= 12 and bot.web_token not in m.redact_secrets(f"token {bot.web_token}")
    finally:
        m._SECRET_ADDED.clear()
        m.register_secrets({})
    for line, kept in (("Authorization: Basic dXNlcjpwYXNzd29yZA==", "Basic [REDACTED]"), ("Cookie: session=abc123; x=1", "Cookie: [REDACTED]"),
                       ("set-cookie: id=zzz", "set-cookie: [REDACTED]"), ("{'Proxy-Authorization': 'Basic Zm9vOmJhcg=='}", "[REDACTED]")):
        out = m.redact_secrets(line)
        assert kept in out and not re.search(r"dXNlcjpw|abc123|zzz|Zm9vOmJhcg", out), (line, out)
    assert m.redact_secrets("a basic error") == "a basic error"
    assert m.stream_server_name("wss://relay.example:9443/SECRETPATH/") == "relay.example:9443"
    assert m.stream_server_name("wss://Relay.Example/SECRETPATH") == "relay.example" and m.stream_server_name("ws://10.0.0.5:8080/x") == "10.0.0.5:8080"
    assert m.stream_server_name("wss://fstream.binance.com/market") == "fstream.binance.com/market"
    source = inspect.getsource(m.main)
    assert source.index("register_secrets(os.environ)") < source.index("config = Config.from_env()")
    print("SECRETS_OK")


# --- Telegram: S-10, S-12, S-15 -----------------------------------------------------------------------------------------------
def message(text: str, uid: int = ADMIN, **extra) -> dict:
    return {"text": text, "chat": {"id": uid}, "from": {"id": uid}, "date": int(time.time()), **extra}


async def telegram() -> None:
    bot = paper()
    answers: list = []
    ran: list[list[str]] = []

    async def answer(req, reply, markup=None, html_mode=False):
        answers.append(reply)

    async def live(req):
        ran.append(req.args)
        if req.args[-1:] == ["abc"]:
            return "用法：/live mode off｜pause｜on"
        return "❌ 未就绪" if req.args[:1] == ["fail"] or req.args[:2] == ["mode", "on"] else f"好的：{' '.join(req.args)}"
    bot.answer = answer
    bot.handlers["/live"] = bot.handlers["/preopen"] = live
    # S-15: a forwarded message is no command (the admin's own, or another's)
    for extra in ({"forward_origin": {"type": "user"}}, {"forward_date": 1}, {"forward_from": {"id": 1}}, {"forward_from_chat": {"id": -1}},
                  {"forward_sender_name": "x"}, {"via_bot": {"id": 2}}, {"is_automatic_forward": True}):
        assert m.forwarded(message("/live pause", **extra))
        await bot.process_message(message("/live pause", **extra))
    assert not ran and not answers and not m.forwarded(message("/live pause"))
    # S-12: the commands that change the trading kept, the others not
    for text in ("/live pause 测试", "/live redeem check", "/live redeem", "/live mode", "/live mode on", "/preopen weekend",
                 "/preopen weekend on", "/live orders", "/preopen", "/live fail", "/live mode abc"):  # (the last: answered with how it is written)
        await bot.process_message(message(text))
    log = bot.store.get("control:log")
    assert [e["action"] for e in log] == ["/live pause 测试", "/live redeem", "/live mode on", "/preopen weekend on"], log
    assert all(e["client"] == "Telegram" for e in log) and log[0]["message"] == "好的：pause 测试" and "ok" not in log[0], log
    assert log[2]["ok"] is False and log[2]["message"] == "❌ 未就绪", log[2]
    text = bot.control_log_text()
    assert text.startswith("最近 4 条改动（共记下 4 条") and text.index("/preopen weekend on") < text.index("/live pause 测试"), text
    assert "｜Telegram｜/live mode on｜❌ 没执行：❌ 未就绪" in text, text
    assert paper().control_log_text().startswith("还没有记下的改动")
    assert "log" in [c for c in m.COMMANDS if c.name == "live"][0].example
    assert 'if action == "log":' in inspect.getsource(L.LiveBot.cmd_live)
    # S-10: two 409s in a row told (privately), then not again within the hour; any other answer starts the count again
    told: list[str] = []
    bot.key_notice = told.append
    conflict = m.RemoteError('HTTP 409: {"ok":false,"error_code":409,"description":"Conflict: terminated by other getUpdates request"}')
    bot.poll_conflict(conflict)
    assert not told
    bot.poll_conflict(conflict)
    assert len(told) == 1 and "HTTP 409，连续 2 次" in told[0] and "第二份机器人" in told[0], told
    bot.poll_conflict(conflict)
    bot.poll_conflict(m.RemoteError("网络错误 (TimeoutError)"))
    bot.poll_conflict(conflict)
    bot.poll_conflict(conflict)
    assert len(told) == 1 and bot.poll_conflicts == 2
    bot.conflict_said -= bot.CONFLICT_SAID_S
    bot.poll_conflict(conflict)
    assert len(told) == 2 and "连续 3 次" in told[1], told
    # through the polling loop: a good poll between two 409s starts the count again (a conflict an hour apart is no second copy)
    bot = paper()
    told = []
    bot.key_notice, bot.telegram_ok = told.append, True
    answers = [conflict, [], conflict, [], conflict, conflict]

    async def call(method, payload=None, timeout=15):
        answer = answers.pop(0)
        if not answers:
            bot.stopping.set()
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def no_wait(seconds):
        await asyncio.sleep(0)
    bot.telegram, bot.wait = types.SimpleNamespace(call=call), no_wait
    await asyncio.wait_for(bot.commands_loop(), 5)
    assert len(told) == 1 and "连续 2 次" in told[0] and not answers and bot.poll_conflicts == 2, (told, bot.poll_conflicts)  # (the last two alone in a row)
    print("TELEGRAM_OK")


# --- S-09, S-16: what is read, and from where ---------------------------------------------------------------------------------
async def outbound() -> None:
    assert m.path_seg(123) == "123" and m.path_seg("0xAbC") == "0xAbC" and m.path_seg("btc-updown-15m-1") == "btc-updown-15m-1"
    assert m.path_seg("a/b?c#d e") == "a%2Fb%3Fc%23d%20e"
    for bad in ("", ".", ".."):
        refused(lambda bad=bad: m.path_seg(bad), "Predict 地址里的一段无效")
    for url in ("file:///etc/hostname", "ftp://example.invalid/x", "data:text/plain,hi", "gopher://x/"):
        refused(lambda url=url: m._http_get(url), "不支持的地址")
    kinds = (urllib.request.FileHandler, urllib.request.FTPHandler, urllib.request.DataHandler)
    assert not any(isinstance(h, kinds) for h in m._OPENER.handlers), m._OPENER.handlers
    assert any(isinstance(h, m._SafeRedirect) for h in m._OPENER.handlers)
    try:
        m._OPENER.open("file:///etc/hostname")
        raise AssertionError("a file read")
    except urllib.error.URLError as error:
        assert "unknown url type" in str(error), error
    for url in ("https://:pw@fapi.binance.com", "https://user:pw@fapi.binance.com", "https:///path", "https://:443", "http://fapi.binance.com"):
        refused(lambda url=url: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "BINANCE_BASE_URL": url}), "BINANCE_BASE_URL")
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "BINANCE_BASE_URL": "https://fapi.binance.com"})
    assert m.plain_ws_hosts(["ws://relay.example:9443/x", "wss://fstream.binance.com/market", "ws://127.0.0.1:8080", "ws://10.0.0.5/x",
                             "ws://svc.railway.internal/x", "ws://localhost/x", "ws://relay.example/y"]) == ["relay.example"]
    bot = paper()
    word, key = bot.market_slug_of("BTC-Updown-15m-1797600000", Clock().now_ms())
    assert word == "btc-updown-15m-1797600000", (word, key)
    word, why = bot.market_slug_of("a/../b-c", Clock().now_ms())
    assert word == "" and "没有名字含" in why, (word, why)
    # every Predict path built from a value: escaped as one segment (no ".." or "/" of a value reaches the path)
    for name in ("main.py", "live.py", "preopen.py", "rules.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"""f["'][^"'\n]*/(?:markets|categories|orders)/\{(?!(?:core\.)?path_seg\()""", source), name
    print("OUTBOUND_OK")


def main() -> None:
    asyncio.run(sign_in())
    order_guards()
    asyncio.run(gas_caps())
    asyncio.run(ledger_unsigned())
    linear_expressions()
    asyncio.run(web())
    secrets_masked()
    asyncio.run(telegram())
    asyncio.run(outbound())
    print("AUDIT12_OK")


if __name__ == "__main__":
    main()
