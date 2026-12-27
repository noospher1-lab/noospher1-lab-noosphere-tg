"""Правила до первого слова: пока человек их не принял, сервер ничего от него не берёт."""

from test_chat import chat, get, say, settled  # noqa: F401
from test_dialog import H, client, get_pass, private  # noqa: F401


def me(c, i=0):
    return c.get("/api/d/1/me", headers=H(c.p[i])).json()


def test_nothing_is_accepted_before_rules(chat, monkeypatch):
    from app import config, dialog
    monkeypatch.setattr(config, "RULES", True)
    assert me(chat)["rules"] is False
    assert say(chat, 0, "Хочу сам").status_code == 403
    for path in ("start", "say", "summary", "confirm"):
        assert chat.post(f"/api/d/1/{path}", json={"text": "Хочу"}, headers=H(chat.p[0])).status_code == 403
    assert chat.post("/api/d/1/rules").status_code == 401
    assert chat.post("/api/d/1/rules", headers=H(chat.p[0])).status_code == 200
    assert me(chat)["rules"] is True and me(chat, 1)["rules"] is False
    assert "id" in say(chat, 0, "Хочу сам").json(); settled(chat)
    monkeypatch.setattr(dialog, "RULES_V", dialog.RULES_V + 1)                   # правила изменились — спросить заново
    assert me(chat)["rules"] is False
    private(chat, "/finish 1")
    assert me(chat)["rules"] is True                            # завершённое обсуждение можно просто читать


def test_hello_does_not_promise_anonymity(chat):
    t = private(chat, "/start", uid=555)[0]["text"]
    assert "гарантировать этого не можем" in t and "правила" in t
    page = chat.get("/dialog").text
    assert "гарантировать не можем" in page and page.count("<li><b>") == 6
