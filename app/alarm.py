"""Пишет организаторам в личку, когда ИИ перестал работать, и когда заработал снова.

Ключ проверяется сам раз в десять минут бесплатным запросом, чтобы об этом первым узнал организатор,
а не участники. Об одной беде — одно сообщение. Нет интернета у самого бота — написать он не сможет,
сообщение уйдёт, когда связь вернётся и беда ещё длится."""

import asyncio
import logging

from . import config, facil

log = logging.getLogger("noo.alarm")
PING = 600
ENOUGH = 3                       # столько сбоев подряд, чтобы не писать из-за одной заминки
TEXT = {
    "key": "ИИ не работает: Anthropic не принимает ключ API. Проверьте ключ в настройках бота и перезапустите его.",
    "money": "ИИ не работает: на счёте Anthropic закончились деньги. Пополните баланс.",
    "down": "ИИ не отвечает уже несколько раз подряд. Похоже на сбой связи или самой Anthropic.",
}
TAIL = "\n\nПока так, новые сообщения в чат не уходят: их нечем проверить на личные данные. Что уже в чате, разберётся само, когда ИИ заработает."
_send = None
_told: str | None = None         # о чём уже написали
_row = 0
_bg: set = set()


def kind(e: BaseException) -> str | None:
    """Что случилось. None — ответ пришёл, просто негодный: это не поломка."""
    code = getattr(e, "status_code", None)
    if code in (401, 403):
        return "key"
    if code == 402 or code == 400 and "credit balance" in str(e).lower():
        return "money"
    if isinstance(e, (ValueError, KeyError, TypeError)) or code == 400:
        return None
    return "down"


async def _tell(text: str) -> bool:
    ok = False
    for admin in config.ADMIN_IDS:
        try:
            await _send(admin, text)
            ok = True
        except Exception as e:
            log.warning("не смог написать организатору: %s", type(e).__name__)
    return ok


def tell(text: str):
    """Письмо организаторам по делу обсуждения."""
    if _send:
        _later(_tell(text))


def _later(coro):
    """Участник не должен ждать, пока письмо организатору уйдёт."""
    t = asyncio.create_task(coro)
    _bg.add(t); t.add_done_callback(_bg.discard)


async def _report(k: str, was: str | None):
    global _told
    if not await _tell(TEXT[k] + TAIL) and _told == k:
        _told = was             # не ушло — напишем при следующем сбое


async def failed(e: BaseException):
    global _told, _row
    k = kind(e)
    if not k:
        return
    _row += 1
    if _send and _told != k and (k != "down" or _row >= ENOUGH and not _told):
        was, _told = _told, k                       # до отправки: сбои приходят пачкой, письмо одно
        _later(_report(k, was))


async def worked(only: str | None = None):
    """only — проверка ключа доказала только то, что ключ годится."""
    global _told, _row
    if only and _told != only:
        return
    _row = 0
    if _told:
        _told = None
        if _send:
            _later(_tell("ИИ снова работает."))
        from . import chat
        await chat.resume()


async def ping():
    try:
        await facil.ping()
    except Exception as e:
        if kind(e) == "key":
            await failed(e)
    else:
        await worked("key")


async def loop(send):
    global _send
    _send = send
    while True:
        if facil.enabled():
            await ping()
        await asyncio.sleep(PING)


def reset():
    global _send, _told, _row
    _send, _told, _row = None, None, 0
