"""Голос: таймаут, черновики во время речи, свой сервер с ключом. Сама модель подменена."""
import asyncio
import importlib
import sys
import time
from types import SimpleNamespace as NS

import pytest

from test_dialog import H, client, get_pass, private  # noqa: F401


@pytest.fixture()
def v(client, monkeypatch):  # noqa: F811
    from app import voice
    monkeypatch.setattr(voice.config, "VOICE", True)
    monkeypatch.setattr(voice.config, "VOICE_URL", "http://gpu")
    monkeypatch.setattr(voice.config, "VOICE_TIMEOUT", 0.3)
    private(client, "/new Т | Вопрос?"); private(client, "/access 1 open"); private(client, "/open 1")
    client.p = get_pass(client, 1, 11)
    return client


def rec(c, q="", data=b"x" * 2000):
    return c.post("/api/d/1/voice" + q, content=data, headers=H(c.p))


def test_text_draft_and_timeout(v, monkeypatch):
    from app import voice

    async def ok(audio, partial):
        return "черновик" if partial else "готово"

    async def hang(audio, partial):
        await asyncio.sleep(30)
    monkeypatch.setattr(voice, "_remote", ok)
    assert rec(v).json() == {"text": "готово"} and rec(v, "?partial=1").json() == {"text": "черновик"}
    assert v.get("/api/d/1/info").json()["voice_live"]
    monkeypatch.setattr(voice, "_remote", hang)
    t = time.time()
    r = rec(v)
    assert r.status_code == 504 and "ещё раз" in r.json()["detail"] and time.time() - t < 2
    assert rec(v, "?partial=1").json() == {"text": None}         # черновик не удался — молча
    monkeypatch.setattr(voice, "_remote", ok)
    assert rec(v).json() == {"text": "готово"}                   # после зависания голос жив
    assert v.post("/api/d/1/voice", content=b"x").status_code == 401


def test_cpu_voice_hidden_until_loaded(v, monkeypatch):
    from app import voice
    monkeypatch.setattr(voice.config, "VOICE_URL", "")
    monkeypatch.setattr(voice, "_state", "loading")
    assert not v.get("/api/d/1/info").json()["voice"] and rec(v).status_code == 503
    monkeypatch.setattr(voice, "_state", "ready")
    monkeypatch.setattr(voice, "_run", lambda audio: "текст")
    i = v.get("/api/d/1/info").json()
    assert i["voice"] and not i["voice_live"] and rec(v).json() == {"text": "текст"}


def test_gpu_server_needs_key(monkeypatch):
    class Fake:
        def __init__(self, *a, **k): pass
        def transcribe(self, audio, **k): return [NS(text=" привет ")], None
    monkeypatch.setitem(sys.modules, "faster_whisper", NS(WhisperModel=Fake))
    monkeypatch.delenv("VOICE_KEY", raising=False)
    sys.modules.pop("voice_server.server", None)
    with pytest.raises(SystemExit):
        importlib.import_module("voice_server.server")
    monkeypatch.setenv("VOICE_KEY", "k" * 32)
    srv = importlib.import_module("voice_server.server")
    from fastapi.testclient import TestClient
    with TestClient(srv.app) as c:
        assert c.post("/transcribe", content=b"a").status_code == 401
        assert c.post("/transcribe", content=b"a", headers={"Authorization": "Bearer " + "k" * 32}).json() == {"text": "привет"}
