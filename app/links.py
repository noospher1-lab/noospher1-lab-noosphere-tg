"""Ссылки Telegram: на сообщение, на тему, на мини-приложение. Чистые функции."""

import re


def _base(chat_id: int, username: str | None) -> str | None:
    if username:
        return f"https://t.me/{username}"
    s = str(chat_id)
    # Ссылки t.me/c/... есть только у супергрупп (id вида -100XXXXXXXXXX).
    # У обычной группы прямых ссылок на сообщения нет вообще.
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}"
    return None


def message_link(chat_id: int, username: str | None, is_forum: bool,
                 thread_id: int, message_id: int) -> str | None:
    base = _base(chat_id, username)
    if not base:
        return None
    if is_forum and thread_id:
        return f"{base}/{thread_id}/{message_id}"
    return f"{base}/{message_id}"


def topic_link(chat_id: int, username: str | None, is_forum: bool, thread_id: int) -> str | None:
    """Ссылка на тему. В форуме — на саму тему; в обычной супергруппе — на
    сообщение-якорь, с которого бот открыл ветку. Общий поток ссылки не имеет."""
    base = _base(chat_id, username)
    if not base or not thread_id:
        return base if username else None
    return f"{base}/{thread_id}"


# start_param допускает только [A-Za-z0-9_-] и до 64 символов.
def chat_key(chat_id: int) -> str:
    return ("g" if chat_id < 0 else "p") + str(abs(chat_id))


_KEY = re.compile(r"^([gp])(\d{1,20})(?:_t(\d{1,12}))?$")


def decode_chat_key(key: str) -> int | None:
    return decode_start(key)[0]


def decode_start(key: str) -> tuple[int | None, int | None]:
    """start_param: ключ чата и, по желанию, тема (_t123) — чтобы кнопка открыла нужную тему."""
    m = _KEY.match(key or "")
    if not m:
        return None, None
    n = int(m.group(2))
    return (-n if m.group(1) == "g" else n), (int(m.group(3)) if m.group(3) else None)


def app_link(bot_username: str, short_name: str, chat_id: int, topic: int | None = None) -> str:
    key = chat_key(chat_id) + (f"_t{topic}" if topic is not None else "")
    return f"https://t.me/{bot_username}/{short_name}?startapp={key}"


def add_to_group_link(bot_username: str) -> str:
    # admin=... — Telegram сразу предложит выдать эти права. Админ видит все
    # сообщения группы независимо от режима приватности бота.
    return f"https://t.me/{bot_username}?startgroup=map&admin=manage_topics+pin_messages"
