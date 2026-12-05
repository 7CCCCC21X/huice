"""1.155.13 — the owner, at BTC 5-minute's cancel time on the control page (10 s, 6 typed; its signed expiry 5 s, 3 typed; neither
saved): "这个撤单时间 如果要设置成开始前3秒 设置不了 / 优化下"; then, of Predict's two minutes: "比如18:00开始的市场 我18:01撤单 / 签名的等于提前1秒".

- The bounds: a signed expiry 1～600 s before the start (was 5～600), the cancel a second or more before it (was 5): 3 and 2, 2 and 1 —
  every card's and each card's own alike; 0, and a cancel at or under the expiry, still refused.
- Refused in words that say which to save first (the page saves one setting at a time, each against the others in force), short
  enough that clean_error keeps them whole (280 characters: the old sentence about every pre-open bound was cut).
- The page: the cancel saved first is refused and changes nothing; the expiry first, then the cancel, goes; the owner's 6 and 3 go
  in either order; the presets have 3 / 5 and 1 / 2, the entry cut-off's no longer 90 / 120 (nearer than Predict takes). In a
  browser (skipped without Node's Playwright), on a phone: BTC 5-minute's group as the owner had it, its 3 clicked first — the
  refusal shown whole, nothing saved; then 2 and 3 — both saved, the page says so.
- A window timed 3 / 2: its cancel at start − 3 s, its signature start − 2 s, asked again until then, read after it as any other.
- Predict's two minutes (HTTP 400 "expiry is too soon"): no window quoted nearer its start than its signed expiry and 125 s, whatever
  the entry cut-off says nearer (entry_cutoff; the status says why); an order with under 121 s left to its signature is not sent.

Run: python tests/test_preopen_short_timing.py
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

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW
BASE = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64}
OWNER = {"PREOPEN_BTC5_CANCEL_SECONDS": "10", "PREOPEN_BTC5_EXPIRY_SECONDS": "5"}  # the owner's screenshot: BTC 5-minute's 10 s and 5 s


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def refused(**env) -> str:
    try:
        m.Config.from_env({**BASE, **env})
    except ValueError as error:
        return str(error)
    raise AssertionError(env)


def timing(key: str = "BTC-5M", **env) -> tuple:
    t = m.Config.from_env({**BASE, **env}).preopen.timing(key)
    return t.cancel_seconds, t.expiry_seconds, t.entry_seconds, t.entry_cutoff


def the_bounds() -> None:
    assert (m.PREOPEN_EXPIRY_MIN, m.PREOPEN_CANCEL_GAP, m.PREOPEN_MIN_LIFE_S) == (1, 1, 125)
    # every card's: 3 and 2, 2 and 1
    assert timing("BTC-15M", PREOPEN_CANCEL_SECONDS="3", PREOPEN_EXPIRY_SECONDS="2") == (3, 2, 180, 180)
    assert timing("BTC-15M", PREOPEN_CANCEL_SECONDS="2", PREOPEN_EXPIRY_SECONDS="1") == (2, 1, 180, 180)
    # each card's own alike, and that card's alone
    for key, stem, name, _ in m.PREOPEN_OWN:
        own = {f"PREOPEN_{stem}_CANCEL_SECONDS": "3", f"PREOPEN_{stem}_EXPIRY_SECONDS": "2"}
        assert timing(key, **own) == (3, 2, 180, 180), name
        assert timing("BTC-1H", **own) == (20, 10, 180, 180), name
    # from the owner's 10 / 5: the typed 6 and 3, each with the other as it is; 3 s once the expiry is 2 or 1
    assert timing(**{**OWNER, "PREOPEN_BTC5_EXPIRY_SECONDS": "3"}) == (10, 3, 180, 180)
    assert timing(**{**OWNER, "PREOPEN_BTC5_CANCEL_SECONDS": "6"}) == (6, 5, 180, 180)
    assert timing(**{**OWNER, "PREOPEN_BTC5_CANCEL_SECONDS": "3", "PREOPEN_BTC5_EXPIRY_SECONDS": "1"}) == (3, 1, 180, 180)
    # refused in words that say which to save first
    said = refused(**{**OWNER, "PREOPEN_BTC5_CANCEL_SECONDS": "3"})
    assert said.startswith("BTC 5 分钟自己的预挂时间（PREOPEN_BTC5_*") and "现在撤单 3、到期 5" in said, said
    assert "想撤得更晚：先把签名到期改成 2 或更小并保存，再保存撤单" in said and "先把撤单改成 6 或更大并保存，再保存签名到期" in said, said
    said = refused(PREOPEN_ETH5_EXPIRY_SECONDS="20")  # at every card's cancel of 20
    assert said.startswith("ETH 5 分钟自己的预挂时间（PREOPEN_ETH5_*") and "现在撤单 20、到期 20" in said and "先把撤单改成 21 或更大" in said, said
    said = refused(PREOPEN_CANCEL_SECONDS="10")  # at every card's expiry of 10
    assert said.startswith("所有卡的预挂时间") and "现在撤单 10、到期 10" in said and "先把签名到期改成 9 或更小" in said, said
    assert "“签名开场前几秒到期”要 1～600 秒，现在是 0" in refused(PREOPEN_EXPIRY_SECONDS="0")
    assert "“签名开场前几秒到期”要 1～600 秒，现在是 601" in refused(PREOPEN_EXPIRY_SECONDS="601", PREOPEN_CANCEL_SECONDS="900", PREOPEN_ENTRY_SECONDS="3600")
    assert "“开场前几秒撤单”要 2～900 秒，现在是 1" in refused(PREOPEN_CANCEL_SECONDS="1", PREOPEN_EXPIRY_SECONDS="1")
    said = refused(PREOPEN_BTC5_CANCEL_SECONDS="150")
    assert "现在是撤单 150、到期 10、新挂截止 180 秒" in said and "先把新挂截止改成 210 或更大并保存" in said, said
    assert "不能是负数" in refused(PREOPEN_BNB5_EXPIRY_SECONDS="-1")
    assert "只挂 3～1440 分钟内开始的场次，现在是 2 分钟" in refused(PREOPEN_BNB15_AHEAD_MINUTES="2")
    for env in ({"PREOPEN_BNB15_CANCEL_SECONDS": "3", "PREOPEN_BNB15_EXPIRY_SECONDS": "600"}, {"PREOPEN_CANCEL_SECONDS": "100", "PREOPEN_EXPIRY_SECONDS": "600"},
                {"PREOPEN_BNB15_CANCEL_SECONDS": "900", "PREOPEN_BNB15_EXPIRY_SECONDS": "10"}):
        said = refused(**env)
        assert m.clean_error(said) == said, ("said whole: clean_error keeps 280 characters", len(said), said)
    # Predict's two minutes: the cut-off in force — as set where that is further (the default), else the signature and 125 s
    assert m.Config.from_env(BASE).preopen.entry_cutoff == 180
    assert timing(**{**OWNER, "PREOPEN_BTC5_ENTRY_SECONDS": "120"}) == (10, 5, 120, 130)
    assert timing("BTC-15M", PREOPEN_CANCEL_SECONDS="3", PREOPEN_EXPIRY_SECONDS="2", PREOPEN_ENTRY_SECONDS="63") == (3, 2, 63, 127)
    assert timing("BTC-15M", PREOPEN_CANCEL_SECONDS="300", PREOPEN_EXPIRY_SECONDS="200", PREOPEN_ENTRY_SECONDS="360") == (300, 200, 360, 360)
    print("bounds ok")


def bot(**env):
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", **BASE, **env}),
                 m.Store(":memory:"), FM(NOW), None)


def the_page() -> None:
    b = bot(**OWNER)
    now = lambda: (b.config.preopen.timing("BTC-5M").cancel_seconds, b.config.preopen.timing("BTC-5M").expiry_seconds)
    assert now() == (10, 5)
    # the cancel first: refused, the way out said, nothing saved
    no = b.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "3"})
    assert not no["ok"] and "先把签名到期改成 2 或更小并保存，再保存撤单" in no["message"] and now() == (10, 5) and b.store.get("control:env") is None, no
    # the expiry first, then the cancel: both go
    yes = b.control_set({"PREOPEN_BTC5_EXPIRY_SECONDS": "2"})
    assert yes["ok"] and now() == (10, 2) and "PREOPEN_BTC5_EXPIRY_SECONDS=2（原 5）" in yes["message"], yes
    yes = b.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "3"})
    assert yes["ok"] and now() == (3, 2) and "PREOPEN_BTC5_CANCEL_SECONDS=3（原 10）" in yes["message"], yes
    assert b.store.get("control:env") == {"PREOPEN_BTC5_EXPIRY_SECONDS": "2", "PREOPEN_BTC5_CANCEL_SECONDS": "3"}
    b.store.close()
    # the owner's typed 6 and 3, from 10 / 5: either first
    for order in ((("PREOPEN_BTC5_CANCEL_SECONDS", "6"), ("PREOPEN_BTC5_EXPIRY_SECONDS", "3")),
                  (("PREOPEN_BTC5_EXPIRY_SECONDS", "3"), ("PREOPEN_BTC5_CANCEL_SECONDS", "6"))):
        b = bot(**OWNER)
        for key, value in order:
            assert b.control_set({key: value})["ok"], (order, key)
        assert (b.config.preopen.timing("BTC-5M").cancel_seconds, b.config.preopen.timing("BTC-5M").expiry_seconds) == (6, 3), order
        b.store.close()
    # the presets: 3 / 5 for the cancel, 1 / 2 for the expiry; no entry cut-off nearer than Predict takes (90, 120 were)
    forms, hints = m.CONTROL_FORMS, {k: h for k, _, h in m.CONTROL_KEYS}
    stems = [stem for _, stem, _, _ in m.PREOPEN_OWN]
    assert {"3", "5"} <= set(forms["PREOPEN_CANCEL_SECONDS"]["presets"]) and {"1", "2"} <= set(forms["PREOPEN_EXPIRY_SECONDS"]["presets"])
    for stem in stems:
        assert "3" in forms[f"PREOPEN_{stem}_CANCEL_SECONDS"]["presets"] and {"1", "2"} <= set(forms[f"PREOPEN_{stem}_EXPIRY_SECONDS"]["presets"]), stem
    for key in ("PREOPEN_ENTRY_SECONDS", *(f"PREOPEN_{stem}_ENTRY_SECONDS" for stem in stems)):
        assert all(v == "0" or int(v) >= m.PREOPEN_EXPIRY_MIN + m.PREOPEN_MIN_LIFE_S for v in forms[key]["presets"]), (key, forms[key]["presets"])
    # the hints: the bounds as they are now, and which to save first
    assert "先把下面“BTC 5 分钟：签名开场前几秒到期”改成 2 或 1 保存，再改这里" in hints["PREOPEN_BTC5_CANCEL_SECONDS"]
    assert "先把签名到期改成 2 或 1 保存，再改这里" in hints["PREOPEN_CANCEL_SECONDS"]
    for key in ("PREOPEN_EXPIRY_SECONDS", *(f"PREOPEN_{stem}_EXPIRY_SECONDS" for stem in stems)):
        assert "1～600" in hints[key] and "5～600" not in hints[key], key
    for key in ("PREOPEN_CANCEL_SECONDS", *(f"PREOPEN_{stem}_CANCEL_SECONDS" for stem in stems)):
        assert "多 1 秒" in hints[key] and "多 5 秒" not in hints[key], key
    for key in ("PREOPEN_ENTRY_SECONDS", *(f"PREOPEN_{stem}_ENTRY_SECONDS" for stem in stems)):
        assert "签名到期前 125 秒" in hints[key], key
    print("page ok")


CHECK = r"""
const { chromium } = require('playwright');
(async () => {
  const [url, key] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('dialog', d => d.accept());
  await page.addInitScript(k => sessionStorage.setItem('ctlkey', k), key);
  await page.goto(url);
  await page.waitForSelector('#gtabs .gtab', { timeout: 15000 });
  await page.click('#gtabs .gtab[data-tab="预挂5"]');
  const CK = 'PREOPEN_BTC5_CANCEL_SECONDS', EK = 'PREOPEN_BTC5_EXPIRY_SECONDS';
  const card = k => `#cards .set[data-key="${k}"]`;
  const now = k => page.$eval(card(k) + ' .ttl .now', e => e.textContent);
  const saved = k => page.waitForFunction(s => (document.querySelector(s + ' .ttl .now') || {}).textContent.includes('已保存'), card(k), { timeout: 8000 });
  const shown = () => page.$eval('#toast .msg', e => e.textContent);
  const r = { errors, before: [await now(CK), await now(EK)] };
  r.buttons = [await page.$$eval(card(CK) + ' .opts button.opt', els => els.map(e => e.textContent)),
               await page.$$eval(card(EK) + ' .opts button.opt', els => els.map(e => e.textContent))];
  // the owner's way: the cancel's 3 first, the signed expiry still 5
  await page.click(card(CK) + ' .opts button.opt[data-v="3"]');
  await page.waitForSelector('#toast:not([hidden]) .msg', { timeout: 8000 });
  r.refused = [await shown(), await page.$eval('#toast', e => e.className)];
  r.toastFits = await page.$eval('#toast', e => { const b = e.getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth && b.top >= 0 && b.bottom <= innerHeight; });
  r.unchanged = [await now(CK), await now(EK)];
  await page.click('#toast button.x');
  // as the refusal says: the expiry's 2, then the cancel's 3
  await page.click(card(EK) + ' .opts button.opt[data-v="2"]');
  await saved(EK);
  r.expiry = await shown();
  await page.click(card(CK) + ' .opts button.opt[data-v="3"]');
  await saved(CK);
  r.cancel = await shown();
  r.after = [await now(CK), await now(EK)];
  r.wide = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  console.log(JSON.stringify(r));
  await browser.close();
})().catch(e => { console.log(JSON.stringify({ failed: e.message })); process.exit(2); });
"""


async def browser_check() -> None:
    probe = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True) if shutil.which("node") else None
    if probe is None or probe.returncode != 0:
        print("browser check skipped (no Node Playwright)")
        return
    key, token = "secret-key-12345", "t" * 20
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": key,
                             "PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc5", **OWNER})
    b = m.Bot(cfg, m.Store(":memory:"), FM(NOW), None)
    web = m.WebServer(b, 0, token)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp, "check.js")
            script.write_text(CHECK, encoding="utf-8")
            proc = await asyncio.create_subprocess_exec("node", str(script), f"http://127.0.0.1:{port}/p/{token}/control", key,
                                                        stdout=asyncio.subprocess.PIPE, env={**os.environ})
            out, _ = await asyncio.wait_for(proc.communicate(), 150)
        left = (b.config.preopen.timing("BTC-5M").cancel_seconds, b.config.preopen.timing("BTC-5M").expiry_seconds, b.store.get("control:env"))
    finally:
        await web.stop()
        b.store.close()
    r = json.loads(out.decode().strip().splitlines()[-1])
    assert "failed" not in r and not r["errors"], r
    assert r["before"] == r["unchanged"] == ["当前 10 秒 环境变量 10", "当前 5 秒 环境变量 5"], r
    assert r["buttons"] == [["0 秒（跟所有卡一样）", "3 秒", "5 秒", "10 秒", "15 秒", "20 秒", "30 秒", "保存"],
                            ["0 秒（跟所有卡一样）", "1 秒", "2 秒", "5 秒", "10 秒", "15 秒", "保存"]], r["buttons"]
    text, kind = r["refused"]
    assert kind == "bad" and text.startswith("BTC 5 分钟自己的预挂时间") and text.endswith("再保存签名到期"), r["refused"]  # (whole: its end shown)
    assert "现在撤单 3、到期 5。想撤得更晚：先把签名到期改成 2 或更小并保存，再保存撤单" in text and r["toastFits"], r
    assert r["expiry"] == "已保存并生效：PREOPEN_BTC5_EXPIRY_SECONDS=2（原 5）" and r["cancel"] == "已保存并生效：PREOPEN_BTC5_CANCEL_SECONDS=3（原 10）", r
    assert r["after"] == ["当前 3 秒 已保存", "当前 2 秒 已保存"] and r["wide"][0] <= r["wide"][1], r
    assert left == (3, 2, {"PREOPEN_BTC5_EXPIRY_SECONDS": "2", "PREOPEN_BTC5_CANCEL_SECONDS": "3"}), left
    print("browser ok")


async def finish(ctl) -> None:
    for task in ctl.settling.values():
        task.cancel()
    await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
    ctl.ledger.close()


async def a_window_timed_3_and_2() -> None:
    ctl, api, clock = tp.controller(PREOPEN_CANCEL_SECONDS="3", PREOPEN_EXPIRY_SECONDS="2")
    c = P.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
    assert (c["cancel_ms"], c["expires"]) == (c["start_ms"] - 3_000, c["start_ms"] // 1000 - 2)
    await ctl.place_pair(c)
    pair = ctl.ledger.rows[c["slug"]]
    assert [o["state"] for o in pair["orders"].values()] == ["open", "open"] and (pair["cancel_ms"], pair["expires"]) == (c["cancel_ms"], c["expires"])
    api.stuck.add("2")  # the down side's cancel does not go through
    clock.ms = c["cancel_ms"]
    assert [x["slug"] for x in ctl.due(clock.ms)] == [c["slug"]]
    await ctl.cancel_many([pair], "deadline")
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    assert (pair["orders"]["up"]["state"], pair["orders"]["down"]["state"]) == ("removed", "open")
    assert ctl.in_sprint(pair) and pair["retry_ms"] == clock.ms + P.SPRINT_MS, (pair["retry_ms"], clock.ms)
    clock.ms = c["expires"] * 1000  # the signature's second, start − 2 s: nothing can fill from here
    assert not ctl.in_sprint(pair)
    ctl.bookkeep(pair)
    assert (pair["tries"], pair["retry_ms"]) == (1, clock.ms + P.RETRY_MS), "read after it as any expired order"
    text = ctl.status()
    assert "撤单：开场前 3 秒发出，之后到开场前 2 秒到期为止每 2 秒催一次；不足 180 秒不再新挂" in text, text
    await finish(ctl)
    print("window ok")


async def predicts_two_minutes() -> None:
    # an entry cut-off nearer than the signature and Predict's two minutes: kept 125 s before the signature (every card's expiry of 10: 135)
    ctl, api, clock = tp.controller(PREOPEN_ENTRY_SECONDS="120")
    assert (ctl.settings.entry_seconds, ctl.settings.entry_cutoff) == (120, 135)
    at = NOW + 15 * 60_000
    assert P.candidate_problem(tp.market(at=at), at - 134_000, ctl.owner.config, ctl.settings) == "已开始或不足 135 秒"
    assert P.candidate(tp.market(at=at), at - 136_000, ctl.owner.config, ctl.settings) is not None
    assert "不足 135 秒不再新挂（设的 120 秒离签名到期不到 2 分钟，Predict 不收，按签名到期前 125 秒算）" in ctl.status()
    await finish(ctl)
    # ...judged again as the order is about to go (before_send): taken 140 s before the start, the sign-in took it to 133 — past the cut-off
    # of 135 though 123 s are left to its signature (over the 121 the send gate wants): not sent, in the cut-off's words
    ctl, api, clock = tp.controller(PREOPEN_ENTRY_SECONDS="120")
    start = NOW + 3600_000
    clock.ms = ctl.account_at = start - 140_000
    c = P.candidate(tp.market(), clock.ms, ctl.owner.config, ctl.settings)
    assert c is not None

    async def slow_sign_in():
        clock.ms = ctl.account_at = start - 133_000
    api.auth = slow_sign_in
    await ctl.place_pair(c)
    assert api.sent == [] and ctl.error == "已过新挂的截止时间（等授权、登录或排队时过了），不再发送", ctl.error
    await finish(ctl)
    # ...a card's own the same way, in its own line of the status
    ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,btc5", PREOPEN_BTC5_EXPIRY_SECONDS="5", PREOPEN_BTC5_CANCEL_SECONDS="10", PREOPEN_BTC5_ENTRY_SECONDS="90")
    assert ctl.settings.timing("BTC-5M").entry_cutoff == 130 and ctl.settings.entry_cutoff == 180
    assert "BTC 5 分钟自己的时间：开场前 10 秒撤单、5 秒签名到期，不足 130 秒不再新挂（设的 90 秒离签名到期不到 2 分钟" in ctl.status(), ctl.status()
    await finish(ctl)
    # an order with under 121 s left to its signature is not sent: signed under an expiry of 100, the settings changed while it waited
    # for the sign-in (the entry cut-off of now passed by it), 100 s left when it would go — Predict would refuse it
    ctl, api, clock = tp.controller(PREOPEN_CANCEL_SECONDS="110", PREOPEN_EXPIRY_SECONDS="100", PREOPEN_ENTRY_SECONDS="230")
    start = NOW + 3600_000
    clock.ms = ctl.account_at = start - 240_000
    c = P.candidate(tp.market(), clock.ms, ctl.owner.config, ctl.settings)
    assert c is not None and c["expires"] == start // 1000 - 100

    async def meanwhile():
        clock.ms = ctl.account_at = start - 200_000
        ctl.settings = dataclasses.replace(ctl.settings, cancel_seconds=20, expiry_seconds=10, entry_seconds=180)
    api.auth = meanwhile
    await ctl.place_pair(c)
    # (nothing of it went out: its record is dropped, the window quoted afresh by a later poll — as at every gate of before_send)
    assert api.sent == [] and ctl.error == "距订单签名到期不足 2 分钟（Predict 不收），不再发送" and c["slug"] not in ctl.ledger.rows, ctl.error
    assert P.SEND_MIN_LEFT_MS == 121_000
    await finish(ctl)
    print("two minutes ok")


async def main() -> None:
    the_bounds()
    the_page()
    await a_window_timed_3_and_2()
    await predicts_two_minutes()
    await browser_check()
    print("PREOPEN_SHORT_TIMING_OK")


if __name__ == "__main__":
    asyncio.run(main())
