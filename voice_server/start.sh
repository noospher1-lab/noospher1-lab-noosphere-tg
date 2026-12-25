#!/bin/bash
# Запуск на сервере с видеокартой NVIDIA. Нужна переменная VOICE_KEY.
set -e
cd "$(dirname "$0")"
pip install -q "faster-whisper==1.2.1" fastapi uvicorn nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
export LD_LIBRARY_PATH="$(python3 -c 'import os, nvidia.cublas.lib as a, nvidia.cudnn.lib as b; print(list(a.__path__)[0] + ":" + list(b.__path__)[0])'):$LD_LIBRARY_PATH"
exec python3 -m uvicorn server:app --host 0.0.0.0 --port 8000 --no-access-log
