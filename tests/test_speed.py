"""Ускорение: реплика по мере написания, глубина размышления, часть большой карты, сравнение. ИИ подменён."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace as NS

import numpy as np

from test_chat import by_text, chat, get, say, settled  # noqa: F401
from test_dialog import H, client, get_pass, private  # noqa: F401


def test_partial_reply_survives_any_cut():
    from app import facil
    full = 'Скажите: «да»\nили "нет"? 🙂 \\ Почему?'
    raw = '```json\n' + json.dumps({"reply": full, "ready": False}) + "\n```"
    was = ""
    for i in range(len(raw) + 1):
        got = facil._partial_reply(raw[:i])
        assert full.startswith(got)
        was = got or was
    assert was == full


def test_reply_is_seen_while_written(chat, monkeypatch):
    from app import facil
    h, go, seen = H(get_pass(chat, 1, 88)), threading.Event(), []

    async def talk(d, history, prev):
        facil.LIVE.get()("Понял. А по")
        while not go.is_set():
            await asyncio.sleep(0.01)
        return {"reply": "Понял. А почему?", "ready": False}
    monkeypatch.setattr(facil, "facilitate", talk)
    t = threading.Thread(target=lambda: seen.append(chat.post("/api/d/1/say", json={"text": "Хочу"}, headers=h).json()))
    t.start()
    for _ in range(100):
        r = chat.get("/api/d/1/say/live", headers=h).json()
        if r["text"]:
            break
        time.sleep(0.02)
    other = chat.get("/api/d/1/say/live", headers=H(get_pass(chat, 1, 89))).json()
    go.set(); t.join(5)
    assert r == {"text": "Понял. А по", "on": True} and other == {"text": "", "on": False}
    assert seen[0]["reply"] == "Понял. А почему?" and not chat.get("/api/d/1/say/live", headers=h).json()["on"]


def test_effort_and_streaming_reach_the_model(monkeypatch):
    from app import config, facil
    calls, shown = [], []

    class Stream:
        def __init__(self, **kw): calls.append(("stream", kw))
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

        @property
        async def text_stream(self):
            for x in ('{"reply": "Да', 'вай"', ', "ready": true}'):
                yield x

        async def get_final_message(self):
            return NS(content=[NS(type="text", text='{"reply": "Давай", "ready": true}')], stop_reason="end_turn", usage=None)

    async def create(**kw):
        calls.append(("create", kw))
        return NS(content=[NS(type="text", text="{}")], stop_reason="end_turn", usage=None)
    monkeypatch.setattr(facil, "_client", NS(messages=NS(create=create, stream=Stream)))

    async def go():
        facil.LIVE.set(shown.append)
        out = await facil.facilitate({"question": "?"}, [{"role": "user", "text": "Хочу"}], None)
        await facil.place_messages({"new": []})
        monkeypatch.setattr(config, "MODEL_CHAT_MAP", "claude-sonnet-4-5")
        await facil.place_messages({"new": []})
        return out
    out = asyncio.run(go())
    assert out == {"reply": "Давай", "ready": True} and shown == ["Да", "Давай", "Давай"]
    assert [(k, kw.get("output_config")) for k, kw in calls] == [("stream", {"effort": "low"}), ("create", {"effort": "medium"}), ("create", None)]


def test_big_map_shows_only_near_arguments(chat, monkeypatch):
    from app import chat as srv, embed
    els = {1: {"id": 1, "type": "position", "parent_id": None, "text": "Да"}}
    for i in range(2, 202):
        els[i] = {"id": i, "type": "argument", "parent_id": 1, "text": f"довод {i}"}
    els[201]["parent_id"] = 200                        # возражение тянет за собой свой довод
    new = [{"text": "Привет. Про налоги"}]

    async def vec(texts):
        return [np.array([1.0, 0]) if t in ("Про налоги", "довод 50", "довод 201") else np.array([0, 1.0]) if t != "Привет." else np.array([0.0, 0]) for t in texts]
    monkeypatch.setattr(embed, "embed_texts", vec)
    monkeypatch.setattr(embed, "warm", lambda: None)
    monkeypatch.setattr(embed, "status", lambda: "loading")
    assert len(asyncio.run(srv._near(els, new, set()))) == 201
    monkeypatch.setattr(embed, "status", lambda: "ready")
    keep = asyncio.run(srv._near(els, new, {150}))
    assert {1, 50, 150, 200, 201} <= keep and len(keep) < 45


def test_speed_compares_and_leaves_map(chat, monkeypatch):
    from app import facil
    chat.box["place"] = by_text
    say(chat, 0, "да, потому: налоги"); say(chat, 1, "нет")
    before = settled(chat)["map"]

    async def place(p, effort=""):
        out = by_text(p)
        if effort == "low":
            out["messages"][0]["places"].pop()
        return out
    monkeypatch.setattr(facil, "place_messages", place)
    private(chat, "/speed 1", uid=555)
    private(chat, "/speed 1")
    text = ""
    for _ in range(100):
        text = next((p["text"] for m, p in chat.sent if m == "sendMessage" and "Как сейчас" in p["text"]), "")
        if text:
            break
        time.sleep(0.02)
    assert "совпали 1 из 2" in text and "№1, быстрее: позиция: Да" in text
    assert get(chat)["map"] == before
