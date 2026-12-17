"""1.155.35 — the trading actions taken on the control page told to the owner's private chat (the owner's choice after the ninth
outside audit, 12-17): 暂停、恢复、紧急停止、撤单、释放、切换模式、挂单测试、领取 — what was done, when (Beijing), from which
address, the answer's own words; one that did not wholly succeed said so. Until now a setting saved alone was told: a pause, an
emergency stop or LIVE=on by whoever held the key was in the change log only. The read-only ones (check, orders, positions) are
neither kept nor told; settings as before.

Offline. Run: python tests/test_control_told.py
"""
import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402

TOKEN, KEY = "k" * 24, "right-key-123456"


class Clock:
    config = None

    def now_ms(self) -> int:
        return 1_795_000_000_000


def paper(**env) -> m.Bot:
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                    "WEB_CONTROL_KEY": KEY, "ADMIN_USER_ID": "4242", **env}), m.Store(":memory:"), Clock(), None)


def body_of(raw: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()
    return reader


async def told() -> None:
    bot = paper()
    notes: list[str] = []
    bot.key_notice = notes.append
    answers: dict[str, dict] = {}
    plain_action = bot.control_action

    async def action(data: dict) -> dict:
        name = str(data.get("action") or "")
        return answers[name] if name in answers else await plain_action(data)
    bot.control_action = action
    web = m.WebServer(bot, 0, TOKEN)

    async def post(data: dict, client: str = "203.0.113.9", key: str = KEY) -> dict:
        body = json.dumps({"key": key, **data}).encode()
        status, _, out = await web.control(body_of(body), f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n", client)
        return json.loads(out)

    assert set(m.WebServer.CONTROL_TOLD) == m.WebServer.CONTROL_LOGGED - {"set", "preset", "reset"}, "every trading action kept is told"
    # each one told once: what was done, when, from where, the answer
    for name, label in m.WebServer.CONTROL_TOLD.items():
        answers[name] = {"ok": True, "message": f"{label}：完成"}
        notes.clear()
        res = await post({"action": name})
        assert res["ok"] and len(notes) == 1, (name, notes)
        note = notes[0]
        assert note.startswith(f"⚙️ 控制台操作：{label}（北京时间 ") and "地址 203.0.113.9" in note and note.endswith(f"：{label}：完成"), note
        assert "没有完全成功" not in note, note
    log = bot.store.get("control:log")
    assert [e["action"] for e in log] == list(m.WebServer.CONTROL_TOLD) and all("ok" not in e for e in log), log
    assert m.WebServer.CONTROL_TOLD["stop"] == "紧急停止" and m.WebServer.CONTROL_TOLD["mode"] == "切换真实交易模式"
    # one that did not wholly succeed — an emergency stop whose cancels failed — told all the same, and said so
    answers["stop"] = {"ok": False, "message": "⛔ 紧急停止：已暂停开新仓\n❌ 2 张撤单失败"}
    notes.clear()
    res = await post({"action": "stop"}, "198.51.100.8")
    assert not res["ok"] and len(notes) == 1, notes
    assert "紧急停止（北京时间 " in notes[0] and "地址 198.51.100.8）——没有完全成功：⛔ 紧急停止：已暂停开新仓\n❌ 2 张撤单失败" in notes[0], notes
    assert bot.store.get("control:log")[-1]["ok"] is False
    # a paper bot's own answer (no real-trading module): refused, told as such
    del answers["mode"]
    notes.clear()
    res = await post({"action": "mode", "value": "on"})
    assert not res["ok"] and len(notes) == 1 and "切换真实交易模式" in notes[0] and "——没有完全成功：真实交易模块未加载" in notes[0], notes
    # the read-only ones: neither kept nor told
    kept = len(bot.store.get("control:log"))
    for name in ("check", "orders", "positions"):
        answers[name] = {"ok": True, "message": "只读"}
        notes.clear()
        await post({"action": name})
        assert not notes, (name, notes)
    assert len(bot.store.get("control:log")) == kept
    # settings as before: a change told as a change; nothing changed, or refused, not told
    notes.clear()
    res = await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "30"}})
    assert res["ok"] and len(notes) == 1 and notes[0].startswith("⚙️ 控制台改了设置（北京时间 "), notes
    await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "30"}})
    await post({"action": "set", "values": {"PREOPEN_CANCEL_SECONDS": "abc"}})
    assert len(notes) == 1, notes
    # a wrong key: no action, nothing of this kind told (the wrong key has its own alert)
    notes.clear()
    await post({"action": "stop"}, "198.51.100.9", "wrong-key-123456")
    assert not [n for n in notes if n.startswith("⚙️")], notes
    print("CONTROL_TOLD_OK")


def main() -> None:
    asyncio.run(told())
    print("ALL_OK")


if __name__ == "__main__":
    main()
