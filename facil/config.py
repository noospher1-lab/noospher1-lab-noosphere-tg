"""Настройки бота-фасилитатора. Отдельный бот, отдельный токен и отдельная база:
с картой группы (app/) он не делит ни людей, ни данные."""

import os


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


BOT_TOKEN = _env("FACIL_BOT_TOKEN")
DB_PATH = _env("FACIL_DB_PATH", "data/facil.db")
ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY")

# Разговор с человеком — сильная модель: темы деликатные. Сводки и проверки — тоже она,
# людей двадцать, экономить тут не на чем.
MODEL_TALK = _env("MODEL_TALK", "claude-opus-5-5")
MODEL_WORK = _env("MODEL_WORK", "claude-sonnet-5-5")

# Telegram id организаторов через запятую: только им доступны команды управления.
ADMIN_IDS = {int(x) for x in _env("ADMIN_IDS").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}

# Сколько уточняющих вопросов бот задаёт по одному основному вопросу, прежде чем пересказать.
MAX_CLARIFY = int(_env("MAX_CLARIFY", "3"))
# Сколько раз человек может пересказать чужую позицию, прежде чем бот покажет её снова и пойдёт дальше.
MAX_RETELL = int(_env("MAX_RETELL", "2"))

# Голосовые: локальная расшифровка faster-whisper, ничего не уходит наружу.
# Пусто — голосовые не принимаются, бот просит написать текстом.
WHISPER_MODEL = _env("WHISPER_MODEL", "small")

# Нарушения правил: на этом числе бот предупреждает, что следующее — исключение,
# а организатору приходит сообщение с ником и командой /kick.
STRIKES_WARN = int(_env("STRIKES_WARN", "2"))
