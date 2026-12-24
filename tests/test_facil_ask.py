"""Запас на размышление и повтор при оборванном ответе."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from app import config, facil


def _client(replies, calls):
    async def create(**kw):
        calls.append(kw)
        text, stop = replies[len(calls) - 1]
        content = [NS(type="thinking", thinking="...")]
        if text:
            content.append(NS(type="text", text=text))
        return NS(content=content, stop_reason=stop)
    return NS(messages=NS(create=create))


def test_reserve_added(monkeypatch):
    calls = []
    monkeypatch.setattr(facil, "_client", _client([('{"ok": true}', "end_turn")], calls))
    assert asyncio.run(facil._ask("s", [], 500)) == {"ok": True}
    assert calls[0]["max_tokens"] == 500 + config.FACIL_THINK_RESERVE


def test_retry_after_cut(monkeypatch):
    calls = []
    monkeypatch.setattr(facil, "_client", _client([("", "max_tokens"), ('{"a": 1}', "end_turn")], calls))
    assert asyncio.run(facil._ask("s", [], 500)) == {"a": 1}
    assert len(calls) == 2


def test_gives_up_after_two(monkeypatch):
    calls = []
    monkeypatch.setattr(facil, "_client", _client([('{"a": ', "max_tokens"), ("", "max_tokens")], calls))
    with pytest.raises(ValueError):
        asyncio.run(facil._ask("s", [], 500))
    assert len(calls) == 2
