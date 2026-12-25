"""Расшифровка голоса на видеокарте. Ставится отдельно от бота, на арендованный сервер с GPU.

Запись приходит в теле запроса, живёт в памяти до расшифровки и забывается: на диск
не пишется, в журнал не попадает ни звук, ни текст. Без ключа VOICE_KEY сервер не
запускается и никому, кроме бота, не отвечает.
"""

import asyncio
import hmac
import io
import os

from fastapi import FastAPI, Header, HTTPException, Request
from faster_whisper import WhisperModel

KEY = os.environ.get("VOICE_KEY", "").strip()
if len(KEY) < 24:
    raise SystemExit("Задайте VOICE_KEY: случайная строка от 24 знаков, такая же, как у бота.")
MAX_BYTES = 8 * 1024 * 1024

model = WhisperModel(os.environ.get("WHISPER_MODEL", "large-v3-turbo"), device=os.environ.get("DEVICE", "cuda"),
                     compute_type=os.environ.get("COMPUTE", "float16"))
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
gpu = asyncio.Semaphore(2)


def run(audio: bytes, partial: bool) -> str:
    segments, _ = model.transcribe(io.BytesIO(audio), beam_size=1 if partial else 5, vad_filter=True,
                                   condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segments).strip()


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.post("/transcribe")
async def transcribe(request: Request, partial: int = 0, authorization: str = Header("")):
    if not hmac.compare_digest(authorization.encode(), f"Bearer {KEY}".encode()):
        raise HTTPException(401)
    if partial and gpu.locked():
        return {"text": None}       # занято: черновик подождёт, готовые записи важнее
    if int(request.headers.get("content-length") or 0) > MAX_BYTES:
        raise HTTPException(413)
    audio = await request.body()
    if not audio or len(audio) > MAX_BYTES:
        raise HTTPException(413)
    async with gpu:
        try:
            return {"text": await asyncio.to_thread(run, audio, bool(partial))}
        except Exception:
            raise HTTPException(422)
