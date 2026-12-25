"""Расшифровка голоса: на своём сервере с видеокартой (VOICE_URL) или на этом же процессоре.

Запись приходит в памяти, расшифровывается и забывается: на диск она не пишется
и сторонним сервисам не уходит. Модель на процессоре грузится при старте сервера,
до этого кнопки микрофона нет: раньше первая запись ждала загрузку целую минуту.
"""

import asyncio
import io
import logging

import httpx

from . import config

log = logging.getLogger("noo.voice")

_model = None
_state = "idle"                # idle | loading | ready | missing | error
_lock = asyncio.Semaphore(1)   # одна расшифровка за раз: процессор один


class Late(Exception):
    """Не уложились в отведённое время."""


def available() -> bool:
    return config.VOICE and (bool(config.VOICE_URL) or _state == "ready")


def live() -> bool:
    """Показывать текст, пока человек говорит. Процессору это не по силам."""
    return config.VOICE and bool(config.VOICE_URL)


def status() -> str:
    return "off" if not config.VOICE else "gpu" if config.VOICE_URL else _state


def _load():
    global _model, _state
    _state = "loading"
    try:
        from faster_whisper import WhisperModel
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8",
                              cpu_threads=config.WHISPER_THREADS)
        _state = "ready"
    except ImportError:
        _state = "missing"
    except Exception:
        _state = "error"
        log.exception("модель голоса не загрузилась")


async def warm():
    if config.VOICE and not config.VOICE_URL and _model is None:
        await asyncio.to_thread(_load)


def _run(audio: bytes) -> str:
    segments, info = _model.transcribe(io.BytesIO(audio), beam_size=5, vad_filter=True,
                                       condition_on_previous_text=False)
    if info.duration and info.duration > config.VOICE_MAX_SECONDS + 5:
        raise ValueError("запись слишком длинная")
    return " ".join(s.text.strip() for s in segments).strip()


async def _local(audio: bytes) -> str:
    async with _lock:
        return await asyncio.to_thread(_run, audio)


async def _remote(audio: bytes, partial: bool) -> str | None:
    async with httpx.AsyncClient(timeout=None) as c:
        r = await c.post(config.VOICE_URL + "/transcribe", params={"partial": int(partial)}, content=audio,
                         headers={"Authorization": f"Bearer {config.VOICE_KEY}"})
    r.raise_for_status()
    return r.json()["text"]


async def transcribe(audio: bytes, partial: bool = False) -> str | None:
    """Время ограничено: 10 секунд и запас на длинную запись, процессору побольше. Зависнуть нельзя."""
    limit = config.VOICE_TIMEOUT + len(audio) / (40_000 if config.VOICE_URL else 10_000)
    # расшифровку на процессоре не оборвать: пусть закончит и только потом освободит очередь
    job = asyncio.ensure_future(_remote(audio, partial) if config.VOICE_URL else _local(audio))
    job.add_done_callback(lambda j: j.cancelled() or j.exception())
    try:
        return await asyncio.wait_for(job if config.VOICE_URL else asyncio.shield(job), limit)
    except asyncio.TimeoutError:
        raise Late from None
