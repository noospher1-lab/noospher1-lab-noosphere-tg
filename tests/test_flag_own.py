"""Свой адрес, который бот пропустил, можно убрать самому: той же кнопкой и той же проверкой."""

from test_chat import chat, people, say, settled  # noqa: F401
from test_dialog import H, client  # noqa: F401


def test_author_reports_own_message(chat, monkeypatch):
    from app import guard

    async def judge(did, text, again=False):
        return {"kind": "privacy"} if "Садовой" in text else None
    a, b = say(chat, 0, "Живу на Садовой").json()["id"], say(chat, 0, "Просто мысль").json()["id"]
    settled(chat)
    monkeypatch.setattr(guard, "judge", judge)
    flag = lambda i: chat.post(f"/api/d/1/chat/flag", json={"id": i}, headers=H(chat.p[0])).json()["verdict"]
    assert (flag(a), flag(b)) == ("private", "none")
    st = settled(chat)["states"]
    assert st[str(a)]["s"] == "hidden" and st[str(b)]["s"] != "hidden"


def test_other_reasons_go_to_the_organizer(chat):
    from app import alarm
    sent = []

    async def send(uid, text):
        sent.append(text)
    a = say(chat, 0, "Купите мой курс").json()["id"]; settled(chat)
    post = lambda who, **k: chat.post("/api/d/1/chat/flag", json={"id": a, **k}, headers=H(chat.p[who]))
    alarm._send = send
    try:
        assert post(1, reason="spam").json() == {"verdict": "sent"}
        nick = chat.get("/api/d/1/me", headers=H(chat.p[1])).json().get("nick") or "?"
        assert "спам" in sent[0] and f"/hide 1 {a}" in sent[0] and nick not in sent[0]
        post(1, reason="spam"); post(2, reason="spam")
        assert len(sent) == 1                                      # об одном и том же второй раз не пишем
        post(2, reason="other", note="Это мошенник")
        assert len(sent) == 2 and "Это мошенник" in sent[1]
        assert post(1, reason="other").status_code == 400 and post(1, reason="xx").status_code == 400 and post(1, reason=[]).status_code == 400
        assert settled(chat)["states"][str(a)]["s"] != "hidden"         # жалоба сама ничего не скрывает
    finally:
        alarm._send = None
    import asyncio
    from app import dialog_db as ddb, report

    async def page():
        return await report.build(await ddb.get_dialog(1))
    html = chat.portal.call(page)
    assert "Жалобы участников" in html and "Это мошенник" in html
