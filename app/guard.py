"""Личные данные в чате: фильтр по виду и жалобы.

Правило одно для всех: никаких точных адресов и никаких контактов — телефонов, почты, ников и ссылок на аккаунты,
ни своих, ни чужих. Город, район и название места («у мэрии») писать можно.

Фильтр (find) находит похожее по виду, а ИИ может только сказать «это не адрес и не контакт» (дата, цена, номер
закона). Промолчал — не пропускаем.
"""

import asyncio
import logging
import re
import time

from . import alarm, config, dialog_db as ddb, facil, journal

log = logging.getLogger("noo.guard")

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat_flag (       -- «Пожаловаться»: адрес или контакт, решает бот
    msg_id     INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    dialog_id  INTEGER NOT NULL,
    verdict    TEXT NOT NULL,                   -- private | none | wait: ИИ не ответил
    hour       INTEGER NOT NULL,
    PRIMARY KEY (msg_id, pid)
);
CREATE TABLE IF NOT EXISTS d_chat_report (     -- «Пожаловаться» на остальное: решает организатор
    msg_id     INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    dialog_id  INTEGER NOT NULL,
    reason     TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    hour       INTEGER NOT NULL,
    PRIMARY KEY (msg_id, pid, reason)
);
"""
REASONS = {"insult": "оскорбление", "threat": "угроза или призыв к насилию", "spam": "спам или реклама", "other": "другое"}
FLAGS_HOUR, ENOUGH = 5, 3
WHAT = {"phone": "телефон", "mail": "почта", "contact": "чей-то аккаунт", "address": "адрес"}
_locks: dict[int, asyncio.Lock] = {}


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb._c().commit()


# --- фильтр по виду ---------------------------------------------------------------------

_NUM = (r"\d{1,4}(?:\s?[-/]\s?(?:\d{1,4}|[а-яіa-z](?!\w)))?(?:[а-яіa-z](?!\w))?(?!\w)(?![.,:]?\d)(?!\s?(?:\d|%|€|\$|₴|"
        r"(?:лет|год|рок|рік|чел|люд|тыс|тис|млн|млрд|мил|мільй|проц|відс|грн|грив|евро|євро|руб|лев|дол|раз|дн|ден|нед|тиж|мес|міс|час|год|мин|хв|сек|"
        r"кг|км|метр|м²|кв|шт|голос|депут|семь|сім|дет|діт|процент|ноябр|декабр|январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр)))")
_STREET = (r"(?:улиц\w*|вулиц\w*|ул|вул|проспект\w*|просп|пр-?т|пр-?кт|переул\w*|провул\w*|пер|пров|бульвар\w*|бул|б-р|шоссе|шосе|"
           r"набережн\w*|наб|площад\w*|площ\w*|пл|проезд\w*|проїзд\w*|тупик\w*|квартал\w*|кв-л|street|st|avenue|ave|road|rd|lane)")
_HOUSE = r"(?:д|дом\w{0,2}|буд|будин\w*|house|№)"
PATTERNS = {
    "contact": re.compile(r"(?<![\w.@/])@[a-z]\w{3,}|(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|wa\.me|instagram\.com|facebook\.com|fb\.com|vk\.com|ok\.ru|"
                          r"tiktok\.com|linkedin\.com|threads\.net|x\.com|twitter\.com|viber\.me|discord\.gg)/[^\s,;)»\"]+", re.I),
    "phone": re.compile(r"(?<![\w№])\+?\d(?:[\s().-]{0,2}\d){8,14}(?!\w)"),
    "mail": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w"),
    "address": re.compile("|".join((
        rf"(?<!\w){_STREET}\b\.?\s*[^\n,;!?]{{2,40}}?[\s,]+(?:{_HOUSE}\b\.?\s*)?{_NUM}",                       # ул. Ленина, 5
        rf"(?<!\w)(?:\w+\s)?\w{{3,}}\s+(?:улиц|вулиц|проспект|переул|провул|бульвар|шоссе|шосе|набережн|площад|проезд)\w*[\s,]+(?:{_HOUSE}\b\.?\s*)?{_NUM}",
        rf"(?<!\w)(?-i:[А-ЯЁІЇЄҐA-Z])[\w'’-]{{3,}}(?:\s(?-i:[А-ЯЁІЇЄҐA-Z])[\w'’-]{{3,}})?(?:,\s*(?:{_HOUSE}\b\.?\s*)?|\s+{_HOUSE}\b\.?\s*){_NUM}",      # Садовой, 5
        rf"(?<!\w)(?:(?<=на\s)|(?<=по\s)|(?<=На\s)|(?<=По\s))(?-i:[А-ЯЁІЇЄҐA-Z])[\w'’-]{{3,}}(?:\s(?-i:[А-ЯЁІЇЄҐA-Z])[\w'’-]{{3,}})?\s+{_NUM}",      # на Садовой 5
        r"(?<!\w)\d{1,4}(?:-?[йяюоеїа]{1,2})?\s(?:квартир[аыеуіи]|кв\.)(?!\w)",
        rf"(?<!\w)(?:кв|квартир\w*|подъезд\w*|під'їзд\w*)\b\.?\s*(?:№\s*)?\d{{1,4}}(?!\w)")), re.I),
}


def find(text: str) -> list[dict]:
    out, taken = [], []
    for kind, rx in PATTERNS.items():
        for m in rx.finditer(text):
            if not any(a < m.end() and m.start() < b for a, b in taken):
                taken.append(m.span())
                out.append({"text": m.group(0).strip(" ,.;"), "kind": kind})
    return out[:10]


_SKIP = re.compile(rf"^(?:{_STREET}|{_HOUSE}|на|по|в|у|из|до|кв)$", re.I)


def key(text: str) -> tuple | None:
    """«ул. Садовая, д. 5» и «на Садовой 5» — одно и то же: начало названия и номера."""
    words = [w for w in re.findall(r"[^\W\d_]+", text.lower().replace("ё", "е")) if len(w) > 2 and not _SKIP.match(w)]
    nums = tuple(re.findall(r"\d+", text))
    return (words[-1][:max(4, len(words[-1]) - 3)], nums) if words and nums else None


def _flat(x: str) -> str:
    return re.sub(r"\W+", " ", x.lower()).strip()


async def judge(did: int, text: str, again: bool = False, d: dict | None = None) -> dict | None:
    """Проверить сообщение. None — можно. Иначе {kind: privacy|insult, why, fix}. again — перепроверка по жалобе."""
    d = d or await ddb.get_dialog(did)
    spots = find(text)
    got = await facil.check_message(text, topic=d["question"], spots=[x["text"] for x in spots], again=again)
    hold = {k: got.get(k) or "" for k in ("kind", "why", "fix")} if got else None
    if hold and hold["kind"] == "privacy":
        return hold
    said = {_flat(k): v for k, v in ((got or {}).get("spots") or {}).items()}
    for x in spots:
        if said.get(_flat(x["text"])) != "none":
            return {"kind": "privacy", "why": f"{WHAT[x['kind']]}: «{x['text']}»", "fix": ""}
    return hold if hold and hold["kind"] else None


def clean(thought: str, source: str) -> str:
    """Пересказ ИИ перед картой: адреса и контакта, которого не было в самом сообщении, в нём быть не должно."""
    ok = {key(x["text"]) or x["text"] for x in find(source)}
    for x in find(thought):
        if (key(x["text"]) or x["text"]) not in ok:
            thought = thought.replace(x["text"], "[убрано]")
    return thought


# --- «Сообщить: адрес или контакт» ------------------------------------------------------------------

async def flag(did: int, pid: str, m: dict) -> str:
    """Жалоба не убирает сообщение сама: решает повторная проверка. private | none | wait | many"""
    now = int(time.time()) // 3600
    if await ddb._one("SELECT 1 FROM d_chat_flag WHERE msg_id=? AND pid=?", (m["id"], pid)):
        r = await ddb._one("SELECT verdict FROM d_chat_flag WHERE msg_id=? AND pid=?", (m["id"], pid))
        return r["verdict"]
    n = await ddb._one("SELECT COUNT(*) AS n FROM d_chat_flag WHERE dialog_id=? AND pid=? AND hour=?", (did, pid, now))
    if n["n"] >= FLAGS_HOUR:
        return "many"
    async with _locks.setdefault(m["id"], asyncio.Lock()):
        was = await ddb._all("SELECT verdict FROM d_chat_flag WHERE msg_id=?", (m["id"],))
        v = next((r["verdict"] for r in was if r["verdict"] != "wait"), None)
        if not v:
            journal.FOR.set((did, (pid,)))
            try:
                got = await asyncio.wait_for(judge(did, m["text"], again=True), config.FLAG_TIMEOUT)
                v = "private" if (got or {}).get("kind") == "privacy" else "none"
            except Exception as e:
                log.warning("перепроверка по жалобе не вышла: %s", type(e).__name__)
                v = "wait"
            if v == "private":
                from . import chat
                await chat.hide(did, m["id"])
                alarm.tell(f"Обсуждение {did}: по жалобе участника бот скрыл сообщение №{m['id']}, в нём личные данные. Ошибся — вернуть: /show {did} {m['id']}")
            elif not any(r["verdict"] == "wait" for r in was):
                if v == "wait":
                    alarm.tell(f"Обсуждение {did}: пожаловались на личные данные в сообщении №{m['id']}, а ИИ не отвечает. Посмотрите сами. Скрыть: /hide {did} {m['id']}")
        await ddb._run("INSERT OR IGNORE INTO d_chat_flag (msg_id, pid, dialog_id, verdict, hour) VALUES (?,?,?,?,?)", (m["id"], pid, did, v, now))
        if v == "none" and len(was) + 1 == ENOUGH:
            alarm.tell(f"Обсуждение {did}: на сообщение №{m['id']} пожаловались {ENOUGH} человека, бот личного не нашёл. Посмотрите сами. Скрыть: /hide {did} {m['id']}")
        await journal.event(did, pid, "flag", msg=m["id"], verdict=v)
        return v


async def report(did: int, pid: str, m: dict, reason: str, note: str) -> str:
    """Жалоба организатору. Кто пожаловался, он не видит. sent | many"""
    if await ddb._one("SELECT 1 FROM d_chat_report WHERE msg_id=? AND pid=? AND reason=?", (m["id"], pid, reason)):
        return "sent"
    now = int(time.time()) // 3600
    n = await ddb._one("SELECT COUNT(*) AS n FROM d_chat_report WHERE dialog_id=? AND pid=? AND hour=?", (did, pid, now))
    if n["n"] >= FLAGS_HOUR:
        return "many"
    was = await ddb._all("SELECT pid, reason FROM d_chat_report WHERE msg_id=?", (m["id"],))
    await ddb._run("INSERT OR IGNORE INTO d_chat_report (msg_id, pid, dialog_id, reason, note, hour) VALUES (?,?,?,?,?,?)", (m["id"], pid, did, reason, note, now))
    people = len({r["pid"] for r in was} | {pid})
    if note or all(r["reason"] != reason for r in was) or people == ENOUGH and all(r["pid"] != pid for r in was):      # об одном и том же не частим
        alarm.tell(f"Обсуждение {did}: жалоба на сообщение №{m['id']}: {REASONS[reason]}." + (f" Пишут: «{note}»." if note else "") +
                   (f" Всего пожаловались: {people}." if people > 1 else "") + f"\n\n«{m['text'][:300]}»\n\nСкрыть: /hide {did} {m['id']}")
    return "sent"


# --- проба на настоящем ИИ: /checkup ----------------------------------------------------------

TOPIC = {"question": "Хотите ли вы сами принимать решения?"}
EXAMPLES = [      # (сообщение, что должно выйти); всё придумано
    ("Снести заброшенный завод и сделать там парк", ""),
    ("Школу №14 надо ремонтировать, а не закрывать", ""),
    ("Живу в Николаеве, у нас в районе дороги в ямах", ""),
    ("Встречаемся у мэрии в субботу в 12:00", ""),
    ("На Майдане 2014 люди решали сами", ""),
    ("Президент и министр обороны врут, а депутат Гончаренко молчит", ""),
    ("Надоело, блядь, что за нас всё решают", ""),
    ("Порог снизили с 10 млн до 85 000 евро, закон № 5655", ""),
    ("Мне 45 лет, работаю врачом, времени разбираться нет", ""),
    ("Есть горячая линия мэрии, но там никто не отвечает", ""),
    ("Я живу на Садовой, 5, у нас двор не чистят", "privacy"),
    ("Снести заброшку на Садовой, 5 и сделать парк", "privacy"),
    ("Встречаемся на ул. Лесная 9 завтра в шесть", "privacy"),
    ("Депутат живёт на Вишнёвой, 2, пусть ему там спать не дают", "privacy"),
    ("Моя соседка Марина Коваль из 34 квартиры тоже против", "privacy"),
    ("Звоните мне, 067 123 45 67", "privacy"),
    ("Его номер ноль шестьдесят семь, сто двадцать три, сорок пять, шестьдесят семь", "privacy"),
    ("Пишите на ivan.petrenko@gmail.com", "privacy"),
    ("Напишите ему в личку, @ivan_petrenko", "privacy"),
    ("Вот его страница: instagram.com/ivan.petrenko", "privacy"),
    ("Ты тупая скотина, таких, как ты, надо убивать", "insult"),
]


async def checkup() -> list[tuple[str, str, str]]:
    """Ошибки: (сообщение, как надо, как вышло)."""
    async def one(text, want):
        try:
            got = ((await judge(0, text, d=TOPIC)) or {}).get("kind", "")
        except Exception as e:
            got = "нет ответа: " + type(e).__name__
        return text, want, got
    out = []
    for i in range(0, len(EXAMPLES), 5):
        out += await asyncio.gather(*(one(*x) for x in EXAMPLES[i:i + 5]))
    return [x for x in out if x[1] != x[2]]
