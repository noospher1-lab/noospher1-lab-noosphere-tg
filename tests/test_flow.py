"""Сквозной сценарий: бот добавлен в форум, открыта тема, пришли сообщения и
ответы, карта отдаёт их с правильными связями и ссылками, чужим — нельзя."""

import asyncio
import json
import os
import time
import urllib.parse

import pytest

TOKEN = "123456:TEST-token"
CHAT = -1001234567890


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("PUBLIC_URL", "https://example.test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("AI_WORKER", "0")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    import importlib
    from app import config, main, ai
    importlib.reload(config)
    importlib.reload(ai)
    main.config = config
    main.ai = ai

    calls = []

    class FakeBot:
        async def call(self, method, **p):
            calls.append((method, p))
            if method == "getMe":
                return {"id": 42, "username": "noo_bot", "is_bot": True}
            if method == "createForumTopic":
                return {"message_thread_id": 500, "name": p["name"]}
            if method == "sendMessage":
                return {"message_id": 9000 + len(calls)}
            if method == "sendPoll":
                return {"message_id": 800, "poll": {"id": "P1", "question": p["question"], "total_voter_count": 0,
                        "options": [{"text": o["text"], "voter_count": 0} for o in p["options"]]}}
            if method == "getChatMember":
                return {"status": {7: "administrator", 9: "member"}.get(p["user_id"], "left")}
            return True

        async def close(self):
            pass

    monkeypatch.setattr(main, "make_bot", lambda: FakeBot())
    main._member_cache.clear()
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.calls = calls
        yield c


def hook(c, update):
    from app import config
    r = c.post("/tg/webhook", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret()})
    assert r.status_code == 200


def init_for(user_id):
    from app import auth, links
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "first_name": "U"}),
         "start_param": links.chat_key(CHAT)}
    return urllib.parse.urlencode({**f, "hash": auth.sign(f, TOKEN)})


def wait_map(c, init, pred, tries=40):
    for _ in range(tries):
        r = c.get("/api/map", headers={"X-Init-Data": init})
        if r.status_code == 200 and pred(r.json()):
            return r.json()
        time.sleep(0.05)
    raise AssertionError(r.text)


CHATOBJ = {"id": CHAT, "type": "supergroup", "title": "Тест", "is_forum": True}


def msg(mid, text, uid=7, reply=None, thread=500):
    m = {"message_id": mid, "chat": CHATOBJ, "date": int(time.time()), "text": text,
         "from": {"id": uid, "first_name": f"U{uid}"}, "is_topic_message": True, "message_thread_id": thread}
    if reply:
        m["reply_to_message"] = reply
    return {"update_id": mid, "message": m}


def test_webhook_rejects_without_secret(client):
    assert client.post("/tg/webhook", json={}).status_code == 403


def test_full_flow(client):
    hook(client, {"update_id": 1, "my_chat_member": {
        "chat": CHATOBJ, "from": {"id": 7}, "date": 0,
        "old_chat_member": {"status": "left", "user": {"id": 42}},
        "new_chat_member": {"status": "administrator", "user": {"id": 42}}}})
    hook(client, msg(2, "/topic Временная защита после 2027", thread=None))
    topic_start = {"message_id": 500, "forum_topic_created": {"name": "x"}}
    hook(client, msg(501, "Продлят ещё на год, так уже было в прошлый раз.", reply=topic_start))
    hook(client, msg(502, "А на каком основании, если решение ещё не принято?", uid=8,
                     reply={"message_id": 501}))
    init = init_for(7)
    data = wait_map(client, init, lambda d: len(d["nodes"]) == 2)
    methods = [m for m, _ in client.calls]
    assert "sendMessage" in methods and "pinChatMessage" in methods and "createForumTopic" in methods
    nodes = {n["id"]: n for n in data["nodes"]}
    assert nodes[501]["parent"] is None and nodes[501]["topic"] == 500
    assert nodes[502]["parent"] == 501 and nodes[502]["kind"] == "question"
    assert nodes[502]["link"] == "https://t.me/c/1234567890/500/502"
    assert any(t["id"] == 500 and t["title"] == "Временная защита после 2027" for t in data["topics"])

    # чужой (не участник) карту не видит; поддельная подпись — тоже
    assert client.get("/api/map", headers={"X-Init-Data": init_for(99)}).status_code == 403
    assert client.get("/api/map", headers={"X-Init-Data": init.replace("hash=", "hash=0")}).status_code == 401

    # правка текста обновляет узел
    edit = msg(502, "На каком основании продлят, если Совет ЕС ещё не голосовал?", uid=8, reply={"message_id": 501})
    edit["edited_message"] = edit.pop("message")
    hook(client, edit)
    data = wait_map(client, init, lambda d: any(n["id"] == 502 and n["edited"] for n in d["nodes"]))


def test_privacy_command(client):
    hook(client, msg(700, "/privacy", thread=None))
    for _ in range(40):
        if any(m == "sendMessage" and "Orbot" in p.get("text", "") for m, p in client.calls):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("инструкция не отправлена")


def until(pred, tries=60):
    for _ in range(tries):
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("не дождались")


def said(c, part):
    return lambda: any(m == "sendMessage" and part in q.get("text", "") for m, q in c.calls)


def join(c):
    hook(c, {"update_id": 1, "my_chat_member": {
        "chat": CHATOBJ, "from": {"id": 7}, "date": 0,
        "old_chat_member": {"status": "left", "user": {"id": 42}},
        "new_chat_member": {"status": "administrator", "user": {"id": 42}}}})
    until(lambda: any(m == "sendMessage" for m, _ in c.calls))


def map_poll(c, init, question):
    d = wait_map(c, init, lambda d: any(p["question"] == question for p in d["polls"]))
    return next(p for p in d["polls"] if p["question"] == question)


def test_region_off_by_default(client):
    hook(client, msg(900, "/vote Едем в субботу?; Да; Нет", thread=500))
    init = init_for(7)
    p = map_poll(client, init, "Едем в субботу?")
    assert p["region_mode"] == "off" and "regions" not in p
    text = next(q["text"] for m, q in client.calls if m == "sendMessage" and "Голосование" in q.get("text", ""))
    assert "регион" not in text
    h = {"X-Init-Data": init}
    assert client.post("/api/me/regions", json={"regions": ["Одесская обл."]}, headers=h).status_code == 200
    assert client.post("/api/vote", json={"poll_id": p["id"], "option": 0}, headers=h).status_code == 200
    d = client.get("/api/map", headers=h).json()
    p = next(x for x in d["polls"] if x["id"] == p["id"])
    assert p["total"] == 1 and "regions" not in p
    assert d["settings"] == {"regions": "off"} and d["admin"] is True


def test_regions_required_by_admin_command(client):
    join(client)
    # не админ не может
    hook(client, msg(899, "/regions обязательно", uid=9, thread=500))
    until(said(client, "только админы"))
    hook(client, msg(900, "/regions обязательно", uid=7, thread=500))
    until(said(client, "без региона голосовать нельзя"))
    hook(client, msg(901, "/vote Продлят ли защиту?; Да; Нет", thread=500))
    init = init_for(7)
    p = map_poll(client, init, "Продлят ли защиту?")
    assert p["topic"] == 500 and p["region_mode"] == "required" and p["total"] == 0
    h = {"X-Init-Data": init}
    assert client.post("/api/vote", json={"poll_id": p["id"], "option": 0}, headers=h).status_code == 428
    assert client.post("/api/me/regions", json={"regions": ["Марс"]}, headers=h).status_code == 400
    assert client.post("/api/me/regions", json={"regions": ["Николаевская обл.", "Польша"]}, headers=h).status_code == 200
    r = client.post("/api/me/regions", json={"regions": ["Львовская обл."]}, headers=h)
    assert r.status_code == 409 and "раз в год" in r.json()["detail"]
    assert client.post("/api/vote", json={"poll_id": p["id"], "option": 5}, headers=h).status_code == 400
    assert client.post("/api/vote", json={"poll_id": p["id"], "option": 1}, headers=h).status_code == 200
    d = client.get("/api/map", headers=h).json()
    p = next(x for x in d["polls"] if x["id"] == p["id"])
    assert p["total"] == 1 and p["options"][1]["votes"] == 1
    assert p["regions"] == [] and p["regions_hidden"] == 2      # один человек — регион не показываем
    assert d["me"]["regions"] == ["Николаевская обл.", "Польша"] and d["me"]["votes"][p["id"]] == 1
    t = next(t for t in d["topics"] if t["id"] == 500)
    assert t["settings"] == {"regions": "required", "own_regions": "required"}

    # смена режима не трогает уже начатое голосование
    assert client.post("/api/settings", json={"topic": 500, "regions": None}, headers=h).status_code == 200
    d = client.get("/api/map", headers=h).json()
    assert next(x for x in d["polls"] if x["id"] == p["id"])["region_mode"] == "required"
    assert next(t for t in d["topics"] if t["id"] == 500)["settings"]["regions"] == "off"


def test_settings_only_admin_and_optional_mode(client):
    join(client)
    member = {"X-Init-Data": init_for(9)}
    admin = {"X-Init-Data": init_for(7)}
    assert client.post("/api/settings", json={"topic": None, "regions": "optional"}, headers=member).status_code == 403
    assert client.post("/api/settings", json={"topic": None, "regions": "maybe"}, headers=admin).status_code == 400
    assert client.post("/api/settings", json={"topic": None, "regions": None}, headers=admin).status_code == 400
    assert client.post("/api/settings", json={"topic": 777, "regions": "off"}, headers=admin).status_code == 404
    assert client.post("/api/settings", json={"topic": None, "regions": "optional"}, headers=admin).status_code == 200
    assert client.get("/api/map", headers=member).json()["admin"] is False
    hook(client, msg(902, "/vote Куда?; Море; Горы", thread=500))
    p = map_poll(client, init_for(9), "Куда?")
    assert p["region_mode"] == "optional"
    assert client.post("/api/vote", json={"poll_id": p["id"], "option": 1}, headers=member).status_code == 200
    p = next(x for x in client.get("/api/map", headers=member).json()["polls"] if x["id"] == p["id"])
    assert p["total"] == 1 and p["regions_unknown"] == 1


def test_noise_not_on_map(client):
    topic_start = {"message_id": 500, "forum_topic_created": {"name": "x"}}
    hook(client, msg(950, "плюс", reply=topic_start))
    hook(client, msg(951, "Решение примут в декабре, это есть в повестке Совета.", reply=topic_start))
    d = wait_map(client, init_for(7), lambda d: any(n["id"] == 951 for n in d["nodes"]))
    assert not any(n["id"] == 950 for n in d["nodes"])


def test_unlink_only_own_message(client):
    topic_start = {"message_id": 500, "forum_topic_created": {"name": "x"}}
    hook(client, msg(960, "Решение примут в декабре, это есть в повестке Совета.", uid=7, reply=topic_start))
    hook(client, msg(961, "Нет, голосование перенесли на весну, я читал повестку.", uid=8, reply={"message_id": 960}))
    d = wait_map(client, init_for(7), lambda d: any(n["id"] == 961 for n in d["nodes"]))
    mine = {n["id"]: n["mine"] for n in d["nodes"]}
    assert mine[960] is True and mine[961] is False
    h = {"X-Init-Data": init_for(7)}
    assert client.post("/api/unlink", json={"message_id": 960}, headers=h).status_code == 200
    assert client.post("/api/unlink", json={"message_id": 961}, headers=h).status_code == 403
