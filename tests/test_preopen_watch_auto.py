"""1.155.62 — 指定地址出现就停, lifted by itself (PREOPEN_BTC5_WATCH_RESUME_MINUTES). The owner, 2027-01-02, shown the live bot's own /preopen —
the address watched had taken 1,703 orders in BTC 5-minute rounds in under two and a half hours of a weekend night, so a stop only
the owner lifts would hold the card most of the week —: "加自动恢复选项". With so many minutes set, a stop is lifted once every watched
address is known to have taken nothing in the card's rounds for that long: from its last take seen, each later one beginning the count
anew; the time a list is not answered is not quiet. 0, the default: as before — the owner's alone to lift (tests/test_preopen_watch.py,
which runs as it was).

The addresses here are made up (nobody's): no account of the owner's, nor one the owner watches, is in this file.

Run: python tests/test_preopen_watch_auto.py
"""
import asyncio
import dataclasses
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as p
import test_preopen as TP
import test_preopen_watch as W

S, START, WHO, ALSO, THIRD = W.S, W.START, W.WHO, W.ALSO, W.THIRD
one, new, slug, step, notes, resting, place, env_of = W.one, W.new, W.slug, W.step, W.notes, W.resting, W.place, W.env_of
KEY = "PREOPEN_BTC5_WATCH_RESUME_MINUTES"
AUTO = {**W.TEN, KEY: "10"}  # the stop reaching ten minutes ahead (the rounds farther off rest on), lifted after ten minutes without a take
OVERLAP = p.WATCH_OVERLAP_MS  # what a poll reads back: a list is known up to that long before its last answered poll began
AGAIN = ("BTC 5 分钟按设置重新挂：撤掉的场次里，离开场还有 180 秒以上的重新挂上（重新排队；一般几秒到一分钟，正赶上新场次发布的那一阵要等它过去，最多两三分钟），"
         "等到不足 180 秒的那一场不挂了")


async def at(ctl, clock, ms: int) -> None:
    """One turn of the watch with the clock there. What lifts a stop is looked for at the head of a turn, by the polls answered before it:
    a poll answered in this turn is gone by in the next."""
    clock.ms = ms
    await step(ctl)


async def stopped(rounds: int = 8, **env):
    """The mode with the card stopped: watched from t0 (23:20:00), the address seen at t0+5 s to have taken in the first round at t0+2 s."""
    ctl, api, clock, feed = await W.book(rounds=rounds, **{**AUTO, **env})
    t0 = clock.ms
    feed.add(WHO, "another-market", t0 - 60 * S)  # (Predict knows the address: nothing to say of it)
    await step(ctl)
    feed.add(WHO, slug(0), t0 + 2 * S)
    await at(ctl, clock, t0 + 5 * S)
    assert ctl.watch.hit is not None and ctl.watch.hit["last"] == t0 + 2 * S and ctl.watch.overlap_ms() == OVERLAP
    return ctl, api, clock, feed, t0


def the_setting() -> None:
    env = lambda **kw: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on", **kw}).preopen
    assert env().watch_resume_minutes == 0 == m.PREOPEN_WATCH_RESUME and env(**W.ON).watch_resume_minutes == 0, "the owner's alone to lift unless set"
    assert [env(**{KEY: v}).watch_resume_minutes for v in ("", "0", " 10 ", "1", "1440")] == [0, 0, 10, 1, 1440]
    for bad in ("-1", "1441", "2.5", "x", "十"):
        try:
            env(**{KEY: bad})
        except ValueError as error:
            assert "BTC 5 分钟“指定地址出现就停”：它多少分钟没再吃单就自动恢复（PREOPEN_BTC5_WATCH_RESUME_MINUTES）要填 0～1440 的整数（0 = 不自动恢复）" in str(error), str(error)
        else:
            raise AssertionError(f"not refused: {bad}")
    # the card's own: unread while the card has none, and a save of it starts nothing again (as the watch's others)
    assert env(PREOPEN_OWN_MARKETS="btc", **{KEY: "nonsense"}).watch_resume_minutes == 0
    assert env(**AUTO) == env() and hash(env(**AUTO)) == hash(env())
    # the control page: the fourth of the watch's, in the card's own group, 0 said as what it is
    listed = [k for k, _, _ in m.CONTROL_KEYS]
    assert listed.index(KEY) - listed.index("PREOPEN_BTC5_WATCH_MINUTES") == 1 and m.preopen_own_setting_cards()[KEY] == "BTC-5M"
    form = m.CONTROL_FORMS[KEY]
    assert (form["kind"], form["group"], form["unit"], form["zero"]) == ("number", "预挂5", "分钟", "不自动恢复") and form["presets"][0] == "0"
    assert all(env(**W.ON, **{KEY: v}).watch_resume_minutes == int(v) for v in form["presets"])
    label, hint = next((lab, h) for k, lab, h in m.CONTROL_KEYS if k == KEY)
    assert label == "BTC 5 分钟：它多少分钟没再吃单就自动恢复"
    for words in ("默认 0 = 不自动恢复，停到你点“恢复 BTC 5 分钟”", "停着时它每吃一笔都重新算", "成交记录查不到（Predict 出错、被限流）的时候不会自动恢复，查得到以后先把那一段补读完再接着算（那一段里它没吃单，就算进安静的时间）",
                  "自动恢复以后它再吃单会再停，每次停、每次恢复都私聊通知", "建议把上面一项（停的时候撤开场前几分钟以内的场次）填小一些，例如 10",
                  "0～1440。改了马上生效：停着的时候改，已经安静够久的当场恢复"):
        assert words in hint, (words, hint)
    assert "下面第四项可以设成它隔多久没再吃单就自动恢复（默认不自动恢复，1.155.62）" in dict((k, h) for k, _, h in m.CONTROL_KEYS)["PREOPEN_BTC5_WATCH"]


async def lifted_after_the_quiet() -> None:
    """Ten minutes set: the stop says so as it comes; ten minutes after the last take — and the fifteen seconds a poll reads back, in which
    a match may still be listed — it is lifted, told, and the rounds are quoted again. What the address takes then stops the card again:
    one taken just before the lift and listed after it too."""
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    assert notes(ctl, "stop") == [
        f"⛔ 盯的地址出现了：{WHO}\n23:20:02 在 BTC 5 分钟 23:30 开场的那一场吃单 100 份，成交后约 2.5 秒看到。\n"
        "BTC 5 分钟预挂已停，停到它连续 10 分钟没再在 BTC 5 分钟吃单（那时自动恢复）或你手动恢复：开场前 10 分钟以内的场次现在撤掉、不再挂"
        "（已经看到有一边全部成交的档，另一边留着）；更远的场次留着排队位置，进到 10 分钟以内再撤。别的卡不受影响。\n"
        "手动恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume。"], notes(ctl, "stop")
    assert w.stop_words() == "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到它 10 分钟没再吃单或手动恢复"
    assert ctl.watch_held() == w.stop_words() + "（恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume）"
    assert [resting(ctl, k) for k in range(8)] == [0, 3, 3, 3, 3, 3, 3, 3]
    # what is known quiet: from the take, up to fifteen seconds before the last answered poll began
    assert w.quiet(clock.ms) == (t0 + 2 * S, t0 + 2 * S), "nothing read past the take yet"
    # ...said on /preopen and on the page, with when it is due at the earliest (as late as the reading is behind: the fifteen seconds) —
    # the same time in the stop's first seconds as a minute on (the span's end is held at the take till the lists are read past it)
    due = "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（最早约 23:30:17）"
    assert w.auto_words(clock.ms) == due, w.auto_words(clock.ms)
    await at(ctl, clock, t0 + 60 * S)
    assert w.quiet(clock.ms) == (t0 + 2 * S, t0 + 60 * S - OVERLAP)
    assert w.auto_words(clock.ms) == due == w.state()["stopped"]["auto"], w.auto_words(clock.ms)
    assert w.line().endswith(f"之后没有再看到它在 BTC 5 分钟吃单。{due}；手动恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume\n"), w.line()
    # the round that comes within the ten minutes goes meanwhile, as without the minutes
    clock.ms = t0 + 400 * S
    ctl.check_watch(clock.ms)
    await W.aside(ctl)
    assert [resting(ctl, k) for k in range(8)] == [0, 0, 3, 3, 3, 3, 3, 3]
    # not a second early: the take was at t0+2, so a poll begun at t0+617 is the first that knows ten minutes of quiet
    for second in (616, 617):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None and len(ctl.told) == 1, second
    assert w.quiet(clock.ms) == (t0 + 2 * S, t0 + 602 * S)
    sent = len(api.sent)
    await at(ctl, clock, t0 + 618 * S)
    assert w.hit is None and w.lifted is None and w.auto_words(clock.ms) == "" and w.quiet(clock.ms) is None
    assert ctl.told[-1] == (f"preopen:watch:auto:{t0 + 618 * S}", (
        "▶️ BTC 5 分钟“指定地址出现就停”自动恢复了：盯的地址最后一次在 BTC 5 分钟吃单是 23:20:02，之后连续 10 分钟没有再吃"
        f"（“它多少分钟没再吃单就自动恢复”设的是 10 分钟）。这次是 23:20:05 停的，停了 10 分 13 秒。{AGAIN}。它再在 BTC 5 分钟吃单，会再停")), ctl.told[-1]
    assert not ctl.watch_stops("BTC-5M", START + 300 * S) and ctl.watch_held() == "" and w.mark() == (True, 0) and "stopped" not in w.state()
    # kept: the stop gone, each address's time at the second after the last take seen — not at the lift, as the owner's own resume puts it
    # ...and when it was lifted: what is read of before that moment from now on undoes it (taken_before_the_lift_listed_after)
    assert ctl.ledger.kept(p.WATCH_KEY) == {"hit": None, "since": {WHO: t0 + 3 * S}, "lags": [2500], "lift": t0 + 618 * S} and w.floor == {WHO: t0 + 3 * S}
    assert w.lift_at == t0 + 618 * S
    assert "；出现后停到它连续 10 分钟没再在 BTC 5 分钟吃单（那时自动恢复）或手动恢复，撤开场前 10 分钟以内的场次" in w.line(), w.line()
    # the rounds withdrawn are quoted again: the one still three minutes and more from its start (the first has begun)
    assert len(api.sent) == sent, "the lift itself sends nothing"
    await W.read_back(ctl, clock)
    assert await place(ctl) == 6 and [resting(ctl, k) for k in range(8)] == [0, 3, 3, 3, 3, 3, 3, 3]
    # what it took before the quiet is nothing, listed again or not...
    await at(ctl, clock, t0 + 619 * S)
    assert w.hit is None
    # ...a take of just before the lift, listed after it: the card stopped again (the owner's own resume passes such a one by — it is
    # asked at a moment the owner chose; this one was lifted for the address having gone, and it had not)
    feed.add(WHO, slug(3), t0 + 612 * S, listed=t0 + 622 * S)
    await at(ctl, clock, t0 + 621 * S)
    assert w.hit is None
    await at(ctl, clock, t0 + 622 * S)
    assert w.hit is not None and (w.hit["executed"], w.hit["at"]) == (t0 + 612 * S, t0 + 622 * S) and len(notes(ctl, "stop")) == 2
    assert [resting(ctl, k) for k in range(8)] == [0, 0, 0, 0, 3, 3, 3, 3], "the rounds within ten minutes, and those up to the one it took in"
    # ...and the count begins anew from that take. It was seen 9.5 s after it executed: a poll reads back three times that and two seconds
    # from then on (Watch.overlap_ms), and the lists are known that much less far — a match may be listed that late
    assert list(w.lags) == [2500, 9500] and w.overlap_ms() == 30_500
    for second in (1228, 1229, 1230, 1242, 1243):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    assert w.quiet(clock.ms) == (t0 + 612 * S, t0 + 1243 * S - 30_500), w.quiet(clock.ms)
    await at(ctl, clock, t0 + 1244 * S)
    assert w.hit is None and ctl.told[-1][0] == f"preopen:watch:auto:{t0 + 1244 * S}" and "最后一次在 BTC 5 分钟吃单是 23:30:12" in ctl.told[-1][1]
    await W.finish(ctl)


async def back_before_requoted() -> None:
    """Lifted, and the address back before the rounds withdrawn are quoted again — they come back within a minute, and the take would meet
    them: stopped again, as after the owner's own resume."""
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    clock.ms = t0 + 610 * S
    ctl.check_watch(clock.ms)
    await W.aside(ctl)
    assert [resting(ctl, k) for k in range(8)] == [0, 0, 0, 3, 3, 3, 3, 3], "the rounds within ten minutes: withdrawn"
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and len(notes(ctl, "auto")) == 1
    feed.add(WHO, slug(2), t0 + 619 * S)  # in a round whose orders are withdrawn, none of them back yet
    await at(ctl, clock, t0 + 621 * S)
    assert [resting(ctl, k) for k in range(3)] == [0, 0, 0]
    assert w.hit is not None and (w.hit["executed"], w.hit["at"]) == (t0 + 619 * S, t0 + 621 * S), w.hit
    assert len(notes(ctl, "stop")) == 2 and "在 BTC 5 分钟 23:40 开场的那一场吃单 100 份" in notes(ctl, "stop")[1], notes(ctl, "stop")
    await W.finish(ctl)
    # the switch off while a lift's notice waits for a chat: nothing is said of it later
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.owner.live_notify = lambda text, key="", **kw: False
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and w.lifted is not None
    env_of(ctl, PREOPEN_BTC5_WATCH="off")
    await at(ctl, clock, t0 + 619 * S)
    assert w.lifted is None and not w.since
    await W.finish(ctl)


async def each_take_begins_it_anew() -> None:
    """A take seen while stopped: the ten minutes count from it. Whatever the address takes elsewhere moves nothing."""
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    feed.add(WHO, slug(2), t0 + 298 * S)
    await at(ctl, clock, t0 + 300 * S)
    assert (w.hit["again"], w.hit["last"]) == (1, t0 + 298 * S)
    feed.add(WHO, "another-market", t0 + 503 * S)  # not the card's: no take of it
    feed.add(WHO, slug(1, stem="btc-updown-15m", step=900), t0 + 504 * S)
    for second in (505, 617, 618, 700, 912):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None and w.hit["last"] == t0 + 298 * S, second
    assert w.auto_words(clock.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（最早约 23:35:13）"
    await at(ctl, clock, t0 + 913 * S)
    assert w.hit is not None and w.auto_words(clock.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（已经安静够久，马上恢复）"
    await at(ctl, clock, t0 + 914 * S)
    assert w.hit is None and len(notes(ctl, "auto")) == 1
    assert notes(ctl, "auto")[0].startswith(
        "▶️ BTC 5 分钟“指定地址出现就停”自动恢复了：盯的地址最后一次在 BTC 5 分钟吃单是 23:24:58，之后连续 10 分钟没有再吃（“它多少分钟没再吃单就自动恢复”设的是 10 分钟）。"
        "这次是 23:20:05 停的，停了 15 分 9 秒，停着的时候又看到它吃单 1 笔。"), notes(ctl, "auto")
    assert w.since == {WHO: t0 + 299 * S}
    await W.finish(ctl)


async def unset_it_is_the_owners() -> None:
    """With no minutes (the default) nothing lifts a stop but the owner; set while stopped, the quiet there has been counts at once; and
    taken back before they are over, nothing is lifted."""
    ctl, api, clock, feed, t0 = await stopped(**{KEY: ""})
    w = ctl.watch
    assert w.resume_ms() == 0 and w.until_words() == "停到你手动恢复" and w.auto_words(clock.ms) == ""
    assert "BTC 5 分钟预挂已停，停到你手动恢复：" in notes(ctl, "stop")[0] and "\n恢复：控制台“待处理”" in notes(ctl, "stop")[0]
    assert w.stop_words() == "盯的地址 0xabab…abab 23:20:05 出现，BTC 5 分钟停到手动恢复" and "auto" not in w.state()["stopped"]
    for second in (600, 1200, 1800, 7200, 7201):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is not None and len(ctl.told) == 1 and w.auto_resume(clock.ms) is False, "two hours of quiet: the owner's alone to lift"
    assert w.line().endswith("之后没有再看到它在 BTC 5 分钟吃单。恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume\n"), w.line()
    env_of(ctl, **{KEY: "30"})
    assert w.auto_words(clock.ms) == "它连续 30 分钟没再在 BTC 5 分钟吃单就自动恢复（已经安静够久，马上恢复）", w.auto_words(clock.ms)
    await at(ctl, clock, t0 + 7202 * S)
    assert w.hit is None and ("最后一次在 BTC 5 分钟吃单是 11-09 23:20:02，之后连续 30 分钟没有再吃（“它多少分钟没再吃单就自动恢复”设的是 30 分钟）。"
                              "这次是 11-09 23:20:05 停的，停了 1 小时 59 分 57 秒。") in ctl.told[-1][1], ctl.told[-1]  # (past midnight: the day said)
    await W.finish(ctl)
    # ...taken back (0) before the minutes are over: as it was
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    await at(ctl, clock, t0 + 500 * S)
    env_of(ctl, **{KEY: "0"})
    for second in (617, 618, 619, 2300, 2301):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is not None and notes(ctl, "auto") == []
    # ...and the owner's own resume lifts it as ever, the addresses' time at that moment
    assert ctl.watch_resume().startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（23:20:05 停的，") and w.since == {WHO: t0 + 2301 * S}
    await W.finish(ctl)


async def unanswered_is_not_quiet() -> None:
    """The time Predict's list is not answered is no quiet: nothing is lifted over it, however long. Once it answers, what the address took
    meanwhile is read — the count from its last take — or, with nothing taken, the whole time is known quiet and the stop lifted."""
    for took in (True, False):
        ctl, api, clock, feed, t0 = await stopped()
        w = ctl.watch
        await at(ctl, clock, t0 + 6 * S)
        feed.down = m.RemoteError("HTTP 503: upstream")
        if took:
            feed.add(WHO, slug(2), t0 + 500 * S, listed=t0 + 503 * S)  # taken, and listed, while nothing is answered
        for second in (7, 100, 617, 618, 619, 899, 900):
            await at(ctl, clock, t0 + second * S)
            assert w.hit is not None and w.quiet(clock.ms) == (t0 + 2 * S, t0 + 2 * S), (second, w.quiet(clock.ms))
        assert w.errors == {one(WHO): "HTTP 503: upstream"} and notes(ctl, "auto") == []
        w.answered[one(WHO)] -= 11  # (ten seconds and more without an answer: said)
        assert w.auto_words(clock.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（现在查不到它的成交记录：查得到以前不会自动恢复，查得到以后把这段时间补读完再接着算）"
        assert w.auto_words(clock.ms) in w.line() and w.state()["stopped"]["auto"] == w.auto_words(clock.ms)
        feed.down = None
        await at(ctl, clock, t0 + 901 * S)  # answered again: all of it read, from the last answered poll on (less the overlap: never before it was watched)
        assert w.hit is not None and not w.errors and feed.queries()[-1]["executedAfter"] == str(W.bound(t0)) and w.polled[one(WHO)] == t0 + 901 * S
        await at(ctl, clock, t0 + 902 * S)
        if took:
            assert w.hit is not None and (w.hit["again"], w.hit["last"]) == (1, t0 + 500 * S), "what it took meanwhile: the count is from there"
            for second in (1114, 1115):
                await at(ctl, clock, t0 + second * S)
                assert w.hit is not None, second
            await at(ctl, clock, t0 + 1116 * S)
            assert w.hit is None and "最后一次在 BTC 5 分钟吃单是 23:28:20" in notes(ctl, "auto")[0], notes(ctl, "auto")
        else:
            assert w.hit is None and len(notes(ctl, "auto")) == 1, "nothing taken in all that time, and all of it read: lifted"
        await W.finish(ctl)
    # the key cooling down after a refusal of its own: nothing is asked — and nothing lifted
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    await at(ctl, clock, t0 + 6 * S)
    ctl.watch_cooling = lambda: 30.0
    for second in (617, 618, 619, 900):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is not None and w.quiet(clock.ms) == (t0 + 2 * S, t0 + 2 * S)
    await W.finish(ctl)


async def left_unread_is_not_quiet() -> None:
    """A poll that left matches unread (more than six pages of them in its span): what it left is never read, and a take among it would go
    unseen — nothing is known quiet up to there, and the ten minutes count from it."""
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    per = p.WATCH_PAGE * p.WATCH_PAGES
    for _ in range(per + 50):
        feed.add(WHO, "another-market", t0 + 99 * S, listed=t0 + 100 * S)
    await at(ctl, clock, t0 + 99 * S)
    assert w.unsure == 0 and w.quiet(clock.ms) is not None
    await at(ctl, clock, t0 + 100 * S)
    assert w.over == {one(WHO): per} and w.unsure == t0 + 100 * S and w.quiet(clock.ms) is None, (w.over, w.unsure)
    assert w.auto_words(clock.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（它的成交记录现在没读全，读全以前不会自动恢复）"
    last_over = 0
    for second in range(101, 131):
        await at(ctl, clock, t0 + second * S)
        if w.over:
            last_over = second
    assert 100 < last_over < 130 and not w.over and w.unsure == t0 + last_over * S, (last_over, w.unsure)
    assert w.quiet(clock.ms) == (t0 + last_over * S, max(t0 + last_over * S, t0 + 130 * S - OVERLAP)), w.quiet(clock.ms)
    for second in (617, 618, 619, last_over + 614, last_over + 615):  # (without it: lifted at 618, as in lifted_after_the_quiet)
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    await at(ctl, clock, t0 + (last_over + 616) * S)
    assert w.hit is None and len(notes(ctl, "auto")) == 1
    await W.finish(ctl)


async def across_a_new_start() -> None:
    """A controller made anew while stopped (a redeploy, a setting saved) reads five minutes back and no farther: what is known quiet
    begins there — or at the last take, when that is later. Never lifted sooner than the one before it would have."""
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder, "bot.sqlite3"))
        ctl, api, clock, feed, t0 = await stopped(db=db)
        await W.finish(ctl)
        again, clock2 = W.restarted(db, t0 + 400 * S, api, feed, **AUTO)
        w = again.watch
        assert w.hit is not None and w.hit["last"] == t0 + 2 * S and w.quiet(clock2.ms) is None, "no list read yet"
        await at(again, clock2, t0 + 400 * S)
        assert w.from_ == {one(WHO): t0 + 100 * S} and w.quiet(clock2.ms) == (t0 + 100 * S, t0 + 385 * S)
        assert w.auto_words(clock2.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（最早约 23:31:55）", w.auto_words(clock2.ms)
        for second in (617, 618, 700, 714, 715):
            await at(again, clock2, t0 + second * S)
            assert w.hit is not None, second
        await at(again, clock2, t0 + 716 * S)
        assert w.hit is None and len(notes(again, "auto")) == 1 and again.ledger.kept(p.WATCH_KEY)["since"] == {WHO: t0 + 3 * S}
        await W.finish(again)
    # ...the last take within those five minutes: from it, as if nothing had happened in between
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder, "bot.sqlite3"))
        ctl, api, clock, feed, t0 = await stopped(db=db)
        feed.add(WHO, slug(2), t0 + 350 * S)
        await at(ctl, clock, t0 + 352 * S)
        assert ctl.watch.hit["last"] == t0 + 350 * S
        await W.finish(ctl)
        again, clock2 = W.restarted(db, t0 + 400 * S, api, feed, **AUTO)
        w = again.watch
        await at(again, clock2, t0 + 400 * S)
        assert w.from_ == {one(WHO): t0 + 351 * S} and w.hit["again"] == 1, (w.from_, w.hit)
        for second in (964, 965, 966):
            await at(again, clock2, t0 + second * S)
            assert w.hit is not None, second
        await at(again, clock2, t0 + 967 * S)
        assert w.hit is None and "最后一次在 BTC 5 分钟吃单是 23:25:50" in notes(again, "auto")[0]
        await W.finish(again)
    # ...and a lift is kept: the next controller finds no stop, and stops for nothing of before it
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder, "bot.sqlite3"))
        ctl, api, clock, feed, t0 = await stopped(db=db, **{KEY: "1"})
        for second in (76, 77):
            await at(ctl, clock, t0 + second * S)
            assert ctl.watch.hit is not None, second
        await at(ctl, clock, t0 + 78 * S)
        assert ctl.watch.hit is None and "之后连续 1 分钟没有再吃" in notes(ctl, "auto")[0]
        await W.finish(ctl)
        again, clock2 = W.restarted(db, t0 + 90 * S, api, feed, **{**AUTO, KEY: "1"})
        await place(again)
        for second in (90, 91, 92):
            await at(again, clock2, t0 + second * S)
        assert again.watch.hit is None and notes(again) == [], "the take that stopped the card a minute and a half ago is read again, and is nothing"
        await W.finish(again)


async def every_address() -> None:
    """Several addresses: the count is from the last take of any of them, and each one's list must have been read — one not answered keeps
    the stop, however quiet the others are."""
    both = {**AUTO, "PREOPEN_BTC5_WATCH_ADDRESSES": f"{WHO},{ALSO}"}
    ctl, api, clock, feed, t0 = await stopped(**both)
    w = ctl.watch
    feed.add(ALSO, slug(2), t0 + 200 * S)
    await at(ctl, clock, t0 + 202 * S)
    assert (w.hit["address"], w.hit["again"], w.hit["last"]) == (WHO, 1, t0 + 200 * S)
    for second in (617, 618, 619, 814, 815):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    await at(ctl, clock, t0 + 816 * S)
    assert w.hit is None and w.since == {WHO: t0 + 201 * S, ALSO: t0 + 201 * S}
    await W.finish(ctl)
    ctl, api, clock, feed, t0 = await stopped(**both)
    w = ctl.watch
    await at(ctl, clock, t0 + 6 * S)
    feed.down_for[ALSO] = m.RemoteError("HTTP 502: bad gateway")
    for second in (617, 618, 619, 1500):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None and w.quiet(clock.ms) == (t0 + 2 * S, t0 + 2 * S), second
    assert set(w.errors) == {one(ALSO)} and w.polled[one(WHO)] == t0 + 1500 * S
    del feed.down_for[ALSO]
    await at(ctl, clock, t0 + 1501 * S)
    await at(ctl, clock, t0 + 1502 * S)
    assert w.hit is None
    await W.finish(ctl)
    # an address added while stopped is watched from then: known quiet from there
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    await at(ctl, clock, t0 + 500 * S)
    env_of(ctl, PREOPEN_BTC5_WATCH_ADDRESSES=f"{WHO},{THIRD}")
    await at(ctl, clock, t0 + 501 * S)
    assert w.from_[one(THIRD)] == t0 + 501 * S and w.quiet(clock.ms) == (t0 + 501 * S, t0 + 501 * S)
    for second in (617, 618, 619, 1115, 1116):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    await at(ctl, clock, t0 + 1117 * S)
    assert w.hit is None
    await W.finish(ctl)
    # the addresses emptied while stopped: nobody is watched, and nothing more can be taken by anyone watched — lifted ten minutes after the last take
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    env_of(ctl, PREOPEN_BTC5_WATCH_ADDRESSES="")
    await at(ctl, clock, t0 + 601 * S)
    assert w.hit is not None and w.quiet(clock.ms) == (t0 + 2 * S, t0 + 601 * S) and not w.began
    await at(ctl, clock, t0 + 602 * S)
    assert w.hit is None and len(notes(ctl, "auto")) == 1
    await W.finish(ctl)


async def told_till_a_chat_takes_it() -> None:
    """The lift's notice, when no chat took it: said again every thirty seconds till one does — or till the card is stopped again (that
    stop's notice says where things are)."""
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    tries: list = []
    ctl.owner.live_notify = lambda text, key="", **kw: bool(tries.append((key, text)))
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and len(tries) == 1 and w.lifted == (tries[0][1], tries[0][0]) and tries[0][0] == f"preopen:watch:auto:{t0 + 618 * S}"
    await at(ctl, clock, t0 + 619 * S)
    assert len(tries) == 1, "not at every turn"
    w.tell_tried -= p.WATCH_TELL_AGAIN_S
    await at(ctl, clock, t0 + 620 * S)
    assert len(tries) == 2 and tries[1] == tries[0] and w.lifted is not None
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    w.tell_tried -= p.WATCH_TELL_AGAIN_S
    await at(ctl, clock, t0 + 621 * S)
    assert w.lifted is None and ctl.told[-1] == tries[0]
    w.tell_tried -= p.WATCH_TELL_AGAIN_S
    await at(ctl, clock, t0 + 622 * S)
    assert len(notes(ctl, "auto")) == 1, "told once"
    await W.finish(ctl)
    # stopped again before a chat took it: dropped
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.owner.live_notify = lambda text, key="", **kw: False
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and w.lifted is not None
    await W.read_back(ctl, clock)
    await place(ctl)
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    feed.add(WHO, slug(3), t0 + 619 * S)
    await at(ctl, clock, t0 + 620 * S)
    assert w.hit is not None and w.lifted is None and [key.split(":")[2] for key, _ in ctl.told[1:]] == ["stop"], ctl.told
    await W.finish(ctl)


async def new_protocol_unjudged() -> None:
    """Predict's new protocol names a match's market by id alone. One whose market is never found is given up after two minutes — it may
    have been a take in the card's rounds: nothing is known quiet up to it. While one still waits for its market, nothing is known at all."""
    ctl, api, clock, feed = await W.book(rounds=8, **AUTO, PREOPEN_PREDICT_PROTOCOL="on")
    w = ctl.watch
    if not ctl.v2_reads():
        ctl.v2_reads = lambda: True
    t0 = clock.ms
    await step(ctl)
    assert set(w.began) == {one(WHO), new(WHO)}
    feed.add(WHO, slug(0), t0 + 2 * S)
    await at(ctl, clock, t0 + 5 * S)
    assert w.hit is not None
    feed.markets["777"] = m.RemoteError("HTTP 500: x")  # a market that cannot be looked up
    feed.add_new(WHO, "777", t0 + 300 * S)
    await at(ctl, clock, t0 + 302 * S)
    assert len(w.owing[new(WHO)]) == 1 and w.quiet(clock.ms) is None
    assert w.auto_words(clock.ms) == "它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（它的成交记录现在没读全，读全以前不会自动恢复）"
    for key in list(w.owing[new(WHO)]):
        w.owing[new(WHO)][key][1] -= p.WATCH_OWING_S  # (two minutes without its market: given up)
    await at(ctl, clock, t0 + 303 * S)
    assert not w.owing[new(WHO)] and w.unsure == t0 + 300 * S and w.lost[new(WHO)][0] == 1
    assert w.quiet(clock.ms)[0] == t0 + 300 * S, w.quiet(clock.ms)
    for second in (617, 618, 619, 914, 915):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    await at(ctl, clock, t0 + 916 * S)
    assert w.hit is None
    await W.finish(ctl)


async def outlasted(db: str = "", **env):
    """A stop that outlasted every round quoted when it began: one round resting, every round withdrawn (the reach as it comes, 全部撤掉),
    the rounds Predict lists meanwhile not quoted — no record of the card's is left to come back. Two seconds before it lifts by itself."""
    ctl, api, clock, feed = await W.book(rounds=1, db=db, **{**W.ON, KEY: "10", **env})
    w, t0 = ctl.watch, clock.ms
    feed.add(WHO, "another-market", t0 - 60 * S)  # (Predict knows the address)
    await step(ctl)
    feed.add(WHO, slug(0), t0 + 2 * S)
    await at(ctl, clock, t0 + 5 * S)
    assert w.hit is not None and w.every_round()
    for _ in range(3):
        ctl.check_watch(clock.ms)
        await W.aside(ctl)
    assert resting(ctl, 0) == 0
    for k in range(1, 6):
        api.markets[str(300 + k)] = TP.market(at=START + k * 300 * S, mid=300 + k, minutes=5)
    clock.ms = t0 + 300 * S
    assert await place(ctl) == 0, "stopped: none of the rounds listed meanwhile is quoted"
    for second in (300, 616, 617):
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    return ctl, api, clock, feed, t0


async def taken_before_the_lift_listed_after() -> None:
    """The independent review, 01-02 (reproduced on this tree): a take of six seconds before the lift, listed by Predict a second after it
    and read before the discovery's next pass, with no record of the card's left to come back — the stop had outlasted every round
    quoted when it began. Nothing rested, nothing was queued, nothing was "about to be quoted again" by any record: passed by for good,
    and the discovery quoted the rounds at once. Now: for a minute from a lift by itself any take, and for ten minutes one that executed
    before it, stops the card again wherever a round it reaches is about to be quoted (Controller.watch_coming)."""
    ctl, api, clock, feed, t0 = await outlasted()
    w = ctl.watch
    feed.add(WHO, slug(2), t0 + 612 * S, listed=t0 + 619 * S)
    await at(ctl, clock, t0 + 618 * S)
    assert w.hit is None and w.lift_at == t0 + 618 * S == ctl.ledger.kept(p.WATCH_KEY)["lift"]
    assert not ctl.watch_armed(clock.ms, {START + 600 * S}), "no record of the card's rests or is on its way: the old rule passed such a take by"
    assert ctl.watch_coming(clock.ms, ()) and ctl.watch_starts()[0] == START + 300 * S, "the rounds it will quote at its next pass"
    await at(ctl, clock, t0 + 619 * S)
    assert w.hit is not None and (w.hit["executed"], w.hit["at"]) == (t0 + 612 * S, t0 + 619 * S) and w.spared == [0, 0], (w.hit, w.spared)
    assert w.lift_at == 0 and "lift" not in ctl.ledger.kept(p.WATCH_KEY) and len(notes(ctl, "stop")) == 2, "the lift is history"
    assert await place(ctl) == 0 and [resting(ctl, k) for k in range(6)] == [0] * 6, "stopped again: nothing is quoted"
    await W.finish(ctl)
    # ...one it took after the lift, within the minute — the rounds are on their way back, none of them with a record yet
    ctl, api, clock, feed, t0 = await outlasted()
    w = ctl.watch
    await at(ctl, clock, t0 + 618 * S)
    assert w.hit is None
    feed.add(WHO, slug(3), t0 + 650 * S, listed=t0 + 652 * S)
    await at(ctl, clock, t0 + 652 * S)
    assert w.hit is not None and w.hit["executed"] == t0 + 650 * S and w.spared == [0, 0]
    await W.finish(ctl)
    # ...a minute on: as it ever was — nothing of the card's near, no stop for it (the discovery has long quoted them by then: a pass
    # every few seconds — here it made none)
    ctl, api, clock, feed, t0 = await outlasted()
    w = ctl.watch
    await at(ctl, clock, t0 + 618 * S)
    late = t0 + 618 * S + p.WATCH_LIFT_ARM_MS + S
    feed.add(WHO, slug(3), late, listed=late + 2 * S)
    await at(ctl, clock, late + 2 * S)
    assert w.hit is None and w.spared == [1, late] and w.lift_at == t0 + 618 * S, (w.hit, w.spared)
    await W.finish(ctl)
    # ...but one of before the lift, whenever it is read (here by the read of what is older than a poll's own span, 83 s after it executed)
    ctl, api, clock, feed, t0 = await outlasted()
    w = ctl.watch
    await at(ctl, clock, t0 + 618 * S)
    feed.add(WHO, slug(4), t0 + 617 * S, listed=t0 + 700 * S)
    await at(ctl, clock, t0 + 699 * S)
    assert w.hit is None
    w.deep_at.pop(one(WHO), None)
    await at(ctl, clock, t0 + 700 * S)
    assert w.hit is not None and (w.hit["executed"], w.hit["at"]) == (t0 + 617 * S, t0 + 700 * S), w.hit
    await W.finish(ctl)
    # ...ten minutes on the lift's moment is let go: nothing of before it is read any more
    ctl, api, clock, feed, t0 = await outlasted()
    w = ctl.watch
    await at(ctl, clock, t0 + 618 * S)
    far = t0 + 618 * S + p.WATCH_LIFT_KEEP_MS + S
    feed.add(WHO, slug(3), far, listed=far + 2 * S)
    await at(ctl, clock, far + 2 * S)
    assert w.hit is None and w.spared == [1, far] and w.lift_at == 0 and "lift" not in ctl.ledger.kept(p.WATCH_KEY)
    await W.finish(ctl)
    # a controller made anew in the seconds after the lift (a setting saved, a redeploy): it reads the same lists — and knows of the lift
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder, "bot.sqlite3"))
        ctl, api, clock, feed, t0 = await outlasted(db=db)
        feed.add(WHO, slug(2), t0 + 612 * S, listed=t0 + 621 * S)
        await at(ctl, clock, t0 + 618 * S)
        assert ctl.watch.hit is None
        await W.finish(ctl)
        again, clock2 = W.restarted(db, t0 + 620 * S, api, feed, **{**W.ON, KEY: "10"})
        w = again.watch
        assert w.hit is None and w.lift_at == t0 + 618 * S
        await at(again, clock2, t0 + 620 * S)
        assert w.hit is None and not again.watch_armed(clock2.ms, {START + 600 * S})
        await at(again, clock2, t0 + 621 * S)
        assert w.hit is not None and w.hit["executed"] == t0 + 612 * S and len(notes(again, "stop")) == 1
        await W.finish(again)
    # with the switch's minutes never set nothing of this is there: a take with nothing near is passed by, as on the live bot
    ctl, api, clock, feed = await W.book(rounds=0, **W.ON)
    w, t0 = ctl.watch, clock.ms
    await step(ctl)
    assert ctl.watch_coming(clock.ms, ()), "rounds it would quote once Predict lists them — and no lift by itself behind it: not asked"
    feed.add(WHO, slug(3), t0 + 2 * S, listed=t0 + 4 * S)
    await at(ctl, clock, t0 + 4 * S)
    assert w.hit is None and w.spared == [1, t0 + 2 * S] and w.lift_at == 0 and set(ctl.ledger.kept(p.WATCH_KEY)) == {"hit", "since", "lags"}
    await W.finish(ctl)


async def what_comes_back() -> None:
    """The lift's notice says what comes back as things are at that moment (the independent review, 01-02: 按设置重新挂 was said with the
    whole mode paused — nothing was quoted). And where nothing is about to be quoted, a take just after the lift touches nothing."""
    tail = "到那时它再在 BTC 5 分钟吃单，会再停"
    # the mode paused by the owner
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.manual_pause = True
    await ctl.cancel_many(ctl.due(clock.ms), "管理员暂停开盘前模式", free=True, patient=False)
    for second in (300, 617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and len(notes(ctl, "auto")) == 1
    assert notes(ctl, "auto")[0].endswith(f"停了 10 分 13 秒。不过 BTC 5 分钟现在不挂：本模式已手动暂停（/preopen resume 恢复）。这一条解除以后才按设置重新挂；{tail}"), notes(ctl, "auto")[0]
    assert "重新挂上" not in notes(ctl, "auto")[0] and [resting(ctl, k) for k in range(8)] == [0] * 8
    assert not ctl.watch_coming(clock.ms, ())
    feed.add(WHO, slug(3), t0 + 640 * S, listed=t0 + 643 * S)
    await at(ctl, clock, t0 + 643 * S)
    assert w.hit is None and w.spared == [1, t0 + 640 * S], "paused: a take touches nothing — no stop to outlast the pause"
    await W.finish(ctl)
    # no round of the card looked for (the weekend's pause, the hours switched off)
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.settings = dataclasses.replace(ctl.settings, off_hours=((0, 1440),))
    assert ctl.watch_starts() == [] and not ctl.watch_coming(clock.ms, ())
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and notes(ctl, "auto")[0].endswith(
        f"不过 BTC 5 分钟眼下没有要挂的场次（周末不挂、指定时间段不挂这些照旧），到有场次要挂的时候按设置挂；{tail}"), notes(ctl, "auto")[0]
    await W.finish(ctl)
    # the card at its own loss line for the day
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.card_stops["BTC-5M"] = {"line": 500.0}
    ctl.card_stop_until["BTC-5M"] = START + 86_400 * S
    assert ctl.card_stopped("BTC-5M", ctl.watch_starts()[0]) and "不再挂这张卡" in ctl.card_stop_text("BTC-5M")
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.hit is None and notes(ctl, "auto")[0].endswith(
        f"不过 {ctl.card_stop_text('BTC-5M')}；明天开场的场次按设置挂。它再在 BTC 5 分钟吃单，会再停"), notes(ctl, "auto")[0]
    assert not ctl.watch_coming(clock.ms, ())
    await W.finish(ctl)
    # ...and as things mostly are: the rounds withdrawn come back (lifted_after_the_quiet has the words whole)
    ctl, api, clock, feed, t0 = await stopped()
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert notes(ctl, "auto")[0].endswith(f"。{AGAIN}。它再在 BTC 5 分钟吃单，会再停") and ctl.watch_coming(clock.ms, ())
    await W.finish(ctl)


async def owed_and_let_go() -> None:
    """What a lift by itself leaves owed — its notice, when no chat took it — is kept with the ledger: the controller after this one says
    it. Let go, and out of what is kept, once it is no longer to be told."""
    with tempfile.TemporaryDirectory() as folder:
        db = str(pathlib.Path(folder, "bot.sqlite3"))
        ctl, api, clock, feed, t0 = await stopped(db=db)
        ctl.owner.live_notify = lambda text, key="", **kw: False
        for second in (617, 618):
            await at(ctl, clock, t0 + second * S)
        owed = ctl.watch.lifted
        assert ctl.watch.hit is None and owed is not None and ctl.ledger.kept(p.WATCH_KEY)["lifted"] == list(owed)
        await W.finish(ctl)
        again, clock2 = W.restarted(db, t0 + 630 * S, api, feed, **AUTO)
        w = again.watch
        assert w.hit is None and w.lifted == owed and again.told == []
        await at(again, clock2, t0 + 630 * S)
        assert again.told == [], "in its turn: thirty seconds from the start"
        w.tell_tried -= p.WATCH_TELL_AGAIN_S
        await at(again, clock2, t0 + 631 * S)
        assert again.told == [(owed[1], owed[0])] and w.lifted is None and "lifted" not in again.ledger.kept(p.WATCH_KEY)
        await W.finish(again)
    # the card no longer among those quoted while the notice waits: nothing is said of it later
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    ctl.owner.live_notify = lambda text, key="", **kw: False
    for second in (617, 618):
        await at(ctl, clock, t0 + second * S)
    assert w.lifted is not None and "lifted" in ctl.ledger.kept(p.WATCH_KEY)
    ctl.settings = dataclasses.replace(ctl.settings, markets=tuple(k for k in ctl.settings.markets if k != "BTC-5M"))
    assert not w.quoted()
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    w.tell_tried -= p.WATCH_TELL_AGAIN_S
    await at(ctl, clock, t0 + 619 * S)
    assert w.lifted is None and "lifted" not in ctl.ledger.kept(p.WATCH_KEY) and notes(ctl, "auto") == []
    await W.finish(ctl)


async def never_judged_is_not_quiet() -> None:
    """What was never judged is not known quiet (the independent review, 01-02): a new-protocol match still waiting for its market when
    its list is let go, and what a read of the older matches left unread (more than six pages of them)."""
    ctl, api, clock, feed = await W.book(rounds=8, **AUTO, PREOPEN_PREDICT_PROTOCOL="on")
    w = ctl.watch
    if not ctl.v2_reads():
        ctl.v2_reads = lambda: True
    t0 = clock.ms
    await step(ctl)
    feed.add(WHO, slug(0), t0 + 2 * S)
    await at(ctl, clock, t0 + 5 * S)
    assert w.hit is not None
    feed.markets["777"] = m.RemoteError("HTTP 500: x")  # a market that cannot be looked up
    feed.add_new(WHO, "777", t0 + 300 * S)
    await at(ctl, clock, t0 + 302 * S)
    assert len(w.owing[new(WHO)]) == 1 and w.quiet(clock.ms) is None and w.unsure == 0
    ctl.v2_reads = lambda: False  # the new protocol's reads switched off: its list is no longer asked for
    await at(ctl, clock, t0 + 303 * S)
    assert set(w.began) == {one(WHO)} and new(WHO) not in w.owing and w.unsure == t0 + 300 * S, (w.began, w.unsure)
    assert w.quiet(clock.ms)[0] == t0 + 300 * S, w.quiet(clock.ms)
    for second in (617, 618, 619, 914, 915):  # (without it: lifted at 618 — the match was forgotten with its list)
        await at(ctl, clock, t0 + second * S)
        assert w.hit is not None, second
    await at(ctl, clock, t0 + 916 * S)
    assert w.hit is None
    await W.finish(ctl)
    # the read of what is older than a poll's own span, cut short
    ctl, api, clock, feed, t0 = await stopped()
    w = ctl.watch
    per = p.WATCH_PAGE * p.WATCH_PAGES
    await at(ctl, clock, t0 + 200 * S)
    for _ in range(per + 50):
        feed.add(WHO, "another-market", t0 + 150 * S, listed=t0 + 201 * S)
    w.deep_at.pop(one(WHO), None)
    asked = len(feed.asked)
    await at(ctl, clock, t0 + 201 * S)
    assert len(feed.queries(asked, older=True)) == p.WATCH_PAGES and not w.over, "six pages of the older ones, and more left"
    assert w.unsure == t0 + 185 * S and w.quiet(clock.ms) == (t0 + 185 * S, t0 + 185 * S), (w.unsure, w.quiet(clock.ms))
    # (those it did read were seen 50 s after they executed: every poll reads two minutes back from now on — the next one's own span
    # holds them all, and says so itself: left_unread_is_not_quiet)
    assert w.overlap_ms() == p.WATCH_OVERLAP_MAX_MS
    await at(ctl, clock, t0 + 202 * S)
    assert w.over == {one(WHO): per} and w.unsure == t0 + 202 * S and w.hit is not None, (w.over, w.unsure)
    await W.finish(ctl)


async def the_bot() -> None:
    """The bot: the setting saved on the page is taken over at once with the mode as it is; /preopen and /live resume say what lifts the
    stop; the page's copy carries it."""
    r = W.TR["make_bot"](PREOPEN_15M="on", PREOPEN_DB=":memory:", PREOPEN_MARKETS="btc,btc5", **W.TEN)
    await r.live_prepare()
    ctl = r.preopen = p.Controller(r)
    now = r.market.now_ms()

    def page() -> dict:
        r.__dict__.pop("preopen_page_held", None)
        return r.preopen_page()
    W.tripped(ctl, now)
    assert "auto" not in page()["watch"]["stopped"]
    got = r.control_set({KEY: "10"})
    assert got == {"ok": True, "message": "已保存并生效：PREOPEN_BTC5_WATCH_RESUME_MINUTES=10（原 0）"}, got
    await W.applied()
    assert r.preopen is ctl and ctl.watch.resume_ms() == 600_000 and ctl.watch.hit is not None, "the mode as it is: nothing started again"
    auto = page()["watch"]["stopped"]["auto"]
    assert auto.startswith("它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（"), auto
    json.dumps(r.control_payload()["preopen"]["watch"])
    shown = {x["key"]: x for x in r.control_payload()["settings"]}
    assert shown[KEY]["value"] == "10" and shown[KEY]["label"] == "BTC 5 分钟：它多少分钟没再吃单就自动恢复"
    reply = await r.cmd_live(m.Request("/live", ["resume"], 1, 0, 1))
    assert reply == (f"▶️ 真实交易已恢复：满足条件的建议会重新下单；开盘前预挂的 BTC 5 分钟仍停着：盯的地址 0xabab…abab {p.hms(now)} 出现，"
                     "BTC 5 分钟停到它 10 分钟没再吃单或手动恢复（恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume）。"), reply
    reply = await r.cmd_preopen(m.Request("/preopen", [], 1, 0, 1))
    assert "。它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（" in reply and "；手动恢复：控制台“待处理”里点“恢复 BTC 5 分钟”，或发 /preopen resume\n" in reply, reply
    for bad in ("-1", "1441", "abc"):
        got = r.control_set({KEY: bad})
        assert not got["ok"] and "0～1440 的整数（0 = 不自动恢复）" in got["message"] and ctl.watch.resume_ms() == 600_000, got
    assert r.control_set({KEY: "0"})["ok"]
    await W.applied()
    assert r.preopen is ctl and ctl.watch.resume_ms() == 0 and "auto" not in page()["watch"]["stopped"]
    # the owner's own button lifts it as ever
    got = await r.control_action({"action": "watch_resume"})
    assert got["ok"] and got["message"].startswith("▶️ BTC 5 分钟“指定地址出现就停”已恢复（"), got
    ctl.ledger.close()
    r.store.close()


PAGE = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForSelector('#livelines .k', { timeout: 15000 });
  const r = { errors };
  const item = '#exlist .ex.bad:has-text("BTC 5 分钟预挂停着")';
  r.why = await page.$eval(item, d => d.querySelector('.why').textContent);
  r.fits = await page.$eval(item, d => d.getBoundingClientRect().right <= innerWidth + 1 && d.scrollWidth <= d.clientWidth + 1);
  r.button = await page.$eval(item, d => d.querySelector('button').textContent);
  // the setting itself, in the card's own group after the watch's other three: its label, what it is now, its presets — 0 named
  await page.click('#gtabs .gtab[data-tab="预挂5"]');
  const card = '#cards .set[data-key="PREOPEN_BTC5_WATCH_RESUME_MINUTES"]';
  await page.waitForSelector(card, { timeout: 8000 });
  r.label = await page.textContent(card + ' > .ttl > b');
  r.now = await page.textContent(card + ' .ttl .now > b');
  r.opts = await page.$$eval(card + ' .opts button.opt', els => els.map(e => [e.dataset.v, e.textContent, e.classList.contains('sel')]));
  r.order = await page.$$eval('#cards .set', els => els.map(e => e.dataset.key).filter(k => /^PREOPEN_BTC5_WATCH/.test(k)));
  console.log(JSON.stringify(r));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def the_page() -> None:
    """The control page on a phone: the stop among what waits for the owner says what lifts it by itself, beside the button that lifts it now."""
    node = shutil.which("node")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True) if node else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    r = W.TR["make_bot"](PREOPEN_15M="on", PREOPEN_DB=":memory:", PREOPEN_MARKETS="btc,btc5", WEB_CONTROL_KEY=key, **{**W.ON, KEY: "10"})
    await r.live_prepare()
    ctl = r.preopen = p.Controller(r)
    now = r.market.now_ms()
    hit = W.tripped(ctl, now)
    web = m.WebServer(r, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(PAGE, encoding="utf-8")
            r.__dict__.pop("preopen_page_held", None)
            proc = await asyncio.create_subprocess_exec(node, str(script), f"http://127.0.0.1:{port}/p/{token}/control", key,
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 150)
            seen = json.loads(out.decode().strip().splitlines()[-1])
    finally:
        await web.stop()
        ctl.ledger.close()
        r.store.close()
    assert "failed" not in seen and not seen["errors"], seen
    words = ctl.watch.took_words(hit, now)
    head = f"{WHO}｜{words}｜之后没有再看到它在 BTC 5 分钟吃单｜全部场次不挂｜它连续 10 分钟没再在 BTC 5 分钟吃单就自动恢复（"
    assert seen["why"].startswith(head) and seen["why"].endswith("），也可以现在点恢复（别的卡不受影响）"), seen["why"]
    assert seen["fits"] and seen["button"] == "恢复 BTC 5 分钟", seen
    assert seen["label"] == "BTC 5 分钟：它多少分钟没再吃单就自动恢复" and seen["order"] == [
        "PREOPEN_BTC5_WATCH", "PREOPEN_BTC5_WATCH_ADDRESSES", "PREOPEN_BTC5_WATCH_MINUTES", "PREOPEN_BTC5_WATCH_RESUME_MINUTES"], seen
    assert seen["opts"][0][:2] == ["0", "0 分钟（不自动恢复）"] and ["10", "10 分钟", True] in seen["opts"] and "10 分钟" in seen["now"], (seen["opts"], seen["now"])
    print("browser ok")


async def main() -> None:
    the_setting()
    for case in (lifted_after_the_quiet, back_before_requoted, each_take_begins_it_anew, unset_it_is_the_owners, unanswered_is_not_quiet, left_unread_is_not_quiet,
                 across_a_new_start, every_address, told_till_a_chat_takes_it, new_protocol_unjudged, taken_before_the_lift_listed_after, what_comes_back,
                 owed_and_let_go, never_judged_is_not_quiet, the_bot, the_page):
        await case()
    print("PREOPEN_WATCH_AUTO_OK")


if __name__ == "__main__":
    asyncio.run(main())
