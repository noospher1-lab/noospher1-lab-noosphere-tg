"""Настройки из переменных окружения. Всё, что можно не задавать, имеет рабочее значение."""

import hashlib
import hmac
import os


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


BOT_TOKEN = _env("BOT_TOKEN")
# Адрес, где живёт сервер (https://...). Задан — бот ставит вебхук. Не задан —
# бот сам опрашивает Telegram (удобно на ноутбуке), но карта внутри Telegram
# тогда не откроется: мини-приложению нужен https.
PUBLIC_URL = _env("PUBLIC_URL").rstrip("/")
# Короткое имя мини-приложения из @BotFather (/newapp).
APP_SHORT_NAME = _env("APP_SHORT_NAME", "map")
DB_PATH = _env("DB_PATH", "data/noo.db")

ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY")
# Разметка каждого сообщения — дешёвая модель; сводка темы — сильная.
MODEL_FAST = _env("MODEL_FAST", "claude-haiku-4-5")
MODEL_SYNTH = _env("MODEL_SYNTH", "claude-sonnet-4-5")

AI_WORKER = _env("AI_WORKER", "1") == "1"
AI_INTERVAL = int(_env("AI_INTERVAL", "15"))      # секунд между проходами разметки
SYNTH_GAP = int(_env("SYNTH_GAP", "90"))          # не чаще раза в N секунд на тему

# Только для локальной разработки: карта открывается в браузере без Telegram.
# При заданном PUBLIC_URL выключается принудительно, чтобы не уехать в прод.
DEV_NOAUTH = _env("DEV_NOAUTH") == "1" and not PUBLIC_URL


def webhook_secret() -> str:
    """Секрет вебхука. Telegram присылает его в заголовке, по нему отсекаем
    чужие запросы на /tg/webhook. Если не задан явно — выводится из токена."""
    explicit = _env("WEBHOOK_SECRET")
    if explicit:
        return explicit
    return hmac.new(BOT_TOKEN.encode(), b"noo-webhook", hashlib.sha256).hexdigest()[:48]
