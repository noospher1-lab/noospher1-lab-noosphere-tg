"""Карта как память: прикрепление, входящие, правки модели, рендер.
Модель эмбеддингов и вызовы ИИ подменены: проверяется логика сервера."""

import asyncio
import re

import numpy as np
import pytest

from app import ai, config, db, embed, mapper

CID, TID = -1001, 50


def fake_vec(text: str) -> np.ndarray:
    """Мешок слов: одинаковые фразы дают 1.0, с общими словами — меньше."""
    v = np.zeros(256, dtype=np.float32)
    for w in re.findall(r"\w+", text.lower()):
        if len(w) > 2:
            v[hash(w) % 256] += 1
    n = np.linalg.norm(v)
    return v / n if n else v


@pytest.fixture()
def env(tmp_path, monkeypatch):
    async def fake_embed(texts):
        return [fake_vec(t) for t in texts]
    monkeypatch.setattr(embed, "embed_texts", fake_embed)
    monkeypatch.setattr(config, "INBOX_MIN", 1)
    monkeypatch.setattr(config, "UPDATE_GAP", 0)
    monkeypatch.setattr(config, "DUP_SIM", 0.85)
    monkeypatch.setattr(config, "PLACE_SIM", 0.3)
    calls = {"update": [], "route": []}
    state = {"ops": [], "route": {}}

    async def fake_update(payload):
        calls["update"].append(payload)
        return {"summary": "сводка", "ops": state["ops"]}

    async def fake_route(items):
        calls["route"].append(items)
        return {it["id"]: state["route"].get(it["id"]) for it in items}
    monkeypatch.setattr(ai, "update", fake_update)
    monkeypatch.setattr(ai, "route", fake_route)
    loop = asyncio.new_event_loop()
    loop.run_until_complete(db.init(str(tmp_path / "m.db")))
    loop.run_until_complete(db.upsert_chat({"id": CID, "type": "supergroup", "title": "T", "is_forum": True}))
    loop.run_until_complete(db.ensure_topic(CID, TID, "Тема"))
    yield loop, calls, state
    loop.run_until_complete(db.close())
    loop.close()


async def put(mid, author, text, kind="argument", parent=None):
    await db.insert_message(CID, {"message_id": mid, "thread_id": TID, "parent_id": parent, "author_id": author,
                                  "author_name": f"u{author}", "text": text, "date": mid},
                            {"kind": kind, "relation": "none", "summary": ""}, ai_done=True)
    await db.set_map_state(CID, mid, "pending")


async def state_of(mid):
    return (await db.get_message(CID, mid))["map_state"]


def test_first_round_builds_map_from_inbox(env):
    loop, calls, st = env

    async def go():
        await put(1, 10, "Прекратить огонь по линии фронта сейчас")
        await put(2, 11, "Каждый день войны гибнут сотни людей")
        await put(3, 12, "Кто защитит людей в серой зоне?", kind="question")
        await put(4, 13, "Интересная мысль")
        await mapper.route_pass()   # карты ещё нет: всё во входящие
        assert {await state_of(i) for i in (1, 2, 3, 4)} == {"inbox"}
        st["ops"] = [
            {"op": "add_position", "ref": "p1", "text": "Прекращение огня по линии", "message_ids": [1]},
            {"op": "add_argument", "position": "p1", "side": "for", "text": "Каждый день гибнут люди", "message_ids": [2]},
            {"op": "add_question", "text": "Кто защитит серую зону?", "message_ids": [3]},
            {"op": "ignore", "message_ids": [4]},
            {"op": "add_position", "text": "Чужое сообщение", "message_ids": [999]},   # нет во входящих
            {"op": "add_argument", "position": 12345, "side": "for", "text": "x", "message_ids": [2]},  # нет варианта
            {"op": "drop_table", "message_ids": [1]},                                     # нет такой правки
        ]
        touched = await mapper.update_pass()
        assert touched == {(CID, TID)}
        els = await db.elements(CID, TID)
        assert sorted(e["type"] for e in els) == ["argument", "position", "question"]
        assert [await state_of(i) for i in (1, 2, 3, 4)] == ["linked", "linked", "linked", "ignored"]
        r = await mapper.render(CID, TID)
        assert r["summary"] == "сводка"
        p = r["positions"][0]
        assert p["title"] == "Прекращение огня по линии" and p["people"] == 2     # автор позиции + автор довода «за»
        assert p["for"][0]["message_ids"] == [2]
        assert r["open_questions"][0]["message_id"] == 3
        assert r["participants"] == 4 and r["with_position"] == 2
    loop.run_until_complete(go())


def test_repeat_links_without_model_and_new_facts_go_to_inbox(env):
    loop, calls, st = env

    async def go():
        await put(1, 10, "Прекращение огня по линии фронта")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_position", "text": "Прекращение огня по линии фронта", "message_ids": [1]}]
        await mapper.update_pass()
        n_updates = len(calls["update"])
        await put(5, 20, "Прекращение огня по линии фронта!")                    # повтор
        await put(6, 21, "Прекращение огня по линии фронта, 59% за это")          # новая цифра
        await put(7, 22, "Огня прекращение надо по фронту и ещё про переговоры")   # похоже, решает роутер
        pos_id = (await db.elements(CID, TID))[0]["id"]
        st["route"] = {7: pos_id}
        await mapper.route_pass()
        assert await state_of(5) == "linked" and await state_of(6) == "inbox" and await state_of(7) == "linked"
        assert calls["route"] and calls["route"][-1][0]["id"] == 7
        assert len(calls["update"]) == n_updates        # сильная модель на повторы не тратилась
        r = await mapper.render(CID, TID)
        assert r["positions"][0]["people"] == 3            # 10, 20, 22
    loop.run_until_complete(go())


def test_reply_to_open_question_goes_to_model_and_closes_it(env):
    loop, calls, st = env

    async def go():
        await put(1, 10, "Нужна ли виза в Намибию?", kind="question")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_question", "text": "Нужна ли виза в Намибию?", "message_ids": [1]}]
        await mapper.update_pass()
        qid = (await db.elements(CID, TID))[0]["id"]
        await put(2, 11, "Нужна, около 80 евро на въезде", kind="info", parent=1)
        await mapper.route_pass()
        assert await state_of(2) == "inbox"
        st["ops"] = [{"op": "close_question", "element_id": qid, "message_ids": [2]}]
        await mapper.update_pass()
        assert (await mapper.render(CID, TID))["open_questions"] == []
    loop.run_until_complete(go())


def test_merge_moves_supporters_and_many_replies_promote(env):
    loop, calls, st = env

    async def go():
        await put(1, 10, "Вариант А про гарантии")
        await put(2, 11, "Вариант Б про гарантии войсками")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_position", "ref": "a", "text": "А", "message_ids": [1]},
                     {"op": "add_position", "ref": "b", "text": "Б", "message_ids": [2]}]
        await mapper.update_pass()
        a, b = await db.elements(CID, TID)
        assert await mapper.apply_ops(CID, TID, [{"op": "merge", "from": a["id"], "into": b["id"]}],
                                      ai.CONSOLIDATE_OPS, set()) == set()
        r = await mapper.render(CID, TID)
        assert len(r["positions"]) == 1 and r["positions"][0]["people"] == 2
        for i, mid in enumerate((3, 4, 5)):   # три ответа на сообщение 2 — оно важное
            await put(mid, 30 + i, f"ответ номер {mid} по сути спора", parent=2)
        await mapper.route_pass()
        assert await state_of(2) == "inbox"
    loop.run_until_complete(go())


def test_without_embeddings_everything_goes_to_inbox(env, monkeypatch):
    loop, calls, st = env

    async def none(texts):
        return None
    monkeypatch.setattr(embed, "embed_texts", none)

    async def go():
        await put(1, 10, "Первый довод")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_position", "text": "Позиция", "message_ids": [1]}]
        await mapper.update_pass()
        await put(2, 11, "Позиция")
        await mapper.route_pass()
        assert await state_of(2) == "inbox"     # fail-open: дороже, но карта растёт
    loop.run_until_complete(go())


def test_positions_show_regions_only_above_threshold(env, monkeypatch):
    loop, calls, st = env
    monkeypatch.setattr(config, "REGION_MIN", 2)

    async def go():
        await db.set_topic_settings(CID, TID, {"regions": "optional"})
        for i, (uid, regs) in enumerate([(10, ["Одесская обл."]), (11, ["Одесская обл.", "Польша"]), (12, ["Львовская обл."])]):
            await db.set_regions(uid, regs)
            await put(1 + i, uid, f"довод номер {i} за прекращение огня")
        await put(4, 13, "без региона за прекращение огня")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_position", "text": "Прекращение огня", "message_ids": [1, 2, 3, 4]}]
        await mapper.update_pass()
        p = (await mapper.render(CID, TID))["positions"][0]
        assert p["regions"] == [{"region": "Одесская обл.", "people": 2}]   # Львов и Польша — по одному, скрыты
        assert p["regions_unknown"] == 1
    loop.run_until_complete(go())


def test_no_region_breakdown_where_regions_off(env):
    loop, calls, st = env

    async def go():
        for uid in (10, 11):
            await db.set_regions(uid, ["Одесская обл."])
        await put(1, 10, "довод за прекращение огня")
        await put(2, 11, "ещё довод за прекращение огня")
        await mapper.route_pass()
        st["ops"] = [{"op": "add_position", "text": "Прекращение огня", "message_ids": [1, 2]}]
        await mapper.update_pass()
        p = (await mapper.render(CID, TID))["positions"][0]
        assert p["people"] == 2 and "regions" not in p and "macros" not in p
    loop.run_until_complete(go())
