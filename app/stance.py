"""Позиция человека в общем чате: одна на вопрос, меняется только с его согласия.

- Первая позиция ставится, только когда человек её назвал. Привёл довод или случай, а сам на вопрос не ответил —
  бот не решает за него, а спрашивает: «Это ваша позиция?». Пока не ответил, ни в чьих сторонниках его нет.
- Так же бот спрашивает, когда не уверен, та ли это позиция или верно ли он понял мысль (d_chat_guess).
  Непонятая мысль до ответа на карту не встаёт. «Пропустить» — тоже ответ, второй раз о том же не спрашиваем.
- Новое сообщение говорит о другой позиции — человек остаётся в прежней, а под его
  сообщением появляется вопрос, который видит только он: «Вы передумали?».
- «Да» переносит его, прежняя позиция остаётся в истории. Причину можно назвать или нет;
  на карту она попадает, только если человек сам это разрешил, и без ника.
- «Не определился» — тоже ответ, его видно на карте отдельно. Кто потом выбрал сторону, переходит
  туда без вопроса «вы передумали?»: менять было нечего.
- «Нет» — сообщение остаётся доводом, позиция прежняя.
"""

import time

from . import dialog_db as ddb

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat_stance (
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    first_el   INTEGER NOT NULL,      -- с чего человек начал
    el_id      INTEGER NOT NULL,      -- где он сейчас
    PRIMARY KEY (dialog_id, pid)      -- база не даст записать человеку вторую позицию
);
CREATE TABLE IF NOT EXISTS d_chat_shift (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    msg_id     INTEGER NOT NULL,
    from_el    INTEGER NOT NULL,
    to_el      INTEGER NOT NULL,
    status     TEXT NOT NULL DEFAULT 'ask',   -- ask | yes | no | stale
    reason     TEXT NOT NULL DEFAULT '',
    public     INTEGER NOT NULL DEFAULT 0,
    convinced  INTEGER,                       -- довод, который переубедил
    hour       INTEGER NOT NULL DEFAULT 0,    -- когда сменил позицию; 0 — до того, как стали записывать
    done       INTEGER NOT NULL DEFAULT 0     -- на вопрос «почему» ответил или пропустил; 2 — определился сам, не спрашивали
);
CREATE INDEX IF NOT EXISTS d_chat_shift_d ON d_chat_shift (dialog_id, pid);
CREATE TABLE IF NOT EXISTS d_chat_guess (      -- бот не уверен и спрашивает самого человека
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    msg_id     INTEGER NOT NULL,
    kind       TEXT NOT NULL,                  -- where: какая у вас позиция | read: верно ли поняли мысль
    el_id      INTEGER,                        -- where: предположение или NULL, если его нет; read: сама мысль
    own        TEXT NOT NULL DEFAULT '',       -- where: как это прозвучало у него, если похоже, но не точно то же
    status     TEXT NOT NULL DEFAULT 'ask',    -- ask | yes | no | skip | stale
    to_el      INTEGER                         -- where: какую позицию он выбрал
);
CREATE INDEX IF NOT EXISTS d_chat_guess_d ON d_chat_guess (dialog_id, pid);
"""


def _hour() -> int:
    return int(time.time()) // 3600


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb.add_column("d_chat_shift", "hour", "INTEGER NOT NULL DEFAULT 0")
    await ddb._c().commit()
    # Обсуждения, начатые до этой версии: пройти сообщения по порядку, как будто они пришли сейчас.
    for m in await ddb._all("SELECT DISTINCT m.id, m.dialog_id, m.pid FROM d_chat m JOIN d_chat_links l ON l.msg_id=m.id "
                            "WHERE NOT EXISTS (SELECT 1 FROM d_chat_stance s WHERE s.dialog_id=m.dialog_id AND s.pid=m.pid) "
                            "ORDER BY m.id"):
        await take(m["dialog_id"], m["pid"], m["id"])


async def of(did: int, pid: str) -> dict | None:
    return await ddb._one("SELECT * FROM d_chat_stance WHERE dialog_id=? AND pid=?", (did, pid))


async def _supports(mid: int) -> list[int]:
    """Какие позиции поддерживает сообщение: названные прямо, потом те, за которые приведён довод."""
    named, meant = await _reads(mid)
    return named + meant


async def _reads(mid: int) -> tuple[list[int], list[int]]:
    """(позиции, названные прямо; позиции, за которые приведён довод)."""
    rows = await ddb._all("SELECT e.id, e.type, e.parent_id, e.side, u.type AS up FROM d_chat_links l JOIN d_chat_els e ON e.id=l.el_id "
                          "LEFT JOIN d_chat_els u ON u.id=e.parent_id "
                          "WHERE l.msg_id=? AND e.active=1 ORDER BY l.rowid", (mid,))
    named = [r["id"] for r in rows if r["type"] == "position"]
    return named, [r["parent_id"] for r in rows if r["side"] == "for" and r["up"] == "position" and r["parent_id"] not in named]


async def _wonder(did: int, pid: str, mid: int, el: int | None, own: str = "") -> None:
    """Спросить человека, какая у него позиция. el — предположение. Больше одного такого вопроса сразу не бывает,
    об одном и том же второй раз не спрашиваем, без предположения — один раз за обсуждение."""
    was = await ddb._all("SELECT * FROM d_chat_guess WHERE dialog_id=? AND pid=? AND kind='where' AND status<>'stale'", (did, pid))
    if was if el is None else any(r["el_id"] == el for r in was):
        return
    for r in was:
        if r["status"] == "ask":
            await ddb._run("UPDATE d_chat_guess SET status='stale' WHERE id=?", (r["id"],))
    await ddb._run("INSERT INTO d_chat_guess (dialog_id, pid, msg_id, kind, el_id, own) VALUES (?,?,?,'where',?,?)", (did, pid, mid, el, own))


async def unsure_read(did: int, pid: str, mid: int, el: int) -> None:
    """ИИ не уверен, что понял мысль: на карту она встанет, когда автор подтвердит."""
    if not await ddb._one("SELECT 1 FROM d_chat_guess WHERE msg_id=? AND el_id=? AND kind='read' AND status<>'stale'", (mid, el)):
        await ddb._run("INSERT INTO d_chat_guess (dialog_id, pid, msg_id, kind, el_id) VALUES (?,?,?,'read',?)", (did, pid, mid, el))


async def _lean(did: int, mid: int) -> tuple[bool, int | None]:
    """О чём спросить того, кто позицию не назвал: (спрашивать ли, предположение). Одного вопроса мало, чтобы допытываться."""
    rows = await ddb._all("SELECT e.type, e.side, e.parent_id, u.type AS up, u.side AS us FROM d_chat_links l JOIN d_chat_els e ON e.id=l.el_id LEFT JOIN d_chat_els u ON u.id=e.parent_id "
                          "WHERE l.msg_id=? AND e.active=1 ORDER BY e.side='example', l.rowid", (mid,))
    near = [r["parent_id"] for r in rows if r["side"] in ("for", "example") and r["up"] == "position" and r["us"] != "none"]
    against = {r["parent_id"] for r in rows if r["side"] == "against"}
    near = [x for x in near if x not in against]               # и за, и против: гадать не будем
    some = await ddb._one("SELECT 1 FROM d_chat_els WHERE dialog_id=? AND type='position' AND side IS NOT 'none' AND active=1", (did,))
    return bool(some) and any(r["type"] != "question" for r in rows), near[0] if len(set(near)) == 1 else None


async def undecided(eid: int) -> bool:
    return bool(await ddb._one("SELECT 1 FROM d_chat_els WHERE id=? AND type='position' AND side='none'", (eid,)))


async def take(did: int, pid: str, mid: int, near: tuple[int, str] | None = None):
    """Учесть разложенное сообщение: поставить названную позицию, спросить о неназванной или спросить, не передумал ли человек.
    near — (похожая позиция, как это прозвучало у него): ИИ не уверен, что это она."""
    named, meant = await _reads(mid)
    ps, st = named + meant, await of(did, pid)
    if not named and (not st or near or meant) and (not st or await undecided(st["el_id"])):
        ask_, el = (True, near[0]) if near else await _lean(did, mid)
        if ask_ and (el is not None or not st):
            await _wonder(did, pid, mid, el, near[1] if near else "")
        return
    if not ps:
        return
    await ddb._run("UPDATE d_chat_guess SET status='stale' WHERE dialog_id=? AND pid=? AND kind='where' AND status='ask'", (did, pid))      # назвал сам
    if not st:
        await ddb._run("INSERT INTO d_chat_stance (dialog_id, pid, first_el, el_id) VALUES (?,?,?,?)", (did, pid, ps[0], ps[0]))
        return
    if st["el_id"] in ps:
        return
    if await undecided(st["el_id"]):
        await ddb._run("INSERT INTO d_chat_shift (dialog_id, pid, msg_id, from_el, to_el, status, done, hour) VALUES (?,?,?,?,?,'yes',2,?)",
                       (did, pid, mid, st["el_id"], ps[0], _hour()))
        await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (ps[0], did, pid))
        return
    ask = await ddb._one("SELECT * FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='ask'", (did, pid))
    if ask and ask["to_el"] == ps[0]:
        return                      # об этом уже спросили
    if ask:
        await ddb._run("UPDATE d_chat_shift SET status='stale' WHERE id=?", (ask["id"],))
    await ddb._run("INSERT INTO d_chat_shift (dialog_id, pid, msg_id, from_el, to_el) VALUES (?,?,?,?,?)",
                   (did, pid, mid, st["el_id"], ps[0]))


async def mine(did: int, pid: str, sid) -> dict | None:
    return await ddb._one("SELECT * FROM d_chat_shift WHERE id=? AND dialog_id=? AND pid=?",
                          (sid, did, pid)) if isinstance(sid, int) else None


async def guess(did: int, pid: str, gid) -> dict | None:
    return await ddb._one("SELECT * FROM d_chat_guess WHERE id=? AND dialog_id=? AND pid=?", (gid, did, pid)) if type(gid) is int else None


async def _on(mid: int, el: int) -> None:
    await ddb._run("DELETE FROM d_chat_off WHERE msg_id=? AND el_id=?", (mid, el))
    await ddb._run("INSERT OR IGNORE INTO d_chat_links (msg_id, el_id) VALUES (?,?)", (mid, el))
    await ddb._run("UPDATE d_chat SET state='linked' WHERE id=? AND state IN ('linked','ignored')", (mid,))


async def confirm_read(g: dict, yes: bool) -> None:
    """Автор сказал, верно ли бот понял его мысль. «Нет» — на карту она не встаёт, вернуть можно как любую снятую."""
    await ddb._run("UPDATE d_chat_guess SET status=? WHERE id=?", ("yes" if yes else "no", g["id"]))
    if yes:
        await _on(g["msg_id"], g["el_id"])
        await take(g["dialog_id"], g["pid"], g["msg_id"])
    else:
        await ddb._run("INSERT OR IGNORE INTO d_chat_off (msg_id, el_id) VALUES (?,?)", (g["msg_id"], g["el_id"]))


async def choose(g: dict, to: int | None) -> None:
    """Человек сам назвал позицию в ответ на вопрос. None — пропустил."""
    did, pid = g["dialog_id"], g["pid"]
    await ddb._run("UPDATE d_chat_guess SET status=?, to_el=? WHERE id=?", ("yes" if to else "skip", to, g["id"]))
    if to is None:
        return
    await _on(g["msg_id"], to)
    st = await of(did, pid)
    if not st:
        await ddb._run("INSERT INTO d_chat_stance (dialog_id, pid, first_el, el_id) VALUES (?,?,?,?)", (did, pid, to, to))
    elif st["el_id"] != to:           # был не определившимся: выбрать сторону — не передумать
        await ddb._run("INSERT INTO d_chat_shift (dialog_id, pid, msg_id, from_el, to_el, status, done, hour) VALUES (?,?,?,?,?,'yes',2,?)",
                       (did, pid, g["msg_id"], st["el_id"], to, _hour()))
        await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (to, did, pid))


async def follow_own(g: dict, to: int) -> None:
    """Его позиция оказалась отдельной: причины из этого сообщения, которые привёл только он, переходят к ней."""
    await ddb._run("UPDATE d_chat_els SET parent_id=? WHERE parent_id=? AND type='argument' AND side IN ('for','if','example') "
                   "AND id IN (SELECT el_id FROM d_chat_links WHERE msg_id=?) "
                   "AND id NOT IN (SELECT l.el_id FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id WHERE m.dialog_id=? AND m.pid<>?) "
                   "AND id NOT IN (SELECT el_id FROM d_chat_agree WHERE dialog_id=? AND pid<>?)",
                   (to, g["el_id"], g["msg_id"], g["dialog_id"], g["pid"], g["dialog_id"], g["pid"]))


async def accept(s: dict):
    await ddb._run("UPDATE d_chat_shift SET status='yes', hour=? WHERE id=?", (_hour(), s["id"]))
    await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (s["to_el"], s["dialog_id"], s["pid"]))


async def move(did: int, pid: str, to: int, convinced: int | None):
    """Человек сам сказал, что чужой довод его переубедил. Дальше его спросят почему, как при любой смене."""
    st = await of(did, pid)
    last = await ddb._one("SELECT MAX(id) AS id FROM d_chat WHERE dialog_id=? AND pid=? AND state<>'hidden'", (did, pid))
    await ddb._run("UPDATE d_chat_shift SET status='stale' WHERE dialog_id=? AND pid=? AND status='ask'", (did, pid))
    await ddb._run("INSERT INTO d_chat_shift (dialog_id, pid, msg_id, from_el, to_el, status, convinced, hour) VALUES (?,?,?,?,?,'yes',?,?)",
                   (did, pid, last["id"], st["el_id"], to, convinced, _hour()))
    await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (to, did, pid))


async def refuse(s: dict) -> bool:
    """Позиция прежняя. True — от сообщения на карте ничего не осталось, его надо разложить заново как довод."""
    await ddb._run("UPDATE d_chat_shift SET status='no' WHERE id=?", (s["id"],))
    await ddb._run("DELETE FROM d_chat_links WHERE msg_id=? AND el_id=?", (s["msg_id"], s["to_el"]))
    left = await ddb._one("SELECT 1 FROM d_chat_links WHERE msg_id=? LIMIT 1", (s["msg_id"],))
    await ddb._run("UPDATE d_chat SET keep=1, state=? WHERE id=?", ("linked" if left else "pending", s["msg_id"]))
    return not left


async def merged(did: int, a: int, b: int):
    """Модель объединила элемент a с b."""
    for col in ("first_el", "el_id"):
        await ddb._run(f"UPDATE d_chat_stance SET {col}=? WHERE dialog_id=? AND {col}=?", (b, did, a))
    for col in ("from_el", "to_el", "convinced"):
        await ddb._run(f"UPDATE d_chat_shift SET {col}=? WHERE dialog_id=? AND {col}=?", (b, did, a))
    await ddb._run("DELETE FROM d_chat_shift WHERE dialog_id=? AND from_el=to_el", (did,))
    for col in ("el_id", "to_el"):
        await ddb._run(f"UPDATE d_chat_guess SET {col}=? WHERE dialog_id=? AND {col}=?", (b, did, a))


async def recheck(did: int, pid: str, mid: int):
    """Сообщение (или одна мысль из него) снято с карты: позиция, которая держалась только на нём, снимается тоже.
    Позицию, подтверждённую кнопкой, это не трогает."""
    ps = await _supports(mid)
    m = await ddb._one("SELECT state FROM d_chat WHERE id=?", (mid,))
    gone = m["state"] in ("hidden", "detached")
    for g in await ddb._all("SELECT * FROM d_chat_guess WHERE dialog_id=? AND pid=? AND msg_id=? AND status IN ('ask','yes')", (did, pid, mid)):
        if g["status"] == "yes" and g["kind"] == "where" and g["to_el"] not in ps or g["status"] == "ask" and (
                gone or g["kind"] == "where" and not g["own"] and (await _lean(did, mid)) != (True, g["el_id"])):
            await ddb._run("UPDATE d_chat_guess SET status='stale' WHERE id=?", (g["id"],))
    ask = await ddb._one("SELECT * FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='ask'", (did, pid))
    if ask and ask["msg_id"] == mid and ask["to_el"] not in ps:
        await ddb._run("DELETE FROM d_chat_shift WHERE id=?", (ask["id"],))
        ask = None
    st = await of(did, pid)
    own = await ddb._one("SELECT * FROM d_chat_shift WHERE dialog_id=? AND pid=? AND msg_id=? AND status='yes' AND done=2 ORDER BY id DESC LIMIT 1", (did, pid, mid))
    if st and own and own["to_el"] == st["el_id"] and own["to_el"] not in ps:       # определился этим сообщением, а его поняли не так
        await ddb._run("DELETE FROM d_chat_shift WHERE id=?", (own["id"],))
        await ddb._run("UPDATE d_chat_stance SET el_id=? WHERE dialog_id=? AND pid=?", (own["from_el"], did, pid))
        return
    if not st or await ddb._one("SELECT 1 FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='yes' LIMIT 1", (did, pid)) or await ddb._one(
            "SELECT 1 FROM d_chat_guess WHERE dialog_id=? AND pid=? AND kind='where' AND status='yes' AND to_el=?", (did, pid, st["el_id"])):
        return
    for m in await ddb._all("SELECT id FROM d_chat WHERE dialog_id=? AND pid=? AND state='linked'", (did, pid)):
        if st["el_id"] in await _supports(m["id"]):
            return
    await ddb._run("DELETE FROM d_chat_stance WHERE dialog_id=? AND pid=?", (did, pid))
    if ask:
        await ddb._run("DELETE FROM d_chat_shift WHERE id=?", (ask["id"],))
        await take(did, pid, ask["msg_id"])


async def all_asks(did: int) -> dict[str, dict[int, dict]]:
    """Что спросить у людей: {pid: {номер сообщения: вопрос}}. Каждому отдаётся только его."""
    out: dict[str, dict[int, dict]] = {}
    past = await ddb._all("SELECT s.id, s.pid, s.from_el, s.hour, e.text, e.id AS el FROM d_chat_shift s JOIN d_chat_els e ON e.id=s.convinced AND e.active=1 "
                          "WHERE s.dialog_id=? AND s.status='yes' ORDER BY s.id", (did,))
    for r in await ddb._all("SELECT s.*, f.text AS ft, t.text AS tt FROM d_chat_shift s JOIN d_chat_els f ON f.id=s.from_el "
                            "JOIN d_chat_els t ON t.id=s.to_el WHERE s.dialog_id=? "
                            "AND (s.status='ask' OR (s.status='yes' AND s.done=0)) ORDER BY s.id", (did,)):
        out.setdefault(r["pid"], {})[r["msg_id"]] = {"id": r["id"], "stage": "ask" if r["status"] == "ask" else "why", "from": r["ft"],
                                                     "to": r["tt"], "from_id": r["from_el"], "to_id": r["to_el"]}
        # возвращается туда, откуда его когда-то увёл чужой довод: напомнить какой
        was = [x for x in past if x["pid"] == r["pid"] and x["from_el"] == r["to_el"] and x["id"] < r["id"]]
        if was and r["status"] == "yes":
            out[r["pid"]][r["msg_id"]]["before"] = {"el": was[-1]["el"], "text": was[-1]["text"], "hour": was[-1]["hour"]}
    # под одним сообщением один вопрос; сначала — верно ли поняли мысль. Назвал позицию иначе — вопрос отпал
    for g in await ddb._all("SELECT g.*, e.text, e.type, e.side, u.text AS up FROM d_chat_guess g LEFT JOIN d_chat_els e ON e.id=g.el_id AND e.active=1 LEFT JOIN d_chat_els u ON u.id=e.parent_id "
                            "LEFT JOIN d_chat_stance s ON s.dialog_id=g.dialog_id AND s.pid=g.pid LEFT JOIN d_chat_els n ON n.id=s.el_id "
                            "WHERE g.dialog_id=? AND g.status='ask' AND (g.el_id IS NULL OR e.id IS NOT NULL) "
                            "AND CASE g.kind WHEN 'where' THEN s.pid IS NULL OR n.side='none' ELSE NOT EXISTS (SELECT 1 FROM d_chat_links l WHERE l.msg_id=g.msg_id AND l.el_id=g.el_id) END "
                            "ORDER BY g.kind<>'read', g.id", (did,)):
        out.setdefault(g["pid"], {}).setdefault(g["msg_id"], {"id": g["id"], "stage": g["kind"], "to": g["text"] or "", "to_id": g["el_id"],
                                                             **({"own": g["own"]} if g["own"] else {}),
                                                             **({"type": g["type"], "side": g["side"], "up": g["up"] or ""} if g["kind"] == "read" else {})})
    return out


async def asks(did: int, pid: str) -> dict[int, dict]:
    return (await all_asks(did)).get(pid, {})


async def summary(did: int) -> dict:
    """now: {pid: позиция}. moves: {(откуда, куда): людей} — первая позиция против нынешней, туда-обратно не в счёт."""
    rows = await ddb._all("SELECT * FROM d_chat_stance WHERE dialog_id=?", (did,))
    shifts = await ddb._all("SELECT * FROM d_chat_shift WHERE dialog_id=? AND status='yes' ORDER BY id", (did,))
    now = {r["pid"]: r["el_id"] for r in rows}
    moves: dict[tuple, int] = {}
    for r in rows:
        if r["first_el"] != r["el_id"]:
            moves[(r["first_el"], r["el_id"])] = moves.get((r["first_el"], r["el_id"]), 0) + 1
    convinced: dict[int, set] = {}
    reasons: dict[int, list] = {}
    for s in shifts:
        if now.get(s["pid"]) != s["to_el"]:
            continue                # потом передумал ещё раз
        if s["convinced"]:
            convinced.setdefault(s["convinced"], set()).add(s["pid"])
        if s["public"] and s["reason"]:
            reasons.setdefault(s["to_el"], []).append({"from": s["from_el"], "text": s["reason"]})
    return {"now": now, "moves": moves, "shifts": shifts, "reasons": reasons,
            "won": convinced}
