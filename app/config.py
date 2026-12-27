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
AI_INTERVAL = int(_env("AI_INTERVAL", "15"))      # секунд между проходами разметки и карты
SYNTH_GAP = int(_env("SYNTH_GAP", "90"))          # без ключа ИИ: пересборка карты по правилам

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

# --- карта как память (mapper.py) ---
DUP_SIM = float(_env("DUP_SIM", "0.85"))          # выше — повтор, прикрепить без модели
PLACE_SIM = float(_env("PLACE_SIM", "0.5"))       # выше — кандидат, решает дешёвая модель
INBOX_MIN = int(_env("INBOX_MIN", "12"))          # столько нового во входящих — правим карту
INBOX_MAX_AGE = int(_env("INBOX_MAX_AGE", "900")) # или если самое старое ждёт дольше, сек
UPDATE_GAP = int(_env("UPDATE_GAP", "60"))        # не чаще раза в N секунд на тему
CONSOLIDATE_EVERY = int(_env("CONSOLIDATE_EVERY", "86400"))  # уборка карты раз в сутки
PROMOTE_REPLIES = int(_env("PROMOTE_REPLIES", "3"))  # столько ответов — сообщение важное

# --- регионы ---
REGION_MIN = int(_env("REGION_MIN", "5"))          # регион с меньшим числом людей не показываем
REGION_LOCK_DAYS = int(_env("REGION_LOCK_DAYS", "365"))  # менять регион не чаще раза в N дней

# --- обсуждение с фасилитатором (app/dialog.py) ---
# Фасилитатор говорит с людьми о трудном — нужна сильная модель.
MODEL_FACIL = _env("MODEL_FACIL", "claude-opus-5-5")
# Opus 5.5 всегда «думает», и эти токены входят в max_tokens. Запас сверх длины ответа:
# без него ответ обрывается на середине. Платим только за то, что реально потрачено.
FACIL_THINK_RESERVE = int(_env("FACIL_THINK_RESERVE", "8000"))
# Telegram ID организаторов через запятую: только они создают обсуждения и ведут раунды.
ADMIN_IDS = {int(x) for x in _env("ADMIN_IDS").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
# Короткое имя второго мини-приложения из @BotFather (/newapp, URL .../dialog).
DIALOG_APP_SHORT_NAME = _env("DIALOG_APP_SHORT_NAME", "dialog")
# Лимиты на участника за раунд: защита бюджета и от флуда.
DIALOG_TURNS_PER_ROUND = int(_env("DIALOG_TURNS_PER_ROUND", "40"))
DIALOG_CHECKS_PER_ROUND = int(_env("DIALOG_CHECKS_PER_ROUND", "60"))
# --- общий чат (app/chat.py) ---
# Сколько модель размышляет перед ответом: low | medium | high. Главный рычаг скорости и цены.
EFFORT_TALK = _env("EFFORT_TALK", "low")                  # разговор до чата: человек ждёт ответа на экране
EFFORT_MAP = _env("EFFORT_MAP", "medium")                 # раскладка идёт в фоне, здесь важнее точность; сравнить: /speed N
FLAG_TIMEOUT = float(_env("FLAG_TIMEOUT", "40"))              # перепроверка сообщения по жалобе
MODEL_CHAT_MAP = _env("MODEL_CHAT_MAP", MODEL_FACIL)      # раскладывает сообщения по карте
RULES = _env("RULES", "1") == "1"                         # писать можно, только приняв правила
CHAT_FIRST = _env("CHAT_FIRST", "1") == "1"               # чат открывается после своего ответа
CHAT_FIRST_MIN = int(_env("CHAT_FIRST_MIN", "20"))        # знаков в первом ответе, чтобы не отделаться «+»
CHAT_DEBOUNCE = float(_env("CHAT_DEBOUNCE", "2"))         # секунд ждать соседние сообщения
CHAT_CHECK_TIMEOUT = float(_env("CHAT_CHECK_TIMEOUT", "6"))  # проверка перед отправкой, две попытки
CHAT_WAIT = float(_env("CHAT_WAIT", "20"))                # длинный опрос, секунд
CHAT_PER_MINUTE = int(_env("CHAT_PER_MINUTE", "12"))
CHAT_PER_HOUR = int(_env("CHAT_PER_HOUR", "80"))
# Голос: расшифровка на этом же сервере (faster-whisper), запись наружу не уходит
# и на диск не пишется. Пока выключен: на время первого теста только текст. VOICE=on включает.
VOICE = _env("VOICE", "off") == "on"
WHISPER_MODEL = _env("WHISPER_MODEL", "small")      # tiny | base | small | medium
WHISPER_THREADS = int(_env("WHISPER_THREADS", "4"))
VOICE_MAX_BYTES = int(_env("VOICE_MAX_BYTES", str(8 * 1024 * 1024)))
VOICE_MAX_SECONDS = int(_env("VOICE_MAX_SECONDS", "240"))


def dialog_secret() -> bytes:
    """Секрет для хэша Telegram ID в отметке о выдаче пропуска. Если не задан явно —
    выводится из токена. Хэш нужен только чтобы не выдать второй пропуск."""
    explicit = _env("DIALOG_SECRET")
    if explicit:
        return explicit.encode()
    return hmac.new(BOT_TOKEN.encode(), b"noo-dialog", hashlib.sha256).digest()

# Во сколько по времени сервера напоминать тем, кто сам это включил
REMIND_HOUR = int(_env("REMIND_HOUR", "19"))
