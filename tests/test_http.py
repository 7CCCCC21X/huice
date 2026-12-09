"""Kept-alive HTTP (1.62.0): one connection per host reused across requests; a pooled connection the server had closed
is retried once on a fresh one for a GET, for a POST only before anything was sent; HTTP errors mapped as before
(status, the service's words, Retry-After, hints); redirects followed; gzip inflated; the pool bounded; a proxy or
plain http takes the urllib way. All with a fake connection class: nothing touches the network."""
import email.message, gzip, io, json, sys, time, urllib.request, urllib.response
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m


class Answer:
    def __init__(self, status=200, body=b"", headers=None, will_close=False):
        self.status, self.body, self.headers, self.will_close, self.pos = status, body, dict(headers or {}), will_close, 0

    def read(self, n=-1):
        chunk = self.body[self.pos:self.pos + n] if n is not None and n >= 0 else self.body[self.pos:]
        self.pos += len(chunk)
        return chunk

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


SCRIPT = {}  # host -> the answers in order: an Answer, "send-fail" (the request could not be written), "recv-fail" (no answer came)
LOG = []     # (connection id, method, path, body)
SENT = []    # (host, the headers of the request) — which host was handed what (1.154.26)


class FakeConn:
    made = 0

    def __init__(self, host, port, timeout=None, context=None):
        FakeConn.made += 1
        self.id, self.host, self.port, self.timeout, self.sock, self.closed, self.pending = FakeConn.made, host, port, timeout, None, False, None

    def request(self, method, path, body=None, headers=None):
        assert not self.closed and headers["Accept-Encoding"] == "gzip" and headers["User-Agent"].startswith("CloseAlert/")
        LOG.append((self.id, method, path, body))
        SENT.append((self.host, dict(headers)))
        step = SCRIPT[self.host].pop(0)
        if step == "send-fail":
            raise ConnectionResetError("Connection reset by peer")
        self.sock = self.sock or _Sock()
        self.pending = step

    def getresponse(self):
        if self.pending == "recv-fail":
            raise m.http.client.RemoteDisconnected("Remote end closed connection without response")
        return self.pending

    def close(self):
        self.closed, self.sock = True, None


class _Sock:
    def settimeout(self, t): self.timeout = t


class Served(urllib.request.BaseHandler):
    """urllib's way offline (1.155.14): http and https answered from ``answers`` (URL -> status, headers, body), ahead of
    urllib's own handlers; ``asked``: (method, URL, headers) of each request it was handed, redirects' included."""
    handler_order = 100

    def __init__(self):
        self.answers, self.asked = {}, []

    def http_open(self, req):
        self.asked.append((req.get_method(), req.full_url, dict(req.header_items())))
        status, headers, body = self.answers[req.full_url]
        info = email.message.Message()
        for name, value in headers.items():
            info[name] = value
        response = urllib.response.addinfourl(io.BytesIO(body), info, req.full_url, status)
        response.msg = "answer"
        return response

    https_open = http_open


def run():
    m.HTTPS_CONNECTION = FakeConn
    real_proxies = urllib.request.getproxies
    urllib.request.getproxies = lambda: {}  # the kept-alive path, whatever this machine's proxy settings
    m._POOL.clear(); m.HTTP_STATS.update(new=0, reused=0, retried=0)
    try:
        host = "api.example.test"
        ok = lambda body=b'{"ok": true}', **kw: Answer(200, body, **kw)
        # 1. two GETs, one connection
        SCRIPT[host] = [ok(b"a"), ok(b"b")]
        assert m._http_get(f"https://{host}/x?q=1") == b"a" and m._http_get(f"https://{host}/y") == b"b"
        assert [(c, meth, p) for c, meth, p, _ in LOG] == [(1, "GET", "/x?q=1"), (1, "GET", "/y")] and m.HTTP_STATS == {"new": 1, "reused": 1, "retried": 0}
        # 2. the pooled connection was closed by the server: the request could not be written -> once more, on a fresh one
        LOG.clear(); SCRIPT[host] = ["send-fail", ok(b"c")]
        assert m._http_get(f"https://{host}/z") == b"c" and [c for c, *_ in LOG] == [1, 2] and m.HTTP_STATS["retried"] == 1
        # 3. ...or no answer came to a GET: again on a fresh one
        LOG.clear(); SCRIPT[host] = ["recv-fail", ok(b"d")]
        assert m._http_get(f"https://{host}/z") == b"d" and [c for c, *_ in LOG] == [2, 3] and m.HTTP_STATS["retried"] == 2
        # 4. a POST on a fresh pooled connection with no answer: never sent twice (the caller treats it as "result unknown")
        LOG.clear(); SCRIPT[host] = ["recv-fail"]
        try:
            m._http_get(f"https://{host}/orders", {"a": 1}); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error).startswith("网络错误 (RemoteDisconnected") and len(LOG) == 1 and LOG[0][1] == "POST" and json.loads(LOG[0][3]) == {"a": 1}, error
        # 5. a POST reuses only a connection used within KEEPALIVE_POST_IDLE_SECONDS; a GET within KEEPALIVE_IDLE_SECONDS
        LOG.clear(); SCRIPT[host] = [ok(b"e"), ok(b"f"), ok(b"g")]
        assert m._http_get(f"https://{host}/a") == b"e"; fresh = LOG[-1][0]
        m._POOL[(host, 443)][-1] = (m._POOL[(host, 443)][-1][0], time.monotonic() - 10)  # idle for 10 s
        assert m._http_get(f"https://{host}/orders", {"b": 2}) == b"f" and LOG[-1][0] != fresh, "a stale-ish connection is not trusted with a body"
        posted = LOG[-1][0]
        m._POOL[(host, 443)][-1] = (m._POOL[(host, 443)][-1][0], time.monotonic() - 10)
        # 1.154.40: on a host that is sent requests with a body, a read takes the pooled connection unused the longest (within
        # KEEPALIVE_IDLE_SECONDS) and leaves the most recent one for the next request with a body (tests/test_audit_feeds.py)
        assert m._http_get(f"https://{host}/a") == b"g" and LOG[-1][0] == fresh != posted, "a GET reuses one: here the one unused longest"
        assert [c.id for c, _ in m._POOL[(host, 443)]] == [posted, fresh]
        m._POOL[(host, 443)][:] = [(c, time.monotonic() - 60) for c, _ in m._POOL[(host, 443)]]
        SCRIPT[host] = [ok(b"h")]
        assert m._http_get(f"https://{host}/a") == b"h" and LOG[-1][0] not in (fresh, posted), "a connection idle a minute is dropped"
        # 6. HTTP errors: the status, the service's words, Retry-After (and Binance's 418/429 floor), Predict's 403 hint
        SCRIPT[host] = [Answer(429, b'{"message": "slow down"}', {"Retry-After": "7"})]
        try:
            m._http_get(f"https://{host}/a"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error) == "HTTP 429: 接口限流，等待后重试" and error.retry_after == 7, (str(error), error.retry_after)  # the hint for a generic host, the service's words for Predict
        SCRIPT["api.predict.fun"] = [Answer(403, b"{}")]
        try:
            m._http_get("https://api.predict.fun/v1/orders", {"x": 1}); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error).startswith("HTTP 403: ") and "受限地区" in str(error), error
        SCRIPT["fapi.binance.com"] = [Answer(418, b"")]
        try:
            m._http_get("https://fapi.binance.com/fapi/v1/time"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error).startswith("HTTP 418") and error.retry_after == 120, (str(error), error.retry_after)
        assert not m._POOL.get(("api.predict.fun", 443)) and not m._POOL.get(("fapi.binance.com", 443)), "an error answer's connection is not pooled"
        # 7. a redirect is followed (a GET), the body of the final answer returned; gzip is inflated; Connection: close is honoured
        LOG.clear(); SCRIPT[host] = [Answer(302, b"", {"Location": f"https://{host}/moved"}), ok(gzip.compress(b"zipped"), headers={"Content-Encoding": "gzip"}, will_close=True), ok(b"i")]
        assert m._http_get(f"https://{host}/old") == b"zipped" and [p for _, _, p, _ in LOG] == ["/old", "/moved"]
        assert m._http_get(f"https://{host}/next") == b"i" and LOG[-1][0] != LOG[-2][0], "the closed connection was not reused"
        # 7b. 1.154.26 (the audit of 11-18, 12): a redirect to another host is followed without the credentials — the API key and
        # the sign-in's token went wherever a Location led; one within the host keeps them; one down to plain http is refused
        # (1.155.14: it went on the urllib way, without them but in clear); a redirect that is not followed (a POST's, one with
        # no Location) is an error, not an answer
        secret = {"x-api-key": "KEY", "Authorization": "Bearer JWT"}
        had = lambda headers: sorted(k for k in headers if k.lower() in m.SECRET_HEADERS)
        del SENT[:]
        SCRIPT[host] = [Answer(302, b"", {"Location": f"https://{host}/v2/x"}), Answer(302, b"", {"Location": "https://elsewhere.example.test/x"})]
        SCRIPT["elsewhere.example.test"] = [ok(b"there")]
        assert m._http_get(f"https://{host}/v1/x", headers=secret) == b"there"
        assert [(h, had(headers)) for h, headers in SENT] == [(host, ["Authorization", "x-api-key"]), (host, ["Authorization", "x-api-key"]),
                                                              ("elsewhere.example.test", [])], SENT
        assert SENT[-1][1]["User-Agent"].startswith("CloseAlert/"), "the other headers go on as they were"
        del SENT[:]
        SCRIPT[host] = [Answer(302, b"", {"Location": f"https://{host}:8443/x"}), ok(b"other port")]  # another port is another origin (the fake's script is by host)
        assert m._http_get(f"https://{host}/v1/p", headers=secret) == b"other port"
        assert [had(headers) for _, headers in SENT] == [["Authorization", "x-api-key"], []], SENT
        del SENT[:]
        SCRIPT[host] = [Answer(302, b"", {"Location": "/v1/q?x=1"}), ok(b"same place")]  # a relative one stays where it is: kept
        assert m._http_get(f"https://{host}/v1/p", headers=secret) == b"same place"
        assert [had(headers) for _, headers in SENT] == [["Authorization", "x-api-key"], ["Authorization", "x-api-key"]], SENT
        handed = []
        real_urlopen = urllib.request.urlopen

        def urlopen(req, *a, **k):
            handed.append((req.full_url, dict(req.header_items())))
            raise OSError("offline")
        urllib.request.urlopen = urlopen
        try:
            # 7c. 1.155.14 (outside audit E5): refused — down to plain http, the same host's or another's; an address of a private
            # network or of the machine itself, however written (no DNS: a name is followed); one that is no http/https address.
            # Nothing is sent there, and nothing goes the urllib way
            inner, no_url = "去向是内网、本机或保留地址", "去向不是 http/https 网址"
            refused = {"http://plain.example.test/x": "从 https 降为 http", f"http://{host}/v1/y": "从 https 降为 http",
                       "https://169.254.169.254/latest/meta-data/": inner, "https://127.0.0.1/x": inner, "https://127.1/x": inner,
                       "https://2130706433/x": inner, "https://0x7f.1/x": inner, "https://\uff11\uff12\uff17.\uff10.\uff10.\uff11/x": inner,
                       "https://10.1.2.3/x": inner, "https://172.16.0.1/x": inner, "https://192.168.1.1:8443/x": inner, "https://100.64.0.1/x": inner,
                       "https://0.0.0.0/x": inner, "https://224.0.0.1/x": inner, "https://240.0.0.1/x": inner, "https://[::1]/x": inner,
                       "https://[fe80::1]/x": inner, "https://[fd00::1]/x": inner, "https://[fec0::1]/x": inner, "https://[::]/x": inner,
                       "https://[::ffff:127.0.0.1]/x": inner, "https://[::ffff:a9fe:a9fe]/x": inner, "https://[64:ff9b::7f00:1]/x": inner,
                       "https://localhost/x": inner, "https://LOCALHOST./x": inner, "https://app.localhost/x": inner,
                       # 1.155.18 (the sixth outside audit, P3-08): the names a private network's by convention (no DNS read here)
                       "https://ip6-localhost/x": inner, "https://metadata.google.internal/computeMetadata/v1/": inner,
                       "https://web.railway.internal/x": inner, "https://printer.local/x": inner, "https://router.home.arpa/x": inner,
                       "ftp://ftp.example.test/x": no_url, "file:///etc/hostname": no_url, "https://[::1/x": no_url, f"https://{host}:99999/x": no_url}
            for where, why in refused.items():
                del SENT[:]
                SCRIPT[host] = [Answer(301, b"", {"Location": where})]
                try:
                    m._http_get(f"https://{host}/v1/y", headers=secret); raise AssertionError("no error")
                except m.RemoteError as error:
                    assert str(error) == f"HTTP 301: 重定向没有跟随（{why}）", (where, error)
                assert len(SENT) == 1, (where, SENT)  # the first request alone
            assert handed == [], handed
            # ...still followed: an address of the public internet, IPv4 or IPv6 (an IPv4 one mapped into IPv6 too)
            for where, there in (("https://8.8.8.8/x", "8.8.8.8"), ("https://[2606:4700:4700::1111]/x", "2606:4700:4700::1111"),
                                 ("https://[::ffff:8.8.8.8]/x", "::ffff:8.8.8.8")):
                del SENT[:]
                SCRIPT[host], SCRIPT[there] = [Answer(302, b"", {"Location": where})], [ok(b"public")]
                assert m._http_get(f"https://{host}/v1/p", headers=secret) == b"public", where
                assert [(h, had(headers)) for h, headers in SENT] == [(host, ["Authorization", "x-api-key"]), (there, [])], SENT
            # ...and the urllib way itself (a proxy): the credentials go with the request, marked as not to be carried over a redirect
            urllib.request.getproxies = lambda: {"https": "http://proxy:3128"}
            seen = []

            def opened(req, *a, **k):
                seen.append((sorted(k for k in req.unredirected_hdrs), sorted(k for k in req.headers if k.lower() in m.SECRET_HEADERS)))
                raise OSError("offline")
            urllib.request.urlopen = opened
            try:
                m._http_get(f"https://{host}/v1/z", headers=secret); raise AssertionError("no error")
            except m.RemoteError:
                pass
            assert seen == [(["Authorization", "X-api-key"], [])], seen
            # 7d. 1.155.14 (outside audit E5): urllib's own redirects (a proxy, plain http) by the same rule — _SafeRedirect, in the
            # opener urlopen uses (installed, the one TLS context with it) — and a POST's not followed: urllib's handler replayed it
            # as a GET to wherever it led. The credentials still not carried on; same-scheme and http -> https ones still followed
            assert [type(h) for h in urllib.request._opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)] == [m._SafeRedirect]
            assert [h._context for h in urllib.request._opener.handlers if isinstance(h, urllib.request.HTTPSHandler)] == [m.SSL_CONTEXT]
            urllib.request.getproxies = lambda: {}
            served = Served()
            opener = urllib.request.build_opener(served, m._SafeRedirect)
            urllib.request.urlopen = lambda req, *a, timeout=None, **k: opener.open(req, timeout=timeout)
            plain = "http://plain.example.test"
            served.answers.update({f"{plain}/a": (301, {"Location": "https://plain.example.test/b"}, b""), "https://plain.example.test/b": (200, {}, b"upgraded"),
                                   f"{plain}/c": (302, {"Location": "/d?x=1"}, b""), f"{plain}/d?x=1": (200, {}, b"same scheme")})
            assert m._http_get(f"{plain}/a", headers=secret) == b"upgraded" and m._http_get(f"{plain}/c", headers=secret) == b"same scheme"
            assert [(u, had(h)) for _, u, h in served.asked] == [(f"{plain}/a", ["Authorization", "X-api-key"]), ("https://plain.example.test/b", []),
                                                                  (f"{plain}/c", ["Authorization", "X-api-key"]), (f"{plain}/d?x=1", [])], served.asked
            proxied = m._proxied
            m._proxied = lambda h: True  # https the urllib way (a proxy)
            try:
                for url, payload, status, where, why in (("https://api.example.test/p", None, 302, "http://api.example.test/p", "从 https 降为 http"),
                                                         (f"{plain}/e", None, 302, "ftp://ftp.example.test/x", no_url),
                                                         (f"{plain}/f", None, 301, "http://169.254.169.254/latest/meta-data/", inner),
                                                         (f"{plain}/g", None, 307, "http://[::1]:8080/x", inner),
                                                         (f"{plain}/h", None, 302, "http://2130706433/x", inner),
                                                         (f"{plain}/orders", {"a": 1}, 302, f"{plain}/login", "POST 不会重发"),
                                                         (f"{plain}/orders", {"a": 1}, 303, f"{plain}/done", "POST 不会重发"),
                                                         (f"{plain}/orders", {"a": 1}, 307, f"{plain}/orders2", "POST 不会重发")):
                    del served.asked[:]
                    served.answers[url] = (status, {"Location": where}, b"")
                    try:
                        m._http_get(url, payload, headers=secret); raise AssertionError("no error")
                    except m.RemoteError as error:
                        assert str(error) == f"HTTP {status}: 重定向没有跟随（{why}）", (url, where, error)
                    assert [u for _, u, _ in served.asked] == [url], (where, served.asked)  # nothing sent where it pointed
                # file: urllib's handler refuses before ours does (its own words): an error all the same, nothing opened
                del served.asked[:]
                served.answers[f"{plain}/i"] = (302, {"Location": "file:///etc/hostname"}, b"")
                try:
                    m._http_get(f"{plain}/i"); raise AssertionError("no error")
                except m.RemoteError as error:
                    assert str(error).startswith("HTTP 302: "), error
                assert [u for _, u, _ in served.asked] == [f"{plain}/i"], served.asked
            finally:
                m._proxied = proxied
        finally:
            urllib.request.urlopen = real_urlopen
            urllib.request.getproxies = lambda: {}
        for answer, payload, word in ((Answer(302, b"<html>", {"Location": f"https://{host}/login"}), {"a": 1}, "POST 不会重发"), (Answer(303, b""), None, "没有给出去向")):
            SCRIPT[host] = [answer]
            try:
                m._http_get(f"https://{host}/v1/orders", payload); raise AssertionError("no error")
            except m.RemoteError as error:
                assert str(error) == f"HTTP {answer.status}: 重定向没有跟随（{word}）", error
        # 8. the pool is bounded per host
        for i in range(m.KEEPALIVE_PER_HOST + 3):
            m._pool_put(host, 443, FakeConn(host, 443))
        assert len(m._POOL[(host, 443)]) == m.KEEPALIVE_PER_HOST
        # 9. a proxy, or plain http: the urllib way (offline here: the guard answers)
        urllib.request.getproxies = lambda: {"https": "http://proxy:3128"}
        n = FakeConn.made
        try:
            m._http_get(f"https://{host}/a"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error) == "网络错误 (OSError)" and FakeConn.made == n, error  # urllib's guard, as before; no pooled connection touched
        urllib.request.getproxies = lambda: {}
        try:
            m._http_get("http://plain.example.test/a"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error) == "网络错误 (OSError)" and FakeConn.made == n, error
        # 10. the real connection class is guarded by offline.py too: connecting raises, mapped to 网络错误
        m.HTTPS_CONNECTION = m.http.client.HTTPSConnection
        try:
            m._http_get("https://nowhere.example.test/a"); raise AssertionError("no error")
        except m.RemoteError as error:
            assert str(error).startswith("网络错误 (OSError: network disabled in tests"), error
    finally:
        m.HTTPS_CONNECTION = m.http.client.HTTPSConnection
        urllib.request.getproxies = real_proxies
        m._POOL.clear()
    print("HTTP_OK")


run()
