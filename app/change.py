"""«Изменить»: человек сам говорит, почему довод больше не такой.

- wrong  — ИИ понял неправильно: на карте встают слова автора, туда, куда он сам скажет.
- drop   — больше так не считаю: довод остаётся с пометкой, позиция прежняя (cards.d_chat_drop).
- reword — скажу точнее: в чат уходит новое сообщение, на карте новая формулировка вместо старой.
- moved  — передумал: другая позиция целиком.

Чужие ответы при этом никто не убирает и не переносит молча. Если за старой формулировкой никого не осталось, её
ответы лежат под новой, в «Ответах на прежние слова», а каждого ответившего лично спрашивают, подходит ли его
ответ. Решает только он; промолчал — всё так и лежит. Любое изменение автор может вернуть.
"""

import time

from . import cards, dialog_db as ddb, journal, stance

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat_swap (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    how        TEXT NOT NULL,                   -- wrong | reword
    msg_id     INTEGER NOT NULL,                -- сообщение, из которого была старая мысль
    new_msg    INTEGER NOT NULL,                -- где новые слова: то же сообщение или новое
    old_el     INTEGER NOT NULL,
    new_el     INTEGER NOT NULL,
    hour       INTEGER NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1       -- 0 — вернул как было
);
CREATE INDEX IF NOT EXISTS d_chat_swap_d ON d_chat_swap (dialog_id, active);
CREATE TABLE IF NOT EXISTS d_chat_swap_msgs (   -- какие его сообщения стояли за старой мыслью
    swap_id    INTEGER NOT NULL,
    msg_id     INTEGER NOT NULL,
    PRIMARY KEY (swap_id, msg_id)
);
"""
MAX_WORDS = 160


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb._c().commit()


async def rows(did: int) -> list[dict]:
    return await ddb._all("SELECT * FROM d_chat_swap WHERE dialog_id=? AND active=1 ORDER BY id", (did,))


def follow(swaps: list[dict], held: set[int], alive: set[int]) -> dict[int, int]:
    """Старая формулировка, за которой никого не осталось -> нынешняя."""
    to = {s["old_el"]: s["new_el"] for s in swaps}
    out = {}
    for a in to:
        b, seen = to[a], {a}
        while b in to and b not in held and b not in seen:
            seen.add(b)
            b = to[b]
        if a not in held and b not in seen and b in alive:
            out[a] = b
    return out


async def redirect(did: int) -> dict[int, int]:
    b = await cards.Board.base(did)
    return b["redir"]


def fits(old: dict, new: dict) -> bool:
    return old["type"] == new["type"]


async def _kids(b: "cards.Board", el: int) -> list[int]:
    return [i for i, e in b.els.items() if e["parent_id"] == el]


async def replace(did: int, pid: str, m: dict, el: int, text: str, slot: tuple, how: str, new_msg: int) -> int | None:
    """Поставить слова автора вместо прежних. slot — (вид, к чему, сторона). None — ничего не изменилось."""
    kind, parent, side = slot
    same = next((e["id"] for e in await ddb._all("SELECT id, text FROM d_chat_els WHERE dialog_id=? AND active=1 AND type=? AND parent_id IS ? AND side IS ?",
                                                 (did, kind, parent, side)) if e["text"].lower() == text.lower()), None)
    if same == el:
        return None
    new = same or await ddb._run("INSERT INTO d_chat_els (dialog_id, type, parent_id, side, text) VALUES (?,?,?,?,?)", (did, kind, parent, side, text))
    # вернулся к словам, от которых ушёл раньше: прежняя замена отменяется, иначе получится круг
    await ddb._run("UPDATE d_chat_swap SET active=0 WHERE dialog_id=? AND pid=? AND old_el=? AND active=1", (did, pid, new))
    mids = [m["id"]] if how == "wrong" else [r["id"] for r in await ddb._all(
        "SELECT c.id FROM d_chat_links l JOIN d_chat c ON c.id=l.msg_id WHERE l.el_id=? AND c.dialog_id=? AND c.pid=?", (el, did, pid))]
    sid = await ddb._run("INSERT INTO d_chat_swap (dialog_id, pid, how, msg_id, new_msg, old_el, new_el, hour) VALUES (?,?,?,?,?,?,?,?)",
                         (did, pid, how, m["id"], new_msg, el, new, int(time.time()) // 3600))
    for i in mids:
        await ddb._run("INSERT OR IGNORE INTO d_chat_swap_msgs (swap_id, msg_id) VALUES (?,?)", (sid, i))
        await ddb._run("DELETE FROM d_chat_links WHERE msg_id=? AND el_id=?", (i, el))
    await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) VALUES (?,?)", (new_msg, new))
    if how == "reword":
        await ddb._run("DELETE FROM d_chat_agree WHERE dialog_id=? AND pid=? AND el_id=?", (did, pid, el))
    await cards.keep(did, pid, el)
    await cards.keep(did, pid, new)
    b = await cards.Board.load(did, pid)
    old_e, new_e = b.els.get(el), b.els.get(new)
    if old_e and new_e and fits(old_e, new_e):          # свои примеры и пояснения автор уносит с собой
        for k in await _kids(b, el):
            if b.people(k) == {pid}:
                await ddb._run("UPDATE d_chat_els SET parent_id=? WHERE id=?", (new, k))
    await _ask(did, pid, el, new_msg)
    for i in dict.fromkeys(mids + [new_msg]):
        await stance.recheck(did, pid, i)
    await stance.take(did, pid, new_msg)
    return new


async def _ask(did: int, pid: str, el: int, msg: int) -> None:
    """Спросить тех, кто ответил на прежние слова."""
    b = await cards.Board.load(did, pid)
    if el not in b.redir:
        return                                          # за прежними словами стоит кто-то ещё: спор с ним продолжается
    for old in [a for a, t in b.redir.items() if t == b.redir[el]]:
        for k in await _kids(b, old):
            if b.els[k]["type"] == "question" or b.els[k]["side"] in ("example", "problem"):
                continue
            for who in {l["pid"] for l in b.links.get(k, ()) if (l["pid"], k) not in b.dropped} - {pid}:
                at = next(l["id"] for l in reversed(b.links[k]) if l["pid"] == who)
                await ddb._run("DELETE FROM d_chat_cards WHERE dialog_id=? AND pid=? AND el_id=? AND kind='still'", (did, who, k))
                await ddb._run("INSERT INTO d_chat_cards (dialog_id, pid, kind, el_id, msg_id, at_msg) VALUES (?,?,'still',?,?,?)", (did, who, k, msg, at))


async def undo(did: int, pid: str, sid) -> bool:
    """Вернуть как было. Только последнюю замену в цепочке."""
    s = await ddb._one("SELECT * FROM d_chat_swap WHERE id=? AND dialog_id=? AND pid=? AND active=1", (sid, did, pid)) if type(sid) is int else None
    if not s or await ddb._one("SELECT 1 FROM d_chat_swap WHERE dialog_id=? AND pid=? AND old_el=? AND active=1", (did, pid, s["new_el"])):
        return False
    await ddb._run("UPDATE d_chat_swap SET active=0 WHERE id=?", (s["id"],))
    await ddb._run("DELETE FROM d_chat_links WHERE msg_id=? AND el_id=?", (s["new_msg"], s["new_el"]))
    back = [r["msg_id"] for r in await ddb._all("SELECT x.msg_id FROM d_chat_swap_msgs x JOIN d_chat m ON m.id=x.msg_id WHERE x.swap_id=? AND m.state<>'hidden'", (s["id"],))]
    if s["how"] == "reword" and await ddb._one("SELECT 1 FROM d_chat WHERE id=? AND state<>'hidden'", (s["new_msg"],)):
        back.append(s["new_msg"])                       # новое сообщение остаётся в чате и говорит о том же
    for i in back:
        await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) VALUES (?,?)", (i, s["old_el"]))
        await ddb._run("UPDATE d_chat SET state='linked' WHERE id=?", (i,))
    b = await cards.Board.load(did, pid)
    if s["new_el"] in b.els and not b.people(s["new_el"]) and s["old_el"] in b.els and fits(b.els[s["old_el"]], b.els[s["new_el"]]):
        await ddb._run("UPDATE d_chat_els SET parent_id=? WHERE dialog_id=? AND parent_id=?", (s["old_el"], did, s["new_el"]))
    for i in dict.fromkeys(back + [s["new_msg"]]):
        await stance.recheck(did, pid, i)
    for i in back:
        await stance.take(did, pid, i)
    await journal.event(did, pid, "change_undo", swap=s["id"])
    return True


async def still_fits(did: int, card: dict) -> bool:
    if not card["fits"]:
        return False
    await ddb._run("UPDATE d_chat_els SET parent_id=? WHERE id=? AND dialog_id=?", (card["target"], card["el"], did))
    await cards.close(card["id"], "answered")
    return True


async def no_longer_fits(did: int, pid: str, card: dict) -> None:
    """Ответивший сам снимает свой ответ с карты. Сообщение остаётся, вернуть можно под ним."""
    for r in await ddb._all("SELECT m.id FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id WHERE l.el_id=? AND m.dialog_id=? AND m.pid=?", (card["el"], did, pid)):
        await ddb._run("INSERT OR IGNORE INTO d_chat_off (msg_id, el_id) VALUES (?,?)", (r["id"], card["el"]))
        await ddb._run("DELETE FROM d_chat_links WHERE msg_id=? AND el_id=?", (r["id"], card["el"]))
        await stance.recheck(did, pid, r["id"])
    await cards.close(card["id"], "answered")


async def merged(did: int, a: int, b: int) -> None:
    for col in ("old_el", "new_el"):
        await ddb._run(f"UPDATE d_chat_swap SET {col}=? WHERE dialog_id=? AND {col}=?", (b, did, a))
    await ddb._run("UPDATE d_chat_swap SET active=0 WHERE dialog_id=? AND old_el=new_el", (did,))


async def marks(did: int) -> dict[str, dict[int, list]]:
    """Что показать автору под его сообщением: {pid: {сообщение: [замена]}}. Вернуть можно только последнюю."""
    xs = await ddb._all("SELECT s.*, o.text AS was, n.text AS now FROM d_chat_swap s JOIN d_chat_els o ON o.id=s.old_el JOIN d_chat_els n ON n.id=s.new_el "
                        "WHERE s.dialog_id=? AND s.active=1 ORDER BY s.id", (did,))
    later = {(s["pid"], s["old_el"]) for s in xs}
    out: dict[str, dict[int, list]] = {}
    for s in xs:
        if (s["pid"], s["new_el"]) not in later:
            out.setdefault(s["pid"], {}).setdefault(s["msg_id"], []).append({"id": s["id"], "how": s["how"], "was": s["was"], "now": s["now"], "msg": s["new_msg"]})
    return out
