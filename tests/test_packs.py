"""Наборы: что уходит в Телеграм и что бывает при повторе и отказе."""
import asyncio, json
import httpx
from app import packs
from app.tg import Bot, TgError


def _bot(have=None, fail=None, slow=False):
    """Телеграм понарошку: помнит, что в наборе уже есть."""
    seen, st = [], {"have": have, "slow": slow}
    def handler(req):
        m = req.url.path.rsplit("/", 1)[1]
        body = req.read(); seen.append((m, body))
        if m == "getStickerSet":
            if st["have"] is None or fail:
                return httpx.Response(400, json={"ok": False, "error_code": 400, "description": fail or "Bad Request: STICKERSET_INVALID"})
            return httpx.Response(200, json={"ok": True, "result": {"stickers": [{"emoji": e} for e in st["have"]]}})
        if m == "addStickerToSet" and st["slow"]:
            st["slow"] = False
            return httpx.Response(429, json={"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 0"})
        return httpx.Response(200, json={"ok": True, "result": True})
    b = Bot("1:x"); b._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return b, seen


def test_new_set():
    for what, kind in (("emoji", b"custom_emoji"), ("stickers", b"regular")):
        b, seen = _bot(slow=True)
        link, n = asyncio.run(packs.create(b, 7, "NooBot", what))
        assert n == len(packs.KINDS) and link.endswith("_by_NooBot")
        assert seen[1][0] == "createNewStickerSet" and kind in seen[1][1]
        adds = [x for m, x in seen if m == "addStickerToSet"]
        assert len(adds) == n            # один повтор после «подождите» и без первого, он ушёл при создании
        for k, _ in packs.KINDS[1:]:
            assert any(f"attach://{k}\"".encode() in x and f'name="{k}"'.encode() in x for x in adds), k


def test_repeat_adds_only_missing():
    first = [e for _, e in packs.KINDS[:6]]
    b, seen = _bot(have=first)
    assert asyncio.run(packs.create(b, 7, "NooBot", "emoji"))[1] == len(packs.KINDS) - 6
    b, seen = _bot(have=[e + "\ufe0f" for _, e in packs.KINDS])
    assert asyncio.run(packs.create(b, 7, "NooBot", "emoji"))[1] == 0 and len(seen) == 1


def test_every_kind_is_different():
    assert len({packs.bare(e) for _, e in packs.KINDS}) == len({k for k, _ in packs.KINDS}) == len(packs.MEAN) <= 120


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
