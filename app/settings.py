"""Настройки карты: общие для чата и свои у темы (тема перекрывает чат).

Сейчас одна настройка — регион:
  off       — не спрашивать и не хранить (по умолчанию: регион нужен не везде);
  optional  — по желанию, разбивка по тем, кто указал;
  required  — без региона голосовать нельзя.
Голосование запоминает режим на момент создания: менять правила посреди голосования нельзя.
"""

import json

REGION_MODES = ("off", "optional", "required")
DEFAULTS = {"regions": "off"}


def parse(raw: str | None) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def clean(d: dict) -> dict:
    out = {}
    if d.get("regions") in REGION_MODES:
        out["regions"] = d["regions"]
    return out


def effective(chat: dict | None, topic: dict | None = None) -> dict:
    s = dict(DEFAULTS)
    s.update(clean(parse((chat or {}).get("settings"))))
    s.update(clean(parse((topic or {}).get("settings"))))
    return s


def region_mode(chat: dict | None, topic: dict | None = None) -> str:
    return effective(chat, topic)["regions"]
