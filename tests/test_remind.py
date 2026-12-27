"""Сводка раз в день: всем вошедшим, один раз, без чужих мнений и без связи с ником."""

import time

from app.tg import TgError
from test_chat import chat, say, settled  # noqa: F401
from test_dialog import client, private  # noqa: F401


class Bot:
    def __init__(self, blocked=()):
        self.out, self.blocked = [], blocked

    async def call(self, method, **p):
        if p["chat_id"] in self.blocked:
            raise TgError("Forbidden: bot was blocked by the user", 403)
        self.out.append(p)


def at(hour, days=0):
    t = time.localtime(time.time() + 86400 * days)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hour, 5, 0, 0, 0, -1))


def run(c, bot, now, ago=2):
    from app import dialog, dialog_db as ddb, remind

    async def go():
        await ddb._run("UPDATE d_chat SET hour=?", (int(now) // 3600 - ago,))
        return await remind.run_once(bot, dialog.open_button, now)
    return c.portal.call(go)


def test_everyone_inside_gets_one_digest_a_day(chat):
    from app import dialog_db as ddb
    hello = private(chat, "/start", uid=555)[0]["text"]
    assert "сводка" in hello and "/stop" in hello
    b = Bot(blocked={103})
    assert run(chat, b, at(19)) == 0                                    # на карте пусто — молчим
    chat.box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [
        {"new": "position", "ref": "p", "text": "Хочу сам"}, {"new": "argument", "position": "p", "side": "for", "text": "Мои налоги"},
        {"new": "question", "text": "Кто считает?"}]} for m in p["new"]]}
    say(chat, 0, "Хочу сам"); settled(chat)
    assert run(chat, b, at(12)) == 0 and run(chat, b, at(23)) == 0      # не вовремя
    assert run(chat, b, at(19)) == 2 and run(chat, b, at(20)) == 0      # второй раз за день нет
    assert sorted(p["chat_id"] for p in b.out) == [101, 102]            # вошедшие; нажавший только «Старт» не получает
    t = b.out[0]["text"]
    assert "1 новая позиция, 1 новый довод, 1 новый вопрос. Без ответа: 1 вопрос." in t and t == b.out[1]["text"]
    assert "Хочу сам" not in t and "налоги" not in t                    # чужих мнений в сводке нет
    assert b.out[0]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].endswith("/dialog?d=1")
    assert [r["chat_id"] for r in chat.portal.call(ddb._all, "SELECT chat_id FROM d_remind ORDER BY 1")] == [101, 102]
    assert run(chat, b, at(19, 1), ago=30) == 0                         # за сутки ничего нового
    private(chat, "/stop", uid=101)
    assert run(chat, b, at(19, 1)) == 1 and b.out[-1]["chat_id"] == 102
    private(chat, "/remind", uid=101)
    assert run(chat, b, at(19, 2)) == 2
    private(chat, "/finish 1")
    assert run(chat, b, at(19, 3)) == 0


def test_those_who_entered_before_update_are_added_on_start(chat):
    from app import dialog_db as ddb
    chat.portal.call(ddb._run, "DELETE FROM d_remind")
    private(chat, "/start", uid=101); private(chat, "/start", uid=555)
    assert [r["chat_id"] for r in chat.portal.call(ddb._all, "SELECT chat_id FROM d_remind")] == [101]
