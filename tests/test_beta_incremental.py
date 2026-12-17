"""1.155.33 — the after-hours β fit (Bot.proxy_beta) on the snapshots it read before and those saved since (Bot.beta_snapshots):
the very rows, in the very order, a read of every snapshot gives — on its first fit only from 60 + 7 days back, on each hourly
refit only a couple of snapshots; Store.each from a key on (the queued records too); and LoopWatch.where naming the store's
own functions in a row by the outermost one, the callers after it. Offline.

Run: python tests/test_beta_incremental.py
"""
import math
import pathlib
import sys
import tempfile
import time
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

NOW = 1797600000000  # 2026-12-17 (ms: thirteen digits, as the saved snapshots' keys)
DAY, HALF = m.DAY_MS, m.PRED_EVERY_MS


def reference_rows(store, key, now_ms):
    """The rows proxy_beta fitted before 1.155.33 — every snapshot of the store read and filtered, as it did."""
    outcomes = {k.rsplit(":", 1)[-1]: float(v) for k, v in store.items(f"outcome:{key}:") if isinstance(v, (int, float))}
    since = now_ms - (m.BETA_WINDOW_DAYS + 7) * DAY
    rows = []
    for k, v in store.items(f"pred:{key}:"):
        saved = k.rsplit(":", 1)[-1]
        if (not saved.isdigit() or int(saved) < since or not isinstance(v, dict) or v.get("mode") != "盘后"
                or v.get("warn")):
            continue
        close, ref, move, remaining = outcomes.get(str(v.get("target"))), v.get("ref_raw", v.get("ref")), v.get("move"), v.get("R")
        if close is None or not ref or close <= 0 or move is None or not remaining or remaining <= 0:
            continue
        rows.append({"target": str(v["target"]), "move": float(move), "y": math.log(close / float(ref)), "R": float(remaining)})
    return rows


class Fit:
    """The bot's β fit on a store of its own (the methods are Bot's)."""
    proxy_beta = m.Bot.proxy_beta
    beta_snapshots = m.Bot.beta_snapshots

    def __init__(self, store):
        self.store, self.beta_cache, self.said = store, {}, []

    def log_limited(self, key, text):
        self.said.append(text)


def snapshot(i, now_ms):
    """The i-th half hour's snapshot back from now_ms: modes, holds, gaps and odd values mixed in."""
    day = (m.dt.datetime.fromtimestamp((now_ms - i * HALF) / 1000, m.BEIJING) + m.dt.timedelta(days=1)).date().isoformat()
    move = ((i * 37) % 23 - 11) / 1000
    v = {"key": "KOSPI", "target": day, "mode": "盘后" if i % 3 else "盘中", "ref_raw": 5000.0 + i % 50, "ref": 5001.0,
         "move": move, "R": 0.4 + (i % 7) / 10, "beta": 0.9, "sigma": 0.02, "eff": 5010.0, "up": 0.55, "trend": 0.001}
    if i % 11 == 0:
        v["warn"] = "盘后合约偏离太大"
    if i % 17 == 0:
        v["R"] = 0
    if i % 19 == 0:
        v["move"] = None
    if i % 23 == 0:
        del v["ref_raw"]
    return v


def fill(store, now_ms, halves):
    for i in range(halves):
        store.put(f"pred:KOSPI:{now_ms - i * HALF}", snapshot(i, now_ms))
    days = sorted({snapshot(i, now_ms)["target"] for i in range(halves)})
    for n, day in enumerate(days):
        if n % 9:  # (some target days without a close yet)
            store.put(f"outcome:KOSPI:{day}", 5000.0 * math.exp(((n * 13) % 17 - 8) / 1000))
    store.put("pred:KOSPI:legacy", {"mode": "盘后", "target": days[0], "ref": 1.0, "move": 0.0, "R": 1.0})  # a key not of a time
    store.put(f"pred:KOSPI2:{now_ms}", snapshot(1, now_ms))  # another card's prefix beside it


class Counting:
    """A store whose each() counts the rows it hands out."""

    def __init__(self, store):
        self.store, self.read, self.starts = store, 0, []

    def each(self, prefix, start=""):
        self.starts.append(start)
        for row in self.store.each(prefix, start):
            self.read += 1
            yield row

    def __getattr__(self, name):
        return getattr(self.store, name)


def captured_rows():
    seen, real = [], m.fit_proxy
    m.fit_proxy = lambda rows: (seen.append([dict(r) for r in rows]), real(rows))[1]
    return seen, real


def test_the_same_rows_read_a_couple_at_a_time():
    with tempfile.TemporaryDirectory() as folder:
        store = m.Store(str(pathlib.Path(folder) / "s.sqlite3"))
        try:
            halves = 80 * 48  # eighty days, a snapshot each half hour: thirteen days before the window
            fill(store, NOW, halves)
            store.flush()
            counting = Counting(store)
            fit = Fit(counting)
            seen, real = captured_rows()
            try:
                first = fit.proxy_beta("KOSPI", 1.0, NOW)
                assert seen and seen[-1] == reference_rows(store, "KOSPI", NOW), "the first fit: the rows of a read of all"
                since = NOW - (m.BETA_WINDOW_DAYS + 7) * DAY
                assert counting.starts == [f"pred:KOSPI:{since}"], counting.starts
                within = sum(1 for i in range(halves) if NOW - i * HALF >= since) + 1  # (+ the legacy key, after the digits)
                assert counting.read == within < halves, (counting.read, within, halves)
                assert first[1].startswith("β ") and "盘后回归" in first[1], first
                # an hour on: two more snapshots (one held back), a close come in, and one saved a little behind the newest kept
                later = NOW + 2 * HALF
                store.put(f"pred:KOSPI:{NOW + HALF}", snapshot(1, later))
                store.put(f"pred:KOSPI:{later}", {**snapshot(2, later), "warn": "盘后合约偏离太大"})
                store.put(f"pred:KOSPI:{NOW - 10 * 60_000}", snapshot(4, later))
                store.put(f"pred:KOSPI:{NOW - HALF}", {**snapshot(1, NOW), "warn": "盘后合约偏离太大"})  # one kept, written over since: as it stands now
                store.put("outcome:KOSPI:" + snapshot(3, NOW)["target"], 5003.0)  # (queued: read back before the writer has them)
                fit.beta_cache["KOSPI"] = (time.monotonic() - m.BETA_REFRESH_SECONDS - 1, *first)  # the hour is up
                counting.read = 0
                again = fit.proxy_beta("KOSPI", 1.0, later)
                assert seen[-1] == reference_rows(store, "KOSPI", later), "the refit: the rows of a read of all"
                assert counting.starts[-1] == f"pred:KOSPI:{NOW - m.BETA_REREAD_MS}", counting.starts
                # (from an hour before the newest kept: the three kept there — that one, half an hour on, the newest — the three
                # saved since, and the key that is no time, after the digits: seven of some 3,200)
                assert counting.read == 7, counting.read
                assert f"pred:KOSPI:{NOW - HALF}" not in fit.beta_snaps["KOSPI"]["rows"], "the one written over is held back now"
                # ten days on: the snapshots before the window let go, the rest as a read of all gives them
                far = NOW + 10 * DAY
                fit.beta_cache["KOSPI"] = (time.monotonic() - m.BETA_REFRESH_SECONDS - 1, *again)
                fit.proxy_beta("KOSPI", 1.0, far)
                assert seen[-1] == reference_rows(store, "KOSPI", far)
                held = fit.beta_snaps["KOSPI"]["rows"]
                since_far = far - (m.BETA_WINDOW_DAYS + 7) * DAY
                assert held and min(int(k.rsplit(":", 1)[-1]) for k in held) >= since_far, "nothing older than the window kept"
                assert all(set(v) <= set(m.BETA_FIELDS) and v["mode"] == "盘后" and not v.get("warn") for v in held.values())
                # beta_cache cleared (a test, a restart): a read of all again — snapshots deleted meanwhile are gone from the fit
                gone = [k for k in held][:200]
                store.delete_keys(gone)
                fit.beta_cache.clear()
                fit.proxy_beta("KOSPI", 1.0, far)
                assert seen[-1] == reference_rows(store, "KOSPI", far) and not set(gone) & set(fit.beta_snaps["KOSPI"]["rows"])
                assert counting.starts[-1] == f"pred:KOSPI:{since_far}"
                # a clock given as a float: the same start, a snapshot saved at the very since (the window's first) not lost
                closed = next(k for k, _ in store.items("outcome:KOSPI:")).rsplit(":", 1)[-1]
                store.put(f"pred:KOSPI:{since_far}", {**snapshot(1, NOW), "target": closed})
                fit.beta_cache.clear()
                fit.proxy_beta("KOSPI", 1.0, float(far))
                assert counting.starts[-1] == f"pred:KOSPI:{since_far}" and seen[-1] == reference_rows(store, "KOSPI", far)
                assert f"pred:KOSPI:{since_far}" in fit.beta_snaps["KOSPI"]["rows"]
                assert fit.said == [], fit.said
            finally:
                m.fit_proxy = real
        finally:
            store.close()


def test_the_store_from_a_key_on():
    with tempfile.TemporaryDirectory() as folder:
        for path in (":memory:", str(pathlib.Path(folder) / "e.sqlite3")):
            store = m.Store(path)
            try:
                for k in ("a:1", "a:3", "a:5", "a:7", "b:2", "a;x"):
                    store.put(k, k)
                store.flush()
                store.put("a:4", "a:4")    # queued (on disk: the writer's)
                store.put("a:2", "a:2")    # queued, before the start
                store.delete_keys(["a:5"])  # a queued delete after it
                got = [k for k, _ in store.each("a:", "a:3")]
                assert got == ["a:3", "a:4", "a:7"], (path, got)
                assert [k for k, _ in store.each("a:", "")] == ["a:1", "a:2", "a:3", "a:4", "a:7"] == [k for k, _ in store.items("a:")]
                assert [k for k, _ in store.each("a:", "a")] == ["a:1", "a:2", "a:3", "a:4", "a:7"]  # a start before the prefix: all of it
                assert [k for k, _ in store.each("a:", "a:9")] == [] and [k for k, _ in store.each("a:", "b")] == []
                assert [v for _, v in store.each("a:", "a:4")] == ["a:4", "a:7"]
            finally:
                store.close()


def test_a_stall_in_the_store_is_named_by_its_caller():
    # stand-in frames on the store's own code: the run of it one name, the outermost; the callers after it
    def frame(code, back):
        return types.SimpleNamespace(f_code=code, f_back=back)
    own = lambda name: types.SimpleNamespace(co_filename="/app/main.py", co_name=name)
    stack = frame(m.Store._each_text.__code__, frame(m.Store.each.__code__, frame(m.Store.items.__code__,
                  frame(own("proxy_beta"), frame(own("kospi_odds"), frame(own("record_predictions"), None))))))
    assert m.LoopWatch.where(stack) == "main.items ← main.proxy_beta ← main.kospi_odds", m.LoopWatch.where(stack)
    parsing = frame(m.parse_rows.__code__, frame(m.Store.each.__code__, frame(own("beta_snapshots"), frame(own("proxy_beta"), None))))
    assert m.LoopWatch.where(parsing) == "main.each ← main.beta_snapshots ← main.proxy_beta"
    lone = frame(m.Store.get.__code__, None)
    assert m.LoopWatch.where(lone) == "main.get"
    twice = frame(m.Store.get.__code__, frame(own("live_paused"), frame(m.Store.get.__code__, frame(own("live_room"), None))))
    assert m.LoopWatch.where(twice) == "main.get ← main.live_paused ← main.get", "a run is the store's own in a row, not every one"
    # and a real one: the frames of a read under way (the cursor's rows handed out), named from inside it
    with tempfile.TemporaryDirectory() as folder:
        store = m.Store(str(pathlib.Path(folder) / "w.sqlite3"))
        try:
            fill(store, NOW, 200)
            store.flush()
            names, conn = [], store.conn

            class Spy:
                def execute(self, *args):
                    rows = conn.execute(*args)

                    class Rows:
                        def __iter__(self):
                            return self

                        def __next__(self):
                            names.append(m.LoopWatch.where(sys._getframe()))
                            return next(rows)
                    return Rows()

                def __getattr__(self, name):
                    return getattr(conn, name)
            store.conn = Spy()
            try:
                Fit(store).proxy_beta("KOSPI", 1.0, NOW)
            finally:
                store.conn = conn
            assert "main.items ← main.proxy_beta" in names and "main.each ← main.beta_snapshots ← main.proxy_beta" in names, set(names)
        finally:
            store.close()


if __name__ == "__main__":
    test_the_same_rows_read_a_couple_at_a_time()
    test_the_store_from_a_key_on()
    test_a_stall_in_the_store_is_named_by_its_caller()
    print("BETA_INCREMENTAL_OK")
