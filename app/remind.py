"""Напоминание раз в день: одно и то же сообщение всем, кто сам его включил.

Личных уведомлений нет намеренно. Чтобы написать «вам ответили», серверу пришлось бы знать,
какой ник у какого аккаунта. Поэтому подписка живёт отдельно: только в переписке с ботом,
никогда не из приложения, и хранит лишь то, что этот чат просил напоминать об обсуждении.
"""

import asyncio
import logging
import time

from . import config, dialog_db as ddb
from .tg import TgError

log = logging.getLogger("noo.remind")

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_remind (
    dialog_id  INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,
    PRIMARY KEY (dialog_id, chat_id)
);
CREATE TABLE IF NOT EXISTS d_remind_log (
    dialog_id  INTEGER NOT NULL,
    day        TEXT NOT NULL,
    PRIMARY KEY (dialog_id, day)
);
"""


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb._c().commit()


async def handle(text: str, chat_id: int, send) -> bool:
    if text == "/stop":
        await ddb._run("DELETE FROM d_remind WHERE chat_id=?", (chat_id,))
        await send(chat_id, "Напоминаний больше не будет. Включить снова: /remind")
        return True
    if text != "/remind":
        return False
    d = await ddb.latest_open()
    if not d or d["mode"] != "chat":
        await send(chat_id, "Сейчас нет открытого обсуждения.")
        return True
    await ddb._run("INSERT OR IGNORE INTO d_remind (dialog_id, chat_id) VALUES (?,?)", (d["id"], chat_id))
    await send(chat_id, f"Включено. Напишу раз в день, около {config.REMIND_HOUR}:00, и только если в обсуждении есть новое. "
                        "Сообщение у всех одинаковое: бот не знает, какой ник ваш. Выключить: /stop")
    return True


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "новое сообщение"
    return "новых сообщения" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "новых сообщений"


async def run_once(bot, button, now: float | None = None) -> int:
    """Разослать, если пора. Возвращает, скольким отправлено."""
    now = time.time() if now is None else now
    t = time.localtime(now)
    if not config.REMIND_HOUR <= t.tm_hour < config.REMIND_HOUR + 3:    # сервер был выключен — ночью не догоняем
        return 0
    day, sent = time.strftime("%Y-%m-%d", t), 0
    for d in await ddb._all("SELECT * FROM d_dialogs WHERE status='open' AND mode='chat'"):
        if await ddb._one("SELECT 1 FROM d_remind_log WHERE dialog_id=? AND day=?", (d["id"], day)):
            continue
        n = (await ddb._one("SELECT COUNT(*) AS n FROM d_chat WHERE dialog_id=? AND state<>'hidden' AND hour>?",
                            (d["id"], int(now) // 3600 - 24)))["n"]
        if not n:
            continue
        await ddb._run("INSERT INTO d_remind_log (dialog_id, day) VALUES (?,?)", (d["id"], day))   # до рассылки: лучше пропустить, чем повторить
        for r in await ddb._all("SELECT chat_id FROM d_remind WHERE dialog_id=?", (d["id"],)):
            try:
                await bot.call("sendMessage", chat_id=r["chat_id"], reply_markup=button(d["id"], "Открыть обсуждение"),
                               text=f"«{d['title']}»: {n} {_plural(n)} за сутки. Загляните, возможно, кто-то ждёт вашего ответа.\n\nВыключить: /stop")
                sent += 1
            except TgError as e:
                if e.code == 403:       # бота заблокировали
                    await ddb._run("DELETE FROM d_remind WHERE chat_id=?", (r["chat_id"],))
                else:
                    log.warning("напоминание не ушло: %s", e.description)
            except Exception as e:
                log.warning("напоминание не ушло: %s", type(e).__name__)
            await asyncio.sleep(0.05)
    return sent


async def loop(bot, button):
    while True:
        try:
            await run_once(bot, button)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("напоминания")
        await asyncio.sleep(300)
