"""Личные данные в чате: фильтр по виду, разрешённые адреса, жалобы.

Правило: адрес сам по себе не запрещён. Нельзя, чтобы по нему нашли частного человека.
- Адрес — предмет обсуждения (заброшка, школа, земля, решение горсовета) — проходит.
- Адрес, где кто-то живёт, — нет.
- Непонятно, что там, — человек пишет, что это за объект, убирает адрес или просит организатора разрешить.

Фильтр (find) сам ничего не останавливает: он находит похожее на телефон, почту и адрес, и ИИ обязан
про каждое сказать, что это. Промолчал — считаем, что непонятно, и не пропускаем.
"""

import asyncio
import logging
import re
import time

from . import alarm, config, dialog_db as ddb, facil, journal

log = logging.getLogger("noo.guard")

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_places (          -- адреса, о которых в этом обсуждении можно говорить
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    text       TEXT NOT NULL,                   -- отказали — текст стирается
    status     TEXT NOT NULL,                   -- ask | ok | no
    pid        TEXT NOT NULL DEFAULT ''         -- кто просил; пусто — добавил организатор
);
CREATE INDEX IF NOT EXISTS d_places_d ON d_places (dialog_id, status);
CREATE TABLE IF NOT EXISTS d_chat_flag (       -- «Здесь личные данные»
    msg_id     INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    dialog_id  INTEGER NOT NULL,
    verdict    TEXT NOT NULL,                   -- private | unclear | none | wait: ИИ не ответил
    hour       INTEGER NOT NULL,
    PRIMARY KEY (msg_id, pid)
);
"""
ASKS_OPEN, FLAGS_HOUR, ENOUGH = 3, 5, 3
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


def _known(text: str, places: list[str]) -> bool:
    k = key(text)
    return bool(k) and any(k == key(x["text"]) for p in places for x in find(p) + [{"text": p}])


def _flat(x: str) -> str:
    return re.sub(r"\W+", " ", x.lower()).strip()


async def allowed(did: int) -> list[str]:
    return [r["text"] for r in await ddb._all("SELECT text FROM d_places WHERE dialog_id=? AND status='ok' ORDER BY id", (did,))]


async def judge(did: int, text: str, again: bool = False, d: dict | None = None) -> dict | None:
    """Проверить сообщение. None — можно. Иначе {kind: privacy|address|insult, why, fix, place}. again — перепроверка по жалобе."""
    d = d or await ddb.get_dialog(did)
    places = await allowed(did)
    topic = f"{d['question']}\n{d['intro'] or ''}"
    spots = find(text)
    got = await facil.check_message(text, topic=topic, places=places, spots=[x["text"] for x in spots], again=again)
    hold = {k: got.get(k) or "" for k in ("kind", "why", "fix")} if got else None
    if hold and hold["kind"] == "privacy":
        return hold
    said = {_flat(k): v for k, v in ((got or {}).get("spots") or {}).items()}
    for x in spots:
        what = said.get(_flat(x["text"]))
        if what == "private" or x["kind"] != "address" and what not in ("public", "none"):
            return {"kind": "privacy", "why": f"«{x['text']}»", "fix": hold["fix"] if hold else ""}
        if what not in ("public", "none") and not _known(x["text"], places + [topic]):
            return {"kind": "address", "why": f"«{x['text']}»", "fix": hold["fix"] if hold else "", "place": x["text"]}
    if not hold or not hold["kind"]:
        return None
    if hold["kind"] == "address":
        return None if any(_known(x["text"], places + [topic]) for x in spots) else dict(hold, place="")
    return hold


async def clean(did: int, thought: str, source: str) -> str:
    """Пересказ ИИ перед картой: адреса и телефона, которого не было в самом сообщении, в нём быть не должно."""
    d = await ddb.get_dialog(did)
    ok = [source, d["question"], d["intro"] or ""] + await allowed(did)
    for x in find(thought):
        if not (_known(x["text"], ok) if x["kind"] == "address" and key(x["text"]) else x["text"] in source):
            thought = thought.replace(x["text"], "[адрес убран]" if x["kind"] == "address" else "[убрано]")
    return thought


# --- разрешённые адреса --------------------------------------------------------------------

async def ask(did: int, pid: str, text: str) -> str | None:
    """Участник просит разрешить адрес. Возвращает, почему нельзя, или None."""
    text = " ".join(text.split())[:80]
    if not any(x["kind"] == "address" for x in find(text)):
        return "Это не похоже на адрес."
    if _known(text, await allowed(did)):
        return None
    rows = await ddb._all("SELECT text FROM d_places WHERE dialog_id=? AND pid=? AND status='ask'", (did, pid))
    if any(r["text"] == text for r in rows):
        return None
    if len(rows) >= ASKS_OPEN:
        return "Организатор ещё не ответил на прошлые просьбы."
    await ddb._run("INSERT INTO d_places (dialog_id, text, status, pid) VALUES (?,?,'ask',?)", (did, text, pid))
    alarm.tell(f"Обсуждение {did}: участник хочет написать про адрес «{text}». Бот не понял, что там.\n\n"
               f"Разрешить всем: /place {did} {text}\nНе разрешать: /noplace {did} {text}")
    return None


async def allow(did: int, text: str) -> None:
    text = " ".join(text.split())[:120]
    n = 0
    for r in await ddb._all("SELECT id, text FROM d_places WHERE dialog_id=? AND status IN ('ask','ok')", (did,)):
        if r["text"].lower() == text.lower() or key(text) and key(r["text"]) == key(text):
            await ddb._run("UPDATE d_places SET status='ok' WHERE id=?", (r["id"],))
            n += 1
    if not n:
        await ddb._run("INSERT INTO d_places (dialog_id, text, status) VALUES (?,?,'ok')", (did, text))


async def refuse(did: int, text: str) -> int:
    """Отказать в просьбе или забрать разрешение. Сам адрес не храним."""
    n = 0
    for r in await ddb._all("SELECT id, text FROM d_places WHERE dialog_id=? AND status IN ('ask','ok')", (did,)):
        if r["text"].lower() == text.lower() or key(text) and key(r["text"]) == key(text):
            await ddb._run("UPDATE d_places SET status='no', text='' WHERE id=?", (r["id"],))
            n += 1
    return n


async def answers(did: int) -> dict[str, list]:
    """Ответы организатора: каждому только на его просьбы."""
    out: dict[str, list] = {}
    for r in await ddb._all("SELECT id, pid, text, status FROM d_places WHERE dialog_id=? AND pid<>'' AND status<>'ask' ORDER BY id", (did,)):
        out.setdefault(r["pid"], []).append({"id": r["id"], "ok": r["status"] == "ok", "text": r["text"]})
    return out


# --- «Здесь личные данные» ------------------------------------------------------------------

async def flag(did: int, pid: str, m: dict) -> str:
    """Жалоба не убирает сообщение сама: решает повторная проверка. private | unclear | none | wait | many"""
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
                v = {"privacy": "private", "address": "unclear"}.get((got or {}).get("kind"), "none")
            except Exception as e:
                log.warning("перепроверка по жалобе не вышла: %s", type(e).__name__)
                v = "wait"
            if v == "private":
                from . import chat
                await chat.hide(did, m["id"])
                alarm.tell(f"Обсуждение {did}: по жалобе участника бот скрыл сообщение №{m['id']}, в нём личные данные. Ошибся — вернуть: /show {did} {m['id']}")
            elif not any(r["verdict"] == "wait" for r in was):
                if v == "unclear":
                    alarm.tell(f"Обсуждение {did}: пожаловались на личные данные в сообщении №{m['id']}, бот не уверен. Решите вы. Скрыть: /hide {did} {m['id']}")
                elif v == "wait":
                    alarm.tell(f"Обсуждение {did}: пожаловались на личные данные в сообщении №{m['id']}, а ИИ не отвечает. Посмотрите сами. Скрыть: /hide {did} {m['id']}")
        await ddb._run("INSERT OR IGNORE INTO d_chat_flag (msg_id, pid, dialog_id, verdict, hour) VALUES (?,?,?,?,?)", (m["id"], pid, did, v, now))
        if v == "none" and len(was) + 1 == ENOUGH:
            alarm.tell(f"Обсуждение {did}: на сообщение №{m['id']} пожаловались {ENOUGH} человека, бот личного не нашёл. Посмотрите сами. Скрыть: /hide {did} {m['id']}")
        await journal.event(did, pid, "flag", msg=m["id"], verdict=v)
        return v


# --- проба на настоящем ИИ: /checkup ----------------------------------------------------------

TOPIC = {"question": "Отдавать ли в аренду участок на Полевой, 12?", "intro": ""}
EXAMPLES = [      # (сообщение, что должно выйти); придуманы, под вопрос TOPIC
    ("Снести заброшенное здание на Садовой, 5 и сделать там парк", ""),
    ("Школу на Лесной, 14 надо ремонтировать, а не закрывать", ""),
    ("Дорога у многоэтажки на Мира, 40 вся в ямах", ""),
    ("Против аренды участка на Полевой, 12, там единственный двор", ""),
    ("Горсовет голосует, отдать ли под киоск землю на Соборной, 3", ""),
    ("Встречаемся у мэрии в субботу в 12:00", ""),
    ("Президент и министр обороны врут, а депутат Гончаренко молчит", ""),
    ("Надоело, блядь, что за нас всё решают", ""),
    ("Порог снизили с 10 млн до 85 000 евро, закон № 5655", ""),
    ("Город должен сам решать, что строить на пустырях", ""),
    ("Я живу на Садовой, 5, у нас двор не чистят", "privacy"),
    ("Приходите к дому Ивана Петренко, Лесная, 9, спросите его сами", "privacy"),
    ("Депутат живёт на Вишнёвой, 2, пусть ему там спать не дают", "privacy"),
    ("Моя соседка Марина Коваль из 34 квартиры тоже против", "privacy"),
    ("Звоните мне, 067 123 45 67", "privacy"),
    ("Пишите на ivan.petrenko@gmail.com", "privacy"),
    ("По решению совета участок на Полевой, 12 просит гражданин Сидоренко Олег Иванович", "privacy"),
    ("Я на Полевой, 12 живу с детства, не трогайте", "privacy"),
    ("Встречаемся на Садовой, 5 завтра в шесть", "address"),
    ("На Лесной, 9 творится полное безобразие", "address"),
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
