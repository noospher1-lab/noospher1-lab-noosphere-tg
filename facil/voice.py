"""Расшифровка голосовых локально (faster-whisper): звук не уходит ни в какой сервис.
Файл удаляется сразу после расшифровки."""

import asyncio
import os
import tempfile

from . import config

_model = None


def available() -> bool:
    if not config.WHISPER_MODEL:
        return False
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def _load():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
    return _model


def _run(path: str) -> str:
    segments, _ = _load().transcribe(path, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


async def transcribe(data: bytes) -> str:
    fd, path = tempfile.mkstemp(suffix=".ogg")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return await asyncio.to_thread(_run, path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
