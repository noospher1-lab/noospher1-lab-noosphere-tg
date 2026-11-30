"""Карта темы как память обсуждения.

Модель не держит переписку, она держит карту. Каждое сообщение по существу
проходит три ступени, и до сильной модели доходит только новое:

1. route_pass — прикрепление по смыслу (эмбеддинги, без модели):
   - почти то же, что элемент карты (≥ DUP_SIM) → прикрепить сразу;
   - похоже (≥ PLACE_SIM) → дешёвая модель выбирает из 1–3 кандидатов или
     говорит «тут новое»;
   - не похоже ни на что → во «входящие».
   Важное уходит во входящие, даже если похоже: новый факт или цифра, вопрос,
   которого на карте нет, сообщение, на которое много отвечают.
2. update_pass — сильная модель получает карту (несколько тысяч токенов) и
   только входящие, возвращает правки. Сервер проверяет каждую правку.
   Запускается, когда входящих набралось или самое старое ждёт слишком долго.
3. consolidate_pass — раз в сутки уборка: дубли, формулировки, доводы не у
   той позиции, оспоренные выводы.

Числа людей считаются по прикреплениям в базе, а не по тому, что сказала
модель. Карта для мини-приложения собирается из базы (render).
"""

import json
import logging
import re
import time

from . import ai, config, db, embed, regions, settings

log = logging.getLogger("noo.mapper")

TYPES = ("position", "argument", "crux", "question", "conclusion")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _now() -> int:
    return int(time.time())


def element_text(e: dict, parent: dict | None = None) -> str:
    """Что кладётся в вектор элемента: у довода — вместе с вариантом."""
    if e["type"] == "argument" and parent:
        return f"{e['text']} ({parent['text']})"
    return e["text"]


async def embed_elements(els: list[dict]):
    """Посчитать векторы элементам, у которых их нет (новые и переименованные)."""
    need = [e for e in els if not e.get("vec") and e["status"] == "active"]
    if not need:
        return
    by_id = {e["id"]: e for e in els}
    vecs = await embed.embed_texts([element_text(e, by_id.get(e["parent_id"])) for e in need])
    if not vecs:
        return
    for e, v in zip(need, vecs):
        e["vec"] = embed.to_blob(v)
        await db.update_element(e["id"], vec=e["vec"])


# --- 1. прикрепление ----------------------------------------------------------

def new_numbers(text: str, against: str) -> bool:
    """В сообщении есть цифры, которых нет в тексте элемента: возможно, новый факт."""
    have = set(_NUM.findall(against))
    return any(n not in have for n in _NUM.findall(text))


async def route_pass(limit: int = 200) -> set[tuple[int, int]]:
    """Возвращает темы, где изменились прикрепления (их карту надо перерисовать)."""
    pending = await db.messages_in_state("pending", limit)
    touched: set[tuple[int, int]] = set()
    groups: dict[tuple[int, int], list[dict]] = {}
    for m in pending:
        groups.setdefault((m["chat_id"], m["thread_id"]), []).append(m)
    for (cid, tid), msgs in groups.items():
        els = await db.elements(cid, tid)
        await embed_elements(els)
        cands_els = [e for e in els if e["type"] in ("position", "argument", "question", "crux") and e.get("vec")]
        vecs = await embed.embed_texts([m["text"] for m in msgs]) if cands_els else None
        # ответ на сообщение, которое держит открытый вопрос, — возможно, ответ на него:
        # такое решает сильная модель (close_question), а не прикрепление по похожести
        q_ids = {e["id"] for e in els if e["type"] == "question"}
        answer_to_q = set()
        if q_ids:
            for l in await db.topic_links(cid, tid):
                if l["element_id"] in q_ids:
                    answer_to_q.add(l["message_id"])
        ask = []
        for i, m in enumerate(msgs):
            if m["parent_id"] in answer_to_q and m["kind"] != "question":
                await db.set_map_state(cid, m["message_id"], "inbox")
                continue
            if not vecs:
                await db.set_map_state(cid, m["message_id"], "inbox")
                continue
            pool = [e for e in cands_els if (e["type"] == "question") == (m["kind"] == "question")]
            scored = sorted(((embed.cos(vecs[i], embed.from_blob(e["vec"])), e) for e in pool),
                            key=lambda x: -x[0])
            best = scored[0] if scored else (0.0, None)
            if best[1] is not None and best[0] >= config.PLACE_SIM and new_numbers(m["text"], best[1]["text"]):
                # новая цифра или дата — возможно, факт, которого на карте нет
                await db.set_map_state(cid, m["message_id"], "inbox")
            elif best[1] is not None and best[0] >= config.DUP_SIM:
                await db.link(cid, m["message_id"], best[1]["id"], "auto")
                await db.set_map_state(cid, m["message_id"], "linked")
                touched.add((cid, tid))
            elif best[1] is not None and best[0] >= config.PLACE_SIM:
                ask.append((m, [e for s, e in scored[:3] if s >= config.PLACE_SIM]))
            else:
                await db.set_map_state(cid, m["message_id"], "inbox")
        if ask:
            parents = {p["message_id"]: p for p in await db.messages_by_ids(
                cid, [m["parent_id"] for m, _ in ask if m["parent_id"]])}
            items = [{"id": m["message_id"], "text": m["text"],
                      "parent": parents[m["parent_id"]]["text"][:300] if m["parent_id"] in parents else None,
                      "candidates": [{"id": e["id"], "type": e["type"], "text": e["text"]} for e in c]}
                     for m, c in ask]
            try:
                decided = await ai.route(items)
            except Exception:
                log.warning("маршрутизатор не ответил — всё во входящие", exc_info=True)
                decided = {}
            for m, _ in ask:
                eid = decided.get(m["message_id"])
                if eid:
                    await db.link(cid, m["message_id"], eid, "router")
                    await db.set_map_state(cid, m["message_id"], "linked")
                    touched.add((cid, tid))
                else:
                    await db.set_map_state(cid, m["message_id"], "inbox")
        # сообщение, на которое много отвечают, важно, даже если оно «повтор»
        replies = await db.reply_counts(cid, tid)
        for mid, n in replies.items():
            if n >= config.PROMOTE_REPLIES:
                row = await db.get_message(cid, mid)
                if row and row["map_state"] == "linked" and not row["promoted"]:
                    await db._c().execute("UPDATE messages SET promoted = 1 WHERE chat_id = ? AND message_id = ?",
                                          (cid, mid))
                    await db.set_map_state(cid, mid, "inbox")
    return touched


# --- 2. правки карты ---------------------------------------------------------------

async def map_payload(cid: int, tid: int, title: str, with_samples: int = 0) -> tuple[dict, dict[int, str]]:
    """Карта в виде, который видит модель, и псевдонимы авторов."""
    els = await db.elements(cid, tid)
    lk = await db.topic_links(cid, tid)
    people: dict[int, set[int]] = {}
    msgs_of: dict[int, list[int]] = {}
    for l in lk:
        people.setdefault(l["element_id"], set()).add(l["author_id"])
        msgs_of.setdefault(l["element_id"], []).append(l["message_id"])
    alias = {a: f"У{i + 1}" for i, a in enumerate(await db.topic_authors(cid, tid))}
    topic = await db.get_topic(cid, tid)
    out = []
    for e in els:
        d = {"id": e["id"], "type": e["type"], "text": e["text"], "people": len(people.get(e["id"], ()))}
        if e["type"] == "argument":
            d.update(position=e["parent_id"], side=e["side"], fact=bool(e["fact"]))
        if e["poll_id"]:
            d["poll"] = {"poll_id": e["poll_id"], "option": e["poll_option"]}
        if with_samples:
            sample = await db.messages_by_ids(cid, msgs_of.get(e["id"], [])[:with_samples])
            d["examples"] = [{"id": m["message_id"], "participant": alias.get(m["author_id"], "?"), "text": m["text"][:400]}
                             for m in sample]
        out.append(d)
    polls = [{"poll_id": p["poll_id"], "question": p["question"], "options": [o["text"] for o in json.loads(p["options"])]}
             for p in await db.topic_polls(cid, tid)]
    return {"topic": title, "summary": (topic or {}).get("summary") or "", "map": out, "polls": polls}, alias


async def update_pass() -> set[tuple[int, int]]:
    touched = set()
    now = _now()
    for t in await db.inbox_topics():
        due = t["n"] >= config.INBOX_MIN or (t["oldest"] and now - t["oldest"] >= config.INBOX_MAX_AGE)
        if not due or now - (t["map_at"] or 0) < config.UPDATE_GAP:
            continue
        cid, tid = t["chat_id"], t["thread_id"]
        batch = await db.inbox(cid, tid, 60)
        payload, alias = await map_payload(cid, tid, t["title"])
        parents = {p["message_id"]: p for p in await db.messages_by_ids(
            cid, [m["parent_id"] for m in batch if m["parent_id"]])}
        payload["new_messages"] = [
            {"id": m["message_id"], "participant": alias.get(m["author_id"], "?"), "kind": m["kind"],
             "reply_to": ({"id": m["parent_id"], "text": parents[m["parent_id"]]["text"][:300]}
                          if m["parent_id"] in parents else None),
             "text": m["text"]} for m in batch]
        try:
            data = await ai.update(payload)
        except Exception:
            log.warning("правка карты не удалась, повторим позже", exc_info=True)
            await db.set_topic_map(cid, tid)   # не долбить модель каждый проход
            continue
        used = await apply_ops(cid, tid, data.get("ops") or [], ai.UPDATE_OPS, {m["message_id"] for m in batch})
        for m in batch:   # что модель не упомянула, на карту не нужно
            await db.set_map_state(cid, m["message_id"], "linked" if m["message_id"] in used else "ignored")
        await db.set_topic_map(cid, tid, summary=str(data.get("summary") or "")[:400] or None)
        touched.add((cid, tid))
    return touched


async def consolidate_pass() -> set[tuple[int, int]]:
    touched = set()
    for t in await db.topics_for_consolidation(config.CONSOLIDATE_EVERY):
        cid, tid = t["chat_id"], t["thread_id"]
        payload, _ = await map_payload(cid, tid, t["title"], with_samples=3)
        if not payload["map"]:
            await db.set_topic_map(cid, tid, consolidated=True)
            continue
        try:
            data = await ai.consolidate(payload)
        except Exception:
            log.warning("уборка карты не удалась", exc_info=True)
            continue
        await apply_ops(cid, tid, data.get("ops") or [], ai.CONSOLIDATE_OPS, set())
        await db.set_topic_map(cid, tid, summary=str(data.get("summary") or "")[:400] or None, consolidated=True)
        touched.add((cid, tid))
    return touched


def _ids(v) -> list[int]:
    if isinstance(v, int):
        return [v]
    return [x for x in (v or []) if isinstance(x, int)]


async def apply_ops(cid: int, tid: int, ops: list, allowed: set[str], new_ids: set[int]) -> set[int]:
    """Применить проверенные правки. Возвращает id сообщений, которые получили место."""
    els = {e["id"]: e for e in await db.elements(cid, tid)}
    polls = {p["poll_id"]: len(json.loads(p["options"])) for p in await db.topic_polls(cid, tid)}
    refs: dict[str, int] = {}
    used: set[int] = set()
    # для уборки допустимы любые сообщения темы, для правок — только новые
    valid = new_ids if new_ids else {m["message_id"] for m in await db.topic_messages(cid, tid, limit=100000)}

    def el(ref, type_=None):
        eid = refs.get(ref) if isinstance(ref, str) else ref
        e = els.get(eid)
        if e is None or e["status"] != "active" or (type_ and e["type"] != type_):
            return None
        return e

    async def attach(eid: int, mids: list[int], how="model"):
        for mid in mids:
            if mid in valid:
                await db.link(cid, mid, eid, how)
                used.add(mid)

    async def add(type_, text, mids, **kw):
        text = str(text or "").strip()[:200]
        ok = [m for m in mids if m in valid]
        if not text or not ok:
            return None
        eid = await db.add_element(cid, tid, type_, text, **kw)
        els[eid] = {"id": eid, "type": type_, "status": "active", "text": text, "parent_id": kw.get("parent_id")}
        await attach(eid, ok)
        return eid

    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict) or op.get("op") not in allowed:
            continue
        kind, mids = op["op"], _ids(op.get("message_ids", op.get("message_id")))
        try:
            if kind == "link":
                e = el(op.get("element_id"))
                if e and e["type"] != "conclusion":
                    await attach(e["id"], mids)
            elif kind == "add_position":
                if sum(1 for e in els.values() if e["type"] == "position" and e["status"] == "active") >= 12:
                    continue   # предохранитель: модель должна была объединить
                eid = await add("position", op.get("text") or op.get("title"), mids)
                if eid and op.get("ref"):
                    refs[op["ref"]] = eid
            elif kind == "add_argument":
                p = el(op.get("position"), "position")
                if p and op.get("side") in ("for", "against"):
                    eid = await add("argument", op.get("text"), mids, parent_id=p["id"], side=op["side"],
                                    fact=bool(op.get("fact")))
                    if eid and op.get("ref"):
                        refs[op["ref"]] = eid
            elif kind in ("add_crux", "add_question", "add_conclusion"):
                await add(kind[4:], op.get("text"), mids)
            elif kind == "close_question":
                e = el(op.get("element_id"), "question")
                if e:
                    await db.update_element(e["id"], status="closed")
                    e["status"] = "closed"
                    for mid in mids:
                        if mid in valid:
                            await db.link(cid, mid, e["id"], "answer")
                            used.add(mid)
            elif kind == "retract_conclusion":
                e = el(op.get("element_id"), "conclusion")
                if e:
                    await db.update_element(e["id"], status="retracted")
                    e["status"] = "retracted"
                    used.update(m for m in mids if m in valid)
            elif kind == "merge":
                a, b = el(op.get("from")), el(op.get("into"))
                if a and b and a["id"] != b["id"] and a["type"] == b["type"]:
                    await db.move_links(a["id"], b["id"])
                    await db.update_element(a["id"], status="merged", merged_into=b["id"])
                    a["status"] = "merged"
            elif kind == "rename":
                e = el(op.get("element_id"))
                text = str(op.get("text") or "").strip()[:200]
                if e and text:
                    await db.update_element(e["id"], text=text, vec=None)
                    e["text"] = text
            elif kind == "move_argument":
                e, p = el(op.get("element_id"), "argument"), el(op.get("position"), "position")
                if e and p and op.get("side") in ("for", "against"):
                    await db.update_element(e["id"], parent_id=p["id"], side=op["side"], vec=None)
            elif kind == "set_poll":
                e = el(op.get("element_id"), "position")
                opt = op.get("option")
                if e and op.get("poll_id") in polls and isinstance(opt, int) and 0 <= opt < polls[op["poll_id"]]:
                    await db.update_element(e["id"], poll_id=op["poll_id"], poll_option=opt)
            elif kind == "ignore":
                for mid in mids:
                    if mid in valid:
                        await db.set_map_state(cid, mid, "ignored")
        except Exception:
            log.warning("правка %s не применена", kind, exc_info=True)
    # векторы новым и переименованным — чтобы следующие сообщения к ним прикреплялись
    await embed_elements(await db.elements(cid, tid))
    return used


# --- 3. карта для мини-приложения --------------------------------------------------

async def render(cid: int, tid: int) -> dict:
    els = await db.elements(cid, tid, active_only=False)
    lk = await db.topic_links(cid, tid)
    by_el: dict[int, list[dict]] = {}
    for l in lk:
        by_el.setdefault(l["element_id"], []).append(l)

    def mids(eid):
        return [l["message_id"] for l in sorted(by_el.get(eid, []), key=lambda l: l["date"])]

    def authors(eid):
        return {l["author_id"] for l in by_el.get(eid, [])}

    active = [e for e in els if e["status"] == "active"]
    args_of: dict[int, list[dict]] = {}
    for e in active:
        if e["type"] == "argument":
            args_of.setdefault(e["parent_id"], []).append(e)
    positions, counted = [], set()
    for p in (e for e in active if e["type"] == "position"):
        backers = authors(p["id"])
        ids = mids(p["id"])
        for a in args_of.get(p["id"], []):
            if a["side"] == "for":   # кто приводит довод «за», тот за вариант
                backers |= authors(a["id"])
                ids += mids(a["id"])
        if not ids:
            continue
        counted |= backers
        pos = {"title": p["text"], "message_ids": sorted(set(ids)), "people": len(backers),
               "for": [], "against": []}
        for a in args_of.get(p["id"], []):
            if mids(a["id"]):
                pos["for" if a["side"] == "for" else "against"].append(
                    {"text": a["text"], "message_ids": mids(a["id"]), "fact": bool(a["fact"])})
        if p["poll_id"]:
            pos["poll"] = {"poll_id": p["poll_id"], "option": p["poll_option"]}
        positions.append(pos)
    # по регионам — со слов людей и только сводно (регион меньше REGION_MIN не показываем);
    # в темах, где регион не спрашивают, разбивки нет вовсе
    topic = await db.get_topic(cid, tid)
    if settings.region_mode(await db.get_chat(cid), topic) == "off":
        positions.sort(key=lambda p: -p["people"])
        return await _finish(cid, tid, topic, active, mids, positions, counted)
    who = {}
    for p in (e for e in active if e["type"] == "position"):
        b_ = authors(p["id"])
        for a in args_of.get(p["id"], []):
            if a["side"] == "for":
                b_ |= authors(a["id"])
        who[p["text"]] = b_
    reg = await db.regions_of(set().union(*who.values()) if who else set())
    for pos in positions:
        counts: dict[str, int] = {}
        unknown = 0
        for u in who.get(pos["title"], ()):
            if u not in reg:
                unknown += 1
            for r in reg.get(u, []):
                counts[r] = counts.get(r, 0) + 1
        pos["regions"] = [{"region": r, "people": n} for r, n in sorted(counts.items(), key=lambda x: -x[1])
                          if n >= config.REGION_MIN][:8]
        mc: dict[str, int] = {}
        for u in who.get(pos["title"], ()):
            for m in regions.macros(reg.get(u, [])):
                mc[m] = mc.get(m, 0) + 1
        pos["macros"] = [{"region": m, "people": mc[m]} for m in regions.MACROS if mc.get(m, 0) >= config.REGION_MIN]
        pos["regions_unknown"] = unknown
    positions.sort(key=lambda p: -p["people"])
    return await _finish(cid, tid, topic, active, mids, positions, counted)


async def _finish(cid, tid, topic, active, mids, positions, counted) -> dict:
    def plain(type_):
        return [{"text": e["text"], "message_ids": mids(e["id"])} for e in active if e["type"] == type_ and mids(e["id"])]

    questions = []
    for e in active:
        if e["type"] == "question" and mids(e["id"]):
            questions.append({"text": e["text"], "message_id": mids(e["id"])[0]})
    return {"summary": (topic or {}).get("summary") or "", "positions": positions, "cruxes": plain("crux"),
            "open_questions": questions, "conclusions": plain("conclusion"), "source": "ai",
            "participants": len(await db.topic_authors(cid, tid)), "with_position": len(counted)}
