"""Напоминание раз в день: только тем, кто включил, один раз и без связи с ником."""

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


def run(c, bot, now):
    from app import dialog, dialog_db as ddb, remind

    async def go():
        await ddb._run("UPDATE d_chat SET hour=?", (int(now) // 3600 - 2,))
        return await remind.run_once(bot, dialog.open_button, now)
    return c.portal.call(go)


def test_once_a_day_only_to_subscribers(chat):
    from app import dialog_db as ddb
    assert "/remind" in private(chat, "/start", uid=555)[0]["text"]
    assert "ник" in private(chat, "/remind", uid=555)[0]["text"]
    private(chat, "/remind", uid=666)
    b = Bot(blocked={666})
    assert run(chat, b, at(19)) == 0                       # нового нет — молчим
    say(chat, 0, "Хочу сам"); say(chat, 1, "И я"); settled(chat)
    assert run(chat, b, at(12)) == 0 and run(chat, b, at(23)) == 0
    assert run(chat, b, at(19)) == 1 and run(chat, b, at(20)) == 0
    assert b.out[0]["chat_id"] == 555 and "2 новых сообщения" in b.out[0]["text"]
    assert b.out[0]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].endswith("/dialog?d=1")
    assert [r["chat_id"] for r in chat.portal.call(ddb._all, "SELECT chat_id FROM d_remind")] == [555]     # заблокировавший убран
    assert run(chat, b, at(19, 1)) == 1
    private(chat, "/stop", uid=555)
    assert run(chat, b, at(19, 2)) == 0
    private(chat, "/remind", uid=555); private(chat, "/finish 1")
    assert run(chat, b, at(19, 3)) == 0
