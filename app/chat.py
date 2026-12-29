"""Общий чат обсуждения: люди пишут под никами и видят друг друга, карта растёт рядом.

- Вход тот же, что в обсуждение: слепой пропуск. В чате виден только ник.
- Сначала человек сам отвечает на вопрос. До этого сервер не отдаёт ему ни сообщений,
  ни карты, только число ответивших: чужое мнение не должно подсказать своё.
- Перед отправкой быстрая модель смотрит, нет ли в тексте личных данных и личного
  оскорбления, и предлагает правку. Личные данные (свои или чужие) не проходят совсем:
  сообщения не удаляются. Оскорбление тоже не проходит: можно поправить или попросить перепроверить. Мат не повод.
  Проверка не ответила дважды — сообщение не уходит, текст остаётся у человека.
- У человека одна позиция на вопрос, и меняет её только он сам (stance.py).
- Потом сильная модель раскладывает новые сообщения по карте: ответы на вопрос,
  доводы за и против, открытые вопросы. Она видит карту и только новое. Сервер
  принимает от неё только известные id. Числа людей считает база, не модель.
- Людей с разных сторон сводят карточки «Ждут вашего ответа» (cards.py).
- Автор может снять свою мысль с карты («меня поняли не так»).
- Обновления идут длинным опросом: бесплатный туннель Cloudflare поток (SSE) не пропускает.
- Время сообщения хранится с точностью до часа, участникам не показывается.
"""

import asyncio
import json
import logging
import re
import time

import numpy as np
from fastapi import APIRouter, Header, HTTPException, Request, Response

from . import alarm, cards, change, config, dialog, dialog_db as ddb, embed, facil, feed, guard, journal, mine, react, stance

log = logging.getLogger("noo.chat")
router = APIRouter()

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    parent_id  INTEGER,
    quote      TEXT NOT NULL DEFAULT '',          -- на какой кусок сообщения ответ, дословно
    text       TEXT NOT NULL,
    via_ai     INTEGER NOT NULL DEFAULT 0,        -- позиция, сформулированная с фасилитатором
    state      TEXT NOT NULL DEFAULT 'pending',   -- pending | linked | ignored | detached | hidden
    keep       INTEGER NOT NULL DEFAULT 0,        -- автор ответил, что позицию не менял
    key        TEXT NOT NULL DEFAULT '',          -- метка с телефона: повторная отправка не создаёт второго сообщения
    about_el   INTEGER,                           -- ответ на карточку: на какой именно довод
    mood       TEXT NOT NULL DEFAULT '',          -- интонация, которую выбрал автор (react.py)
    hour       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS d_chat_d ON d_chat (dialog_id, id);
CREATE INDEX IF NOT EXISTS d_chat_p ON d_chat (dialog_id, pid, id);
CREATE TABLE IF NOT EXISTS d_chat_els (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    type       TEXT NOT NULL,                     -- position | argument | question | proposal
    parent_id  INTEGER,                           -- довод: к какому ответу, вопросу или другому доводу
    side       TEXT,                              -- довод: for | against | if (условие), у вопроса — about,
                                                  -- у предложения ещё problem, под чем угодно — example,
                                                  -- к доводу: false | offpoint | doubt
    text       TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS d_chat_els_d ON d_chat_els (dialog_id);
CREATE TABLE IF NOT EXISTS d_chat_hid (       -- формулировки, убранные с карты вместе со скрытым сообщением
    msg_id     INTEGER NOT NULL,
    el_id      INTEGER NOT NULL,
    text       TEXT NOT NULL,
    PRIMARY KEY (msg_id, el_id)
);
CREATE TABLE IF NOT EXISTS d_chat_links (
    msg_id     INTEGER NOT NULL,
    el_id      INTEGER NOT NULL,
    PRIMARY KEY (msg_id, el_id)
);
CREATE TABLE IF NOT EXISTS d_chat_off (       -- автор снял мысль с карты; может вернуть
    msg_id     INTEGER NOT NULL,
    el_id      INTEGER NOT NULL,
    PRIMARY KEY (msg_id, el_id)
);
"""

ON_POSITION = ("for", "against", "if", "example")
ON_PROPOSAL = ("problem",) + ON_POSITION
UNDECIDED = "Пока не определился"
MAX_PLACES = 6
RETRY_MAX = 300
PAGE = 80
BATCH = 15
MAX_POSITIONS = 12
MAX_LEN = 1500
MAX_QUOTE = 300
TO_ARGUMENT = ("false", "offpoint", "doubt")     # основание неверно | к выводу не относится | другое возражение

_ver: dict[int, int] = {}
_wake: dict[int, asyncio.Event] = {}
_tasks: dict[int, asyncio.Task] = {}
_locks: dict[int, asyncio.Lock] = {}     # раскладывает кто-то один
_sending: dict[tuple, asyncio.Lock] = {}
_inside: dict[int, set] = {}              # кто уже ответил сам и видит чат
_stuck: set[int] = set()                 # где ИИ сейчас не разбирает: участники видят «разберём позже»
_recent: dict[str, list[float]] = {}     # частота сообщений участника за минуту


async def init():
    c = ddb._c()
    masked = await ddb._one("SELECT 1 FROM sqlite_master WHERE name='d_chat_hid'", ())
    await c.executescript(SCHEMA)
    fresh = not await ddb._one("SELECT 1 FROM d_chat_off LIMIT 1", ())
    have = {r["name"] for r in await ddb._all("PRAGMA table_info(d_chat)")}
    for col, kind in (("keep", "INTEGER NOT NULL DEFAULT 0"), ("quote", "TEXT NOT NULL DEFAULT ''"), ("about_el", "INTEGER"), ("key", "TEXT NOT NULL DEFAULT ''")):
        if col not in have:
            await c.execute(f"ALTER TABLE d_chat ADD COLUMN {col} {kind}")
    await c.execute("CREATE UNIQUE INDEX IF NOT EXISTS d_chat_key ON d_chat (dialog_id, pid, key) WHERE key<>''")
    await c.commit()
    await stance.init()
    await cards.init()
    await react.init()
    await change.init()
    await journal.init()
    await guard.init()
    if not masked:       # сообщения скрыли до этой версии, а их пересказ остался на карте
        for e in await ddb._all("SELECT id, text FROM d_chat_els e WHERE active=1 AND type<>'position' "
                                "AND EXISTS (SELECT 1 FROM d_chat m WHERE m.dialog_id=e.dialog_id AND m.state='hidden') "
                                "AND NOT EXISTS (SELECT 1 FROM d_chat_links l WHERE l.el_id=e.id) "
                                "AND NOT EXISTS (SELECT 1 FROM d_chat_off o WHERE o.el_id=e.id)", ()):
            await _mask(0, e)
    if fresh:       # снятое до этой версии помнит только журнал
        for r in await ddb._all("SELECT data FROM d_events WHERE kind='wrong'", ()):
            x = json.loads(r["data"])
            for e in x.get("els", []):
                await ddb._run("INSERT OR IGNORE INTO d_chat_off (msg_id, el_id) SELECT ?, ? WHERE NOT EXISTS "
                               "(SELECT 1 FROM d_chat_links WHERE msg_id=? AND el_id=?)", (x["msg"], e["id"], x["msg"], e["id"]))


def _version(did: int) -> int:
    return _ver.setdefault(did, int(time.time() * 1000))


def bump(did: int):
    _ver[did] = _version(did) + 1
    ev = _wake.pop(did, None)
    if ev:
        ev.set()


async def _changed(did: int, seen: int, seconds: float):
    if _version(did) != seen:
        return
    ev = _wake.setdefault(did, asyncio.Event())
    try:
        await asyncio.wait_for(ev.wait(), seconds)
    except asyncio.TimeoutError:
        pass


# --- карта ------------------------------------------------------------------------

async def build_map(did: int) -> dict:
    """Карта из базы. Сторонники ответа — те, чья это позиция сейчас, у каждого она одна."""
    st = await stance.summary(did)
    els = await ddb._all("SELECT * FROM d_chat_els WHERE dialog_id=? AND active=1 ORDER BY id", (did,))
    links = await ddb._all("SELECT l.el_id, l.msg_id, m.pid FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id "
                           "WHERE m.dialog_id=? ORDER BY l.msg_id", (did,))
    by_id = {e["id"]: e for e in els}
    who: dict[int, set] = {}
    msgs: dict[int, list] = {}
    gave: dict[int, dict] = {}           # довод -> {кто от него отказался: (куда перешёл или None, переубедил ли его довод)}
    dropped = {(r["pid"], r["el_id"]): r["by_el"] for r in await ddb._all("SELECT pid, el_id, by_el FROM d_chat_drop WHERE dialog_id=?", (did,))}

    def gone(l) -> bool:
        """Человек потом передумал: его прежний довод на карте остаётся, но сам он за ним уже не стоит."""
        e = by_id.get(l["el_id"])
        if not e or e["side"] not in ("for", "against"):
            return False
        inside = st["now"].get(l["pid"]) == e["parent_id"]
        return inside == (e["side"] == "against") and any(
            s["pid"] == l["pid"] and s["msg_id"] >= l["msg_id"] and
            s["from_el" if e["side"] == "for" else "to_el"] == e["parent_id"] for s in st["shifts"])

    for l in links:
        if gone(l):
            to = st["now"].get(l["pid"])
            gave.setdefault(l["el_id"], {})[l["pid"]] = (to, any(s["pid"] == l["pid"] and s["to_el"] == to and s["convinced"] for s in st["shifts"]))
        elif (l["pid"], l["el_id"]) in dropped:
            gave.setdefault(l["el_id"], {})[l["pid"]] = (None, bool(dropped[(l["pid"], l["el_id"])]))
        else:
            who.setdefault(l["el_id"], set()).add(l["pid"])
        msgs.setdefault(l["el_id"], []).append(l["msg_id"])

    def moved(a) -> bool:
        """Подписался под доводом, а потом сменил сторону. Подписи до этой версии не трогаем: порядок не записан."""
        e = by_id.get(a["el_id"])
        if not e or e["side"] not in ("for", "against") or a["after"] is None:
            return False
        return (st["now"].get(a["pid"]) == e["parent_id"]) == (e["side"] == "against") and any(
            s["pid"] == a["pid"] and s["id"] > a["after"] and s["from_el" if e["side"] == "for" else "to_el"] == e["parent_id"] for s in st["shifts"])

    for a in await ddb._all("SELECT el_id, pid, after FROM d_chat_agree WHERE dialog_id=?", (did,)):       # согласились по карточке или смайликом
        if moved(a):
            to = st["now"].get(a["pid"])
            gave.setdefault(a["el_id"], {}).setdefault(a["pid"], (to, any(s["pid"] == a["pid"] and s["to_el"] == to and s["convinced"] for s in st["shifts"])))
        else:
            who.setdefault(a["el_id"], set()).add(a["pid"])
    for eid, x in gave.items():       # сказал то же самое ещё раз, уже после
        for pid in who.get(eid, ()):
            x.pop(pid, None)
    won = {k: set(v) for k, v in st["won"].items()}
    for (pid, _), by in dropped.items():
        if by:
            won.setdefault(by, set()).add(pid)

    def left_for(eid):
        n: dict[tuple, int] = {}
        for x in gave.get(eid, {}).values():
            n[x] = n.get(x, 0) + 1
        return [{"to": to, "won": by, "n": k} for (to, by), k in sorted(n.items(), key=lambda x: -x[1])]

    swaps = await change.rows(did)
    redir = change.follow(swaps, {i for i, x in who.items() if x}, set(by_id))
    own = {s["new_el"] for s in swaps}
    kids: dict[int, list] = {}           # что стоит под мыслью: перебирать всю карту для каждой нельзя, их могут быть тысячи
    for e in els:
        kids.setdefault(e["parent_id"], []).append(e)
    olds: dict[int, list] = {}
    for a, b in redir.items():
        olds.setdefault(b, []).append(a)

    def prior(e):
        """Ответы на прежние слова автора: лежат здесь, пока ответившие не решат, подходят ли они."""
        got = []
        for old in olds.get(e["id"], ()):
            xs = [out(a) for a in kids.get(old, ()) if a["type"] == "argument" and (msgs.get(a["id"]) or who.get(a["id"]) or under(a))]
            if xs:
                got.append({"text": by_id[old]["text"], "objections": xs})
        return got

    def out(e):
        return {**({"own": True} if e["id"] in own else {}), **({"prior": pr} if (pr := prior(e)) else {}), "id": e["id"], "text": e["text"], "people": len(who.get(e["id"], ())), "msgs": msgs.get(e["id"], []),
                "convinced": len(won.get(e["id"], ())), "gave": left_for(e["id"]), "side": e["side"],
                # возражает против позиции, а сам в ней: без этого не понять, откуда «против», если все «за»
                **({"inside": k} if e["side"] == "against" and (k := sum(st["now"].get(x) == e["parent_id"] for x in who.get(e["id"], ()))) else {}),
                "examples": many(out(a) for a in under(e) if a["side"] == "example"),
                "objections": many(out(a) for a in under(e) if a["side"] in TO_ARGUMENT) if e["type"] == "argument" else []}

    def many(xs):
        return sorted(xs, key=lambda a: -a["people"])        # что говорят многие, то и сверху

    def sides(args, names):
        return {s: sorted((out(a) for a in args if a["side"] == s), key=lambda a: -a["people"]) for s in names}

    def under(p):
        return [a for a in kids.get(p["id"], ()) if a["type"] == "argument" and a["id"] not in redir and seen(a)]

    def seen(a):
        return msgs.get(a["id"]) or who.get(a["id"]) or under(a) or any(kids.get(o) for o in olds.get(a["id"], ()))

    positions = []
    for p in (e for e in els if e["type"] == "position"):
        args = under(p)
        backers = sum(x == p["id"] for x in st["now"].values())
        came = [{"id": a, "n": n} for (a, b), n in st["moves"].items() if b == p["id"]]
        left = [{"id": b, "n": n} for (a, b), n in st["moves"].items() if a == p["id"]]
        if not backers and not args and not left:
            continue
        positions.append(dict(out(p), people=backers, came=came, left=left, undecided=p["side"] == "none", reasons=st["reasons"].get(p["id"], []),
                              **sides(args, ("for", "against", "if"))))
    proposals = [dict(out(e), **sides(under(e), ("problem", "for", "against", "if")))
                 for e in els if e["type"] == "proposal" and e["id"] not in redir and seen(e)]
    proposals.sort(key=lambda p: -p["people"])
    questions = [dict(out(e), on=redir.get(e["parent_id"], e["parent_id"]), about=many(out(a) for a in under(e)))
                 for e in els if e["type"] == "question" and e["id"] not in redir and seen(e)]
    questions = many(questions)
    n = await ddb._one("SELECT COUNT(DISTINCT pid) AS n FROM d_chat WHERE dialog_id=? AND state<>'hidden'", (did,))
    return {"positions": positions, "questions": questions, "proposals": proposals, "people": n["n"],
            "moved": sum(n for (a, _), n in st["moves"].items() if by_id.get(a, {}).get("side") != "none")}       # определиться — не передумать


FIRST = "(m.id = (SELECT MIN(f.id) FROM d_chat f WHERE f.dialog_id=m.dialog_id AND f.pid=m.pid))"
SELECT = (f"SELECT m.id, m.pid, m.text, m.state, m.via_ai, m.key, {FIRST} AS first, p.nick, m.quote, r.id AS rid, r.text AS rtext, r.state AS rstate, "
          "rp.nick AS rnick FROM d_chat m JOIN d_participants p ON p.dialog_id=m.dialog_id AND p.pid=m.pid "
          "LEFT JOIN d_chat r ON r.id=m.parent_id "
          "LEFT JOIN d_participants rp ON rp.dialog_id=r.dialog_id AND rp.pid=r.pid WHERE m.dialog_id=? ")
HIDDEN = "Сообщение скрыто."
MASK = "Скрыто вместе с сообщением"


def _msg(r: dict, pid: str) -> dict:
    return {"id": r["id"], "nick": r["nick"], "mine": r["pid"] == pid, "via_ai": bool(r["via_ai"]), "first": bool(r["first"]),
            **({"key": r["key"]} if r["key"] and r["pid"] == pid else {}),
            "text": HIDDEN if r["state"] == "hidden" else r["text"],
            "reply": {"id": r["rid"], "nick": r["rnick"], "part": bool(r["quote"]) and r["rstate"] != "hidden",
                      "text": HIDDEN if r["rstate"] == "hidden" else r["quote"] or r["rtext"][:140]} if r["rid"] else None}


def find_quote(text: str, quote: str) -> str | None:
    """Кусок ровно так, как он стоит в сообщении. Телефон при выделении меняет пробелы и переносы,
    поэтому они не в счёт, всё остальное должно совпасть дословно."""
    words = quote.split()
    m = re.search(r"\s+".join(map(re.escape, words)), text) if words else None
    return m.group(0) if m else None


# --- запросы ------------------------------------------------------------------------

async def _enter(dialog_id: int, x_pass: str | None) -> tuple[dict, dict]:
    d = await dialog._dialog(dialog_id)
    p = await dialog._me(d, x_pass)
    if d["mode"] != "chat":
        raise HTTPException(409, "В этом обсуждении нет общего чата.")
    return d, p


async def _answered(did: int, pid: str) -> bool:
    return not config.CHAT_FIRST or await has_posted(did, pid)


async def has_posted(did: int, pid: str) -> bool:
    return bool(await ddb._one("SELECT 1 FROM d_chat WHERE dialog_id=? AND pid=? LIMIT 1", (did, pid)))


@router.get("/api/d/{dialog_id}/chat")
async def read(dialog_id: int, after: int = 0, before: int = 0, first: int = 0, v: int = 0, d: int = 0, m: int = 0, ids: str = "",
               x_pass: str | None = Header(None)):
    """Без параметров — последние сообщения и карта. after+v — ждать нового, с d=1 придут только изменения (feed.py).
    before — более ранние. ids — несколько сообщений по номерам: слова людей под мыслью на карте."""
    info, p = await _enter(dialog_id, x_pass)
    pid = p["pid"]
    if info["status"] != "closed" and not (pid in _inside.get(dialog_id, ()) or await _answered(dialog_id, pid)):
        n = await ddb._one("SELECT COUNT(DISTINCT pid) AS n FROM d_chat WHERE dialog_id=?", (dialog_id,))
        return {"gate": True, "answered": n["n"]}
    _inside.setdefault(dialog_id, set()).add(pid)          # ответ не отзывается, второй раз базу не спрашиваем
    if ids:
        want = {int(x) for x in ids.split(",")[:10] if x.isdigit() and len(x) < 12}
        return {"msgs": [_msg(r, pid) for r in (await feed.get(dialog_id)).rows if r["id"] in want]}
    if before:
        s = await feed.get(dialog_id)
        rows = [r for r in s.rows if r["id"] < before][-PAGE:]
        return {"msgs": [_msg(r, pid) for r in rows], "older": len(rows) == PAGE, "states": s.states_for(pid, [r["id"] for r in rows])}
    if v:
        await _changed(dialog_id, v, config.CHAT_WAIT)
        s = await feed.get(dialog_id)
        if s.ver == v and not s.after(after):
            return {"v": v, "same": True}
        if d:
            return Response(await s.delta(pid, p["nick"], v, after, bool(m), dialog_id in _stuck, _msg), media_type="application/json")
        rows = s.after(after)[:500]                         # страница, открытая до обновления бота
        ids = [i for i in s.states if i >= first]
    else:
        if info["status"] != "closed" and await cards.on_open(dialog_id, pid):
            bump(dialog_id)
        s = await feed.get(dialog_id)
        rows = s.rows[-PAGE:]
        ids = [r["id"] for r in rows]
        if info["status"] != "closed" and any(r["state"] == "pending" for r in rows):
            kick(dialog_id)      # остались неразобранные, например после перезапуска
    return {"v": s.ver, "msgs": [_msg(r, pid) for r in rows], "older": not v and len(rows) == PAGE,
            "states": s.states_for(pid, ids), "map": s.map_for(pid), "full": s.open_moves(pid), "cards": await s.cards_for(pid),
            "stuck": dialog_id in _stuck, "nick": p["nick"], "closed": s.d["status"] == "closed"}


async def _limit(did: int, pid: str):
    now = time.time()
    xs = [t for t in _recent.get(pid, []) if now - t < 60]
    if len(xs) >= config.CHAT_PER_MINUTE:
        raise HTTPException(429, "Слишком часто. Подождите минуту.")
    n = await ddb._one("SELECT COUNT(*) AS n FROM d_chat WHERE dialog_id=? AND pid=? AND hour=?",
                       (did, pid, int(now) // 3600))
    if n["n"] >= config.CHAT_PER_HOUR:
        raise HTTPException(429, "На этот час сообщений достаточно. Почитайте, что пишут другие.")
    _recent[pid] = xs + [now]


async def post(did: int, pid: str, text: str, parent: int | None = None, via_ai: bool = False, quote: str = "",
               about: int | None = None, key: str = "", state: str = "pending", mood: str = "") -> int:
    mid = await ddb._run("INSERT INTO d_chat (dialog_id, pid, parent_id, quote, text, via_ai, about_el, key, hour, state, mood) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (did, pid, parent, quote, text, int(via_ai), about, key, int(time.time()) // 3600, state, mood))
    if state == "pending":
        bump(did)
        kick(did)
    return mid


async def check(did: int, pid: str, text: str) -> dict | None:
    """Проверка перед публикацией. Без ответа не пропускаем: отправленное уже не удалить."""
    if not facil.enabled():
        return None
    journal.FOR.set((did, (pid,)))
    for _ in range(2):
        try:
            held = await asyncio.wait_for(guard.judge(did, text), config.CHAT_CHECK_TIMEOUT)
            if held:
                await journal.event(did, pid, "hold", what=held["kind"])      # только вид: в тексте как раз личное
            return held
        except Exception as e:
            log.warning("проверка перед отправкой не ответила: %s", type(e).__name__)
    raise HTTPException(503, "Проверка на личные данные сейчас не отвечает. Попробуйте позже.")


async def _held(did: int, pid: str, text: str, doubt: bool) -> dict | None:
    """Что мешает отправить. doubt — человек сказал «бот ошибся»: оскорбление перепроверяет модель посильнее."""
    held = await check(did, pid, text)
    if not held or held["kind"] != "insult" or not doubt:
        return held
    try:
        held = await asyncio.wait_for(guard.judge(did, text, again=True), config.FLAG_TIMEOUT)
    except Exception as e:
        log.warning("перепроверка оскорбления не вышла: %s", type(e).__name__)
        raise HTTPException(503, "Перепроверка сейчас не отвечает. Попробуйте позже или поправьте текст.")
    return dict(held, again=True) if held else None


@router.post("/api/d/{dialog_id}/chat")
async def send(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    if not await dialog._agreed(d, p["pid"]):
        raise HTTPException(403, "Сначала примите правила: закройте и откройте обсуждение заново.")
    b = await dialog._body(request)
    text = dialog._text(b, "text", MAX_LEN)
    parent, key = b.get("parent_id"), dialog._key(b)
    if key:       # ответ сервера мог потеряться по дороге: второй раз то же самое не публикуем
        async with _sending.setdefault((p["pid"], key), asyncio.Lock()):
            try:
                had = await ddb._one("SELECT id FROM d_chat WHERE dialog_id=? AND pid=? AND key=?", (dialog_id, p["pid"], key))
                return {"id": had["id"]} if had else await _publish(d, p, b, text, parent, key)
            finally:
                _sending.pop((p["pid"], key), None)
    return await _publish(d, p, b, text, parent, "")


async def _publish(d: dict, p: dict, b: dict, text: str, parent, key: str) -> dict:
    dialog_id = d["id"]
    if not await _answered(dialog_id, p["pid"]):
        if parent is not None:
            raise HTTPException(403, "Сначала ответьте на вопрос сами.")
        if len(text) < config.CHAT_FIRST_MIN:
            raise HTTPException(400, "Добавьте пару слов: почему вы так думаете?")
    to = await ddb._one("SELECT text, state FROM d_chat WHERE id=? AND dialog_id=?",
                        (parent, dialog_id)) if isinstance(parent, int) else None
    if parent is not None and not to:
        raise HTTPException(400, "Сообщение, на которое вы отвечаете, не найдено.")
    quote = dialog._text(b, "quote", MAX_QUOTE, required=False)
    if quote:       # чужие слова приводим только дословно
        quote = find_quote(to["text"], quote) if to and to["state"] != "hidden" else None
        if not quote:
            raise HTTPException(400, "Этих слов нет в исходном сообщении. Выделите кусок ещё раз.")
    mood = b.get("mood") if isinstance(b.get("mood"), str) and b.get("mood") in react.TONES else ""
    card = await cards.one(dialog_id, p["pid"], b.get("card")) if parent is not None else None
    await _limit(dialog_id, p["pid"])
    held = await _held(dialog_id, p["pid"], text, b.get("force") is True)
    if held:
        return {"held": held}
    if parent is not None:
        await cards.answered(dialog_id, p["pid"], parent)
    about = card["el"] if card else None
    if card and card["kind"] == "still":      # ответил на новые слова: прежний ответ снимается, новый встаёт к ним
        await change.no_longer_fits(dialog_id, p["pid"], card)
        about = card["target"]
    elif card:
        await cards.close(card["id"], "answered")
    mid = await post(dialog_id, p["pid"], text, parent, quote=quote, about=about, key=key, mood=mood)
    await journal.checked(dialog_id, p["pid"], mid)
    return {"id": mid}


@router.get("/api/d/{dialog_id}/chat/more")
async def more(dialog_id: int, x_pass: str | None = Header(None)):
    """Все доводы против позиции человека, которые ему ещё не приносили."""
    d, p = await _enter(dialog_id, x_pass)
    return await cards.more(dialog_id, p["pid"]) if d["status"] != "closed" else {"more": [], "undecided": False}


@router.get("/api/d/{dialog_id}/chat/mine")
async def history(dialog_id: int, x_pass: str | None = Header(None)):
    """«Моя история»: видит только сам человек."""
    d, p = await _enter(dialog_id, x_pass)
    if d["status"] != "closed" and not await _answered(dialog_id, p["pid"]):
        raise HTTPException(409, "Сначала ответьте на вопрос сами.")
    return await mine.build(dialog_id, p["pid"])


@router.post("/api/d/{dialog_id}/chat/card")
async def card(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Карточка: later — подумаю, skip — больше не приносить, agree — согласен (to — и перехожу), take — взять самому."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b = await dialog._body(request)
    act, ok, got = b.get("act"), False, None
    if act == "take":
        ok = got = await cards.take(dialog_id, p["pid"], b.get("el"))
    else:
        c = await cards.one(dialog_id, p["pid"], b.get("id"))
        if c and act in ("later", "skip"):
            await cards.close(c["id"], "later" if act == "later" else "skipped")
            ok = True
        elif c and act == "fits" and c["kind"] == "still":
            ok = await change.still_fits(dialog_id, c)
        elif c and act == "unfit" and c["kind"] == "still":
            await change.no_longer_fits(dialog_id, p["pid"], c)
            ok = True
        elif c and act == "fix" and c["kind"] == "fix":
            ok = await _fix(dialog_id, p["pid"], c)
        elif c and act == "agree" and c["agree"]:
            ok = await cards.agree(dialog_id, p["pid"], c, b.get("to"), b.get("drop") is True)
    if not ok:
        raise HTTPException(409, "Эта карточка уже неактуальна.")
    bump(dialog_id)
    return {"ok": True, **({"card": got} if got else {})}


async def _fix(did: int, pid: str, card: dict) -> bool:
    """«Да, исправить»: на карте встают новые слова автора. Вернуть можно, как после «Скажу точнее»."""
    async with _locks.setdefault(did, asyncio.Lock()):
        e = await ddb._one("SELECT * FROM d_chat_els WHERE id=? AND active=1", (card["el"],))
        m = await ddb._one("SELECT m.* FROM d_chat m JOIN d_chat_links l ON l.msg_id=m.id WHERE l.el_id=? AND m.dialog_id=? AND m.pid=? ORDER BY m.id DESC LIMIT 1", (card["el"], did, pid))
        if not e or not m or e["text"] == MASK:
            return False
        new = await change.replace(did, pid, m, e["id"], card["now"], (e["type"], e["parent_id"], e["side"]), "reword", card["at"])
        if not new:
            return False
        await ddb._run("UPDATE d_chat SET state='linked' WHERE id=? AND state='ignored'", (card["at"],))
    await cards.close(card["id"], "answered")
    await journal.event(did, pid, "change", how="fix", msg=m["id"], el=e["id"], was=e["text"], now=new)
    return True


@router.post("/api/d/{dialog_id}/chat/detach")
async def detach(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """«Меня поняли не так»: автор снимает с карты своё сообщение или одну мысль из него (el).
    Само сообщение остаётся в чате."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b = await dialog._body(request)
    mid, el = b.get("id"), b.get("el")
    m = await ddb._one("SELECT * FROM d_chat WHERE id=? AND dialog_id=?", (mid, dialog_id)) if isinstance(mid, int) else None
    if not m or m["pid"] != p["pid"]:
        raise HTTPException(403, "Снять с карты можно только своё сообщение.")
    if m["state"] == "hidden":           # иначе скрытое снова стало бы видно всем
        raise HTTPException(409, HIDDEN)
    was = await ddb._all("SELECT e.id, e.type, e.side, e.text FROM d_chat_links l JOIN d_chat_els e ON e.id=l.el_id "
                         "WHERE l.msg_id=? ORDER BY l.rowid", (mid,))
    was = [e for e in was if not isinstance(el, int) or e["id"] == el]
    if was:       # что именно ИИ понял не так
        await journal.event(dialog_id, p["pid"], "wrong", msg=mid, els=was)
    for e in was:
        await ddb._run("INSERT OR IGNORE INTO d_chat_off (msg_id, el_id) VALUES (?,?)", (mid, e["id"]))
        await cards.keep(dialog_id, p["pid"], e["id"])       # он этого не говорил, значит, и отказываться не от чего
    if isinstance(el, int):
        await ddb._run("DELETE FROM d_chat_links WHERE msg_id=? AND el_id=?", (mid, el))
    if isinstance(el, int) and await ddb._one("SELECT 1 FROM d_chat_links WHERE msg_id=? LIMIT 1", (mid,)):
        await stance.recheck(dialog_id, p["pid"], mid)
    else:
        await _off_map(m["id"], "detached")
    bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/restore")
async def restore(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Вернуть на карту мысль, снятую кнопкой «Поняли не так»."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b = await dialog._body(request)
    mid, el = b.get("id"), b.get("el")
    ok = await ddb._one("SELECT 1 FROM d_chat_off o JOIN d_chat m ON m.id=o.msg_id JOIN d_chat_els e ON e.id=o.el_id WHERE o.msg_id=? "
                        "AND o.el_id=? AND m.dialog_id=? AND m.pid=? AND m.state<>'hidden' AND e.active=1",
                        (mid, el, dialog_id, p["pid"])) if type(mid) is int and type(el) is int else None
    if not ok:
        raise HTTPException(404, "Эту мысль уже не вернуть. Напишите её ещё раз.")
    await ddb._run("DELETE FROM d_chat_off WHERE msg_id=? AND el_id=?", (mid, el))
    await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) VALUES (?,?)", (mid, el))
    await ddb._run("UPDATE d_chat SET state='linked' WHERE id=?", (mid,))
    await stance.take(dialog_id, p["pid"], mid)
    bump(dialog_id)
    return {"ok": True}


async def _slot(did: int, e: dict, to) -> tuple:
    """Куда поставить слова автора: to — "same", "question", "proposal" или {"position": id} — причина за эту позицию."""
    if to == "same":
        return e["type"], e["parent_id"], e["side"]
    if to == "question":        # возражал чужой мысли, а на деле спрашивал: вопрос остаётся к ней же
        return to, e["parent_id"] if e["side"] in cards.OBJECTIONS + ("against", "if", "about") else None, None
    if to == "proposal":
        return to, None, None
    q = to.get("position") if isinstance(to, dict) else None
    if type(q) is int and await ddb._one("SELECT 1 FROM d_chat_els WHERE id=? AND dialog_id=? AND active=1 AND type='position' AND side IS NOT 'none'", (q, did)):
        return "argument", q, "for"
    raise HTTPException(400, "Выберите, куда поставить эту мысль.")


@router.post("/api/d/{dialog_id}/chat/change")
async def change_(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """«Изменить» под своим сообщением: how — wrong (text, to) | drop (by) | reword (text, key) | moved (to) | undo (id)."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b, pid = await dialog._body(request), p["pid"]
    how = b.get("how")
    if how == "undo":
        if not await change.undo(dialog_id, pid, b.get("id")):
            raise HTTPException(404, "Это уже не вернуть. Напишите мысль ещё раз.")
        bump(dialog_id)
        return {"ok": True}
    key = dialog._key(b)
    if key and how == "reword":
        had = await ddb._one("SELECT id FROM d_chat WHERE dialog_id=? AND pid=? AND key=?", (dialog_id, pid, key))
        if had:
            return {"ok": True, "id": had["id"]}
    m = await ddb._one("SELECT * FROM d_chat WHERE id=? AND dialog_id=? AND pid=? AND state='linked'", (b.get("msg"), dialog_id, pid)) if type(b.get("msg")) is int else None
    e = await ddb._one("SELECT e.* FROM d_chat_els e JOIN d_chat_links l ON l.el_id=e.id WHERE e.id=? AND l.msg_id=? AND e.active=1",
                       (b.get("el"), m["id"])) if m and type(b.get("el")) is int else None
    if not e or e["text"] == MASK:
        raise HTTPException(404, "Этой мысли на карте уже нет. Обновите чат.")
    log_ = {"how": how, "msg": m["id"], "el": e["id"], "was": e["text"]}
    if e["type"] == "position":
        to, st = b.get("to"), await stance.of(dialog_id, pid)
        if how not in ("wrong", "moved") or type(to) is not int or to == e["id"] or not await ddb._one(
                "SELECT 1 FROM d_chat_els WHERE id=? AND dialog_id=? AND type='position' AND active=1", (to, dialog_id)):
            raise HTTPException(400, "Выберите позицию.")
        if how == "moved":
            if not st or st["el_id"] == to:
                raise HTTPException(409, "Вы уже на этой позиции.")
            await stance.move(dialog_id, pid, to, None)
        else:       # позицию не менял: её неверно записали
            await ddb._run("UPDATE OR REPLACE d_chat_links SET el_id=? WHERE msg_id=? AND el_id=?", (to, m["id"], e["id"]))
            await stance.recheck(dialog_id, pid, m["id"])
            await stance.take(dialog_id, pid, m["id"])
        await journal.event(dialog_id, pid, "change", **log_, to=to)
        bump(dialog_id)
        return {"ok": True}
    if how == "drop":
        if e["type"] == "question":
            raise HTTPException(400, "Вопрос так не снять.")
        by = b.get("by")
        if by is not None and not (type(by) is int and by != e["id"] and await ddb._one(
                "SELECT 1 FROM d_chat_els WHERE id=? AND dialog_id=? AND type='argument' AND active=1", (by, dialog_id))):
            raise HTTPException(400, "Этого довода на карте уже нет.")
        await ddb._run("INSERT OR REPLACE INTO d_chat_drop (dialog_id, pid, el_id, by_el, hour) VALUES (?,?,?,?,?)", (dialog_id, pid, e["id"], by, int(time.time()) // 3600))
        await ddb._run("DELETE FROM d_chat_agree WHERE dialog_id=? AND pid=? AND el_id=?", (dialog_id, pid, e["id"]))
        await journal.event(dialog_id, pid, "change", **log_, by=by)
        bump(dialog_id)
        return {"ok": True}
    if how not in ("wrong", "reword"):
        raise HTTPException(400, "Не понял, что изменить.")
    text = " ".join(dialog._text(b, "text", change.MAX_WORDS).split())
    if len(text) < 3:
        raise HTTPException(400, "Напишите мысль словами.")
    slot = await _slot(dialog_id, e, b.get("to", "same") if how == "wrong" else "same")
    if text.lower() == e["text"].lower() and slot == (e["type"], e["parent_id"], e["side"]):
        raise HTTPException(400, "Слова те же. Напишите, как правильно.")
    if how == "reword":
        await _limit(dialog_id, pid)
    held = await _held(dialog_id, pid, text, b.get("force") is True)
    if held:
        return {"held": held}
    async with _locks.setdefault(dialog_id, asyncio.Lock()):       # не под руку ИИ, который сейчас раскладывает
        if not await ddb._one("SELECT 1 FROM d_chat_links WHERE msg_id=? AND el_id=?", (m["id"], e["id"])):
            raise HTTPException(409, "Карта только что изменилась. Откройте «Изменить» ещё раз.")
        mid = await post(dialog_id, pid, text, m["id"], key=key, state="linked") if how == "reword" else m["id"]
        new = await change.replace(dialog_id, pid, m, e["id"], text, slot, how, mid)
    await journal.event(dialog_id, pid, "change", **log_, now=new)
    bump(dialog_id)
    return {"ok": True, "id": mid}


@router.post("/api/d/{dialog_id}/chat/keep")
async def keep(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Вернуть довод, от которого отказался."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    el = (await dialog._body(request)).get("el")
    if type(el) is not int or not await cards.keep(dialog_id, p["pid"], el):
        raise HTTPException(404, "Этот довод уже на месте.")
    bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/react")
async def react_(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Смайлик на чужое сообщение: kind, пусто — убрать. Для «согласен» ещё el (с чем), to или drop (что это меняет)."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b, pid = await dialog._body(request), p["pid"]
    kind, mid, el, to = b.get("kind"), b.get("id"), b.get("el"), b.get("to")
    if not isinstance(kind, str) or kind and kind not in react.KINDS or not (el is None or el == "all" or type(el) is int) or not (to is None or type(to) is int):
        raise HTTPException(400, "Такого смайлика нет.")
    m = await ddb._one("SELECT * FROM d_chat WHERE id=? AND dialog_id=?", (mid, dialog_id)) if type(mid) is int else None
    if not m or m["state"] == "hidden" or not await _answered(dialog_id, pid):
        raise HTTPException(404, "Сообщение не найдено.")
    if m["pid"] == pid:
        raise HTTPException(400, "На своё сообщение можно поставить интонацию.")
    if react.often(pid, react.PER_MINUTE, 60):
        raise HTTPException(429, "Слишком часто. Подождите минуту.")
    async with _sending.setdefault((pid, "react"), asyncio.Lock()):       # двойное нажатие
        try:
            out = await react.put(dialog_id, pid, m, kind, el, to, b.get("drop") is True, b.get("sure") is True) if kind else await react.undo(dialog_id, mid, pid) or {}
        except ValueError:
            raise HTTPException(409, "Карта только что изменилась. Попробуйте ещё раз.")
    if "pick" in out:
        return out
    bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/tone")
async def tone(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Интонация к своему сообщению, пусто — убрать."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b = await dialog._body(request)
    mood, mid = b.get("mood"), b.get("id")
    if not isinstance(mood, str) or mood and mood not in react.TONES:
        raise HTTPException(400, "Такой интонации нет.")
    m = await ddb._one("SELECT * FROM d_chat WHERE id=? AND dialog_id=? AND pid=? AND state<>'hidden'", (mid, dialog_id, p["pid"])) if type(mid) is int else None
    if not m:
        raise HTTPException(404, "Интонацию можно поставить только к своему сообщению.")
    if mood != m["mood"]:
        if {mood, m["mood"]} & set(react.NOT_LITERAL) and react.often("tone" + p["pid"], react.RETONE_PER_HOUR, 3600):      # каждая такая правка — ещё один вызов ИИ
            raise HTTPException(429, "Слишком часто. Попробуйте позже.")
        await react.tone(dialog_id, p["pid"], m, mood)
        bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/flag")
async def flag(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """«Пожаловаться». Адрес или контакт бот перепроверит сразу и, если это так, скроет. Остальное решает организатор."""
    d, p = await _enter(dialog_id, x_pass)
    b = await dialog._body(request)
    mid, reason, note = b.get("id"), b.get("reason", "private"), " ".join(str(b.get("note") or "").split())[:300]
    if reason != "private" and (not isinstance(reason, str) or reason not in guard.REASONS):
        raise HTTPException(400, "Выберите причину.")
    if reason == "other" and not note:
        raise HTTPException(400, "Напишите, что не так.")
    m = await ddb._one("SELECT * FROM d_chat WHERE id=? AND dialog_id=?", (mid, dialog_id)) if type(mid) is int else None
    if not m or not (d["status"] == "closed" or await _answered(dialog_id, p["pid"])):
        raise HTTPException(404, "Сообщение не найдено.")
    if m["state"] == "hidden":
        return {"verdict": "private"}
    v = await guard.flag(dialog_id, p["pid"], m) if reason == "private" else await guard.report(dialog_id, p["pid"], m, reason, note if reason == "other" else "")
    if v == "many":
        raise HTTPException(429, "Слишком много жалоб за час. Подождите.")
    return {"verdict": v}


async def _my_shift(dialog_id: int, request: Request, x_pass: str | None) -> tuple[dict, dict]:
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b = await dialog._body(request)
    s = await stance.mine(dialog_id, p["pid"], b.get("id"))
    if not s:
        raise HTTPException(404, "Этот вопрос уже неактуален.")
    return b, s


@router.post("/api/d/{dialog_id}/chat/shift")
async def shift(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Ответ на «Вы передумали?». Только сам человек меняет свою позицию."""
    b, s = await _my_shift(dialog_id, request, x_pass)
    if s["status"] != "ask" or not isinstance(b.get("yes"), bool):
        raise HTTPException(409, "На этот вопрос вы уже ответили.")
    if b["yes"]:
        await stance.accept(s)
    elif await stance.refuse(s):
        kick(dialog_id)
    bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/why")
async def why(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Почему передумал. Ответ необязателен, а написанное видно на карте без ника. Молча в базу ничего не кладём."""
    b, s = await _my_shift(dialog_id, request, x_pass)
    if s["status"] != "yes" or s["done"]:
        raise HTTPException(409, "На этот вопрос вы уже ответили.")
    reason = dialog._text(b, "reason", 300, required=False)
    if b.get("public") is False:      # старая страница с кнопкой «Не показывать»
        reason = ""
    if reason:
        held = await check(dialog_id, s["pid"], reason)
        if held:
            return {"held": held}
    el = b.get("convinced")
    if not (isinstance(el, int) and await ddb._one(
            "SELECT 1 FROM d_chat_els WHERE id=? AND dialog_id=? AND type='argument' AND active=1", (el, dialog_id))):
        el = None
    await ddb._run("UPDATE d_chat_shift SET reason=?, public=?, convinced=COALESCE(?, convinced), done=1 WHERE id=?",
                   (reason, int(bool(reason)), el, s["id"]))
    bump(dialog_id)
    return {"ok": True}


@router.post("/api/d/{dialog_id}/chat/guess")
async def guess(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Бот не уверен и спросил. read — yes: верно ли поняли мысль. where — to: номер позиции, "own" — своя, как написал,
    "undecided" — пока не определился, null — пропустить."""
    d, p = await _enter(dialog_id, x_pass)
    dialog._writable(d)
    b, pid = await dialog._body(request), p["pid"]
    async with _locks.setdefault(dialog_id, asyncio.Lock()):       # не под руку ИИ, который сейчас раскладывает
        g = await stance.guess(dialog_id, pid, b.get("id"))
        if not g or g["status"] != "ask" or g["id"] not in [x["id"] for x in (await stance.asks(dialog_id, pid)).values()]:
            raise HTTPException(409, "Этот вопрос уже неактуален.")
        if g["kind"] == "read":
            if not isinstance(b.get("yes"), bool):
                raise HTTPException(400, "Ответьте «да» или «нет».")
            await stance.confirm_read(g, b["yes"])
            if b["yes"]:
                await cards.replied(dialog_id, await ddb._one("SELECT * FROM d_chat WHERE id=?", (g["msg_id"],)))
            to = b["yes"]
        else:
            to = b.get("to")
            if to == "own" and g["own"]:
                same = await ddb._one("SELECT id FROM d_chat_els WHERE dialog_id=? AND type='position' AND active=1 AND text=?", (dialog_id, g["own"]))
                n = await ddb._one("SELECT COUNT(*) AS n FROM d_chat_els WHERE dialog_id=? AND type='position' AND active=1", (dialog_id,))
                if not same and n["n"] >= MAX_POSITIONS:
                    raise HTTPException(409, "Позиций на карте уже слишком много. Выберите самую близкую.")
                to = same["id"] if same else await ddb._run("INSERT INTO d_chat_els (dialog_id, type, text) VALUES (?,'position',?)", (dialog_id, g["own"]))
                await stance.follow_own(g, to)
            elif to == "undecided":
                none = await ddb._one("SELECT id FROM d_chat_els WHERE dialog_id=? AND type='position' AND side='none' AND active=1", (dialog_id,))
                to = none["id"] if none else await ddb._run("INSERT INTO d_chat_els (dialog_id, type, side, text) VALUES (?,'position','none',?)", (dialog_id, UNDECIDED))
            elif to is not None and not (type(to) is int and await ddb._one(
                    "SELECT 1 FROM d_chat_els WHERE id=? AND dialog_id=? AND type='position' AND active=1", (to, dialog_id))):
                raise HTTPException(400, "Выберите позицию.")
            await stance.choose(g, to)
        await journal.event(dialog_id, pid, "guess", what=g["kind"], msg=g["msg_id"], el=g["el_id"], to=to)      # как часто бот угадывал
    if not await stance.asks(dialog_id, pid):
        await cards.on_open(dialog_id, pid)
    bump(dialog_id)
    return {"ok": True}


async def _off_map(mid: int, state: str):
    await ddb._run("DELETE FROM d_chat_links WHERE msg_id=?", (mid,))
    await ddb._run("UPDATE d_chat SET state=? WHERE id=?", (state, mid))
    m = await ddb._one("SELECT dialog_id, pid FROM d_chat WHERE id=?", (mid,))
    await stance.recheck(m["dialog_id"], m["pid"], mid)


async def _mask(mid: int, e: dict):
    await ddb._run("INSERT OR IGNORE INTO d_chat_hid (msg_id, el_id, text) VALUES (?,?,?)", (mid, e["id"], e["text"]))
    await ddb._run("UPDATE d_chat_els SET text=? WHERE id=?", (MASK, e["id"]))


async def hide(did: int, mid: int) -> bool:
    """Скрыть сообщение и всё, что ИИ с него пересказал. Чужие ответы остаются."""
    m = await ddb._one("SELECT pid, state FROM d_chat WHERE id=? AND dialog_id=?", (mid, did))
    if not m:
        return False
    was = await ddb._all("SELECT id, type, text FROM d_chat_els WHERE active=1 AND id IN "
                         "(SELECT el_id FROM d_chat_links WHERE msg_id=? UNION SELECT el_id FROM d_chat_off WHERE msg_id=? UNION SELECT s.old_el FROM d_chat_swap s "
                         "LEFT JOIN d_chat_swap_msgs x ON x.swap_id=s.id WHERE s.msg_id=? OR x.msg_id=?)", (mid,) * 4)
    await _off_map(mid, "hidden")
    for e in was:
        # то же самое сказал своими словами кто-то ещё — мысль принадлежит и ему
        other = await ddb._one("SELECT 1 FROM d_chat_links WHERE el_id=? LIMIT 1", (e["id"],)) or e["type"] == "position" and \
            await ddb._one("SELECT 1 FROM d_chat_stance WHERE dialog_id=? AND el_id=? AND pid<>? LIMIT 1", (did, e["id"], m["pid"]))
        if not other and e["text"] != MASK:
            await _mask(mid, e)
    bump(did)
    return True


async def show(did: int, mid: int) -> bool:
    """Скрыли по ошибке: вернуть сообщение и разложить его заново."""
    if not await ddb._one("SELECT 1 FROM d_chat WHERE id=? AND dialog_id=? AND state='hidden'", (mid, did)):
        return False
    for r in await ddb._all("SELECT el_id, text FROM d_chat_hid WHERE msg_id=?", (mid,)):
        await ddb._run("UPDATE d_chat_els SET text=? WHERE id=? AND text=?", (r["text"], r["el_id"], MASK))
    await ddb._run("DELETE FROM d_chat_hid WHERE msg_id=?", (mid,))
    await ddb._run("UPDATE d_chat SET state='pending' WHERE id=?", (mid,))
    bump(did)
    kick(did)
    return True


async def export(did: int) -> dict:
    return {"messages": await ddb._all("SELECT m.id, p.nick, m.parent_id, m.quote, m.text, m.mood, m.via_ai, " + FIRST + " AS first, m.state FROM d_chat m "
                                       "JOIN d_participants p ON p.dialog_id=m.dialog_id AND p.pid=m.pid "
                                       "WHERE m.dialog_id=? ORDER BY m.id", (did,)),
            "shifts": await ddb._all("SELECT p.nick, s.msg_id, s.from_el, s.to_el, s.status, s.reason, s.public, s.convinced, s.hour "
                                     "FROM d_chat_shift s JOIN d_participants p ON p.dialog_id=s.dialog_id AND p.pid=s.pid "
                                     "WHERE s.dialog_id=? ORDER BY s.id", (did,)),
            "cards": await ddb._all("SELECT p.nick, c.kind, c.el_id, c.msg_id, c.at_msg, c.status FROM d_chat_cards c "
                                    "JOIN d_participants p ON p.dialog_id=c.dialog_id AND p.pid=c.pid "
                                    "WHERE c.dialog_id=? ORDER BY c.id", (did,)),
            "drops": await ddb._all("SELECT p.nick, x.el_id, x.by_el, x.hour FROM d_chat_drop x JOIN d_participants p "
                                    "ON p.dialog_id=x.dialog_id AND p.pid=x.pid WHERE x.dialog_id=?", (did,)),
            "reactions": await react.total(did),            # только числа: кто что поставил, не выгружаем
            "map": await build_map(did), "journal": await journal.export(did)}


# --- раскладка по карте ----------------------------------------------------------------

def kick(did: int):
    t = _tasks.get(did)
    if facil.enabled() and (t is None or t.done()):
        _tasks[did] = asyncio.create_task(_work(did))


async def _work(did: int):
    fails = 0
    while True:
        await asyncio.sleep(config.CHAT_DEBOUNCE)      # собрать соседние сообщения в один вызов
        try:
            more = await map_pass(did)
            fails = 0
            if did in _stuck:
                _stuck.discard(did)
                bump(did)
            if not more:
                return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            fails += 1
            log.warning("раскладка чата %s не удалась (%s)", did, fails, exc_info=True)
            if did not in _stuck:
                _stuck.add(did)
                bump(did)
            # ИИ недоступен — стучимся, пока не ответит. Отвечает негодным — каждая попытка стоит денег, поэтому редко.
            await asyncio.sleep(min(10 * 2 ** min(fails - 1, 5), RETRY_MAX) if alarm.kind(e) or fails < 4 else 3600)


async def resume():
    """Разобрать то, что осталось: после перезапуска или когда ИИ снова заработал."""
    for r in await ddb._all("SELECT DISTINCT m.dialog_id AS id FROM d_chat m JOIN d_dialogs d ON d.id=m.dialog_id "
                            "WHERE m.state='pending' AND d.status<>'closed'", ()):
        t = _tasks.get(r["id"])
        if t and t is not asyncio.current_task() and r["id"] in _stuck:
            t.cancel()          # спит до следующей попытки
            _tasks.pop(r["id"])
        kick(r["id"])


async def map_pass(did: int) -> bool:
    """Разложить очередную порцию. False — раскладывать нечего."""
    async with _locks.setdefault(did, asyncio.Lock()):
        new = await ddb._all("SELECT * FROM d_chat WHERE dialog_id=? AND state='pending' ORDER BY id LIMIT ?", (did, BATCH))
        if not new:
            return False
        await _place(did, new)
        return True


async def _orphans(did: int, mids: list[int]) -> set[int]:
    """Что опустеет, если убрать с карты эти сообщения. Позиции людей, подписи и ответы других держат мысль на месте."""
    q = ",".join("?" * len(mids))
    keep = {r["id"] for r in await ddb._all(
        f"SELECT l.el_id AS id FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id WHERE m.dialog_id=? AND m.id NOT IN ({q}) "
        "UNION SELECT el_id FROM d_chat_agree WHERE dialog_id=? UNION SELECT el_id FROM d_chat_stance WHERE dialog_id=? "
        "UNION SELECT first_el FROM d_chat_stance WHERE dialog_id=? UNION SELECT from_el FROM d_chat_shift WHERE dialog_id=? "
        "UNION SELECT to_el FROM d_chat_shift WHERE dialog_id=? UNION SELECT convinced FROM d_chat_shift WHERE dialog_id=? "
        "UNION SELECT el_id FROM d_chat_drop WHERE dialog_id=? UNION SELECT by_el FROM d_chat_drop WHERE dialog_id=? "
        "UNION SELECT old_el FROM d_chat_swap WHERE dialog_id=? UNION SELECT new_el FROM d_chat_swap WHERE dialog_id=? "
        "UNION SELECT el_id FROM d_chat_guess WHERE dialog_id=? AND status='ask' AND el_id IS NOT NULL "
        "UNION SELECT o.el_id FROM d_chat_off o JOIN d_chat m ON m.id=o.msg_id WHERE m.dialog_id=?", (did, *mids) + (did,) * 12)}
    up = {e["id"]: e["parent_id"] for e in await ddb._all("SELECT id, parent_id FROM d_chat_els WHERE dialog_id=? AND active=1", (did,))}
    for i in list(keep):
        while up.get(i) and up[i] not in keep:
            i = up[i]
            keep.add(i)
    return set(up) - keep


async def resort(did: int, mid: int | None = None) -> int:
    """Разложить уже разобранные сообщения заново, по нынешним правилам. Тексты, позиции людей, их подписи
    и снятое автором не меняются, лишних вопросов и карточек никто не получает. ИИ не ответил — карта прежняя."""
    async with _locks.setdefault(did, asyncio.Lock()):
        rows = await ddb._all("SELECT * FROM d_chat WHERE dialog_id=? AND state IN ('linked','ignored') ORDER BY id", (did,))
        said = {x for s in await change.rows(did) for x in (s["msg_id"], s["new_msg"])}      # здесь автор уже сказал сам
        rows = [m for m in rows if (mid is None or m["id"] == mid) and m["id"] not in said]
        for i in range(0, len(rows), BATCH):
            await _place(did, rows[i:i + BATCH], again=True)
        return len(rows)


async def compare(did: int, efforts=("medium", "low"), last: int = 8) -> list[dict]:
    """Те же сообщения при разной глубине размышления. Карту не меняет: показывает время, цену и куда легли мысли."""
    rows = await ddb._all("SELECT * FROM (SELECT * FROM d_chat WHERE dialog_id=? AND state='linked' ORDER BY id DESC LIMIT ?) ORDER BY id", (did, last))
    out = []
    for e in efforts if rows else ():
        async with _locks.setdefault(did, asyncio.Lock()):
            t0 = time.monotonic()
            data, els = await _place(did, rows, again=True, dry=e)
        r = await ddb._one("SELECT * FROM d_ai WHERE dialog_id=? AND what='place' ORDER BY id DESC LIMIT 1", (did,))
        got = {x["id"]: [(p.get("side") or p.get("new") or (els.get(p.get("element")) or {}).get("side") or (els.get(p.get("element")) or {}).get("type") or "?",
                          p.get("text") or (els.get(p.get("element")) or {}).get("text") or "") for p in x.get("places") or [] if isinstance(p, dict)]
               for x in data.get("messages") or [] if isinstance(x, dict) and "id" in x}
        out.append({"effort": e, "sec": time.monotonic() - t0, "usd": (journal.cost(r) or 0) if r else 0, "got": got})
    return out


BIG_MAP, NEAR = 60, 30


_vec: dict[str, object] = {}        # текст мысли -> вектор: считать заново для каждого сообщения дорого
MAX_VEC = 200_000


async def _near(els: dict, new: list[dict], must: set[int]) -> set[int]:
    """Какие мысли показать ИИ, когда карта разрослась. Позиции видны все, из доводов, вопросов и предложений — близкие
    по смыслу к новым сообщениям: иначе цена сообщения росла бы вместе с картой. Модели смысла нет — показываем всё:
    лучше дороже, чем плодить дубли."""
    rest = [e for e in els.values() if e["type"] != "position"]
    if len(rest) <= BIG_MAP:
        return set(els)
    if embed.status() != "ready":
        embed.warm()
        return set(els)
    pieces = [x.strip() for m in new for x in re.split(r"(?<=[.!?…])\s+|\n+", m["text"]) if x.strip()][:60]
    if not pieces:
        pieces = [m["text"] for m in new]
    fresh = list(dict.fromkeys(e["text"] for e in rest if e["text"] not in _vec))
    vs = await embed.embed_texts(pieces + fresh)
    if not vs:
        return set(els)
    qs = vs[:len(pieces)]
    if len(_vec) + len(fresh) > MAX_VEC:
        _vec.clear()
        fresh = list(dict.fromkeys(e["text"] for e in rest))
        vs = qs + (await embed.embed_texts(fresh) or [])
    _vec.update(zip(fresh, vs[len(qs):]))
    if any(e["text"] not in _vec for e in rest):
        return set(els)
    score = (np.stack([_vec[e["text"]] for e in rest]) @ np.stack(qs).T).max(axis=1)
    keep = {e["id"] for e in els.values() if e["type"] == "position"} | (must & set(els))
    order = [rest[i] for i in np.argsort(-score, kind="stable")]
    for kinds, n in ((("argument",), NEAR), (("question", "proposal"), NEAR // 2)):
        keep |= {e["id"] for e in [e for e in order if e["type"] in kinds][:n + 5 * len(new)]}
    for i in list(keep):
        while els[i]["parent_id"] in els and els[i]["parent_id"] not in keep:
            i = els[i]["parent_id"]
            keep.add(i)
    return keep


async def _place(did: int, new: list[dict], again: bool = False, dry: str = ""):
    mids = [m["id"] for m in new]
    empty = await _orphans(did, mids) if again else set()
    journal.FOR.set((did, tuple(m["pid"] for m in new)))
    journal.MIDS.set(tuple(mids))
    d = await ddb.get_dialog(did)
    els = {e["id"]: e for e in await ddb._all("SELECT * FROM d_chat_els WHERE dialog_id=? AND active=1 ORDER BY id", (did,)) if e["id"] not in empty}
    alias: dict[str, str] = {}

    def who(pid):
        return alias.setdefault(pid, f"У{len(alias) + 1}")

    before = await ddb._all("SELECT id, pid, text FROM d_chat WHERE dialog_id=? AND id<? AND state<>'hidden' "
                            "ORDER BY id DESC LIMIT 10", (did, new[0]["id"]))
    items = []
    for m in new:
        reply = None
        if m["parent_id"]:
            r = await ddb._one("SELECT id, pid, text FROM d_chat WHERE id=?", (m["parent_id"],))
            on = await ddb._all("SELECT el_id FROM d_chat_links WHERE msg_id=?", (m["parent_id"],))
            reply = {"id": r["id"], "who": who(r["pid"]), "text": r["text"][:400], "elements": [x["el_id"] for x in on if x["el_id"] in els],
                     **({"quote": m["quote"]} if m["quote"] else {}),
                     **({"about": m["about_el"]} if m["about_el"] in els else {})}
        st = await stance.of(did, m["pid"])
        prev = None if reply else await ddb._one("SELECT id, pid, text, state FROM d_chat WHERE dialog_id=? AND id<? ORDER BY id DESC LIMIT 1", (did, m["id"]))
        if prev and prev["pid"] != m["pid"] and prev["state"] != "hidden":      # «согласен с вами» без «ответить»: с кем — видно только по соседству
            on = await ddb._all("SELECT el_id FROM d_chat_links WHERE msg_id=?", (prev["id"],))
            after = {"after": {"id": prev["id"], "who": who(prev["pid"]), "text": prev["text"][:300], "elements": [x["el_id"] for x in on if x["el_id"] in els]}}
        else:
            after = {}
        own = [r["id"] for r in await ddb._all("SELECT DISTINCT e.id FROM d_chat_links l JOIN d_chat c ON c.id=l.msg_id JOIN d_chat_els e ON e.id=l.el_id WHERE c.dialog_id=? "
                                               "AND c.pid=? AND c.id<? AND e.type<>'position' AND e.active=1 ORDER BY e.id", (did, m["pid"], m["id"])) if r["id"] in els]
        items.append({"id": m["id"], "who": who(m["pid"]), "reply_to": reply, **after, "text": m["text"], **({"tone": react.TONES[m["mood"]]} if m["mood"] in react.TONES else {}),
                      "position_now": st["el_id"] if st else None, "mine": own, "brought": await cards.seen(did, m["pid"]), **({"position_unchanged": True} if m["keep"] else {})})
    must = {i for m in items for i in (m["reply_to"] or {}).get("elements", []) + m.get("after", {}).get("elements", []) + [(m["reply_to"] or {}).get("about")] if i}
    must |= {r["el_id"] for m in new for r in await ddb._all("SELECT DISTINCT l.el_id FROM d_chat_links l JOIN d_chat c ON c.id=l.msg_id "
                                                             "WHERE c.dialog_id=? AND c.pid=?", (did, m["pid"]))}
    redir = {} if again else await change.redirect(did)
    show = await _near(els, new, must) - set(redir)       # прежние слова, за которыми никого: новое к ним не приписываем
    data = await facil.place_messages({
        "question": d["question"],
        "map": [{"id": e["id"], "type": e["type"], "text": e["text"], **({"undecided": True} if e["side"] == "none" else {}), **({"hidden": True} if e["text"] == MASK else {}),
                 **({"to": e["parent_id"]} if e["type"] == "question" and e["parent_id"] in els else {} if e["type"] != "argument" else {"question": e["parent_id"]} if e["side"] == "about" else
                    {} if e["parent_id"] not in els else
                    {els[e["parent_id"]]["type"]: e["parent_id"], "side": e["side"]})}
                for e in els.values() if e["id"] in show],
        "context": [{"who": who(m["pid"]), "text": m["text"][:300]} for m in reversed(before)],
        "new": items}, **({"effort": dry} if dry else {}))
    if dry:
        return data, els
    if again:
        q = ",".join("?" * len(mids))
        if not isinstance(data.get("messages"), list) or not data["messages"]:
            raise ValueError("ИИ вернул пустой ответ")
        await ddb._run(f"DELETE FROM d_chat_links WHERE msg_id IN (SELECT id FROM d_chat WHERE id IN ({q}) AND state IN ('linked','ignored'))", mids)
        await ddb._run(f"UPDATE d_chat SET state='pending' WHERE id IN ({q}) AND state IN ('linked','ignored')", mids)
        for i in empty & await _orphans(did, mids):
            await ddb._run("UPDATE d_chat_els SET active=0 WHERE id=?", (i,))
    await _apply(did, els, new, data, again)
    bump(did)


async def _apply(did: int, els: dict, new: list[dict], data: dict, again: bool = False):
    refs: dict[str, int] = {}
    redir = await change.redirect(did)

    def above(x, i):
        """Стоит ли мысль x где-то над мыслью i. Слить их нельзя: ветка замкнулась бы сама на себя."""
        i = els[i]["parent_id"]
        while i in els and i != x:
            i = els[i]["parent_id"]
        return i == x

    def el(x, type_=None):
        x = refs.get(x) if isinstance(x, str) else x if isinstance(x, int) else None
        e = els.get(redir.get(x, x))
        return e if e and (type_ is None or e["type"] == type_) else None

    async def add(type_, text, parent=None, side=None):
        text = guard.clean(" ".join(str(text or "").split()), saying)[:160]
        if not text:
            return None
        same = next((e for e in els.values() if e["type"] == type_ and e["parent_id"] == parent and
                     e["side"] == side and e["text"].lower() == text.lower()), None)
        if same:
            return same["id"]
        eid = await ddb._run("INSERT INTO d_chat_els (dialog_id, type, parent_id, side, text) VALUES (?,?,?,?,?)",
                             (did, type_, parent, side, text))
        els[eid] = {"id": eid, "type": type_, "parent_id": parent, "side": side, "text": text}
        return eid

    saying = ""                          # сообщение, которое сейчас раскладываем
    places: dict[int, list] = {}
    picks: dict[int, list] = {}         # сообщение -> чужие доводы, которые спорят с доводом автора
    asks: dict[int, object] = {}        # сообщение -> открытый вопрос, на который автор может ответить
    done = []
    for it in data.get("messages") if isinstance(data.get("messages"), list) else []:
        if isinstance(it, dict) and isinstance(it.get("id"), int) and isinstance(it.get("places"), list):
            places[it["id"]] = [x for x in it["places"] if isinstance(x, dict)][:MAX_PLACES]
            picks[it["id"]] = [x for x in it["clashes"] if isinstance(x, dict)][:3] if isinstance(it.get("clashes"), list) else []
            asks[it["id"]] = it.get("question")
    for m in new:
        got, saying, better, near, doubt = [], m["text"], [], None, None
        st = await stance.of(did, m["pid"])
        free = not again and not m["keep"] and (not st or await stance.undecided(st["el_id"]))        # позиции ещё нет: сомнение разрешит сам человек
        for x in places.get(m["id"], []):
            eid, kind = None, x.get("new")
            if kind is None:
                e = el(x.get("element"))
                eid = e["id"] if e and e["text"] != MASK else None       # чужое скрытое никому не приписываем
            elif kind == "fix":
                e, words = el(x.get("element")), guard.clean(" ".join(str(x.get("text") or "").split()), saying)[:160]
                if e and e["type"] != "position" and e["text"] != MASK and len(words) > 2 and words.lower() != e["text"].lower():
                    better.append((e["id"], words))
                continue
            elif kind == "undecided":
                eid = next((e["id"] for e in els.values() if e["type"] == "position" and e["side"] == "none"), None) or \
                    await add("position", UNDECIDED, side="none")
            elif kind == "position":
                if sum(e["type"] == "position" for e in els.values()) < MAX_POSITIONS:
                    eid = await add("position", x.get("text"))
            elif kind == "argument":
                p, q = el(x.get("position"), "position"), el(x.get("question"), "question")
                a, pr = el(x.get("argument"), "argument"), el(x.get("proposal"), "proposal")
                if pr and x.get("side") in ON_PROPOSAL:
                    eid = await add("argument", x.get("text"), pr["id"], x["side"])
                elif a and not p and not q:
                    eid = await add("argument", x.get("text"), a["id"],
                                    x["side"] if x.get("side") in TO_ARGUMENT + ("example",) else "doubt")
                elif q and not p:
                    eid = await add("argument", x.get("text"), q["id"], "about")
                elif p and x.get("side") in ON_POSITION:
                    eid = await add("argument", x.get("text"), p["id"], x["side"])
            elif kind == "question":
                to = el(x.get("to"))        # вопрос к чьей-то мысли стоит под ней, но виден и среди всех вопросов
                eid = await add("question", x.get("text"), to["id"] if to else None)
            elif kind == "proposal":
                eid = await add("proposal", x.get("text"))
            if eid:
                if isinstance(x.get("ref"), str):
                    refs[x["ref"]] = eid
                if m["keep"] and els[eid]["type"] == "position":
                    continue        # автор сказал, что позицию не менял
                if x.get("sure") is False and els[eid]["type"] == "position" and els[eid]["side"] != "none" and free:
                    own = guard.clean(" ".join(str(x.get("text") or "").split()), saying)[:160] if kind is None else ""
                    near = near or (eid, "" if own.lower() == els[eid]["text"].lower() else own)
                    continue
                if x.get("sure") is False and els[eid]["type"] != "position" and not again and doubt is None and eid not in got:
                    doubt = eid
                    continue
                if eid not in got:
                    got.append(eid)
        # пока модель думала, сообщение могли скрыть или снять с карты
        cur = await ddb._one("SELECT state FROM d_chat WHERE id=?", (m["id"],))
        if cur["state"] != "pending":
            continue
        off = {r["el_id"] for r in await ddb._all("SELECT el_id FROM d_chat_off WHERE msg_id=?", (m["id"],))}
        got = [i for i in got if i not in off]      # автор уже сказал, что это не его мысль
        for eid in got:
            await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) VALUES (?,?)", (m["id"], eid))
            if not again:
                await cards.keep(did, m["pid"], eid)       # отказывался, а теперь сам говорит это снова
        await ddb._run("UPDATE d_chat SET state=? WHERE id=?", ("linked" if got else "ignored", m["id"]))
        if doubt and doubt not in got and doubt not in off:
            await stance.unsure_read(did, m["pid"], m["id"], doubt)
        if (got or near) and not m["keep"] and not (again and st):
            await stance.take(did, m["pid"], m["id"], near)
        if got and not again:
            done.append(m)
        for eid, words in [] if again else better[:1]:
            if await ddb._one("SELECT 1 FROM d_chat_links l JOIN d_chat c ON c.id=l.msg_id WHERE l.el_id=? AND c.dialog_id=? AND c.pid=? AND c.id<?", (eid, did, m["pid"], m["id"])):
                await cards.offer_fix(did, m["pid"], m["id"], eid, words)       # поправить можно только свои слова
    for mid, xs in picks.items():
        found = []
        for x in xs:
            a, b = el(x.get("mine"), "argument"), el(x.get("other"), "argument")
            if a and b and a["id"] != b["id"]:
                await cards.clash(did, a["id"], b["id"])
                found.append(b["id"])
        picks[mid] = found
    for x in data.get("merge") if isinstance(data.get("merge"), list) else []:
        a, b = (el(x.get("from")), el(x.get("into"))) if isinstance(x, dict) else (None, None)
        if not a or not b or a["id"] == b["id"] or a["type"] != b["type"] or above(a["id"], b["id"]) or \
                "none" in (a["side"], b["side"]) or MASK in (a["text"], b["text"]) or \
                (a["type"] == "argument" and (a["parent_id"], a["side"]) != (b["parent_id"], b["side"])):
            continue
        await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) SELECT msg_id, ? FROM d_chat_links WHERE el_id=?",
                       (b["id"], a["id"]))
        await ddb._run("DELETE FROM d_chat_links WHERE el_id=?", (a["id"],))
        await ddb._run("UPDATE OR IGNORE d_chat_off SET el_id=? WHERE el_id=?", (b["id"], a["id"]))
        await ddb._run("DELETE FROM d_chat_off WHERE el_id=?", (a["id"],))
        await ddb._run("UPDATE d_chat_els SET parent_id=? WHERE parent_id=?", (b["id"], a["id"]))
        await ddb._run("UPDATE d_chat_els SET active=0 WHERE id=?", (a["id"],))
        await change.merged(did, a["id"], b["id"])
        await stance.merged(did, a["id"], b["id"])
        await cards.merged(did, a["id"], b["id"])
        await react.merged(did, a["id"], b["id"])
        picks = {k: [b["id"] if x == a["id"] else x for x in xs] for k, xs in picks.items()}
        asks = {k: b["id"] if x == a["id"] else x for k, x in asks.items()}
        for e in els.values():
            if e["parent_id"] == a["id"]:
                e["parent_id"] = b["id"]
        els.pop(a["id"])
    for m in [] if again else new:
        await react.placed(did, m["id"])
    for m in done:
        await cards.replied(did, m)
        if m["id"] not in await stance.asks(did, m["pid"]):      # сначала пусть ответит, не передумал ли
            await cards.bring(did, m["pid"], m["id"], picks.get(m["id"], []), asks.get(m["id"]))


async def stop():
    for t in _tasks.values():
        t.cancel()
    await react.stop()
    feed.reset(); _inside.clear(); _locks.clear(); _stuck.clear(); _sending.clear(); _tasks.clear(); _wake.clear(); _ver.clear(); _recent.clear()
