"""Единый поток обсуждения: один снимок на всех и только изменения каждому.

Снимок собирается один раз на каждую версию обсуждения, сколько бы людей его ни ждало. Версия растёт
при любом изменении (chat.bump). У каждой мысли на карте и у каждого состояния сообщения записано,
в какой версии оно менялось последний раз, поэтому «что нового после версии v» — это простой отбор.

Здесь нет ничего о Telegram: тот же поток может читать сайт или другой сервер.

Полный ответ (v не задан): msgs, states, map, cards.
Изменения (v — последняя увиденная версия, d=1), "delta": true:
  msgs    новые сообщения
  again   прежние, которые вернули после скрытия, и ответы на них: их слова у телефона уже стёрты
  states  {номер: {s, els, mood}} — только изменившиеся; mood — интонация автора
  mine    {номер: {ask, off, gave, swap, re, my}} — всё личное целиком, оно маленькое. re — сколько каких смайликов:
          число видит только тот, кто сам отметил это сообщение, ответил на него или написал его
  map     {people, moved, order: {positions, proposals, questions}, set: {id: мысль}}; чего нет в order — убрано
  cards   личные карточки целиком
m=1 в запросе — у читателя карта со сведениями о смене позиций; права изменились — придёт вся карта.
"""

import asyncio
import json

from . import cards, change, dialog_db as ddb, react

GROUPS = ("positions", "proposals", "questions")
_snaps: dict[int, "Snap"] = {}
_locks: dict[int, asyncio.Lock] = {}
builds = 0                       # сколько раз собирали: для проверки, что один раз на версию


def dump(x) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def blind_item(p: dict) -> dict:
    """Кто сколько раз передумал, видит только тот, у кого уже есть своя позиция: чужие переходы давят на выбор."""
    if "came" not in p:
        return p

    def calm(xs):
        return [dict({k: v for k, v in a.items() if k != "inside"}, convinced=0, gave=[], objections=calm(a["objections"]), examples=calm(a["examples"]),
                     **({"prior": [dict(p, objections=calm(p["objections"])) for p in a["prior"]]} if "prior" in a else {})) for a in xs]
    return dict(p, came=[], left=[], reasons=[], **{k: calm(p[k]) for k in ("for", "against", "if", "examples")})


class Snap:
    ver: int
    d: dict                      # само обсуждение
    map: dict                    # полная карта
    items: dict                  # id мысли верхнего уровня -> (мысль, версия последнего изменения)
    states: dict                 # номер сообщения -> ({s, els}, версия)
    rows: list                   # все сообщения по порядку
    back: dict                   # номер вернувшегося сообщения -> версия
    stance: dict                 # pid -> позиция
    asks: dict
    off: dict
    swaps: dict                  # pid -> {сообщение: [что он исправил или сказал точнее]}
    gave: dict                   # pid -> {сообщение: доводы, которые он больше не защищает}
    cards: dict                  # pid -> строки карточек
    re: dict                     # pid -> {сообщение: {re, my}}
    re_all: dict                 # то же для всех: обсуждение завершено
    board: dict

    def open_moves(self, pid: str) -> bool:
        return self.d["status"] == "closed" or pid in self.stance

    def map_for(self, pid: str) -> dict:
        if self.open_moves(pid):
            return self.map
        return dict(self.map, moved=0, positions=[blind_item(p) for p in self.map["positions"]])

    def personal(self, pid: str) -> dict[int, dict]:
        out: dict[int, dict] = {}
        for mid, a in self.asks.get(pid, {}).items():
            out.setdefault(mid, {})["ask"] = a
        for mid, o in self.off.get(pid, {}).items():
            if self.states[mid][0]["s"] != "hidden":
                out.setdefault(mid, {})["off"] = o
        for mid, o in self.gave.get(pid, {}).items():
            if self.states[mid][0]["s"] != "hidden":
                out.setdefault(mid, {})["gave"] = o
        for mid, o in self.swaps.get(pid, {}).items():
            if mid in self.states and self.states[mid][0]["s"] != "hidden":
                out.setdefault(mid, {})["swap"] = o
        for mid, o in {**self.re_all, **self.re.get(pid, {})}.items():
            if mid in self.states and self.states[mid][0]["s"] != "hidden":
                out.setdefault(mid, {}).update(o)
        return out

    def states_for(self, pid: str, ids) -> dict:
        mine = self.personal(pid)
        return {i: {**self.states[i][0], **mine.get(i, {})} for i in ids}

    def after(self, mid: int) -> list[dict]:
        """Сообщения новее mid. Их мало, поэтому с конца."""
        i = len(self.rows)
        while i and self.rows[i - 1]["id"] > mid:
            i -= 1
        return self.rows[i:]

    def _once(self, key, make) -> str:
        """Почти все ждут одно и то же: упаковать один раз."""
        if key not in self.packed:
            self.packed[key] = dump(make())
        return self.packed[key]

    def _changed_map(self, since: int, full: bool) -> dict:
        show = (lambda p: p) if full else blind_item
        return {"people": self.map["people"], "moved": self.map["moved"] if full else 0,
                "order": {g: [p["id"] for p in self.map[g]] for g in GROUPS},
                "set": {i: show(p) for i, (p, ver) in self.items.items() if ver > since}}

    async def delta(self, pid: str, nick: str, since: int, after: int, had_full: bool, stuck: bool, view) -> str:
        full = self.open_moves(pid)
        new = self.after(after)[:500]
        if any(r["pid"] == pid for r in new):
            msgs = dump([view(r, pid) for r in new])
        else:
            msgs = self._once(("msgs", after), lambda: [view(r, "") for r in new])
        base = since if full == had_full else 0
        back = [view(r, pid) for r in self.rows if r["id"] <= after and self.back.get(r["id"], 0) > since] if self.back else []
        return "".join(('{"v":', str(self.ver), ',"delta":true,"msgs":', msgs, ',"again":', dump(back),
                        ',"states":', self._once(("states", since), lambda: {i: s for i, (s, ver) in self.states.items() if ver > since}),
                        ',"map":', self._once(("map", base, full), lambda: self._changed_map(base, full)),
                        ',"full":', "true" if full else "false",
                        ',"mine":', dump(self.personal(pid)), ',"cards":', dump(await self.cards_for(pid)),
                        ',"stuck":', "true" if stuck else "false", ',"nick":', dump(nick),
                        ',"closed":', "true" if self.d["status"] == "closed" else "false", "}"))

    async def cards_for(self, pid: str) -> list[dict]:
        rows = self.cards.get(pid)
        return await cards.read(self.d["id"], pid, rows, self.board, self.stance.get(pid)) if rows and self.d["status"] != "closed" else []


def peek(did: int) -> Snap | None:
    return _snaps.get(did)


async def get(did: int) -> Snap:
    from . import chat
    s = _snaps.get(did)
    if s and s.ver == chat._version(did):
        return s
    async with _locks.setdefault(did, asyncio.Lock()):
        s = _snaps.get(did)
        if not s or s.ver != chat._version(did):
            s = _snaps[did] = await _build(did, s)
        return s


async def _build(did: int, old: Snap | None) -> Snap:
    """Версию берём до чтения: изменилось что-то по ходу — следующая сборка это увидит и отметит."""
    from . import chat, stance
    global builds
    builds += 1
    s = Snap()
    s.ver, s.packed = chat._version(did), {}
    s.d = await ddb.get_dialog(did)
    s.map = await chat.build_map(did)
    was = old.items if old else {}
    s.items = {}
    for g in GROUPS:
        for p in s.map[g]:
            o = was.get(p["id"])
            s.items[p["id"]] = o if o and o[0] == p else (p, s.ver)

    # сообщения неизменны, кроме состояния: дочитываем только новые
    s.rows = list(old.rows) if old else []
    s.rows += await ddb._all(chat.SELECT + "AND m.id>? ORDER BY m.id", (did, s.rows[-1]["id"] if s.rows else 0))
    els: dict[int, list] = {}
    for l in await ddb._all("SELECT l.msg_id, l.el_id FROM d_chat_links l JOIN d_chat m ON m.id=l.msg_id "
                            "WHERE m.dialog_id=? ORDER BY l.rowid", (did,)):
        els.setdefault(l["msg_id"], []).append(l["el_id"])
    was = old.states if old else {}
    s.states = {}
    for r in await ddb._all("SELECT id, state, mood FROM d_chat WHERE dialog_id=? ORDER BY id", (did,)):
        now, o = {"s": r["state"], "els": els.get(r["id"], []), **({"mood": r["mood"]} if r["mood"] and r["state"] != "hidden" else {})}, was.get(r["id"])
        s.states[r["id"]] = o if o and o[0] == now else (now, s.ver)
    s.rows = [r for r in s.rows if r["id"] in s.states]
    s.back = dict(old.back) if old else {}
    risen = {i for i, (x, _) in was.items() if x["s"] == "hidden" and i in s.states and s.states[i][0]["s"] != "hidden"}
    if risen:
        s.back.update({r["id"]: s.ver for r in s.rows if r["id"] in risen or r["rid"] in risen})
    known = {r["id"] for r in s.rows}
    s.states = {i: x for i, x in s.states.items() if i in known}        # пришло между двумя запросами: войдёт в следующую сборку
    for i, r in enumerate(s.rows):
        st, rst = s.states[r["id"]][0]["s"], s.states.get(r["rid"], ({"s": r["rstate"]},))[0]["s"]
        if (st, rst) != (r["state"], r["rstate"]):
            s.rows[i] = dict(r, state=st, rstate=rst)

    s.stance = {r["pid"]: r["el_id"] for r in await ddb._all("SELECT pid, el_id FROM d_chat_stance WHERE dialog_id=?", (did,))}
    s.asks = await stance.all_asks(did)
    s.off = {}
    for l in await ddb._all("SELECT o.msg_id, m.pid, e.id, e.text FROM d_chat_off o JOIN d_chat m ON m.id=o.msg_id JOIN d_chat_els e ON e.id=o.el_id "
                            "WHERE m.dialog_id=? AND e.active=1 ORDER BY o.rowid", (did,)):
        if l["msg_id"] in known:
            s.off.setdefault(l["pid"], {}).setdefault(l["msg_id"], []).append({"id": l["id"], "text": l["text"]})
    s.gave = {}
    for l in await ddb._all("SELECT l.msg_id, m.pid, e.id, e.text FROM d_chat_drop x JOIN d_chat_links l ON l.el_id=x.el_id JOIN d_chat m ON m.id=l.msg_id AND m.pid=x.pid "
                            "JOIN d_chat_els e ON e.id=x.el_id WHERE x.dialog_id=? AND e.active=1 ORDER BY l.rowid", (did,)):
        if l["msg_id"] in known:
            s.gave.setdefault(l["pid"], {}).setdefault(l["msg_id"], []).append({"id": l["id"], "text": l["text"]})
    s.swaps = await change.marks(did)
    s.re, s.re_all = await react.seen(did, s.rows, s.d["status"] == "closed")
    s.cards = {}
    for r in await ddb._all("SELECT * FROM d_chat_cards WHERE dialog_id=? AND status IN ('new','later') ORDER BY id", (did,)):
        s.cards.setdefault(r["pid"], []).append(r)
    s.board = await cards.Board.base(did) if s.cards else {}
    s.board["msgs"] = {r["id"]: r for r in s.rows}
    for pid, a in s.asks.items():
        s.asks[pid] = {k: v for k, v in a.items() if k in known}
    return s


def reset():
    _snaps.clear(); _locks.clear()
