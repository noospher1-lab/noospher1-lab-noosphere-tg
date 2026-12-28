"""Общий чат: видимость, раскладка по карте, проверка перед отправкой, права. ИИ подменён."""

import asyncio
import time

import pytest

from test_dialog import H, client, get_pass, private, wait_round  # noqa: F401


@pytest.fixture()
def chat(client, monkeypatch):  # noqa: F811
    from app import config, facil
    monkeypatch.setattr(config, "CHAT_DEBOUNCE", 0.0)
    monkeypatch.setattr(config, "CHAT_WAIT", 3.0)
    monkeypatch.setattr(config, "CHAT_FIRST", False)     # первый ответ проверяется отдельно, ниже
    box = {"place": None, "hold": None, "calls": []}

    async def place(payload):
        box["calls"].append(payload)
        return box["place"](payload)

    async def check(text, **kw):
        box["asked"] = kw
        if isinstance(box["hold"], Exception):
            raise box["hold"]
        return box["hold"]

    monkeypatch.setattr(facil, "place_messages", place)
    monkeypatch.setattr(facil, "check_message", check)
    box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [{"new": "position", "text": m["text"]}]} for m in p["new"]]}
    private(client, "/new Т | Вопрос?")
    private(client, "/access 1 open")
    private(client, "/open 1")
    client.box = box
    client.p = [get_pass(client, 1, u) for u in (101, 102, 103)]
    return client


def say(c, who, text, **kw):
    return c.post("/api/d/1/chat", json={"text": text, **kw}, headers=H(c.p[who]))


def get(c, who=0, q=""):
    r = c.get("/api/d/1/chat" + q, headers=H(c.p[who]))
    assert r.status_code == 200, r.text
    return r.json()


def settled(c, who=0):
    from app import chat as srv
    for _ in range(200):
        if all(t.done() for t in srv._tasks.values()):       # раскладка закончена целиком, вместе с карточками
            s = get(c, who)
            if all(x["s"] != "pending" for x in s["states"].values()):
                return s
        time.sleep(0.02)
    raise AssertionError("не разложилось")


def test_new_dialog_is_chat_and_everyone_sees_messages(chat):
    assert chat.get("/api/d/1/info").json()["mode"] == "chat"
    a = say(chat, 0, "Хочу сам").json()["id"]
    say(chat, 1, "Отвечаю", parent_id=a)
    s = settled(chat, 2)
    assert [m["text"] for m in s["msgs"]] == ["Хочу сам", "Отвечаю"]
    assert s["msgs"][1]["reply"]["text"] == "Хочу сам"
    assert not any(m["mine"] for m in s["msgs"]) and get(chat, 0)["msgs"][0]["mine"]
    assert "pid" not in str(s) and chat.p[0].split(".")[0] not in str(s)
    assert chat.get("/api/d/1/chat").status_code == 401


def test_map_counts_people_not_messages(chat):
    say(chat, 0, "Решать самим")
    s = settled(chat)
    pos = s["map"]["positions"][0]["id"]
    chat.box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [
        {"element": pos}, {"new": "argument", "position": pos, "side": "against" if "нет" in m["text"] else "for", "text": m["text"]}]
        if "нет" not in m["text"] else [{"new": "argument", "position": pos, "side": "against", "text": m["text"]}]} for m in p["new"]]}
    for who, t in ((0, "повтор"), (1, "да потому"), (1, "и ещё"), (2, "нет времени")):
        assert "id" in say(chat, who, t).json()
        settled(chat)
    p = settled(chat)["map"]["positions"][0]
    assert p["people"] == 2                       # 0 и 1; возразивший в сторонники не попал
    assert len(p["for"]) == 3 and p["against"][0]["people"] == 1


def test_model_garbage_is_rejected(chat):
    chat.box["place"] = lambda p: {"messages": [
        {"id": 999, "places": [{"new": "position", "text": "чужое"}]},
        {"id": p["new"][0]["id"], "places": [{"element": 777}, {"new": "argument", "position": 5, "side": "for", "text": "x"},
                                             {"new": "position", "text": "  "}, "мусор"]}], "merge": [{"from": 1, "into": 2}, 5]}
    say(chat, 0, "что-то")
    s = settled(chat)
    assert s["map"]["positions"] == [] and list(s["states"].values())[0]["s"] == "ignored"


def test_refs_and_merge(chat):
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [
        {"new": "position", "ref": "p1", "text": "А"}, {"new": "argument", "position": "p1", "side": "for", "text": "потому"}]}]}
    say(chat, 0, "1")
    a = settled(chat)["map"]["positions"][0]["id"]
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [{"new": "position", "ref": "x", "text": "А бис"}]}],
                                   "merge": [{"from": "x", "into": a}]}
    say(chat, 1, "2")
    ps = settled(chat)["map"]["positions"]
    assert len(ps) == 1 and ps[0]["people"] == 2


def test_nothing_held_can_be_forced_but_insult_is_rechecked(chat):
    chat.box["hold"] = {"kind": "privacy", "why": "адрес", "fix": "у меня в районе"}
    assert say(chat, 0, "Живу на Садовой, 5").json()["held"]["fix"] == "у меня в районе"
    assert "held" in say(chat, 0, "Живу на Садовой, 5", force=True).json() and get(chat)["msgs"] == []
    chat.box["hold"] = {"kind": "insult", "why": "грубо", "fix": ""}
    assert "held" in say(chat, 0, "грубость").json()
    x = say(chat, 0, "грубость", force=True).json()
    assert x["held"]["again"] and chat.box["asked"]["again"] is True and get(chat)["msgs"] == []

    from app import facil
    was = facil.check_message

    async def softer(text, again=False, **kw):
        return None if again else await was(text, **kw)
    facil.check_message = softer          # модель посильнее оскорбления не нашла: сообщение выходит
    try:
        assert "id" in say(chat, 0, "грубость", force=True).json()
    finally:
        facil.check_message = was


def test_no_check_no_send(chat):
    chat.box["hold"] = RuntimeError("модель легла")
    r = say(chat, 0, "Живу на Садовой, 5")
    assert r.status_code == 503 and "Попробуйте позже" in r.json()["detail"] and get(chat)["msgs"] == []


def test_hand_edited_position_is_checked_too(chat):
    h = H(chat.p[0])
    chat.post("/api/d/1/say", json={"text": "Моя мысль"}, headers=h)
    d = chat.post("/api/d/1/summary", json={}, headers=h).json()
    chat.box["hold"] = {"kind": "privacy", "why": "адрес", "fix": ""}
    r = chat.post("/api/d/1/confirm", json={"id": d["id"], "theses": ["Живу на Садовой, 5"]}, headers=h)
    assert r.status_code == 422 and get(chat)["msgs"] == []


def test_detach_only_own_and_hide(chat):
    mid = say(chat, 0, "Мысль").json()["id"]
    assert settled(chat)["map"]["positions"]
    assert chat.post("/api/d/1/chat/detach", json={"id": mid}, headers=H(chat.p[1])).status_code == 403
    assert chat.post("/api/d/1/chat/detach", json={"id": mid}, headers=H(chat.p[0])).status_code == 200
    s = get(chat)
    assert s["map"]["positions"] == [] and s["msgs"][0]["text"] == "Мысль"
    bad = say(chat, 1, "спам").json()["id"]
    settled(chat)
    private(chat, f"/hide 1 {bad}")
    s = get(chat)
    assert "спам" not in str(s) and s["map"]["positions"] == []


def test_long_poll_returns_new_message(chat):
    v = get(chat)["v"]
    t = time.time()
    assert get(chat, 0, f"?v={v}&after=0") == {"v": v, "same": True} and time.time() - t >= 2.9
    mid = say(chat, 1, "новое").json()["id"]
    t = time.time()
    r = get(chat, 0, f"?v={v}&after=0")
    assert [m["id"] for m in r["msgs"]] == [mid] and time.time() - t < 1


def test_failed_model_keeps_message_pending_and_retries(chat, monkeypatch):
    from app import chat as mod
    n = []

    def boom(p):
        n.append(1)
        raise RuntimeError("нет ответа")
    chat.box["place"] = boom
    real = asyncio.sleep
    monkeypatch.setattr(mod.asyncio, "sleep", lambda s: real(0))
    say(chat, 0, "важное")
    for _ in range(100):
        if len(n) >= 4:
            break
        time.sleep(0.02)
    assert list(get(chat)["states"].values())[0]["s"] == "pending"
    chat.box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [{"new": "position", "text": "есть"}]} for m in p["new"]]}
    get(chat)
    assert settled(chat)["map"]["positions"][0]["text"] == "есть"


def test_limits_closed_and_commands(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 2)
    say(chat, 0, "1"); say(chat, 0, "2")
    assert say(chat, 0, "3").status_code == 429
    assert say(chat, 1, "x" * 1501).status_code == 413
    assert "раундов нет" in private(chat, "/round 1")[0]["text"]
    private(chat, "/finish 1")
    assert say(chat, 1, "поздно").status_code == 409 and get(chat, 1)["closed"]


def test_position_from_facilitator_lands_in_chat(chat):
    h = H(chat.p[0])
    chat.post("/api/d/1/start", headers=h)
    chat.post("/api/d/1/say", json={"text": "Моя мысль"}, headers=h)
    d = chat.post("/api/d/1/summary", json={}, headers=h).json()
    assert chat.post("/api/d/1/confirm", json={"id": d["id"]}, headers=h).status_code == 200
    s = settled(chat, 1)
    assert s["msgs"][0]["via_ai"] and s["map"]["positions"]


def test_rounds_mode_has_no_chat(chat):
    private(chat, "/mode 1 rounds")
    assert chat.get("/api/d/1/chat", headers=H(chat.p[0])).status_code == 409


def test_old_database_gets_mode_column(tmp_path):
    from app import db, dialog_db as ddb

    async def go():
        await db.init(str(tmp_path / "old.db"))
        await ddb._c().executescript(ddb.SCHEMA.replace(
            "    mode         TEXT NOT NULL DEFAULT 'rounds',  -- chat: общий чат | rounds: раунды с карточками\n", ""))
        await ddb._run("INSERT INTO d_dialogs (title, question, key_pem, key_n, created_at) VALUES ('т','в','','1',1)")
        await ddb.init()
        assert (await ddb.get_dialog(1))["mode"] == "rounds"
        await db.close()
    asyncio.run(go())


def test_nothing_is_visible_before_own_answer(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_FIRST", True)
    assert get(chat, 0) == {"gate": True, "answered": 0}
    secret = "Хочу решать сам, потому что живу здесь"
    a = say(chat, 0, secret).json()["id"]
    settled(chat, 0)
    for q in ("", "?v=1&after=0", "?before=999", "?first=1&v=5"):
        assert get(chat, 1, q) == {"gate": True, "answered": 1}
    assert "живу здесь" not in chat.get("/api/d/1/me", headers=H(chat.p[1])).text
    assert "живу здесь" not in chat.get("/api/d/1/map", headers=H(chat.p[1])).text
    assert say(chat, 1, "Отвечаю на чужое сообщение сразу", parent_id=a).status_code == 403
    assert say(chat, 1, "да").status_code == 400
    b = say(chat, 1, "Пусть решают специалисты, мне некогда").json()["id"]
    s = settled(chat, 1)
    assert [m["id"] for m in s["msgs"]] == [a, b] and all(m["first"] for m in s["msgs"])
    say(chat, 1, "да", parent_id=a)
    assert [m["first"] for m in settled(chat, 1)["msgs"]] == [True, True, False]


def test_held_first_answer_does_not_open_chat(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_FIRST", True)
    chat.box["hold"] = {"kind": "privacy", "why": "имя", "fix": "без имени"}
    assert "held" in say(chat, 0, "Я Иван Петров и хочу решать сам").json()
    assert get(chat, 0)["gate"]


def test_position_from_facilitator_opens_chat(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_FIRST", True)
    h = H(chat.p[0])
    chat.post("/api/d/1/start", headers=h)
    chat.post("/api/d/1/say", json={"text": "Моя мысль"}, headers=h)
    assert get(chat, 0)["gate"]
    d = chat.post("/api/d/1/summary", json={}, headers=h).json()
    chat.post("/api/d/1/confirm", json={"id": d["id"]}, headers=h)
    assert get(chat, 0)["msgs"][0]["first"]


def test_closed_chat_is_readable_without_answer(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_FIRST", True)
    say(chat, 0, "Хочу решать сам, потому что живу здесь")
    private(chat, "/finish 1")
    assert get(chat, 1)["closed"]


def test_ai_talk_before_chat_keeps_answer_private(chat, monkeypatch):
    from app import config, facil
    monkeypatch.setattr(config, "CHAT_FIRST", True)
    seen = []
    real = facil.facilitate

    async def spy(d, history, previous):
        seen.append((d.get("before_chat"), [t["role"] for t in history]))
        return await real(d, history, previous)
    monkeypatch.setattr(facil, "facilitate", spy)
    h = H(chat.p[0])
    r = chat.post("/api/d/1/say", json={"text": "Хотел бы, но не знаю как"}, headers=h)     # без /start: первым говорит человек
    assert r.status_code == 200 and seen == [(True, ["user"])]
    say(chat, 1, "Пусть решают специалисты, мне некогда")
    assert "не знаю как" not in str(settled(chat, 1)) and get(chat, 0)["gate"]
    d = chat.post("/api/d/1/summary", json={}, headers=h).json()
    chat.post("/api/d/1/confirm", json={"id": d["id"]}, headers=h)
    assert len(get(chat, 0)["msgs"]) == 2
    chat.post("/api/d/1/say", json={"text": "ещё"}, headers=h)
    assert seen[-1][0] is False


def test_only_fixed_instruction_is_cached():
    from app import facil
    blocks = facil._system(facil.before_chat_prompt())
    assert "cache_control" in blocks[0] and "cache_control" not in blocks[1]
    assert facil._system(facil.before_chat_prompt())[0] == blocks[0] and "Швейцария" in blocks[1]["text"]
    assert len(facil._system(facil.SYSTEM_PLACE)) == 1


def test_prompt_choice(monkeypatch):
    from app import facil
    got = []

    async def ask(system, messages, max_tokens, model=None, what="", **kw):
        got.append(system)
        return {"reply": "ок", "ready": True}
    monkeypatch.setattr(facil, "_ask", ask)
    for flag in (True, False):
        asyncio.run(facil.facilitate({"question": "?", "before_chat": flag}, [{"role": "user", "text": "а"}], None))
    assert "СПРАВКА" in got[0] and "СПРАВКА" not in got[1]
    assert all(w in got[0] for w in facil.WAYS)
    last = {facil.before_chat_prompt().rsplit("\n- ", 1)[1] for _ in range(200)}
    assert len(last) == len(facil.WAYS)      # последним бывает любой вариант


# --- одна позиция на человека ----------------------------------------------------------

def by_text(p):
    """«да…» и «нет…» — позиции, «потому: X» — довод за «Нет», остальное пусто."""
    ids = {e["text"]: e["id"] for e in p["map"]}
    out = []
    for m in p["new"]:
        t, places = m["text"].lower(), []
        for w, name in (("да", "Да"), ("нет", "Нет")):
            if t.startswith(w) and not m.get("position_unchanged"):
                places = [{"element": ids[name]} if name in ids else {"new": "position", "ref": name, "text": name}]
                if "потому" in t:
                    places.append({"new": "argument", "position": ids.get(name, name), "side": "for", "text": m["text"].split(": ")[1]})
        if m.get("position_unchanged"):
            places = [{"new": "argument", "position": m["position_now"], "side": "against", "text": m["text"]},
                      {"new": "position", "text": "лишняя"}]
        out.append({"id": m["id"], "places": places})
    return {"messages": out}


def people(s):
    return {p["text"]: p["people"] for p in s["map"]["positions"]}


def ask_of(s):
    return next((x["ask"] for x in s["states"].values() if "ask" in x), None)


def shift(c, who, sid, yes):
    return c.post("/api/d/1/chat/shift", json={"id": sid, "yes": yes}, headers=H(c.p[who]))


def test_change_of_mind_needs_consent(chat):
    chat.box["place"] = by_text
    say(chat, 1, "нет, потому: некогда"); settled(chat)
    say(chat, 0, "да, потому: мои налоги"); settled(chat)
    say(chat, 0, "нет, вообще против")
    s = settled(chat, 0)
    assert people(s) == {"Да": 1, "Нет": 1} and s["map"]["moved"] == 0
    a = ask_of(s)
    assert (a["stage"], a["from"], a["to"]) == ("ask", "Да", "Нет")
    assert ask_of(settled(chat, 1)) is None                       # другим вопрос не виден
    assert shift(chat, 1, a["id"], True).status_code == 404       # и ответить за другого нельзя
    assert shift(chat, 0, a["id"], True).status_code == 200
    assert shift(chat, 0, a["id"], True).status_code == 409
    s = settled(chat, 0)
    pos = {p["text"]: p for p in s["map"]["positions"]}
    assert people(s) == {"Да": 0, "Нет": 2} and s["map"]["moved"] == 1
    assert pos["Нет"]["came"] == [{"id": pos["Да"]["id"], "n": 1}] and pos["Да"]["left"] == [{"id": pos["Нет"]["id"], "n": 1}]
    assert pos["Да"]["for"][0]["text"] == "мои налоги" and pos["Да"]["for"][0]["people"] == 0
    # причина и довод, который убедил
    arg = pos["Нет"]["for"][0]["id"]
    assert ask_of(s)["stage"] == "why"
    r = chat.post("/api/d/1/chat/why", json={"id": a["id"], "reason": "правда некогда", "convinced": arg}, headers=H(chat.p[0]))
    assert r.status_code == 200
    s = settled(chat, 1)
    no = {p["text"]: p for p in s["map"]["positions"]}["Нет"]
    assert no["reasons"][0]["text"] == "правда некогда" and no["for"][0]["convinced"] == 1
    assert "nick" not in str(s["map"])                            # на карте только числа
    # у того, кто ещё не выбрал позицию, чужих переходов нет
    fresh = get(chat, 2)["map"]
    assert fresh["moved"] == 0 and "правда некогда" not in str(fresh)
    # вернулся обратно — передумавшим не считается, довод снова его
    say(chat, 0, "да, всё-таки"); s = settled(chat, 0)
    shift(chat, 0, ask_of(s)["id"], True)
    s = settled(chat, 0)
    assert people(s) == {"Да": 1, "Нет": 1} and s["map"]["moved"] == 0
    assert {p["text"]: p for p in s["map"]["positions"]}["Да"]["for"][0]["people"] == 1


def test_against_marks_who_moved_and_who_stays_inside(chat):
    chat.box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [
        {"new": "position", "text": m["text"].split(",")[0]}] if not m["text"].startswith("против") else
        [{"new": "argument", "position": yes, "side": "against", "text": m["text"]}]} for m in p["new"]]}
    against = lambda s: {a["text"]: a for q in s["map"]["positions"] if q["text"] == "Да" for a in q["against"]}  # noqa: E731
    say(chat, 0, "Да"); s = settled(chat)
    yes = s["map"]["positions"][0]["id"]
    say(chat, 0, "против, но сам за"); settled(chat)
    say(chat, 1, "Нет"); settled(chat, 1)
    say(chat, 1, "против, ведь я в «Нет»"); s = settled(chat, 1)
    a = against(s)
    assert a["против, но сам за"]["inside"] == 1 and "inside" not in a["против, ведь я в «Нет»"]
    say(chat, 1, "Да, передумал"); s = settled(chat, 1)
    assert shift(chat, 1, ask_of(s)["id"], True).status_code == 200
    a = against(settled(chat, 1))["против, ведь я в «Нет»"]
    assert a["people"] == 0 and a["gave"] == [{"to": yes, "won": False, "n": 1}] and "inside" not in a
    assert "inside" not in str(get(chat, 2)["map"])          # кто ещё не ответил, чужих позиций не видит


def test_old_page_private_reason_is_not_stored(chat):
    chat.box["place"] = by_text
    say(chat, 0, "да"); settled(chat); say(chat, 0, "нет")
    a = ask_of(settled(chat, 0)); shift(chat, 0, a["id"], True)
    chat.post("/api/d/1/chat/why", json={"id": a["id"], "reason": "личное", "public": False}, headers=H(chat.p[0]))
    assert "личное" not in str(settled(chat, 0)["map"]) and ask_of(settled(chat, 0)) is None
    from app import dialog_db as ddb
    assert "личное" not in str(chat.portal.call(ddb._all, "SELECT * FROM d_chat_shift"))


def test_refusal_keeps_position_and_makes_argument(chat):
    chat.box["place"] = by_text
    say(chat, 0, "да"); settled(chat); say(chat, 0, "нет времени у людей")
    a = ask_of(settled(chat, 0))
    assert shift(chat, 0, a["id"], False).status_code == 200
    s = settled(chat, 0)
    assert people(s) == {"Да": 1} and ask_of(s) is None
    assert s["map"]["positions"][0]["against"][0]["text"] == "нет времени у людей"


def test_detach_removes_position_or_one_thought(chat):
    chat.box["place"] = by_text
    a = say(chat, 0, "да, потому: налоги").json()["id"]
    s = settled(chat, 0)
    els = s["states"][str(a)]["els"]
    assert len(els) == 2
    chat.post("/api/d/1/chat/detach", json={"id": a, "el": els[1]}, headers=H(chat.p[0]))
    s = get(chat, 0)
    assert s["states"][str(a)]["els"] == [els[0]] and people(s) == {"Да": 1} and s["map"]["positions"][0]["for"] == []
    say(chat, 0, "нет"); assert ask_of(settled(chat, 0))
    chat.post("/api/d/1/chat/detach", json={"id": a}, headers=H(chat.p[0]))
    s = settled(chat, 0)
    assert people(s) == {"Нет": 1} and ask_of(s) is None          # спрашивать больше не о чем


def test_argument_under_question_survives(chat):
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [{"new": "question", "text": "Как быть с властью?"}]}]}
    say(chat, 0, "как быть с властью?")
    q = settled(chat)["map"]["questions"][0]["id"]
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [
        {"element": q}, {"new": "argument", "question": q, "text": "У них танки"}]}]}
    m = say(chat, 1, "Как быть с властью? У них танки").json()["id"]
    s = settled(chat, 1)
    assert len(s["map"]["questions"]) == 1 and s["map"]["questions"][0]["about"][0]["text"] == "У них танки"
    assert len(s["states"][str(m)]["els"]) == 2


def test_old_chat_gets_one_position_after_update(chat):
    """База с прошлой версии: человек стоял в двух позициях сразу."""
    from app import dialog_db as ddb, stance
    chat.box["place"] = by_text
    say(chat, 0, "да"); settled(chat); say(chat, 0, "нет"); settled(chat)

    async def go():
        await ddb._run("DELETE FROM d_chat_stance"); await ddb._run("DELETE FROM d_chat_shift")
        await stance.init()
        await stance.init()
    chat.portal.call(go)
    s = get(chat, 0)
    assert people(s) == {"Да": 1} and ask_of(s)["to"] == "Нет"


def test_plain_start_opens_current_dialog(chat):
    out = private(chat, "/start", uid=555)[0]
    assert "Вопрос?" in out["text"] and out["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].endswith("/dialog?d=1")
    assert "группу" in private(chat, "/group", uid=555)[0]["text"]
    private(chat, "/access 1 invite")
    assert "код" in private(chat, "/start", uid=555)[0]["text"]
    private(chat, "/finish 1")
    assert "группу" in private(chat, "/start", uid=555)[0]["text"]


def test_reply_to_part_is_verbatim(chat):
    chat.box["place"] = lambda p: {"messages": []}
    a = say(chat, 0, "Налоги растут.\nА дороги (всё) хуже").json()["id"]
    r = say(chat, 1, "Это неправда", parent_id=a, quote="растут. А дороги (всё)")
    assert r.status_code == 200
    s = settled(chat, 2)
    assert s["msgs"][1]["reply"]["part"] and s["msgs"][1]["reply"]["text"] == "растут.\nА дороги (всё)"
    assert chat.box["calls"][-1]["new"][-1]["reply_to"]["quote"] == "растут.\nА дороги (всё)"
    for bad in ("Налоги падают", ".*", "x" * 301):
        assert say(chat, 1, "Нет", parent_id=a, quote=bad).status_code in (400, 413)
    assert say(chat, 1, "Нет", quote="Налоги").status_code == 400        # цитата без сообщения
    private(chat, f"/hide 1 {a}")
    assert "дороги" not in str(get(chat, 2)["msgs"])                     # скрыли исходное — пропала и цитата
    assert say(chat, 1, "Нет", parent_id=a, quote="Налоги").status_code == 400


def test_objection_stands_under_argument(chat):
    chat.box["place"] = by_text
    say(chat, 0, "да, потому: налоги выросли вдвое"); s = settled(chat)
    arg = s["map"]["positions"][0]["for"][0]["id"]
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [
        {"new": "argument", "argument": arg, "side": "false", "text": "Выросли на 10%"},
        {"new": "argument", "argument": arg, "side": "чушь", "text": "Есть сомнение"}]}]}
    say(chat, 1, "Неправда, на 10%")
    s = settled(chat)
    assert people(s) == {"Да": 1}                                         # возражение позицию не меняет
    assert [(o["side"], o["text"]) for o in s["map"]["positions"][0]["for"][0]["objections"]] == \
        [("false", "Выросли на 10%"), ("doubt", "Есть сомнение")]
    chat.box["place"] = lambda p: {"messages": []}
    say(chat, 2, "ещё"); settled(chat)
    assert {"id": s["map"]["positions"][0]["for"][0]["objections"][0]["id"], "type": "argument", "text": "Выросли на 10%",
            "argument": arg, "side": "false"} in chat.box["calls"][-1]["map"]


def test_taken_off_thought_can_be_put_back(chat):
    from app import chat as srv, dialog_db as ddb
    chat.box["place"] = by_text
    m = say(chat, 0, "нет, потому: некогда").json()["id"]
    before = people(settled(chat))
    chat.post("/api/d/1/chat/detach", json={"id": m}, headers=H(chat.p[0]))
    s = get(chat, 0)
    assert s["msgs"][0]["text"] == "нет, потому: некогда" and s["map"]["positions"] == []
    off = s["states"][str(m)]["off"]
    assert [o["text"] for o in off] == ["Нет", "некогда"]
    say(chat, 1, "да"); settled(chat, 1)
    assert "off" not in get(chat, 1)["states"][str(m)]                  # чужое снятое не видно
    back = lambda who, el: chat.post("/api/d/1/chat/restore", json={"id": m, "el": el}, headers=H(chat.p[who])).status_code
    assert back(1, off[0]["id"]) == 404 and back(0, 999) == 404
    chat.portal.call(ddb._run, "DELETE FROM d_chat_off")                # снято до обновления: помнит журнал
    chat.portal.call(srv.init)
    assert [o["text"] for o in get(chat, 0)["states"][str(m)]["off"]] == ["Нет", "некогда"]
    assert back(0, off[0]["id"]) == 200 and back(0, off[1]["id"]) == 200 and back(0, off[1]["id"]) == 404
    s = get(chat, 0)
    assert people(s) == dict(before, Да=1) and "off" not in s["states"][str(m)]


def test_author_cannot_bring_hidden_message_back(chat):
    m = say(chat, 0, "Живу на Садовой").json()["id"]; settled(chat)
    private(chat, f"/hide 1 {m}")
    assert chat.post("/api/d/1/chat/detach", json={"id": m}, headers=H(chat.p[0])).status_code == 409
    assert "Садовой" not in str(get(chat))
