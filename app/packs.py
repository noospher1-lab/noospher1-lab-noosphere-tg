"""Наборы Noosphere в Телеграме: живые смайлики и стикеры. Заводит их бот, владелец — организатор."""
import asyncio
import json
import re
from pathlib import Path

from .tg import TgError

DIR = Path(__file__).parent / "packs"
# (файл, обычный смайлик для подсказки в Телеграме, что значит в разговоре)
MEAN = [
    ("sphere", "🌍", "Ноосфера"), ("smile", "🙂", "по-доброму"), ("yes", "✅", "согласен"), ("no", "❌", "не согласен"),
    ("ask", "❓", "вопрос"), ("turn", "🔄", "передумал"), ("half", "🌗", "отчасти согласен"), ("got", "💬", "понял тебя"),
    ("up", "👍", "поддерживаю"), ("down", "👎", "не поддерживаю"), ("plus", "➕", "добавлю"), ("bang", "❗", "это важно"),
    ("bulb", "💡", "дошло, есть идея"), ("dots", "💭", "думаю"), ("star", "⭐", "сильный довод"), ("target", "🎯", "в точку"),
    ("bolt", "⚡", "резко"), ("fire", "🔥", "огонь"), ("heart", "❤", "от души"), ("deal", "🤝", "договорились"),
    ("scales", "⚖", "взвешиваю"), ("search", "🔍", "чем докажешь"), ("link", "🔗", "это связано"), ("loop", "♾", "ходим по кругу"),
    ("wait", "⏳", "дай время"), ("hand", "✋", "стоп"), ("eyes", "👀", "слежу"), ("off", "↗", "не по теме"),
    ("laugh", "😂", "смешно"), ("wink", "😉", "с намёком"), ("joke", "😜", "шучу"), ("irony", "🙃", "с иронией"),
    ("delight", "🤩", "в восторге"), ("love", "😍", "нравится"), ("cool", "😎", "уверен"), ("calm", "😌", "спокойно"),
    ("oops", "😅", "неловко"), ("think", "🤔", "дай подумать"), ("doubt", "🤨", "сомневаюсь"), ("puzzled", "😕", "не понял"),
    ("meh", "😐", "всё равно"), ("wow", "😮", "удивлён"), ("sad", "😔", "грустно"), ("cry", "😢", "больно"),
    ("angry", "😠", "злюсь"), ("sleep", "😴", "скучно"),
]
KINDS = [(k, e) for k, e, _ in MEAN]
# Нос — наш герой: стикеры, где он вместе со сферой, и смайлики с его лицом
NOS = [("hug", "🤗", "моё, не отдам"), ("spin", "🌍", "легко"), ("sowhat", "🤷", "ну и чё?"), ("yes", "✅", "за"), ("no", "❌", "против"),
       ("ask", "❓", "вопрос"), ("laugh", "😂", "ржёт"), ("angry", "😡", "злится"), ("shock", "😱", "в шоке"), ("cute", "🥺", "умиляется"),
       ("think", "🤔", "думает"), ("idea", "💡", "дошло"), ("turn", "🔄", "передумал"), ("seeds", "👀", "грызёт семечки и смотрит"),
       ("run", "🏃", "бежит по планете"), ("fall", "🤕", "упал, и ладно"), ("sleep", "😴", "уснул"), ("hi", "👋", "привет"), ("proof", "🔍", "а докажи")]
NOS_FACE = [("grin", "😁", "рад"), ("sowhat", "😏", "ну и чё?"), ("yes", "✅", "за"), ("no", "❌", "против"), ("ask", "❓", "вопрос"),
            ("laugh", "😂", "ржёт"), ("angry", "😡", "злится"), ("shock", "😱", "в шоке"), ("cute", "🥺", "умиляется"), ("love", "😍", "влюбился"),
            ("think", "🤔", "думает"), ("idea", "💡", "дошло"), ("seeds", "👀", "грызёт семечки и смотрит"), ("sad", "😢", "грустит"),
            ("sleep", "😴", "уснул"), ("hi", "👋", "привет")]
# вид: (начало файлов, тип у Телеграма, начало ссылки, имя набора, заголовок, что внутри)
SETS = {"emoji": ("e", "custom_emoji", "t.me/addemoji/", "noosphere_emoji_by_", "Noosphere", MEAN),
        "stickers": ("s", "regular", "t.me/addstickers/", "noosphere_by_", "Noosphere", MEAN),
        "nos_emoji": ("ne", "custom_emoji", "t.me/addemoji/", "noosphere_nos_emoji_by_", "Нос · Noosphere", NOS_FACE),
        "nos_stickers": ("ns", "regular", "t.me/addstickers/", "noosphere_nos_by_", "Нос · Noosphere", NOS)}


bare = lambda e: e.replace("\ufe0f", "")


async def create(bot, owner: int, username: str, what: str) -> tuple[str, int]:
    """Возвращает ссылку и сколько добавлено. Заведённый набор не пересоздаёт, а дополняет тем, чего в нём нет."""
    pre, kind, link, name, title, what_in = SETS[what]
    kinds = [(k, e) for k, e, _ in what_in]
    name += username
    file = lambda k: (f"{k}.webm", (DIR / f"{pre}_{k}.webm").read_bytes(), "video/webm")
    item = lambda k, e: {"sticker": f"attach://{k}", "format": "video", "emoji_list": [e]}
    try:
        have = {bare(s.get("emoji", "")) for s in (await bot.call("getStickerSet", name=name))["stickers"]}
    except TgError as e:
        if "STICKERSET_INVALID" not in e.description.upper():
            raise
        have = None
    n = 0
    if have is None:                # набор заводим с одного, остальные докладываем: обрыв на полпути не страшен
        k, e = kinds[0]
        await bot.upload("createNewStickerSet", {k: file(k)}, user_id=str(owner), name=name, title=title,
                         sticker_type=kind, stickers=json.dumps([item(k, e)], ensure_ascii=False))
        have, n = {bare(e)}, 1
    for k, e in kinds:
        if bare(e) in have:
            continue
        for left in (3, 2, 1, 0):
            try:
                await bot.upload("addStickerToSet", {k: file(k)}, user_id=str(owner), name=name,
                                 sticker=json.dumps(item(k, e), ensure_ascii=False))
                break
            except TgError as err:  # Телеграм просит подождать — ждём и повторяем
                m = re.search(r"retry after (\d+)", err.description, re.I)
                if not m or not left or int(m[1]) > 120:
                    raise
                await asyncio.sleep(int(m[1]) + 1)
        n += 1
    return link + name, n
