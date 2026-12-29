"""Тонкий клиент Bot API: один метод call(), без лишних зависимостей."""

import httpx


class TgError(Exception):
    def __init__(self, description: str, code: int | None = None):
        super().__init__(description)
        self.description = description
        self.code = code


class Bot:
    def __init__(self, token: str):
        self._base = f"https://api.telegram.org/bot{token}/"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(50.0, connect=10.0))

    async def call(self, method: str, **params):
        payload = {k: v for k, v in params.items() if v is not None}
        r = await self._client.post(self._base + method, json=payload)
        data = r.json()
        if not data.get("ok"):
            raise TgError(data.get("description", "unknown error"), data.get("error_code"))
        return data["result"]

    async def send_document(self, chat_id: int, filename: str, data: bytes, caption: str = "", mime: str = "application/json"):
        r = await self._client.post(self._base + "sendDocument",
                                    data={"chat_id": str(chat_id), "caption": caption},
                                    files={"document": (filename, data, mime)})
        out = r.json()
        if not out.get("ok"):
            raise TgError(out.get("description", "unknown error"), out.get("error_code"))
        return out["result"]

    async def upload(self, method: str, files: dict, **data):
        """Вызов с несколькими файлами: files — имя поля → (имя файла, байты, тип)."""
        r = await self._client.post(self._base + method, data=data, files=files, timeout=180.0)
        out = r.json()
        if not out.get("ok"):
            raise TgError(out.get("description", "unknown error"), out.get("error_code"))
        return out["result"]

    async def close(self):
        await self._client.aclose()
