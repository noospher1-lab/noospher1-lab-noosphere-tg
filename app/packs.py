"""Наборы Noosphere в Телеграме: живые смайлики и стикеры. Заводит их бот, владелец — организатор."""
import json
from pathlib import Path

from .tg import TgError

DIR = Path(__file__).parent / "packs"
KINDS = [("sphere", "🌍"), ("smile", "🙂"), ("yes", "✅"), ("no", "❌"), ("ask", "❓"), ("turn", "🔄")]
# вид: (начало файлов, тип у Телеграма, начало ссылки, имя набора)
SETS = {"emoji": ("e", "custom_emoji", "t.me/addemoji/", "noosphere_emoji_by_"),
        "stickers": ("s", "regular", "t.me/addstickers/", "noosphere_by_")}


async def create(bot, owner: int, username: str, what: str) -> tuple[str, bool]:
    """Возвращает ссылку и то, новый ли набор. Уже заведённый не трогает."""
    pre, kind, link, name = SETS[what]
    name += username
    try:
        await bot.call("getStickerSet", name=name)
        return link + name, False
    except TgError as e:
        if "STICKERSET_INVALID" not in e.description.upper():
            raise
    files = {k: (f"{k}.webm", (DIR / f"{pre}_{k}.webm").read_bytes(), "video/webm") for k, _ in KINDS}
    stickers = [{"sticker": f"attach://{k}", "format": "video", "emoji_list": [e]} for k, e in KINDS]
    await bot.upload("createNewStickerSet", files, user_id=str(owner), name=name, title="Noosphere",
                     sticker_type=kind, stickers=json.dumps(stickers, ensure_ascii=False))
    return link + name, True
