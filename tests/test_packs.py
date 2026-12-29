"""Наборы: что уходит в Телеграм и что бывает при повторе и отказе."""
import asyncio, json
import httpx
from app import packs
from app.tg import Bot, TgError


def _bot(have=False, fail=None):
    seen = []
    def handler(req):
        m = req.url.path.rsplit("/", 1)[1]
        seen.append((m, req.read()))
        if m == "getStickerSet" and not have:
            return httpx.Response(400, json={"ok": False, "error_code": 400, "description": fail or "Bad Request: STICKERSET_INVALID"})
        return httpx.Response(200, json={"ok": True, "result": True})
    b = Bot("1:x"); b._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return b, seen


def test_new_set():
    for what, kind in (("emoji", b"custom_emoji"), ("stickers", b"regular")):
        b, seen = _bot()
        link, new = asyncio.run(packs.create(b, 7, "NooBot", what))
        assert new and link.endswith("_by_NooBot")
        m, body = seen[-1]
        assert m == "createNewStickerSet" and kind in body and body.count(b"video/webm") == 6
        for k, _ in packs.KINDS:
            assert f"attach://{k}".encode() in body and f'name="{k}"'.encode() in body


def test_repeat_keeps_set():
    b, seen = _bot(have=True)
    assert asyncio.run(packs.create(b, 7, "NooBot", "emoji"))[1] is False
    assert [m for m, _ in seen] == ["getStickerSet"]


def test_other_error_is_not_hidden():
    b, seen = _bot(fail="Too Many Requests")
    try:
        asyncio.run(packs.create(b, 7, "NooBot", "emoji")); assert False
    except TgError:
        assert len(seen) == 1


def test_files_fit_telegram():
    for pre, limit in (("e", 64), ("s", 256)):
        for k, _ in packs.KINDS:
            f = packs.DIR / f"{pre}_{k}.webm"
            assert f.read_bytes()[:4] == b"\x1aE\xdf\xa3" and f.stat().st_size <= limit * 1024
