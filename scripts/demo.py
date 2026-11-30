"""Локальное демо карты без Telegram: python -m scripts.demo, затем
DEV_NOAUTH=1 DB_PATH=data/demo.db uvicorn app.main:app и открыть
http://localhost:8000/app?dev_chat=-1009999999999 . Данные — пример."""

import asyncio
import os
import time

from app import db

CHAT = -1009999999999
NOW = int(time.time())


async def main():
    path = os.environ.get("DB_PATH", "data/demo.db")
    if os.path.exists(path):
        os.remove(path)
    await db.init(path)
    await db.upsert_chat({"id": CHAT, "title": "Ноосфера · демо", "type": "supergroup", "is_forum": True})
    await db.ensure_topic(CHAT, 10, "Временная защита после 2027")
    await db.ensure_topic(CHAT, 20, "Как устроить первый тест")
    M = [
        # id, тема, родитель, автор, имя, текст, kind, relation
        (11, 10, None, 1, "Оля", "Думаю, защиту продлят ещё на год: в прошлый раз решение тоже приняли в последний момент.", "argument", "none"),
        (12, 10, 11, 2, "Игорь", "На каком основании, если Совет ЕС ещё не голосовал?", "question", "question"),
        (13, 10, 12, 3, "Марина", "Предложение Комиссии уже есть, голосование обычно формальность.", "argument", "answer"),
        (14, 10, 11, 4, "Денис", "Не продлят. Страны давят, чтобы людей переводили на национальные статусы.", "argument", "refute"),
        (15, 10, 14, 5, "Аня", "В Польше и Чехии это уже делают, но в Германии пока нет.", "info", "qualify"),
        (16, 10, 14, 2, "Игорь", "Согласен, надо готовить документы на ВНЖ уже сейчас.", "argument", "support"),
        (17, 10, None, 6, "Сергей", "Кто знает, нужен ли перевод диплома для ВНЖ по работе в Болгарии?", "question", "none"),
        (18, 10, 13, 4, "Денис", "Формальность — пока нет политического решения. В этот раз его нет.", "argument", "refute"),
        (19, 10, 16, 1, "Оля", "Тут спорить не о чем: подстраховаться с ВНЖ разумно в любом случае.", "argument", "support"),
        (20, 10, None, 7, "Кирилл", "А что будет с теми, у кого паспорт просрочен?", "question", "none"),
        (21, 10, 11, 8, "Лена", "Плюс", "noise", "none"),
        (22, 10, 15, 3, "Марина", "В Германии Jobcenter уже рассылает письма о смене статуса, так что и там начинается.", "info", "refute"),
        (31, 20, None, 1, "Оля", "Предлагаю 20 человек и одну тему, раунд в день.", "argument", "none"),
        (32, 20, 31, 9, "Паша", "20 мало, позиции не разойдутся. Хотя бы 40.", "argument", "refute"),
        (33, 20, 31, 2, "Игорь", "Как будем отбирать участников, чтобы были разные взгляды?", "question", "question"),
    ]
    for i, (mid, tid, par, uid, name, text, kind, rel) in enumerate(M):
        await db.insert_message(CHAT, {"message_id": mid, "thread_id": tid, "parent_id": par, "author_id": uid,
                                       "author_name": name, "text": text, "date": NOW - 3600 + i * 200},
                                {"kind": kind, "relation": rel, "summary": ""}, ai_done=True)
    await db.save_synth(CHAT, 10, {
        "summary": "Спорят, продлят ли временную защиту после 2027 года. Все сходятся, что документы на ВНЖ "
                   "стоит готовить уже сейчас.",
        "positions": [
            {"title": "Продлят ещё на год, как в прошлый раз", "message_ids": [11, 13], "people": 2,
             "for": [{"text": "Решение о продлении уже принимали в последний момент", "message_ids": [11], "fact": True},
                     {"text": "Предложение Комиссии уже есть, голосование обычно формальность", "message_ids": [13], "fact": True}],
             "against": [{"text": "Без политического решения голосование не формальность", "message_ids": [18], "fact": False}]},
            {"title": "Не продлят, людей переводят на национальные статусы", "message_ids": [14, 18, 22], "people": 2,
             "for": [{"text": "Польша и Чехия уже переводят людей на национальные статусы", "message_ids": [15], "fact": True},
                     {"text": "Jobcenter в Германии рассылает письма о смене статуса", "message_ids": [22], "fact": True}],
             "against": [{"text": "В Германии массового перевода пока нет", "message_ids": [15], "fact": True}]},
        ],
        "cruxes": [{"text": "Будет ли политическое решение в Совете ЕС до конца года", "message_ids": [13, 18]}],
        "open_questions": [
            {"text": "Нужен ли перевод диплома для ВНЖ по работе в Болгарии?", "message_id": 17},
            {"text": "Что будет с теми, у кого паспорт просрочен?", "message_id": 20},
        ],
        "conclusions": [{"text": "Готовить документы на ВНЖ стоит в любом случае", "message_ids": [16, 19]}],
        "source": "ai"})
    await db.insert_poll(CHAT, 10, 23, {"id": "demo-poll", "question": "Продлят ли защиту после 2027?",
                                         "options": [{"text": "Да, ещё на год", "voter_count": 14},
                                                     {"text": "Нет", "voter_count": 9},
                                                     {"text": "Не знаю", "voter_count": 5}],
                                         "total_voter_count": 28}, tracked=True)
    await db.close()
    print("демо-база:", path)


if __name__ == "__main__":
    asyncio.run(main())
