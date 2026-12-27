"""Отправлено или нет, повтор без дублей, очередь на разбор и письмо организатору о поломке ИИ."""

import asyncio
import time

import pytest

from test_chat import by_text, chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401

KEY = "k" * 24


class Api(Exception):
    def __init__(self, code, text=""):
        super().__init__(text)
        self.status_code = code


def wait(f, n=150):
    for _ in range(n):
        if f():
            return True
        time.sleep(0.02)
    return False


def test_same_key_is_published_once(chat):
    r = [chat.post("/api/d/1/chat", json={"text": "Плачу налоги и хочу решать", "key": KEY}, headers=H(chat.p[0])).json() for _ in range(3)]
    assert len({x["id"] for x in r}) == 1 and len(settled(chat, 0)["msgs"]) == 1
    assert get(chat, 0)["msgs"][0]["key"] == KEY
    say(chat, 1, "нет, некогда"); settled(chat)
    assert "key" not in get(chat, 1)["msgs"][0]                                        # чужую метку не отдаём
    assert chat.post("/api/d/1/chat", json={"text": "у другого своя", "key": KEY}, headers=H(chat.p[2])).json()["id"] != r[0]["id"]


def test_map_waits_for_ai_and_catches_up(chat, monkeypatch):
    from app import alarm, chat as srv, facil
    real = facil.place_messages

    async def dead(p):
        raise Api(401)
    monkeypatch.setattr(facil, "place_messages", dead)
    say(chat, 0, "да, хочу")
    assert wait(lambda: get(chat, 0)["stuck"])
    s = get(chat, 0)
    assert s["msgs"][0]["text"] == "да, хочу" and list(s["states"].values())[0]["s"] == "pending"
    chat.box["place"] = by_text
    monkeypatch.setattr(facil, "place_messages", real)
    alarm._told = "key"
    chat.portal.call(alarm.worked, "key")                                               # ключ заработал: не ждать следующей попытки
    assert wait(lambda: not get(chat, 0)["stuck"] and people(get(chat, 0)) == {"Да": 1})


def test_private_talk_saves_once_and_can_be_asked_again(chat, monkeypatch):
    from app import dialog_db as ddb, facil
    from test_dialog import get_pass
    h = H(get_pass(chat, 1, 77))
    n = []

    async def talk(d, history, prev):
        n.append([t["text"] for t in history])
        if len(n) == 1:
            raise Api(401)
        return {"reply": "Почему?", "ready": False}
    monkeypatch.setattr(facil, "facilitate", talk)
    r = chat.post("/api/d/1/say", json={"text": "Хочу", "key": KEY}, headers=h)
    assert r.status_code == 502 and r.headers["X-Saved"] == "1"
    assert chat.post("/api/d/1/say", json={"again": True}, headers=h).json()["reply"] == "Почему?"
    assert chat.post("/api/d/1/say", json={"text": "Хочу", "key": KEY}, headers=h).json()["reply"] == "Почему?"
    assert n == [["Хочу"], ["Хочу"]]                                                    # второй раз не сохранено и ИИ зря не звали
    assert chat.portal.call(ddb._one, "SELECT COUNT(*) AS n FROM d_turns WHERE text='Хочу'", ())["n"] == 1


@pytest.fixture
def mail(monkeypatch):
    from app import alarm, chat as srv, config
    alarm.reset()
    got = []

    async def send(to, text):
        got.append(text)

    async def none():
        pass
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(srv, "resume", none)
    alarm._send = send
    yield got
    alarm.reset()


def run(*steps):
    async def go():
        for s in steps:
            await s()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
    asyncio.run(go())


def test_one_letter_per_trouble(mail):
    from app import alarm
    bad = lambda e: lambda: alarm.failed(e)
    run(bad(Api(401)), bad(Api(401)), bad(Api(401)))
    assert len(mail) == 1 and "ключ" in mail[0]
    run(alarm.worked, alarm.worked)
    assert mail[1:] == ["ИИ снова работает."]
    run(bad(Api(529)), bad(Api(529)), alarm.worked, bad(Api(529)), bad(ValueError("не JSON")), bad(Api(529)))
    assert len(mail) == 2                                                               # заминка — не повод
    run(bad(Api(529)))
    assert "подряд" in mail[2]
    run(lambda: alarm.worked("key"))
    assert len(mail) == 3                                                               # годный ключ не значит, что ИИ ожил
    run(bad(Api(400, "Your credit balance is too low")))
    assert "деньги" in mail[3]


def test_letter_is_repeated_if_it_did_not_leave(mail):
    from app import alarm
    good = alarm._send

    async def offline(to, text):
        raise OSError
    alarm._send = offline
    run(lambda: alarm.failed(Api(401)))
    alarm._send = good
    run(lambda: alarm.failed(Api(401)))
    assert len(mail) == 1


def test_ping_finds_dead_key_before_people(mail, monkeypatch):
    from app import alarm, facil

    async def dead():
        raise Api(401)
    monkeypatch.setattr(facil, "ping", dead)
    run(alarm.ping, alarm.ping)

    async def ok():
        pass
    monkeypatch.setattr(facil, "ping", ok)
    run(alarm.ping)
    assert len(mail) == 2 and "ключ" in mail[0] and "снова" in mail[1]
