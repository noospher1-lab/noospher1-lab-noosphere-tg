"""Онлайн-поток событий карты: подписчики по чатам, всё в памяти процесса.
Поэтому сервер работает одним воркером."""

import asyncio
from collections import defaultdict

_subs: dict[int, set[asyncio.Queue]] = defaultdict(set)


def subscribe(chat_id: int) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    _subs[chat_id].add(q)
    return q


def unsubscribe(chat_id: int, q: asyncio.Queue):
    _subs[chat_id].discard(q)
    if not _subs[chat_id]:
        _subs.pop(chat_id, None)


def publish(chat_id: int, event: dict):
    for q in list(_subs.get(chat_id, ())):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass  # медленный клиент пропустит событие и догонит при переподключении


def watchers(chat_id: int) -> int:
    return len(_subs.get(chat_id, ()))
