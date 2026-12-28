"""Сервер: вебхук Telegram, бот, онлайн-карта (мини-приложение) и ИИ-воркер."""

import asyncio
import hmac
import json
import logging
import re
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import alarm, ai, auth, chat, config, db, dialog, dialog_db, embed, hub, links, mapper, placement, regions, settings, tg

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("noo")

STATIC = Path(__file__).resolve().parent.parent / "static"
ALLOWED_UPDATES = ["message", "edited_message", "my_chat_member", "poll"]

state: dict = {"bot": None, "me": None, "queue": None}


def make_bot():
    return tg.Bot(config.BOT_TOKEN) if config.BOT_TOKEN else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init(config.DB_PATH)
    await dialog_db.init()
    await chat.init()
    await dialog.remind.init()
    await chat.resume()          # не разобранное до остановки
    state["queue"] = asyncio.Queue()
    tasks = [asyncio.create_task(update_consumer())]
    bot = make_bot()
    state["bot"] = bot
    if bot:
        state["me"] = await bot.call("getMe")
        await setup_bot(bot)
        tasks.append(asyncio.create_task(dialog.remind.loop(bot, dialog.open_button)))
        tasks.append(asyncio.create_task(alarm.loop(lambda to, text: bot.call("sendMessage", chat_id=to, text=text))))
        if config.PUBLIC_URL:
            await bot.call("setWebhook", url=f"{config.PUBLIC_URL}/tg/webhook",
                           secret_token=config.webhook_secret(), allowed_updates=ALLOWED_UPDATES)
            log.info("вебхук: %s/tg/webhook", config.PUBLIC_URL)
        else:
            await bot.call("deleteWebhook")
            tasks.append(asyncio.create_task(poll_loop(bot)))
            log.info("PUBLIC_URL не задан — опрашиваю Telegram сам")
    else:
        log.warning("BOT_TOKEN не задан — бот выключен, работает только карта")
    if config.AI_WORKER:
        if ai.enabled():
            embed.warm()
        tasks.append(asyncio.create_task(ai_loop()))
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        await chat.stop()
        alarm.reset()
        if bot:
            await bot.close()
        await db.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(dialog.router)
app.include_router(chat.router)


async def setup_bot(bot):
    try:
        await bot.call("setMyCommands", scope={"type": "all_group_chats"}, commands=[
            {"command": "topic", "description": "Открыть новую тему: /topic Название"},
            {"command": "vote", "description": "Голосование: /vote Вопрос; вариант 1; вариант 2"},
            {"command": "map", "description": "Кнопка карты обсуждения"},
            {"command": "privacy", "description": "Как писать безопаснее"},
            {"command": "help", "description": "Как это работает"},
        ])
        await bot.call("setMyCommands", scope={"type": "all_private_chats"}, commands=[
            {"command": "start", "description": "Начать обсуждение"},
            {"command": "remind", "description": "Присылать сводку раз в день"},
            {"command": "stop", "description": "Не присылать сводку"},
            {"command": "group", "description": "Подключить карту к группе"},
            {"command": "privacy", "description": "Как писать безопаснее"},
        ])
        for admin in config.ADMIN_IDS:
            await bot.call("setMyCommands", scope={"type": "chat", "chat_id": admin}, commands=[
                {"command": "dialogs", "description": "Обсуждения с фасилитатором"},
                {"command": "new", "description": "Новое: /new Заголовок | Вопрос | Вводный текст"},
                {"command": "round", "description": "Закрыть раунд: /round N"},
                {"command": "report", "description": "Отчёт о тесте: /report N"},
                {"command": "resort", "description": "Разложить чат по карте заново: /resort N"},
                {"command": "speed", "description": "Сравнить быструю и вдумчивую раскладку: /speed N"},
                {"command": "hide", "description": "Скрыть сообщение: /hide N номер"},
                {"command": "checkup", "description": "Проверить, что бот останавливает: адреса, телефоны"},
                {"command": "trial", "description": "Прогоны на выдуманных людях: /trial 1 — логика, /trial 2 — кнопки, /trial 3 — рост и цена"},
                {"command": "dhelp", "description": "Все команды обсуждений"},
                {"command": "start", "description": "Начать обсуждение"},
                {"command": "remind", "description": "Присылать сводку раз в день"},
                {"command": "stop", "description": "Не присылать сводку"},
                {"command": "group", "description": "Подключить карту к группе"},
            ])
    except tg.TgError:
        log.warning("не удалось задать команды", exc_info=True)


# --- приём обновлений ---------------------------------------------------------

@app.post("/tg/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(None)):
    if not hmac.compare_digest(x_telegram_bot_api_secret_token or "", config.webhook_secret()):
        raise HTTPException(403)
    # Очередь, а не задача на каждое обновление: родитель должен встать на
    # карту раньше ответа на него, иначе связь потеряется.
    await state["queue"].put(await request.json())
    return {"ok": True}


async def poll_loop(bot):
    offset = None
    while True:
        try:
            updates = await bot.call("getUpdates", offset=offset, timeout=30, allowed_updates=ALLOWED_UPDATES)
            for u in updates:
                offset = u["update_id"] + 1
                await state["queue"].put(u)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("getUpdates упал, повтор через 5 с", exc_info=True)
            await asyncio.sleep(5)


async def update_consumer():
    while True:
        u = await state["queue"].get()
        try:
            await handle_update(u)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("обновление %s не обработано", u.get("update_id"))


async def handle_update(u: dict):
    if "my_chat_member" in u:
        await on_membership(u["my_chat_member"])
        return
    if "poll" in u:
        await on_poll(u["poll"])
        return
    edited = "edited_message" in u
    msg = u.get("edited_message") or u.get("message")
    if not msg:
        return
    chat = msg["chat"]
    if chat["type"] == "private":
        await on_private(msg)
        return
    if chat["type"] not in ("group", "supergroup"):
        return
    cid = chat["id"]
    if msg.get("migrate_to_chat_id"):
        await db.migrate_chat(cid, msg["migrate_to_chat_id"])
        return
    await db.upsert_chat(chat)
    if "forum_topic_created" in msg:
        await add_topic(cid, msg["message_thread_id"], msg["forum_topic_created"].get("name"))
        return
    if "forum_topic_edited" in msg and msg["forum_topic_edited"].get("name"):
        await add_topic(cid, msg["message_thread_id"], msg["forum_topic_edited"]["name"])
        return
    if "poll" in msg and not edited:
        # опрос, созданный человеком: на карте он будет, но счёт голосов
        # Telegram присылает боту только по его собственным опросам
        tid = await topic_of(cid, bool(chat.get("is_forum")), msg)
        await db.ensure_topic(cid, tid, None, "Общая тема" if chat.get("is_forum") else "Общий поток")
        await db.insert_poll(cid, tid, msg["message_id"], msg["poll"], tracked=False)
        await publish_poll(cid, msg["poll"]["id"])
        return
    text = msg.get("text") or ""
    if text.startswith("/") and not edited:
        await on_command(msg)
        return
    ex = placement.extract(msg)
    if not ex:
        return
    if edited:
        await on_edit(cid, ex)
    else:
        await on_message(cid, bool(chat.get("is_forum")), ex)


async def add_topic(cid: int, thread_id: int, title: str | None):
    await db.ensure_topic(cid, thread_id, title)
    chat = await db.get_chat(cid)
    hub.publish(cid, {"type": "topic", "topic": topic_out(await db.get_topic(cid, thread_id), chat)})


async def on_message(cid: int, is_forum: bool, ex: dict):
    # lookup — асинхронный, а resolve — чистая функция; поэтому ищем заранее
    found = await db.lookup(cid, ex["reply_to"]) if ex["reply_to"] and not is_forum else None
    topic, parent = placement.resolve(ex, is_forum, lambda _mid: found)
    await db.ensure_topic(cid, topic, None, "Общая тема" if is_forum else "Общий поток")
    parent_row = await db.get_message(cid, parent) if parent else None
    if parent and not parent_row:
        parent = None   # ответ на сообщение, которого нет на карте
    labels = ai.instant_labels(ex["text"], parent_row["kind"] if parent_row else None)
    rec = {**ex, "thread_id": topic, "parent_id": parent}
    await db.insert_message(cid, rec, labels, ai_done=not ai.enabled())
    # с ИИ тема пересобирается после разметки, и только если сообщение по существу
    if not ai.enabled() and labels["kind"] in ai.SUBSTANTIVE:
        await db.mark_dirty(cid, topic)
    chat = await db.get_chat(cid)
    hub.publish(cid, {"type": "node", "node": node_out(await db.get_message(cid, ex["message_id"]), chat)})


async def on_edit(cid: int, ex: dict):
    row = await db.get_message(cid, ex["message_id"])
    if not row:
        return
    parent_row = await db.get_message(cid, row["parent_id"]) if row["parent_id"] else None
    labels = ai.instant_labels(ex["text"], parent_row["kind"] if parent_row else None)
    await db.update_text(cid, ex["message_id"], ex["text"], labels, ai_done=not ai.enabled())
    await db.mark_dirty(cid, row["thread_id"])
    chat = await db.get_chat(cid)
    hub.publish(cid, {"type": "node", "node": node_out(await db.get_message(cid, ex["message_id"]), chat)})


# --- тексты бота ---------------------------------------------------------------

PRIVACY_TEXT = """Как писать безопаснее

Telegram знает номер телефона и IP каждого участника. Наш сервер IP не записывает, но хостинг видит подключение, когда вы открываете карту.

Если тема для вас опасна:
1. Пишите с отдельного аккаунта Telegram, не связанного с вами. Например, с анонимным номером +888 с Fragment.
2. Включите Tor на всё устройство: Orbot в режиме VPN (Android, iOS). Прокси в настройках Telegram карту не защищает: она открывается мимо него.
3. Не пишите деталей, по которым вас можно узнать: город, работа, родственники, даты.

Пока участников мало, сообщение и вход на карту можно сопоставить по времени даже через Tor."""


def map_button(cid: int) -> dict:
    me = state["me"]["username"]
    return {"inline_keyboard": [[{"text": "Открыть карту", "url": links.app_link(me, config.APP_SHORT_NAME, cid)}]]}


def welcome_text(chat: dict, is_admin: bool) -> str:
    parts = ["Я строю карту этого обсуждения: какие есть позиции, где спорят и какие вопросы остались без ответа. "
             "Карта обновляется онлайн, а из любой её точки можно перейти к сообщению и ответить."]
    if chat.get("username"):
        parts.append("Сообщения этого чата обрабатываются ИИ и выводятся на карту. Чат открытый, "
                     "поэтому карту может открыть любой, у кого есть ссылка.")
    else:
        parts.append("Сообщения этого чата обрабатываются ИИ и выводятся на карту. Карту видят только участники группы.")
    parts.append("/topic Название — открыть новую тему\n"
                 "/vote Вопрос; вариант 1; вариант 2 — голосование, результаты видны на карте\n"
                 "/regions — нужен ли регион в голосованиях этой темы (для админов)\n"
                 "/map — кнопка карты\n"
                 "/privacy — как писать безопаснее, если тема для вас опасна")
    if not is_admin:
        parts.append("Чтобы видеть все сообщения, мне нужны права администратора.")
    if chat.get("type") == "group" or not chat.get("is_forum"):
        parts.append("Совет: включите в настройках группы «Темы». Тогда каждая тема станет отдельной веткой, "
                     "а переход из карты к сообщению заработает для всех.")
    return "\n\n".join(parts)


async def send(cid: int, text: str, thread_id: int | None = None, markup: dict | None = None,
               reply_to: int | None = None) -> dict | None:
    try:
        return await state["bot"].call(
            "sendMessage", chat_id=cid, text=text, message_thread_id=thread_id, reply_markup=markup,
            reply_parameters={"message_id": reply_to, "allow_sending_without_reply": True} if reply_to else None,
            link_preview_options={"is_disabled": True})
    except tg.TgError:
        log.warning("sendMessage в %s не прошёл", cid, exc_info=True)
        return None


async def on_membership(upd: dict):
    me = state["me"]
    if not me or upd["new_chat_member"]["user"]["id"] != me["id"]:
        return
    chat = upd["chat"]
    if chat["type"] not in ("group", "supergroup"):
        return
    old, new = upd["old_chat_member"]["status"], upd["new_chat_member"]["status"]
    if new in ("left", "kicked"):
        return
    await db.upsert_chat(chat)
    if old in ("left", "kicked"):
        sent = await send(chat["id"], welcome_text(chat, new == "administrator"), markup=map_button(chat["id"]))
        if sent and new == "administrator":
            try:
                await state["bot"].call("pinChatMessage", chat_id=chat["id"], message_id=sent["message_id"],
                                        disable_notification=True)
            except tg.TgError:
                pass
    elif new == "administrator" and old != "administrator":
        await send(chat["id"], "Теперь я вижу все сообщения и вывожу их на карту.", markup=map_button(chat["id"]))


async def dialog_send(cid: int, text: str, markup: dict | None = None, html: bool = False):
    try:
        await state["bot"].call("sendMessage", chat_id=cid, text=text, reply_markup=markup,
                                parse_mode="HTML" if html else None, link_preview_options={"is_disabled": True})
    except tg.TgError:
        log.warning("sendMessage в %s не прошёл", cid, exc_info=True)


async def on_private(msg: dict):
    if await dialog.handle_private(msg, state["bot"], state["me"], dialog_send):
        return
    text = msg.get("text") or ""
    if text.startswith("/privacy"):
        await send(msg["chat"]["id"], PRIVACY_TEXT)
        return
    if not text.startswith(("/start", "/group")):
        return
    me = state["me"]["username"]
    await send(msg["chat"]["id"],
               "Добавьте меня в группу, и у обсуждения появится онлайн-карта: позиции, споры, открытые вопросы. "
               "Из карты можно перейти к любому сообщению и ответить.",
               markup={"inline_keyboard": [[{"text": "Добавить в группу", "url": links.add_to_group_link(me)}]]})


async def on_command(msg: dict):
    text = msg.get("text") or ""
    head, _, arg = text.partition(" ")
    name, _, mention = head[1:].partition("@")
    if mention and mention.lower() != state["me"]["username"].lower():
        return
    chat = msg["chat"]
    thread = msg.get("message_thread_id") if msg.get("is_topic_message") else None
    cmd = name.lower()
    if cmd == "topic":
        await cmd_topic(msg, arg.strip())
    elif cmd in ("map", "start"):
        await send(chat["id"], "Карта обсуждения:", thread, map_button(chat["id"]))
    elif cmd == "vote":
        await cmd_vote(msg, arg)
    elif cmd == "privacy":
        await send(chat["id"], PRIVACY_TEXT, thread)
    elif cmd == "regions":
        await cmd_regions(msg, arg.strip().lower())
    elif cmd == "help":
        await send(chat["id"], welcome_text(chat, True), thread, map_button(chat["id"]))


async def cmd_topic(msg: dict, title: str):
    chat = msg["chat"]
    cid = chat["id"]
    if not title:
        await send(cid, "Напишите название: /topic Как устроить первый тест", reply_to=msg["message_id"],
                   thread_id=msg.get("message_thread_id") if msg.get("is_topic_message") else None)
        return
    title = title[:120]
    if chat.get("is_forum"):
        try:
            t = await state["bot"].call("createForumTopic", chat_id=cid, name=title)
        except tg.TgError as e:
            await send(cid, f"Не получилось создать тему: {e.description}. Дайте мне право управлять темами.",
                       reply_to=msg["message_id"])
            return
        tid = t["message_thread_id"]
        await add_topic(cid, tid, title)
        await send(cid, f"Тема «{title}» открыта. Пишите здесь — сообщения появятся на карте.", tid, map_button(cid))
        return
    sent = await send(cid, f"Тема: {title}\n\nЧтобы попасть в эту ветку карты, отвечайте на это сообщение "
                           f"или на ответы к нему.", markup=map_button(cid))
    if sent:
        await add_topic(cid, sent["message_id"], title)


async def topic_of(cid: int, is_forum: bool, msg: dict) -> int:
    if is_forum:
        return msg.get("message_thread_id") if msg.get("is_topic_message") else placement.GENERAL
    reply = (msg.get("reply_to_message") or {}).get("message_id")
    found = await db.lookup(cid, reply) if reply else None
    return found[1] if found else placement.GENERAL


async def cmd_vote(msg: dict, arg: str):
    """Голосование в карте, а не опрос Telegram: так голос можно разложить по регионам,
    и при этом никто в чате не видит, кто как проголосовал."""
    chat = msg["chat"]
    cid = chat["id"]
    thread = msg.get("message_thread_id") if msg.get("is_topic_message") else None
    parts = [x.strip() for x in re.split(r"[;\n]", arg) if x.strip()]
    if len(parts) < 3:
        await send(cid, "Так: /vote Продлят ли защиту после 2027?; Да; Нет; Не знаю", thread,
                   reply_to=msg["message_id"])
        return
    question, options = parts[0][:300], [o[:100] for o in parts[1:11]]
    tid = await topic_of(cid, bool(chat.get("is_forum")), msg)
    await db.ensure_topic(cid, tid, None, "Общая тема" if chat.get("is_forum") else "Общий поток")
    mode = settings.region_mode(await db.get_chat(cid), await db.get_topic(cid, tid))
    text = "Голосование: " + question + "\n\n" + "\n".join(f"• {o}" for o in options) + \
        "\n\nГолосуют в карте. " + VOTE_REGION_NOTE[mode] + "Кто как проголосовал, не видит никто."
    me = state["me"]["username"]
    sent = await send(cid, text, thread, {"inline_keyboard": [[{"text": "Голосовать",
                                                               "url": links.app_link(me, config.APP_SHORT_NAME, cid, tid)}]]})
    if not sent:
        return
    poll_id = await db.create_map_poll(cid, tid, sent["message_id"], question, options, mode)
    await publish_poll(cid, poll_id)


VOTE_REGION_NOTE = {
    "off": "",
    "optional": "Можно указать свой регион, тогда в итогах будет видно, как голосуют в разных областях. ",
    "required": "Нужно один раз указать свой регион: в итогах будет видно, как голосуют в разных областях. ",
}
MODE_WORDS = {"off": "off", "нет": "off", "выкл": "off", "optional": "optional", "желанию": "optional",
              "по желанию": "optional", "required": "required", "обязательно": "required", "да": "required"}
MODE_TEXT = {"off": "регион не спрашиваем", "optional": "регион по желанию",
             "required": "без региона голосовать нельзя"}


async def is_admin(chat: dict, user_id: int | None) -> bool:
    if user_id is None:
        return False
    if config.DEV_NOAUTH and not state["bot"]:
        return True   # локальная разработка без бота
    key = (chat["id"], -user_id)
    hit = _member_cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        m = await state["bot"].call("getChatMember", chat_id=chat["id"], user_id=user_id)
        ok = m["status"] in ("creator", "administrator")
    except tg.TgError:
        ok = False
    _member_cache[key] = (time.time(), ok)
    return ok


async def apply_settings(cid: int, topic: int | None, regions_mode: str | None):
    """topic=None — по умолчанию для чата; regions_mode=None у темы — как у чата."""
    if topic is None:
        chat = await db.get_chat(cid)
        cur = settings.clean(settings.parse(chat.get("settings")))
        if regions_mode:
            cur["regions"] = regions_mode
        await db.set_chat_settings(cid, cur)
        tids = [t["thread_id"] for t in (await db.chat_map(cid))[0]]
    else:
        t = await db.get_topic(cid, topic)
        cur = settings.clean(settings.parse(t.get("settings")))
        if regions_mode:
            cur["regions"] = regions_mode
        else:
            cur.pop("regions", None)
        await db.set_topic_settings(cid, topic, cur)
        tids = [topic]
    for tid in tids:   # разбивку позиций по регионам пересчитываем сразу, без ИИ
        await publish_map(cid, tid)
    hub.publish(cid, {"type": "settings"})


async def cmd_regions(msg: dict, arg: str):
    chat = msg["chat"]
    cid = chat["id"]
    thread = msg.get("message_thread_id") if msg.get("is_topic_message") else None
    sender = (msg.get("from") or {}).get("id")
    anon_admin = (msg.get("sender_chat") or {}).get("id") == cid
    if not anon_admin and not await is_admin(chat, sender):
        await send(cid, "Менять настройки карты могут только админы группы.", thread, reply_to=msg["message_id"])
        return
    tid = await topic_of(cid, bool(chat.get("is_forum")), msg) if thread else None
    mode = MODE_WORDS.get(arg)
    if arg in ("чат", "как в чате", "inherit") and tid is not None:
        await apply_settings(cid, tid, None)
    elif not mode:
        where = "в этой теме" if tid is not None else "по умолчанию для всех тем"
        cur = settings.region_mode(await db.get_chat(cid), await db.get_topic(cid, tid) if tid is not None else None)
        await send(cid, f"Сейчас {where}: {MODE_TEXT[cur]}.\n\n/regions нет — не спрашивать\n"
                        "/regions по желанию\n/regions обязательно — без региона голосовать нельзя" +
                   ("\n/regions как в чате — убрать настройку темы" if tid is not None else "") +
                   "\n\nДействует на новые голосования. Удобнее — в карте, кнопка «Настройки».",
                   thread, reply_to=msg["message_id"])
        return
    else:
        if tid is not None:
            await db.ensure_topic(cid, tid, None, "Общая тема" if chat.get("is_forum") else "Общий поток")
        await apply_settings(cid, tid, mode)
    cur = settings.region_mode(await db.get_chat(cid), await db.get_topic(cid, tid) if tid is not None else None)
    await send(cid, ("В этой теме" if tid is not None else "Во всех темах по умолчанию") + f": {MODE_TEXT[cur]}. "
               "Действует на новые голосования.", thread, reply_to=msg["message_id"])


async def on_poll(poll: dict):
    row = await db.update_poll(poll)
    if row:
        await publish_poll(row["chat_id"], row["poll_id"])


async def publish_poll(cid: int, poll_id: str):
    row = await db.get_poll(poll_id)
    chat = await db.get_chat(cid)
    if row and chat:
        hub.publish(cid, {"type": "poll", "poll": await poll_full(row, chat)})


# --- ИИ-воркер -----------------------------------------------------------------

async def ai_loop():
    while True:
        try:
            await ai_pass()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("проход ИИ упал")
        await asyncio.sleep(config.AI_INTERVAL)


async def ai_pass():
    # 1) дешёвая модель размечает новые сообщения
    rows = await db.pending(40)
    by_chat: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_chat[r["chat_id"]].append(r)
    touched: set[tuple[int, int]] = set()
    for cid, batch in by_chat.items():
        items = []
        for r in batch:
            p = await db.get_message(cid, r["parent_id"]) if r["parent_id"] else None
            items.append({"id": r["message_id"], "text": r["text"], "parent": p["text"][:600] if p else None})
        labels = await ai.classify(items)
        chat = await db.get_chat(cid)
        for r in batch:
            lab = labels.get(r["message_id"])
            if not lab:
                continue
            await db.set_labels(cid, r["message_id"], lab["kind"], lab["relation"], lab["summary"])
            if r["edited"] or r["map_state"] == "linked":
                await db.unlink_message(cid, r["message_id"])   # смысл мог измениться
                touched.add((cid, r["thread_id"]))
            await db.set_map_state(cid, r["message_id"], "pending" if lab["kind"] in ai.SUBSTANTIVE else "ignored")
            hub.publish(cid, {"type": "node", "node": node_out(await db.get_message(cid, r["message_id"]), chat)})
    if ai.enabled():
        # 2) прикрепление по смыслу, 3) правки карты по входящим, 4) редкая уборка
        touched |= await mapper.route_pass()
        touched |= await mapper.update_pass()
        touched |= await mapper.consolidate_pass()
        for cid, tid in touched:
            await publish_map(cid, tid)
        return
    # без ключа ИИ — карта по правилам: только вопросы без ответа
    for t in await db.dirty_topics(config.SYNTH_GAP):
        msgs = await db.topic_messages(t["chat_id"], t["thread_id"])
        synth = ai.fallback_synth(msgs)
        await db.save_synth(t["chat_id"], t["thread_id"], synth)
        hub.publish(t["chat_id"], {"type": "synth", "topic": t["thread_id"], "synth": synth})


async def publish_map(cid: int, tid: int):
    synth = await mapper.render(cid, tid)
    await db.save_synth(cid, tid, synth)
    hub.publish(cid, {"type": "synth", "topic": tid, "synth": synth})


# --- карта (мини-приложение) ------------------------------------------------------

def node_out(r: dict, chat: dict) -> dict:
    return {"id": r["message_id"], "topic": r["thread_id"], "parent": r["parent_id"],
            "author": r["author_name"], "text": r["text"], "date": r["date"], "kind": r["kind"],
            "relation": r["relation"], "summary": r["summary"], "edited": bool(r["edited"]),
            "pending": ai.enabled() and not r["ai_done"],
            "link": links.message_link(chat["id"], chat.get("username"), bool(chat.get("is_forum")),
                                       r["thread_id"], r["message_id"])}


def poll_out(p: dict, chat: dict) -> dict:
    return {"id": p["poll_id"], "topic": p["thread_id"], "question": p["question"],
            "options": json.loads(p["options"]), "total": p["total"], "closed": bool(p["closed"]),
            "tracked": bool(p["tracked"]),
            "link": links.message_link(chat["id"], chat.get("username"), bool(chat.get("is_forum")),
                                       p["thread_id"], p["message_id"])}


def region_counts(people_regions: list[list[str] | None]) -> dict:
    """Сводка по регионам: только регионы, где не меньше REGION_MIN человек, чтобы никого не вычислить."""
    counts: dict[str, int] = {}
    unknown = 0
    for rs in people_regions:
        if not rs:
            unknown += 1
            continue
        for r in rs:
            counts[r] = counts.get(r, 0) + 1
    shown = {r: n for r, n in counts.items() if n >= config.REGION_MIN}
    return {"shown": dict(sorted(shown.items(), key=lambda x: -x[1])),
            "hidden": sum(n for r, n in counts.items() if r not in shown), "unknown": unknown}


async def poll_full(p: dict, chat: dict) -> dict:
    out = poll_out(p, chat)
    out["source"] = p.get("source") or "telegram"
    if out["source"] != "map":
        return out
    votes = await db.poll_votes(p["poll_id"])
    mode = p.get("region_mode") or "required"
    out["region_mode"] = mode
    n = len(out["options"])
    counts = [0] * n
    by_region: dict[str, list[int]] = {}
    for v in votes:
        if 0 <= v["option"] < n:
            counts[v["option"]] += 1
            for r in v["regions"]:
                by_region.setdefault(r, [0] * n)[v["option"]] += 1
    for o, c in zip(out["options"], counts):
        o["votes"] = c
    out["total"] = len(votes)
    if mode == "off":
        return out
    out["regions_unknown"] = sum(1 for v in votes if not v["regions"])
    out["regions"] = [{"region": r, "options": c, "total": sum(c)}
                      for r, c in sorted(by_region.items(), key=lambda x: -sum(x[1])) if sum(c) >= config.REGION_MIN]
    out["regions_hidden"] = sum(sum(c) for c in by_region.values() if sum(c) < config.REGION_MIN)
    by_macro: dict[str, list[int]] = {}
    for v in votes:
        if 0 <= v["option"] < n:
            for m in regions.macros(v["regions"]):
                by_macro.setdefault(m, [0] * n)[v["option"]] += 1
    out["macros"] = [{"region": m, "options": by_macro[m], "total": sum(by_macro[m])}
                     for m in regions.MACROS if m in by_macro and sum(by_macro[m]) >= config.REGION_MIN]
    return out


def topic_out(t: dict, chat: dict) -> dict:
    own = settings.clean(settings.parse(t.get("settings")))
    return {"id": t["thread_id"], "title": t["title"], "synth": json.loads(t["synth"]) if t["synth"] else None,
            "settings": {"regions": settings.region_mode(chat, t), "own_regions": own.get("regions")},
            "link": links.topic_link(chat["id"], chat.get("username"), bool(chat.get("is_forum")), t["thread_id"])}


_member_cache: dict[tuple[int, int], tuple[float, bool]] = {}


async def can_view(chat: dict, user_id: int) -> bool:
    if chat.get("username"):
        return True   # открытый чат читает кто угодно, карта не раскрывает больше
    key = (chat["id"], user_id)
    hit = _member_cache.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        m = await state["bot"].call("getChatMember", chat_id=chat["id"], user_id=user_id)
        ok = m["status"] in ("creator", "administrator", "member") or \
            (m["status"] == "restricted" and m.get("is_member"))
    except tg.TgError:
        ok = False
    _member_cache[key] = (time.time(), ok)
    return ok


async def viewer_chat(init: str, dev_chat: str | None) -> dict:
    return (await viewer(init, dev_chat))[0]


async def viewer(init: str, dev_chat: str | None, dev_user: int | None = None) -> tuple[dict, int | None, int | None]:
    """Чат, id пользователя и тема из кнопки. В режиме разработки пользователь — dev_user."""
    if config.DEV_NOAUTH and dev_chat:
        chat = await db.get_chat(int(dev_chat))
        if not chat:
            raise HTTPException(404, "чат не найден")
        return chat, dev_user, None
    if not state["bot"]:
        raise HTTPException(503, "бот не настроен")
    try:
        d = auth.check(init, config.BOT_TOKEN)
    except auth.AuthError as e:
        raise HTTPException(401, str(e))
    cid, start_topic = links.decode_start(d["start_param"])
    chat = await db.get_chat(cid) if cid is not None else None
    if not chat:
        raise HTTPException(404, "Эта карта не найдена. Откройте её кнопкой из чата.")
    if not await can_view(chat, d["user"]["id"]):
        raise HTTPException(403, "Карту видят только участники группы.")
    return chat, d["user"]["id"], start_topic


@app.get("/app")
async def app_page():
    return FileResponse(STATIC / "map.html", headers={"Cache-Control": "no-cache"})


# Проверка: тянет ли телефон распознавание речи сам, без сервера. Заголовки разрешают странице считать в несколько потоков.
ISOLATED = {"Cache-Control": "no-cache", "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp"}


@app.get("/voicetest")
async def voicetest_page():
    return FileResponse(STATIC / "voicetest.html", headers=ISOLATED)


@app.get("/voicetest/worker.js")
async def voicetest_worker():
    return FileResponse(STATIC / "voicetest-worker.js", media_type="text/javascript", headers=ISOLATED)


@app.get("/api/map")
async def api_map(init: str = "", dev_chat: str | None = None, dev_user: int | None = None,
                  x_init_data: str | None = Header(None)):
    chat, uid, start_topic = await viewer(x_init_data or init, dev_chat, dev_user)
    topics, msgs = await db.chat_map(chat["id"])
    me = None
    if uid is not None:
        reg = await db.get_regions(uid)
        me = {"regions": reg["regions"] if reg else [],
              "next_change": (reg["set_at"] + config.REGION_LOCK_DAYS * 86400) if reg else 0,
              "votes": await db.my_votes(chat["id"], uid)}
    return {"chat": {"title": chat["title"], "is_forum": bool(chat["is_forum"]),
                     "public": bool(chat.get("username")), "links": links.message_link(
                         chat["id"], chat.get("username"), False, 0, 1) is not None},
            "topics": [topic_out(t, chat) for t in topics],
            "polls": [await poll_full(p, chat) for p in await db.chat_polls(chat["id"])],
            "me": me, "start_topic": start_topic, "region_list": regions.GROUPS, "region_min": config.REGION_MIN,
            "settings": settings.effective(chat), "admin": await is_admin(chat, uid),
            # шум на карту не идёт вообще, даже в граф
            "nodes": [dict(node_out(m, chat), mine=uid is not None and m["author_id"] == uid)
                      for m in msgs if m["kind"] != "noise"]}


@app.post("/api/unlink")
async def api_unlink(request: Request, x_init_data: str | None = Header(None), dev_chat: str | None = None):
    """«Это не сюда»: автор убирает своё сообщение с места на карте, его разберут заново."""
    chat, uid, _ = await viewer(x_init_data or "", dev_chat)
    body = await request.json()
    m = await db.get_message(chat["id"], int(body.get("message_id") or 0))
    if not m:
        raise HTTPException(404, "Сообщение не найдено.")
    if uid is not None and m["author_id"] != uid:
        raise HTTPException(403, "Переместить можно только своё сообщение.")
    await db.unlink_message(chat["id"], m["message_id"])
    await db.set_map_state(chat["id"], m["message_id"], "inbox")
    await publish_map(chat["id"], m["thread_id"])
    return {"ok": True}


@app.get("/api/stream")
async def api_stream(request: Request, init: str = "", dev_chat: str | None = None):
    chat = await viewer_chat(init, dev_chat)
    cid = chat["id"]
    q = hub.subscribe(cid)

    async def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            hub.unsubscribe(cid, q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/me/regions")
async def api_set_regions(request: Request, x_init_data: str | None = Header(None), dev_chat: str | None = None,
                          dev_user: int | None = None):
    _, uid, _ = await viewer(x_init_data or "", dev_chat, dev_user)
    if uid is None:
        raise HTTPException(401, "Откройте карту из Telegram.")
    rs = regions.clean((await request.json()).get("regions"))
    if rs is None:
        raise HTTPException(400, "Укажите одну или две области из списка.")
    cur = await db.get_regions(uid)
    if cur and cur["regions"] != rs:
        until = cur["set_at"] + config.REGION_LOCK_DAYS * 86400
        if time.time() < until:
            raise HTTPException(409, "Регион можно менять раз в год. Следующая смена — " +
                                time.strftime("%d.%m.%Y", time.gmtime(until)) + ".")
    if not cur or cur["regions"] != rs:
        await db.set_regions(uid, rs)
    return {"ok": True, "regions": rs}


@app.post("/api/vote")
async def api_vote(request: Request, x_init_data: str | None = Header(None), dev_chat: str | None = None,
                   dev_user: int | None = None):
    chat, uid, _ = await viewer(x_init_data or "", dev_chat, dev_user)
    if uid is None:
        raise HTTPException(401, "Откройте карту из Telegram.")
    body = await request.json()
    p = await db.get_poll(str(body.get("poll_id") or ""))
    if not p or p["chat_id"] != chat["id"] or (p.get("source") or "telegram") != "map":
        raise HTTPException(404, "Голосование не найдено.")
    if p["closed"]:
        raise HTTPException(409, "Голосование закрыто.")
    opt = body.get("option")
    if not isinstance(opt, int) or not 0 <= opt < len(json.loads(p["options"])):
        raise HTTPException(400, "Нет такого варианта.")
    mode = p.get("region_mode") or "required"
    reg = await db.get_regions(uid) if mode != "off" else None
    if mode == "required" and not reg:
        raise HTTPException(428, "Чтобы голосовать в этом голосовании, укажите свой регион.")
    # где регион не нужен, его не пишем даже в голос
    await db.cast_vote(p["poll_id"], uid, opt, reg["regions"] if reg else [])
    await publish_poll(chat["id"], p["poll_id"])
    return {"ok": True}


@app.post("/api/settings")
async def api_settings(request: Request, x_init_data: str | None = Header(None), dev_chat: str | None = None,
                       dev_user: int | None = None):
    chat, uid, _ = await viewer(x_init_data or "", dev_chat, dev_user)
    if not await is_admin(chat, uid):
        raise HTTPException(403, "Настройки карты меняют только админы группы.")
    body = await request.json()
    mode = body.get("regions")
    topic = body.get("topic")
    if mode is not None and mode not in settings.REGION_MODES:
        raise HTTPException(400, "Нет такого режима.")
    if topic is None and mode is None:
        raise HTTPException(400, "Для всего чата режим нужно выбрать.")
    if topic is not None:
        if not isinstance(topic, int) or not await db.get_topic(chat["id"], topic):
            raise HTTPException(404, "Тема не найдена.")
    await apply_settings(chat["id"], topic, mode)
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    return {"ok": True, "bot": bool(state["bot"]), "ai": ai.enabled(), "embed": embed.status(),
            "voice": dialog.voice.status()}
