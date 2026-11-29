"""Проверка initData мини-приложения.

Telegram подписывает initData токеном бота. Подделать её без токена нельзя,
поэтому сервер верит только проверенной подписи: и пользователю, и start_param
(в нём ключ чата). Членство в группе проверяется отдельно, через getChatMember.
Документация: core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""

import hashlib
import hmac
import json
import time
import urllib.parse


class AuthError(Exception):
    pass


def sign(fields: dict, bot_token: str) -> str:
    """Подпись в формате Telegram. Нужна тестам и демо; проверка — check()."""
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()


def check(init_data: str, bot_token: str, max_age: int = 86400, now: float | None = None) -> dict:
    if not init_data or not bot_token:
        raise AuthError("нет initData")
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as e:
        raise AuthError("initData не разбирается") from e
    data = dict(pairs)
    got = data.pop("hash", "")
    if not got or not hmac.compare_digest(sign(data, bot_token), got):
        raise AuthError("подпись не сходится")
    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError as e:
        raise AuthError("плохой auth_date") from e
    if (now or time.time()) - auth_date > max_age:
        raise AuthError("initData устарела, откройте карту заново")
    try:
        user = json.loads(data.get("user") or "{}")
    except ValueError as e:
        raise AuthError("плохой user") from e
    if not user.get("id"):
        raise AuthError("нет пользователя")
    return {"user": user, "start_param": data.get("start_param") or "", "auth_date": auth_date}
