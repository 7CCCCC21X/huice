"""1.154.94 — a listing's first levels go out alone (the owner picked it after /preopen 排队 of 12-02 10:00: four cards listed
together, seven levels each, and BTC 15-minute's first level rested 2.0 s after it was found where BNB 5-minute's took 0.3 s): a
window found at its listing has its deeper levels wait FRESH_DEEP_WAIT_MS on the side (parked, deep_wait) before they are queued;
the status says so apart from what a hold keeps back; a known window's deeper levels are queued as before; the status's 发现→挂上
counts first levels alone.

Run: python tests/test_preopen_first.py
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW


async def flow() -> None:
    start = NOW + 900_000
    slug = f"btc-updown-15m-{start // 1000}"
    ctl, api, clock = tp.controller([tp.market(at=start)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS="48x20,47x40", PREOPEN_DEEP_AHEAD_MINUTES="0")
    api.unlisted = {slug}
    await ctl.discover()
    clock.ms += 500
    api.unlisted = set()
    await ctl.discover()  # found at its listing: three levels wanted
    assert [ctl.queue.get_nowait()[2]["slug"] for _ in range(ctl.queue.qsize())] == [slug], "the first level alone on the queue"
    assert sorted(ctl.parked) == [slug + "#1", slug + "#2"] and all(c.get("deep_wait") and at == NOW + 500 + P.FRESH_DEEP_WAIT_MS
                                                                   for at, c in ctl.parked.values()), ctl.parked
    assert {slug, slug + "#1", slug + "#2"} <= ctl.queued, "still queued: the discovery does not read them again meanwhile"
    status = ctl.status()
    assert "（2 档是刚发布场次的深档，第 1 档先挂，3 秒后再挂）" in status and "场在等，见暂不新挂" not in status, status
    clock.ms = NOW + 500 + P.FRESH_DEEP_WAIT_MS - 1
    ctl.unpark()
    assert ctl.queue.qsize() == 0 and len(ctl.parked) == 2
    clock.ms += 1
    ctl.unpark()
    deep = [ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())]
    assert [c["slug"] for c in deep] == [slug + "#1", slug + "#2"] and not ctl.parked, "the soonest level first"
    assert not any(c.get("deep_wait") for c in deep), "its wait over: held again later, as any other"
    held = {**deep[0], "slug": "x"}
    ctl.parked["x"] = (clock.ms + 5_000, held)  # one a hold keeps back is still said so
    assert "（1 场在等，见暂不新挂）" in ctl.status() and "刚发布场次的深档" not in ctl.status()
    await tp.PreopenTests.finish(None, ctl)

    # the status's 发现→挂上: first levels alone (a listing's deeper ones wait on purpose)
    ctl, api, clock = tp.controller([tp.market(at=start)], PREOPEN_MARKETS="btc", PREOPEN_LEVELS="48x20", PREOPEN_DEEP_AHEAD_MINUTES="0")
    api.unlisted = {slug}
    await ctl.discover()
    clock.ms += 500
    api.unlisted = set()
    await ctl.discover()
    _, _, first = ctl.queue.get_nowait()
    clock.ms += 400
    assert await ctl.place_pair(first) == ""
    clock.ms += P.FRESH_DEEP_WAIT_MS
    ctl.unpark()
    _, _, deeper = ctl.queue.get_nowait()
    ctl.account_at = clock.ms
    assert await ctl.place_pair(deeper) == ""
    assert ctl.ledger.rows[slug + "#1"]["placed_ms"] - ctl.ledger.rows[slug + "#1"]["seen_ms"] == 400 + P.FRESH_DEEP_WAIT_MS
    assert "发现→挂上中位 0.4 秒（最长 0.4；1 场）" in ctl.timing_line(), ctl.timing_line()
    await asyncio.gather(*ctl.queue_looks.values())
    await tp.PreopenTests.finish(None, ctl)


asyncio.run(flow())
print("PREOPEN_FIRST_OK")
