"""Смайлики Ноосферы в чате: интонация к своей мысли и ответ на чужую.

- Интонацию выбирает сам автор, её видят все сразу. ИИ её тоже видит: «шучу» не становится доводом.
- На чужое сообщение у человека один смайлик, поменять или убрать можно всегда. Не писал — не видит, сколько чужих:
  число открывается тому, кто сам отметил это сообщение, ответил на него или написал его. Кто именно, не видит никто.
- «Согласен» ставит подпись под мыслью на карте, как «Согласен» на карточке. Мыслей в сообщении несколько — человек
  сам говорит, с какой. Согласие спорит с его позицией — спрашиваем, что это меняет: молча никого не переносим.
- «Не согласен» доводом не становится: бот лично спрашивает почему (карточка whynot).
- Убрал смайлик — вернулось всё, что он поменял: подпись, позиция, снятый довод.
"""

import asyncio
import logging
import time

from . import cards, dialog_db as ddb, facil, journal, stance

log = logging.getLogger("noo.react")

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat_react (
    dialog_id  INTEGER NOT NULL,
    msg_id     INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    kind       TEXT NOT NULL,
    wait       INTEGER NOT NULL DEFAULT 0,     -- согласился раньше, чем ИИ разложил сообщение
    shift_id   INTEGER,                        -- из-за этого сменил позицию
    first      INTEGER NOT NULL DEFAULT 0,     -- из-за этого позиция появилась
    drop_el    INTEGER,                        -- из-за этого снял свой довод
    hour       INTEGER NOT NULL,
    PRIMARY KEY (msg_id, pid)
);
CREATE INDEX IF NOT EXISTS d_chat_react_d ON d_chat_react (dialog_id);
CREATE TABLE IF NOT EXISTS d_chat_react_els (  -- под какими мыслями он подписался этим смайликом
    dialog_id  INTEGER NOT NULL,
    msg_id     INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    el_id      INTEGER NOT NULL,
    PRIMARY KEY (msg_id, pid, el_id)
);
"""
# вид -> что он значит. Те же слова стоят в static/chat.js
KINDS = {"yes": "согласен", "no": "не согласен", "got": "понял вас", "half": "отчасти согласен", "star": "сильный довод", "target": "в точку",
         "bulb": "дошло", "think": "надо подумать", "doubt": "сомневаюсь", "search": "чем докажете", "puzzled": "не понял", "heart": "от души",
         "laugh": "смешно", "wow": "удивлён", "sad": "грустно"}
TONES = {"joke": "шучу", "irony": "с иронией", "wink": "с намёком", "smile": "по-доброму", "calm": "спокойно", "cool": "уверен", "doubt": "сомневаюсь",
         "think": "думаю вслух", "bang": "это важно", "bolt": "резко", "angry": "злюсь", "sad": "грустно", "cry": "больно", "oops": "неловко",
         "delight": "в восторге", "wow": "удивлён", "heart": "от души", "meh": "всё равно"}
NOT_LITERAL = ("joke", "irony")                # от этого зависит, что встанет на карту
PER_MINUTE, RETONE_PER_HOUR = 30, 6
_recent: dict[str, list[float]] = {}
_bg: set = set()


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb.add_column("d_chat", "mood", "TEXT NOT NULL DEFAULT ''")
    await ddb._c().commit()


def often(key: str, n: int, seconds: int) -> bool:
    now = time.time()
    xs = [t for t in _recent.get(key, []) if now - t < seconds]
    _recent[key] = xs + ([now] if len(xs) < n else [])
    return len(xs) >= n


async def _row(mid: int, pid: str) -> dict | None:
    return await ddb._one("SELECT * FROM d_chat_react WHERE msg_id=? AND pid=?", (mid, pid))


async def _set(did: int, mid: int, pid: str, kind: str, **more) -> None:
    await ddb._run("INSERT OR IGNORE INTO d_chat_react (dialog_id, msg_id, pid, kind, hour) VALUES (?,?,?,?,?)", (did, mid, pid, kind, stance._hour()))
    for k, v in {"kind": kind, "wait": 0, **more}.items():
        await ddb._run(f"UPDATE d_chat_react SET {k}=? WHERE msg_id=? AND pid=?", (v, mid, pid))


async def _close_cards(did: int, mid: int, pid: str) -> None:
    await ddb._run("UPDATE d_chat_cards SET status='skipped' WHERE dialog_id=? AND pid=? AND msg_id=? AND kind IN ('whynot','which') AND status IN ('new','later')", (did, pid, mid))


async def options(b: "cards.Board", mid: int) -> list[dict]:
    """Под чем в этом сообщении человек может подписаться. sure — ничего у него самого не меняет, можно не переспрашивать."""
    from . import chat
    out = []
    for r in await ddb._all("SELECT el_id FROM d_chat_links WHERE msg_id=? ORDER BY rowid", (mid,)):
        e = b.els.get(r["el_id"])
        if not e or e["text"] == chat.MASK:
            continue
        x = {"el": e["id"], "text": e["text"], "type": e["type"], "side": e["side"], "moves": [], "mine": None, "sure": True}
        if e["type"] == "position":
            if e["id"] != b.mine:
                out.append(dict(x, sure=False, lost=b.lost, now=b.els[b.mine]["text"] if b.mine in b.els and not b.lost else "", now_id=b.mine))
            continue
        if b.pid in b.people(e["id"]):
            continue
        moves = b.moves(e) if e["type"] == "argument" else []
        hit = b.struck(e["id"]) if moves else None
        out.append(dict(x, moves=[{"id": i, "text": b.els[i]["text"]} for i in moves], mine={"id": hit, "text": b.els[hit]["text"]} if hit else None, lost=b.lost, sure=not moves and not hit))
    return out


async def _sign(did: int, mid: int, pid: str, el: int) -> None:
    await cards.sign(did, pid, el)
    await ddb._run("INSERT OR IGNORE INTO d_chat_react_els (dialog_id, msg_id, pid, el_id) VALUES (?,?,?,?)", (did, mid, pid, el))


async def _again(did: int, mid: int, pid: str) -> None:
    """Под этой мыслью он уже подписался в другом сообщении: подпись держится на обоих."""
    await ddb._run("INSERT OR IGNORE INTO d_chat_react_els (dialog_id, msg_id, pid, el_id) SELECT DISTINCT ?, ?, x.pid, x.el_id FROM d_chat_react_els x "
                   "JOIN d_chat_links l ON l.el_id=x.el_id AND l.msg_id=? WHERE x.dialog_id=? AND x.pid=?", (did, mid, mid, did, pid))


async def undo(did: int, mid: int, pid: str) -> None:
    r = await _row(mid, pid)
    if not r:
        return
    els = [x["el_id"] for x in await ddb._all("SELECT el_id FROM d_chat_react_els WHERE msg_id=? AND pid=?", (mid, pid))]
    await ddb._run("DELETE FROM d_chat_react_els WHERE msg_id=? AND pid=?", (mid, pid))
    for i in els:
        if not await ddb._one("SELECT 1 FROM d_chat_react_els WHERE dialog_id=? AND pid=? AND el_id=? LIMIT 1", (did, pid, i)):
            await ddb._run("DELETE FROM d_chat_agree WHERE dialog_id=? AND pid=? AND el_id=?", (did, pid, i))
    if r["drop_el"]:
        await cards.keep(did, pid, r["drop_el"])
    if r["shift_id"]:
        s = await ddb._one("SELECT * FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='yes' ORDER BY id DESC LIMIT 1", (did, pid))
        st = await stance.of(did, pid)
        if s and st and s["id"] == r["shift_id"] and st["el_id"] == s["to_el"]:      # потом передумал ещё раз — назад не тащим
            await ddb._run("DELETE FROM d_chat_shift WHERE id=?", (s["id"],))
            await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (s["from_el"], did, pid))
    await ddb._run("DELETE FROM d_chat_react WHERE msg_id=? AND pid=?", (mid, pid))
    if r["first"]:
        await stance.recheck(did, pid, 0)
    await _close_cards(did, mid, pid)


async def _ask(did: int, mid: int, pid: str, kind: str, el: int | None = None) -> None:
    """Личная карточка под этим сообщением: whynot — почему не согласны, which — с чем именно согласны."""
    await ddb._run("DELETE FROM d_chat_cards WHERE dialog_id=? AND pid=? AND msg_id=? AND kind IN ('whynot','which')", (did, pid, mid))
    if el:      # тот же довод уже приносили карточкой: спрашивать дважды незачем
        await ddb._run("UPDATE d_chat_cards SET status='skipped' WHERE dialog_id=? AND pid=? AND el_id=? AND kind='against' AND status IN ('new','later')", (did, pid, el))
    await ddb._run("INSERT INTO d_chat_cards (dialog_id, pid, kind, el_id, msg_id, at_msg) VALUES (?,?,?,?,?,?)", (did, pid, kind, el, mid, mid))


async def _position(did: int, mid: int, pid: str, o: dict) -> None:
    st = await stance.of(did, pid)
    if not st:
        await ddb._run("INSERT INTO d_chat_stance (dialog_id, pid, first_el, el_id) VALUES (?,?,?,?)", (did, pid, o["el"], o["el"]))
        await _set(did, mid, pid, "yes", first=1)
        return
    await stance.move(did, pid, o["el"], None)
    s = await ddb._one("SELECT MAX(id) AS id FROM d_chat_shift WHERE dialog_id=? AND pid=?", (did, pid))
    if o["lost"]:           # определился, а не передумал: «что изменило мнение» не спрашиваем
        await ddb._run("UPDATE d_chat_shift SET done=2 WHERE id=?", (s["id"],))
    await _set(did, mid, pid, "yes", shift_id=s["id"])


async def put(did: int, pid: str, m: dict, kind: str, el=None, to=None, drop: bool = False, sure: bool = False) -> dict:
    """Поставить смайлик. {"pick": [...]} — сначала человек должен сказать, с чем согласен. el: id | "all" | 0 — просто отметить.
    ValueError — выбранного уже нет."""
    mid, had = m["id"], await _row(m["id"], pid)
    if kind != "yes":
        if had and had["kind"] == kind:
            return {}
        await undo(did, mid, pid)
        await _set(did, mid, pid, kind)
        if kind in ("no", "half"):
            b = await cards.Board.load(did, pid)
            els = [x["el_id"] for x in await ddb._all("SELECT el_id FROM d_chat_links WHERE msg_id=?", (mid,)) if x["el_id"] in b.els and b.els[x["el_id"]]["type"] != "position"]
            await _ask(did, mid, pid, "whynot", els[0] if len(els) == 1 else None)
        return {}
    b = await cards.Board.load(did, pid)
    xs = await options(b, mid)
    easy = [x for x in xs if x["sure"]]
    chosen = []
    if el == "all":
        chosen = easy
    elif el:
        one = next((x for x in xs if x["el"] == el), None)
        if not one or not one["sure"] and not sure:
            raise ValueError
        chosen = [one]
    elif el is None and xs and m["state"] == "linked":
        if len(xs) > 1 or not easy:
            return {"pick": xs}
        chosen = easy
    if to is not None and to not in [p["id"] for x in chosen for p in x["moves"]] or drop and (to is not None or not any(x["mine"] for x in chosen)):
        raise ValueError
    await undo(did, mid, pid)
    await _set(did, mid, pid, "yes", wait=int(m["state"] == "pending"))
    for x in chosen:
        if x["type"] == "position":
            await _position(did, mid, pid, x)
            continue
        await _sign(did, mid, pid, x["el"])
        await ddb._run("UPDATE d_chat_cards SET status='agreed' WHERE dialog_id=? AND pid=? AND el_id=? AND kind IN ('against','question') AND status IN ('new','later')", (did, pid, x["el"]))
        if drop:
            await ddb._run("INSERT OR IGNORE INTO d_chat_drop (dialog_id, pid, el_id, by_el, hour) VALUES (?,?,?,?,?)", (did, pid, x["mine"]["id"], x["el"], stance._hour()))
            await _set(did, mid, pid, "yes", drop_el=x["mine"]["id"])
        if to is not None:
            await stance.move(did, pid, to, x["el"])
            s = await ddb._one("SELECT MAX(id) AS id FROM d_chat_shift WHERE dialog_id=? AND pid=?", (did, pid))
            await _set(did, mid, pid, "yes", shift_id=s["id"])
    await _again(did, mid, pid)
    return {}


async def placed(did: int, mid: int) -> None:
    """ИИ разложил сообщение, с которым уже успели согласиться."""
    for r in await ddb._all("SELECT pid FROM d_chat_react WHERE msg_id=? AND kind='yes' AND wait=1", (mid,)):
        await _set(did, mid, r["pid"], "yes")
        xs = await options(await cards.Board.load(did, r["pid"]), mid)
        if len(xs) == 1 and xs[0]["sure"]:
            await _sign(did, mid, r["pid"], xs[0]["el"])
        elif xs:
            await _ask(did, mid, r["pid"], "which")
        await _again(did, mid, r["pid"])


async def merged(did: int, a: int, b: int) -> None:
    await ddb._run("UPDATE OR IGNORE d_chat_react_els SET el_id=? WHERE dialog_id=? AND el_id=?", (b, did, a))
    await ddb._run("DELETE FROM d_chat_react_els WHERE dialog_id=? AND el_id=?", (did, a))
    await ddb._run("UPDATE d_chat_react SET drop_el=? WHERE dialog_id=? AND drop_el=?", (b, did, a))


async def seen(did: int, rows: list[dict], closed: bool) -> tuple[dict, dict]:
    """({pid: {сообщение: {re: {вид: сколько}, my: вид}}}, общее для всех — только когда обсуждение завершено)."""
    n: dict[int, dict] = {}
    my: dict[str, dict] = {}
    for r in await ddb._all("SELECT msg_id, pid, kind FROM d_chat_react WHERE dialog_id=? ORDER BY hour, rowid", (did,)):
        n.setdefault(r["msg_id"], {})
        n[r["msg_id"]][r["kind"]] = n[r["msg_id"]].get(r["kind"], 0) + 1
        my.setdefault(r["pid"], {})[r["msg_id"]] = r["kind"]
    out: dict[str, dict] = {}
    for pid, xs in my.items():
        for mid, k in xs.items():
            out.setdefault(pid, {})[mid] = {"re": n[mid], "my": k}
    for m in rows if n else ():
        for mid in (m["id"], m["rid"]):             # своё сообщение и то, на которое ответил
            if mid in n:
                out.setdefault(m["pid"], {}).setdefault(mid, {"re": n[mid]})
    return out, {i: {"re": x} for i, x in n.items()} if closed else {}


async def total(did: int) -> dict:
    """Для отчёта и выгрузки: только числа, без людей."""
    out: dict[int, dict] = {}
    for r in await ddb._all("SELECT msg_id, kind, COUNT(*) AS n FROM d_chat_react WHERE dialog_id=? GROUP BY msg_id, kind", (did,)):
        out.setdefault(r["msg_id"], {})[r["kind"]] = r["n"]
    return out


async def tone(did: int, pid: str, m: dict, mood: str) -> None:
    """Автор поставил, поменял или убрал интонацию. «Шучу» и «с иронией» меняют смысл сказанного: раскладываем заново."""
    await ddb._run("UPDATE d_chat SET mood=? WHERE id=?", (mood, m["id"]))
    if mood == m["mood"] or not {mood, m["mood"]} & set(NOT_LITERAL) or not facil.enabled():
        return

    async def go():
        from . import chat
        for wait in (0, 20, 120):
            await asyncio.sleep(wait)
            try:
                await chat.resort(did, m["id"])
                await stance.recheck(did, pid, m["id"])
                chat.bump(did)
                return
            except Exception as e:
                log.warning("сообщение %s не разложилось заново: %s", m["id"], type(e).__name__)
        await journal.event(did, pid, "error", what="tone", where=str(m["id"]))
    t = asyncio.create_task(go())
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def stop():
    for t in _bg:
        t.cancel()
    _recent.clear()
