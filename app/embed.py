"""Эмбеддинги: прикрепить сообщение к элементу карты по смыслу, без вызова модели.

Та же многоязычная модель, что в PoC: русская и украинская формулировки одной
мысли дают ~0,9, посторонние ≤ 0,3. Локальная (ONNX через fastembed), без ключа.
Работает по принципу fail-open: если модель не загрузилась, ничего не
прикрепляется автоматически, всё уходит во «входящие» и карта всё равно растёт,
только дороже.
"""

import asyncio
import logging
import os
import threading

import numpy as np

log = logging.getLogger("noo.embed")

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
ENABLED = os.environ.get("EMBED", "1") != "0"
CACHE_DIR = os.environ.get("EMBED_CACHE") or None

_model = None
_failed = False
_lock = threading.Lock()


def _load():
    global _model, _failed
    if _model is not None or _failed or not ENABLED:
        return _model
    with _lock:
        if _model is None and not _failed:
            try:
                from fastembed import TextEmbedding
                _model = TextEmbedding(MODEL, cache_dir=CACHE_DIR)
                log.info("эмбеддинги загружены: %s", MODEL)
            except Exception:
                _failed = True
                log.warning("эмбеддинги недоступны — всё новое пойдёт во входящие", exc_info=True)
    return _model


def _embed_sync(texts: list[str]) -> list[np.ndarray] | None:
    m = _load()
    if m is None:
        return None
    out = []
    for v in m.embed([t[:1000] for t in texts]):
        v = np.asarray(v, dtype=np.float32)
        n = np.linalg.norm(v)
        out.append(v / n if n else v)
    return out


async def embed_texts(texts: list[str]) -> list[np.ndarray] | None:
    """Нормированные векторы или None, если модели нет. Тесты подменяют эту функцию."""
    if not texts:
        return []
    return await asyncio.to_thread(_embed_sync, texts)


def status() -> str:
    """Для /healthz: ready — модель загружена, loading — ещё качается, off — недоступна."""
    if _model is not None:
        return "ready"
    if _failed or not ENABLED:
        return "off"
    return "loading"


def warm():
    """Загрузить модель в фоне при старте, чтобы первый проход не ждал."""
    threading.Thread(target=_load, daemon=True).start()


def to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def from_blob(b: bytes | None) -> np.ndarray | None:
    return np.frombuffer(b, dtype=np.float32) if b else None


def cos(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))
