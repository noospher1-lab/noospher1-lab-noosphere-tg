"""Куда встаёт сообщение на карте. Чистые функции без базы и сети.

Правила:
- Форум (группа с темами). Тема = message_thread_id. В теме Telegram помечает
  каждое сообщение как ответ на служебное «тема создана», поэтому такой ответ
  означает «корень темы», а не связь с конкретным сообщением.
- Обычная супергруппа. Тему открывает бот сообщением-якорем (/topic). Ответ на
  якорь — корень этой темы; ответ на другое сообщение наследует его тему.
  Всё остальное — «Общий поток» (тема 0).
"""

import re

GENERAL = 0

_ONLY_SYMBOLS = re.compile(r"^[\W_\d\s]*$", re.UNICODE)
# Реплики, которые почти никогда не несут довода. Это только мгновенный
# первый фильтр: окончательно решает дешёвая модель.
_FILLER = re.compile(
    r"^\W*(\+1?|плюс|согласен|согласна|согл|да|нет|ок|окей|ага|угу|спасибо|спс|ахах\w*|хаха\w*|лол|"
    r"класс|супер|круто|огонь|ого|вау|завидую|ого,?\s*завидую|понял|поняла|ясно|жиза)\W*$", re.I | re.U)


def extract(msg: dict) -> dict | None:
    """Сообщение, которое стоит положить на карту, или None."""
    sender = msg.get("from") or {}
    if sender.get("is_bot"):
        return None
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if not text or text.startswith("/"):
        return None
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) \
        or (msg.get("sender_chat") or {}).get("title") or "Участник"
    reply = msg.get("reply_to_message") or {}
    return {
        "message_id": msg["message_id"],
        "thread_id": msg.get("message_thread_id") if msg.get("is_topic_message") else None,
        "reply_to": reply.get("message_id"),
        "reply_is_topic_start": "forum_topic_created" in reply,
        "author_id": sender.get("id") or (msg.get("sender_chat") or {}).get("id") or 0,
        "author_name": name,
        "text": text[:4000],
        "date": msg.get("date") or 0,
    }


def resolve(ex: dict, is_forum: bool, lookup) -> tuple[int, int | None]:
    """(тема, родитель). lookup(message_id) -> ("topic", tid) | ("msg", tid) | None."""
    reply = ex["reply_to"]
    if is_forum:
        topic = ex["thread_id"] or GENERAL
        if not reply or ex["reply_is_topic_start"] or reply == topic:
            return topic, None
        return topic, reply
    if not reply:
        return GENERAL, None
    found = lookup(reply)
    if found is None:
        # Ответ на сообщение, которого нет на карте (старое, до бота, или шум).
        return GENERAL, None
    kind, tid = found
    if kind == "topic":
        return tid, None
    return tid, reply


def is_noise(text: str) -> bool:
    t = text.strip()
    if len(t) < 12 or _ONLY_SYMBOLS.match(t) or _FILLER.match(t):
        return True
    # короткая реплика без вопроса и без цифр почти всегда реакция
    letters = re.sub(r"[\W\d_]", "", t)
    return len(letters) < 16 and "?" not in t and not re.search(r"\d", t)


def heuristic(text: str, parent_kind: str | None) -> dict:
    """Мгновенная разметка до ИИ, чтобы узел сразу встал на карту с цветом."""
    if is_noise(text):
        kind = "noise"
    elif "?" in text.strip()[-60:]:
        kind = "question"
    else:
        kind = "argument"
    if kind == "noise":
        relation = "none"
    elif parent_kind == "question" and kind != "question":
        relation = "answer"
    elif kind == "question" and parent_kind:
        relation = "question"
    else:
        relation = "none"
    return {"kind": kind, "relation": relation, "summary": ""}
