"""«Ждут вашего ответа»: сводит людей с разных сторон и отходит.

- Карточка приходит, только когда довод одного прямо бьёт в довод другого. Просто разные
  позиции рядом — ещё не спор. Такие пары называет ИИ в том же вызове, где раскладывает
  сообщение, а хранятся они на карте: тот, чей довод задели, увидит это, когда вернётся.
  Сервер проверяет: свой довод человек действительно говорил, чужой против его позиции,
  его сторона на него ещё не ответила, раньше его не приносили.
- Человек назвал позицию без причины — спорить не с чем. Его один раз лично спрашивают «почему?».
- Кто не определился, у того один раз спрашивают, что нужно узнать, чтобы решить; ответ встаёт на карту
  открытым вопросом. Доводы ему приносят парой, по самому сильному с каждой стороны: один склонял бы.
- Открытый вопрос приносят тому, кто, судя по его словам, может ответить.
- Карточку видит только он. Ответ уходит в общий чат ответом живому автору довода, а тому
  приходит карточка «вам ответили». Сам ИИ не спорит.
- Карточки ничего не блокируют и срока не имеют. «Подумаю» откладывает, «Пропустить» убирает насовсем.
- «Согласен» — подпись под чужим доводом. Позиция при этом меняется, только если человек сам так сказал.
"""

from . import change, dialog_db as ddb, stance

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_chat_cards (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,                  -- кому
    kind       TEXT NOT NULL,                  -- against | question | why | reply | still: ваш ответ ещё подходит? | fix: исправить вашу мысль? | whynot: почему не согласны | which: с чем именно согласны
    el_id      INTEGER,                        -- довод или вопрос на карте
    msg_id     INTEGER,                        -- reply: чем именно ответили
    at_msg     INTEGER,                        -- своё сообщение, после которого пришла
    status     TEXT NOT NULL DEFAULT 'new'     -- new | later | answered | agreed | skipped
);
DROP INDEX IF EXISTS d_chat_cards_el;
DROP INDEX IF EXISTS d_chat_cards_one;
DROP INDEX IF EXISTS d_chat_cards_own;
CREATE UNIQUE INDEX IF NOT EXISTS d_chat_cards_once ON d_chat_cards (dialog_id, pid, el_id) WHERE kind NOT IN ('reply','still','fix','whynot','which');
CREATE TABLE IF NOT EXISTS d_chat_fix (       -- карточка fix: «я не это говорил». Новые слова ждут, пока автор согласится
    card_id    INTEGER PRIMARY KEY,
    text       TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS d_chat_cards_msg ON d_chat_cards (dialog_id, pid, msg_id) WHERE kind='reply';
CREATE TABLE IF NOT EXISTS d_chat_clash (     -- два довода, которые прямо спорят друг с другом
    dialog_id  INTEGER NOT NULL,
    a          INTEGER NOT NULL,               -- меньший id
    b          INTEGER NOT NULL,
    PRIMARY KEY (dialog_id, a, b)
);
CREATE TABLE IF NOT EXISTS d_chat_agree (
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    el_id      INTEGER NOT NULL,
    hour       INTEGER NOT NULL DEFAULT 0,     -- когда; 0 — до того, как стали записывать
    after      INTEGER,                        -- последняя смена чьей-то позиции на тот момент: что было потом, видно по номеру
    PRIMARY KEY (dialog_id, pid, el_id)
);
CREATE TABLE IF NOT EXISTS d_chat_drop (      -- человек сам сказал: этот свой довод больше не защищаю
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    el_id      INTEGER NOT NULL,
    by_el      INTEGER,                        -- чужой довод, который переубедил
    hour       INTEGER NOT NULL,
    PRIMARY KEY (dialog_id, pid, el_id)
);
"""
OBJECTIONS = ("false", "offpoint", "doubt")


async def init():
    await ddb._c().executescript(SCHEMA)
    await ddb.add_column("d_chat_agree", "hour", "INTEGER NOT NULL DEFAULT 0")
    await ddb.add_column("d_chat_agree", "after", "INTEGER")
    # карточки прежних версий, где просто стояли рядом две позиции: без ответа убираем, довод сможет прийти по делу
    await ddb._c().execute("DELETE FROM d_chat_cards WHERE kind='against' AND at_msg IS NOT NULL AND status IN ('new','later') "
                           "AND NOT EXISTS (SELECT 1 FROM d_chat_clash x WHERE x.dialog_id=d_chat_cards.dialog_id "
                           "AND d_chat_cards.el_id IN (x.a, x.b)) AND NOT EXISTS (SELECT 1 FROM d_chat_stance s JOIN d_chat_els e ON e.id=s.el_id "
                           "WHERE s.dialog_id=d_chat_cards.dialog_id AND s.pid=d_chat_cards.pid AND e.side='none')")
    await ddb._c().commit()


class Board:
    """Карта глазами одного человека."""

    @staticmethod
    async def base(did: int) -> dict:
        """Общее для всех. Для показа считается один раз на версию (feed.py), для решений — каждый раз заново."""
        x = {"els": {e["id"]: e for e in await ddb._all("SELECT * FROM d_chat_els WHERE dialog_id=? AND active=1 ORDER BY id", (did,))},
             "links": {}, "signed": {}, "since": {}, "clash": {}}
        for l in await ddb._all("SELECT l.el_id, m.id, m.pid, m.text, p.nick FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id "
                                "JOIN d_participants p ON p.dialog_id=m.dialog_id AND p.pid=m.pid "
                                "WHERE m.dialog_id=? AND m.state='linked' ORDER BY m.id", (did,)):
            x["links"].setdefault(l["el_id"], []).append(l)
        for a in await ddb._all("SELECT el_id, pid, after FROM d_chat_agree WHERE dialog_id=?", (did,)):
            x["signed"].setdefault(a["el_id"], set()).add(a["pid"])
            x["since"][(a["pid"], a["el_id"])] = a["after"]
        x["dropped"] = {(r["pid"], r["el_id"]) for r in await ddb._all("SELECT pid, el_id FROM d_chat_drop WHERE dialog_id=?", (did,))}
        held = {i for i, ls in x["links"].items() if any((l["pid"], i) not in x["dropped"] for l in ls)} | {i for i, s in x["signed"].items() if s}
        x["redir"] = change.follow(await change.rows(did), held, set(x["els"]))
        x["now"] = {r["pid"]: r["el_id"] for r in await ddb._all("SELECT pid, el_id FROM d_chat_stance WHERE dialog_id=?", (did,))}
        x["shifts"] = await ddb._all("SELECT id, pid, msg_id, from_el, to_el FROM d_chat_shift WHERE dialog_id=? AND status='yes'", (did,))
        for c in await ddb._all("SELECT a, b FROM d_chat_clash WHERE dialog_id=? ORDER BY rowid", (did,)):
            x["clash"].setdefault(c["a"], []).append(c["b"])
            x["clash"].setdefault(c["b"], []).append(c["a"])
        return x

    @classmethod
    async def load(cls, did: int, pid: str) -> "Board":
        st = await stance.of(did, pid)
        return cls.of(did, pid, await cls.base(did), st["el_id"] if st else None)

    @classmethod
    def of(cls, did: int, pid: str, base: dict, mine: int | None) -> "Board":
        b = cls()
        b.did, b.pid, b.mine, b.msgs = did, pid, mine, base.get("msgs")
        b.now, b.shifts, b.redir, b.since = base["now"], base["shifts"], base["redir"], base["since"]
        b.els, b.links, b.signed, b.clash, b.dropped = base["els"], base["links"], base["signed"], base["clash"], base["dropped"]
        b.lost = bool(mine) and b.els.get(mine, {}).get("side") == "none"      # пока не определился
        return b

    async def message(self, mid: int) -> dict | None:
        m = self.msgs.get(mid) if self.msgs is not None else await ddb._one(
            "SELECT m.id, m.pid, m.text, m.state, p.nick FROM d_chat m JOIN d_participants p ON p.dialog_id=m.dialog_id "
            "AND p.pid=m.pid WHERE m.id=?", (mid,))
        return m if m and m["state"] in ("linked", "ignored") else None

    def people(self, eid: int) -> set:
        return {l["pid"] for l in self.links.get(eid, ()) if (l["pid"], eid) not in self.dropped} | self.signed.get(eid, set())

    def holds(self, eid: int) -> set:
        """Кто стоит за доводом сейчас: без тех, кто потом сам перешёл на другую сторону."""
        lean = self.leaning(self.els[eid]) if self.els[eid]["type"] == "argument" else None
        if not lean:
            return self.people(eid)
        q, sign = lean

        def left(pid, later) -> bool:
            return (self.now.get(pid) == q) == (sign < 0) and any(
                s["pid"] == pid and later(s) and s["from_el" if sign > 0 else "to_el"] == q for s in self.shifts)
        return {l["pid"] for l in self.links.get(eid, ()) if (l["pid"], eid) not in self.dropped and not left(l["pid"], lambda s: s["msg_id"] >= l["id"])} | {
            p for p in self.signed.get(eid, ()) if self.since.get((p, eid)) is None or not left(p, lambda s: s["id"] > self.since[(p, eid)])}

    def leaning(self, e: dict) -> tuple[int, int] | None:
        """За какую позицию (+1) или против какой (-1) в итоге говорит довод. Возражение доводу переворачивает знак."""
        sign = 1
        for _ in range(20):
            up = self.els.get(e["parent_id"])
            if not up:
                return None
            if up["type"] == "proposal" or e["side"] == "if":
                return None             # спор о предложении и условие позицию по вопросу не задевают
            if up["type"] == "position":
                return up["id"], -sign if e["side"] == "against" else sign
            if e["side"] == "example":
                e = up
                continue
            if e["side"] not in OBJECTIONS:
                return None
            sign, e = -sign, up
        return None

    def opposes(self, e: dict) -> bool:
        lean = self.leaning(e) if e["type"] == "argument" and self.mine else None
        return bool(lean) and (lean[0] == self.mine) == (lean[1] < 0)

    def reasons(self) -> list[int]:
        """Доводы самого человека за то, что он думает."""
        return [i for i, e in self.els.items() if e["type"] == "argument" and self.pid in self.people(i)
                and self.leaning(e) and not self.opposes(e)] if self.mine else []

    def explained(self) -> bool:
        if self.lost and any(e["type"] == "question" and self.pid in self.people(i) for i, e in self.els.items()):
            return True
        return bool(self.reasons()) or any(e["parent_id"] == self.mine and e["side"] == "if" and self.pid in self.people(i)
                                           for i, e in self.els.items())

    def struck(self, eid: int) -> int | None:
        """В какой довод человека бьёт этот чужой довод."""
        e, own = self.els[eid], set(self.reasons())
        if e["side"] in OBJECTIONS and e["parent_id"] in own:
            return e["parent_id"]
        return next((i for i in self.clash.get(eid, ()) if i in own), None)

    def said(self, eid: int) -> int | None:
        """Своё сообщение, где это сказано."""
        return next((l["id"] for l in reversed(self.links.get(eid, ())) if l["pid"] == self.pid), None)

    def source(self, eid: int) -> dict | None:
        """Живое чужое сообщение, где это сказано: отвечать человек будет его автору."""
        ls = [l for l in reversed(self.links.get(eid, ())) if l["pid"] != self.pid]
        still = self.holds(eid) if ls and eid in self.els else ()
        return next((l for l in ls if l["pid"] in still), ls[0] if ls else None)

    def answers(self, eid: int) -> list[str]:
        sides = ("about",) if self.els[eid]["type"] == "question" else OBJECTIONS
        return [e["text"] for e in self.els.values() if e["parent_id"] == eid and e["side"] in sides and self.links.get(e["id"])]

    def fits(self, eid) -> str | None:
        """Можно ли принести это человеку. Вид карточки или None."""
        e = self.els.get(eid)
        if not e or not self.mine or self.pid in self.people(eid) or not self.source(eid):
            return None
        if e["type"] == "question":
            told = any(self.pid in self.people(a["id"]) for a in self.els.values() if a["parent_id"] == eid)
            return None if told else "question"
        return "against" if e["side"] != "example" and self.opposes(e) and self.holds(eid) and not self.answers(eid) else None

    def moves(self, e: dict) -> list[int]:
        """Куда человек может перейти, если согласился с доводом целиком."""
        if not self.opposes(e):
            return []
        q, sign = self.leaning(e)
        if sign > 0:
            return [q]
        return [p["id"] for p in self.els.values() if p["type"] == "position" and p["id"] != self.mine and self.links.get(p["id"])][:5]


async def _seen(did: int, pid: str) -> set[int]:
    return {r["el_id"] for r in await ddb._all("SELECT el_id FROM d_chat_cards WHERE dialog_id=? AND pid=? AND el_id IS NOT NULL", (did, pid))}


async def seen(did: int, pid: str) -> list[int]:
    return sorted(await _seen(did, pid))


async def _add(did: int, pid: str, kind: str, el=None, msg=None, at=None) -> bool:
    had = await ddb._one("SELECT COALESCE(MAX(id),0) AS n FROM d_chat_cards", ())
    await ddb._run("INSERT OR IGNORE INTO d_chat_cards (dialog_id, pid, kind, el_id, msg_id, at_msg) VALUES (?,?,?,?,?,?)",
                   (did, pid, kind, el, msg, at))
    return (await ddb._one("SELECT COALESCE(MAX(id),0) AS n FROM d_chat_cards", ()))["n"] > had["n"]


async def candidates(b: Board) -> list[int]:
    """Доводы против позиции человека, на которые его сторона ещё не ответила. Сначала те, под которыми больше людей."""
    was = await _seen(b.did, b.pid)
    out = [i for i in b.els if i not in was and b.fits(i) == "against"]
    return sorted(out, key=lambda i: (-len(b.holds(i)), i))


async def clashes(b: Board) -> list[int]:
    """То же, но только доводы, которые прямо бьют в довод самого человека."""
    return [i for i in await candidates(b) if b.struck(i)]


async def _why(b: Board, at: int | None) -> bool:
    """Позиция есть, а причины нет. Передумавшего о причине уже спросили в другом месте."""
    if not b.mine or b.explained() or not at or await ddb._one(
            "SELECT 1 FROM d_chat_shift WHERE dialog_id=? AND pid=? AND to_el=? AND status='yes' AND done<2 LIMIT 1", (b.did, b.pid, b.mine)):
        return False
    return await _add(b.did, b.pid, "why", el=b.mine, at=at)


async def _both(b: Board, at: int | None) -> None:
    """Не определившемуся: по самому сильному доводу за две главные позиции, сразу оба."""
    if not at or await ddb._one("SELECT 1 FROM d_chat_cards WHERE dialog_id=? AND pid=? AND kind='against' AND status IN ('new','later') LIMIT 1", (b.did, b.pid)):
        return
    best: dict[int, int] = {}
    for i in await candidates(b):           # уже по числу людей
        best.setdefault(b.leaning(b.els[i])[0], i)
    if len(best) > 1:
        for i in list(best.values())[:2]:
            await _add(b.did, b.pid, "against", el=i, at=at)


async def clash(did: int, a: int, b: int) -> None:
    await ddb._run("INSERT OR IGNORE INTO d_chat_clash (dialog_id, a, b) VALUES (?,?,?)", (did, min(a, b), max(a, b)))


async def bring(did: int, pid: str, mid: int, picks: list, question=None) -> None:
    """После разложенного сообщения: не больше одной карточки. picks — чужие доводы, самый прямой спор первым."""
    b = await Board.load(did, pid)
    if b.lost:
        await _both(b, mid)
        await _why(b, mid)          # последней: под сообщением видна она
        return
    here = {i for i, ls in b.links.items() if any(l["id"] == mid for l in ls)}
    found = [i for i in await clashes(b) if i in picks or b.struck(i) in here]
    found.sort(key=lambda i: picks.index(i) if i in picks else len(picks))
    if found:
        await _add(did, pid, "against", el=found[0], at=mid)
    elif await _why(b, mid):
        return
    elif type(question) is int and question not in await _seen(did, pid) and b.fits(question) == "question":
        await _add(did, pid, "question", el=question, at=mid)


async def on_open(did: int, pid: str) -> bool:
    """Человек вернулся: пока его не было, с его доводом могли прямо поспорить. True — появилась карточка."""
    count = lambda: ddb._one("SELECT COUNT(*) AS n FROM d_chat_cards WHERE dialog_id=? AND pid=?", (did, pid))
    was = await count()
    await _bring_back(did, pid)
    return (await count())["n"] > was["n"]


async def _bring_back(did: int, pid: str) -> None:
    if await ddb._one("SELECT 1 FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='ask' LIMIT 1", (did, pid)):
        return
    b = await Board.load(did, pid)
    if b.lost:
        await _both(b, b.said(b.mine))
        await _why(b, b.said(b.mine))          # последней: под сообщением видна она
        return
    found = await clashes(b)
    if found:
        await _add(did, pid, "against", el=found[0], at=b.said(b.struck(found[0])))
    elif b.mine:
        await _why(b, b.said(b.mine))


async def replied(did: int, m: dict) -> None:
    """Сообщение встало на карту: сказать об этом тем, кому оно отвечает."""
    got = [e for e in await ddb._all("SELECT e.*, u.type AS up FROM d_chat_links l JOIN d_chat_els e ON e.id=l.el_id LEFT JOIN d_chat_els u ON u.id=e.parent_id WHERE l.msg_id=? ORDER BY l.rowid", (m["id"],))]
    to: dict[str, int | None] = {}
    for e in got:
        if e["side"] in OBJECTIONS or e["side"] == "about" or e["type"] == "question" and e["up"] in ("proposal", "argument", "question") or e["up"] == "proposal" and e["side"] in ("against", "if"):
            for l in await ddb._all("SELECT DISTINCT c.pid FROM d_chat_links l JOIN d_chat c ON c.id=l.msg_id WHERE l.el_id=?", (e["parent_id"],)):
                to.setdefault(l["pid"], e["id"])
    if m["parent_id"]:
        up = await ddb._one("SELECT pid, state FROM d_chat WHERE id=?", (m["parent_id"],))
        same = {r["el_id"] for r in await ddb._all("SELECT el_id FROM d_chat_links WHERE msg_id=?", (m["parent_id"],))}
        if up["state"] != "hidden" and not {e["id"] for e in got} <= same:      # простое «согласен» ответа не ждёт
            to.setdefault(up["pid"], next((e["id"] for e in got if e["type"] in ("argument", "question") and e["id"] not in same), None))
    to.pop(m["pid"], None)
    for pid, el in to.items():
        await _add(did, pid, "reply", el=el, msg=m["id"])


async def answered(did: int, pid: str, parent: int) -> None:
    await ddb._run("UPDATE d_chat_cards SET status='answered' WHERE dialog_id=? AND pid=? AND kind IN ('reply','whynot') AND msg_id=? "
                   "AND status IN ('new','later')", (did, pid, parent))


async def read(did: int, pid: str, rows: list[dict], base: dict, mine: int | None) -> list[dict]:
    """Карточки человека для показа. Всё, кроме личного, уже собрано."""
    b = Board.of(did, pid, base, mine)
    return [v for v in [await _view(b, r) for r in rows] if v]


async def _view(b: Board, r: dict) -> dict | None:
    """Карточка для показа. None — она потеряла смысл: сообщение скрыли, мысль сняли, человек сменил сторону."""
    e = b.els.get(r["el_id"])
    if r["kind"] == "still":
        old, src = b.els.get(e["parent_id"]) if e else None, await b.message(r["msg_id"])
        new = b.els.get(b.redir.get(old["id"])) if old else None
        if not new or not src or b.pid not in b.people(e["id"]):
            return None
        return {"id": r["id"], "kind": "still", "status": r["status"], "at": r["at_msg"], "el": e["id"], "text": e["text"], "yours": "", "was": old["text"],
                "now": new["text"], "target": new["id"], "fits": change.fits(old, new), "msg": {"id": src["id"], "nick": src["nick"], "text": src["text"]},
                "answers": [], "agree": False, "moves": []}
    if r["kind"] == "fix":
        src, now = await b.message(r["msg_id"]), await ddb._one("SELECT text FROM d_chat_fix WHERE card_id=?", (r["id"],))
        if not e or not src or not now or not b.said(e["id"]) or (b.pid, e["id"]) in b.dropped:
            return None
        return {"id": r["id"], "kind": "fix", "status": r["status"], "at": r["at_msg"], "el": e["id"], "text": now["text"], "yours": "", "was": e["text"], "now": now["text"],
                "msg": {"id": src["id"], "nick": src["nick"], "text": src["text"]}, "answers": [], "agree": False, "moves": []}
    if r["kind"] in ("whynot", "which"):
        src = await b.message(r["msg_id"])
        return {"id": r["id"], "kind": r["kind"], "status": r["status"], "at": r["at_msg"], "el": e["id"] if e else None, "text": e["text"] if e else "", "yours": "",
                "msg": {"id": src["id"], "nick": src["nick"], "text": src["text"]}, "answers": [], "agree": False, "moves": []} if src else None
    if r["kind"] == "reply":
        src = await b.message(r["msg_id"])
        if e and b.pid in b.people(e["id"]):
            e = None
    elif r["kind"] == "why":
        src = next((l for l in reversed(b.links.get(r["el_id"], ())) if l["pid"] == b.pid), None)
        if not e or b.mine != e["id"] or b.explained():
            return None
    else:
        src = b.source(r["el_id"]) if e else None
        if e and e["type"] == "argument" and (not b.opposes(e) or not b.holds(e["id"]) or r["at_msg"] and not b.lost and not b.struck(e["id"])):
            return None
    if not src:
        return None
    argue = bool(e) and e["type"] == "argument" and bool(b.leaning(e))
    hit = b.struck(e["id"]) if argue else None
    return {"id": r["id"], "kind": r["kind"], **({"lost": True} if b.lost else {}),
            **({"side": b.els[b.leaning(e)[0]]["text"]} if b.lost and r["kind"] == "against" else {}), "status": r["status"], "at": r["at_msg"], "el": e["id"] if e else None,
            "text": e["text"] if e else "", "yours": b.els[b.struck(e["id"])]["text"] if r["kind"] == "against" and b.struck(e["id"]) else "", "msg": {"id": src["id"], "nick": src["nick"], "text": src["text"]},
            **({"mine": {"id": hit, "text": b.els[hit]["text"]}} if hit else {}),
            "answers": b.answers(e["id"])[:5] if e and r["kind"] in ("against", "question") else [], "agree": argue,
            "moves": [{"id": i, "text": b.els[i]["text"]} for i in b.moves(e)] if argue else []}


async def one(did: int, pid: str, cid) -> dict | None:
    r = await ddb._one("SELECT * FROM d_chat_cards WHERE id=? AND dialog_id=? AND pid=? AND status IN ('new','later')",
                       (cid, did, pid)) if type(cid) is int else None
    return await _view(await Board.load(did, pid), r) if r else None


async def offer_fix(did: int, pid: str, mid: int, el: int, text: str) -> None:
    """Человек сказал, что его поняли не так. Слова на карте меняет только он сам: спрашиваем."""
    await ddb._run("DELETE FROM d_chat_cards WHERE dialog_id=? AND pid=? AND el_id=? AND kind='fix'", (did, pid, el))
    cid = await ddb._run("INSERT INTO d_chat_cards (dialog_id, pid, kind, el_id, msg_id, at_msg) VALUES (?,?,'fix',?,?,?)", (did, pid, el, mid, mid))
    await ddb._run("INSERT OR REPLACE INTO d_chat_fix (card_id, text) VALUES (?,?)", (cid, text))


async def close(cid: int, status: str) -> None:
    await ddb._run("UPDATE d_chat_cards SET status=? WHERE id=?", (status, cid))


async def keep(did: int, pid: str, el: int) -> bool:
    """Человек снова за свой довод."""
    if not await ddb._one("SELECT 1 FROM d_chat_drop WHERE dialog_id=? AND pid=? AND el_id=?", (did, pid, el)):
        return False
    await ddb._run("DELETE FROM d_chat_drop WHERE dialog_id=? AND pid=? AND el_id=?", (did, pid, el))
    return True


async def sign(did: int, pid: str, el: int) -> None:
    """Подпись под чужой мыслью. Запоминаем, что было до неё: сменит потом сторону — подпись за прежнюю не считаем."""
    await ddb._run("INSERT OR IGNORE INTO d_chat_agree (dialog_id, pid, el_id, hour, after) VALUES (?,?,?,?,(SELECT COALESCE(MAX(id),0) FROM d_chat_shift))", (did, pid, el, stance._hour()))


async def agree(did: int, pid: str, card: dict, to, drop: bool = False) -> bool:
    """to — позиция, в которую человек переходит, или None: позиция прежняя.
    drop — позиция прежняя, но свой довод, в который это бьёт, он больше не защищает."""
    mine = card.get("mine")
    if drop and (to is not None or not mine):
        return False
    if to is not None and to not in [x["id"] for x in card["moves"]]:
        return False
    await sign(did, pid, card["el"])
    if drop:
        await ddb._run("INSERT OR IGNORE INTO d_chat_drop (dialog_id, pid, el_id, by_el, hour) VALUES (?,?,?,?,?)",
                       (did, pid, mine["id"], card["el"], stance._hour()))
        await ddb._run("DELETE FROM d_chat_agree WHERE dialog_id=? AND pid=? AND el_id=?", (did, pid, mine["id"]))
    await close(card["id"], "agreed")
    if to is not None:
        await stance.move(did, pid, to, card["el"])
    return True


async def more(did: int, pid: str) -> dict:
    b = await Board.load(did, pid)
    return {"undecided": b.lost, "more": [{"el": i, "text": b.els[i]["text"], "people": len(b.holds(i)), "nick": b.source(i)["nick"]} for i in await candidates(b)]}


async def take(did: int, pid: str, el) -> dict | None:
    """Человек сам решил ответить на довод из списка."""
    b = await Board.load(did, pid)
    if type(el) is not int or el not in await candidates(b) or not await _add(did, pid, "against", el=el):
        return None
    r = await ddb._one("SELECT * FROM d_chat_cards WHERE dialog_id=? AND pid=? AND el_id=? AND kind NOT IN ('reply','still','fix','whynot','which')", (did, pid, el))
    return await _view(b, r)


async def merged(did: int, a: int, b: int) -> None:
    for x in await ddb._all("SELECT a, b FROM d_chat_clash WHERE dialog_id=? AND ? IN (a, b)", (did, a)):
        other = x["b"] if x["a"] == a else x["a"]
        if other != b:
            await clash(did, other, b)
    await ddb._run("DELETE FROM d_chat_clash WHERE dialog_id=? AND ? IN (a, b)", (did, a))
    await ddb._run("UPDATE d_chat_drop SET by_el=? WHERE dialog_id=? AND by_el=?", (b, did, a))
    for t in ("d_chat_cards", "d_chat_agree", "d_chat_drop"):
        await ddb._run(f"UPDATE OR IGNORE {t} SET el_id=? WHERE dialog_id=? AND el_id=?", (b, did, a))
        await ddb._run(f"DELETE FROM {t} WHERE dialog_id=? AND el_id=?", (did, a))
