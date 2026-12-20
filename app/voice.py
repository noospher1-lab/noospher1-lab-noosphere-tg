"""Расшифровка голоса на этом же сервере (faster-whisper).

Запись приходит в памяти, расшифровывается и забывается: на диск она не
пишется и наружу не уходит. Модель грузится при первой записи (small ~ 0,5 ГБ).
Нет пакета faster-whisper или VOICE=off — голос выключен, текст работает.
"""

import asyncio
import io
import logging

from . import config

log = logging.getLogger("noo.voice")

_model = None
_state = "idle"          # idle | loading | ready | missing | error
_lock = asyncio.Semaphore(1)   # одна расшифровка за раз: процессор один


def available() -> bool:
    if not config.VOICE or _state in ("missing", "error"):
        return False
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def status() -> str:
    return _state if config.VOICE else "off"


def _load():
    global _model, _state
    if _model is not None:
        return _model
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        _state = "missing"
        raise RuntimeError("голос не установлен на сервере")
    _state = "loading"
    try:
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8",
                              cpu_threads=config.WHISPER_THREADS)
    except Exception:
        _state = "error"
        log.exception("модель голоса не загрузилась")
        raise RuntimeError("модель голоса не загрузилась")
    _state = "ready"
    return _model


def _run(audio: bytes) -> str:
    model = _load()
    segments, info = model.transcribe(io.BytesIO(audio), beam_size=5, vad_filter=True,
                                      condition_on_previous_text=False)
    if info.duration and info.duration > config.VOICE_MAX_SECONDS + 5:
        raise ValueError("запись слишком длинная")
    return " ".join(s.text.strip() for s in segments).strip()


async def transcribe(audio: bytes) -> str:
    async with _lock:
        return await asyncio.to_thread(_run, audio)
