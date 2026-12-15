"""Запуск: python -m facil. Бот сам опрашивает Telegram (long polling), вебхук и
публичный адрес не нужны."""

import asyncio
import logging

from app.tg import Bot

from . import bot, config, db

log = logging.getLogger("noo.facil")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not config.BOT_TOKEN:
        raise SystemExit("Нужен FACIL_BOT_TOKEN")
    db.conn()
    tg = Bot(config.BOT_TOKEN)
    bot.state["bot"] = tg
    bot.state["me"] = await tg.call("getMe")
    await tg.call("deleteWebhook")
    await tg.call("setMyCommands", commands=[
        {"command": "positions", "description": "Карта позиций"},
        {"command": "forget", "description": "Удалить мои ответы и выйти"}])
    offset = None
    log.info("бот @%s запущен", bot.state["me"]["username"])
    while True:
        try:
            ups = await tg.call("getUpdates", offset=offset, timeout=45,
                                allowed_updates=["message", "callback_query"])
        except Exception:
            log.exception("getUpdates")
            await asyncio.sleep(5)
            continue
        for u in ups:
            offset = u["update_id"] + 1
            asyncio.create_task(_safe(u))


async def _safe(u):
    try:
        await bot.handle_update(u)
    except Exception:
        log.exception("update")  # текст сообщений в лог не пишем


if __name__ == "__main__":
    asyncio.run(main())
