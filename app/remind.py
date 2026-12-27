"""Сводка раз в день: одинаковая для всех, кто вошёл в обсуждение. Включена сразу, /stop выключает.

Личных уведомлений нет намеренно. Чтобы написать «вам ответили», серверу пришлось бы знать,
какой ник у какого аккаунта. Аккаунт запоминается при выдаче пропуска, которого сервер не видит,
без времени и без порядка записи (WITHOUT ROWID), чтобы очередь входа не выдала ник.
В сводке только числа: её может прочесть и тот, кто ещё не ответил сам, чужие мнения ему рано видеть.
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
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS d_remind_off (chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS d_remind_log (
    dialog_id  INTEGER NOT NULL,
    day        TEXT NOT NULL,
    PRIMARY KEY (dialog_id, day)
);
"""


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb._c().commit()


async def add(did: int, chat_id: int):
    await ddb._run("INSERT OR IGNORE INTO d_remind (dialog_id, chat_id) VALUES (?,?)", (did, chat_id))


async def handle(text: str, chat_id: int, send) -> bool:
    if text == "/stop":
        await ddb._run("INSERT OR IGNORE INTO d_remind_off (chat_id) VALUES (?)", (chat_id,))
        await send(chat_id, "Сводок больше не будет. Включить снова: /remind")
        return True
    if text == "/remind":
        await ddb._run("DELETE FROM d_remind_off WHERE chat_id=?", (chat_id,))
        await send(chat_id, f"Включено. Сводка приходит раз в день, около {config.REMIND_HOUR}:00, тем, кто вошёл в обсуждение, "
                            "и только если есть новое. Выключить: /stop")
        return True
    return False


def _n(n: int, one: str, few: str, many: str) -> str:
    w = one if n % 10 == 1 and n % 100 != 11 else few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many
    return f"{n} {w}"


async def digest(did: int, now: float) -> str | None:
    """Что нового на карте за сутки. Одна болтовня без новых мыслей — не повод писать."""
    fresh = await ddb._all("SELECT e.type, MIN(m.hour) AS h FROM d_chat_els e JOIN d_chat_links l ON l.el_id=e.id "
                           "JOIN d_chat m ON m.id=l.msg_id WHERE e.dialog_id=? AND e.active=1 GROUP BY e.id HAVING h>?",
                           (did, int(now) // 3600 - 24))
    c = {t: sum(r["type"] == t for r in fresh) for t in ("position", "argument", "question", "proposal")}
    if not any(c.values()):
        return None
    out = [_n(c["position"], "новая позиция", "новые позиции", "новых позиций") if c["position"] else "",
           _n(c["argument"], "новый довод", "новых довода", "новых доводов") if c["argument"] else "",
           _n(c["proposal"], "новое предложение", "новых предложения", "новых предложений") if c["proposal"] else "",
           _n(c["question"], "новый вопрос", "новых вопроса", "новых вопросов") if c["question"] else ""]
    left = (await ddb._one("SELECT COUNT(*) AS n FROM d_chat_els q WHERE q.dialog_id=? AND q.type='question' AND q.active=1 "
                           "AND EXISTS (SELECT 1 FROM d_chat_links l WHERE l.el_id=q.id) AND NOT EXISTS (SELECT 1 FROM d_chat_els a "
                           "JOIN d_chat_links l ON l.el_id=a.id WHERE a.parent_id=q.id AND a.active=1)", (did,)))["n"]
    return "За сутки: " + ", ".join(x for x in out if x) + "." + \
        (f" Без ответа: {_n(left, 'вопрос', 'вопроса', 'вопросов')}." if left else "")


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
        news = await digest(d["id"], now)
        if not news:
            continue
        await ddb._run("INSERT INTO d_remind_log (dialog_id, day) VALUES (?,?)", (d["id"], day))   # до рассылки: лучше пропустить, чем повторить
        for r in await ddb._all("SELECT chat_id FROM d_remind WHERE dialog_id=? AND chat_id NOT IN (SELECT chat_id FROM d_remind_off)", (d["id"],)):
            try:
                await bot.call("sendMessage", chat_id=r["chat_id"], reply_markup=button(d["id"], "Открыть обсуждение"),
                               text=f"«{d['question']}»\n{news}\n\nВозможно, кто-то ждёт и вашего ответа: это видно внутри.\n\nНе присылать: /stop")
                sent += 1
            except TgError as e:
                if e.code == 403:       # бота заблокировали
                    await ddb._run("DELETE FROM d_remind WHERE chat_id=?", (r["chat_id"],))
                else:
                    log.warning("сводка не ушла: %s", e.description)
            except Exception as e:
                log.warning("сводка не ушла: %s", type(e).__name__)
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
