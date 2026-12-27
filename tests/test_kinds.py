"""Виды мыслей: предложение, проблема, пример, условие. И раскладка заново по новым правилам. ИИ подменён."""

import time

from test_chat import chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401

TEXT = "Да, хочу сам. Пример: порог упрощёнки снизили. Предприятие не продать без НДС. Предложение: исключение для разовых продаж"
OLD = [{"new": "position", "ref": "p", "text": "Да"},
       *({"new": "argument", "position": "p", "side": "for", "text": t} for t in ("Пример: порог снизили", "Не продать без НДС", "Предлагаю исключение"))]
NEW = [{"new": "argument", "position": None, "side": "example", "text": "Порог упрощёнки снизили"},
       {"new": "proposal", "ref": "r", "text": "Исключение для разовых продаж"},
       {"new": "argument", "proposal": "r", "side": "problem", "text": "Предприятие не продать без НДС"}]


def give(places, seen=None):
    def f(p):
        if seen is not None:
            seen.append(p)
        ids = {e["text"]: e["id"] for e in p["map"]}
        return {"messages": [{"id": m["id"], "places": [{**x, "position": ids["Да"]} if x.get("position", 0) is None else
                              {"element": ids[x["same"]]} if "same" in x else
                              {**x, "proposal": ids[x["proposal"]]} if x.get("proposal") in ids else x for x in places]} for m in p["new"]]}
    return f


def els(s, who):
    m = s["map"]
    return [a["text"] for p in m["positions"] for a in p["for"]], [e["text"] for p in m["positions"] for e in p["examples"]], m["proposals"]


def resort(c, arg="1", uid=None):
    from app import main
    sent = []

    async def doc(chat_id, name, data, caption="", mime=""):
        sent.append((data.decode(), caption))
    main.state["bot"].send_document = doc
    out = private(c, f"/resort {arg}", **({"uid": uid} if uid else {}))
    for _ in range(100):
        if sent or uid:
            break
        time.sleep(0.02)
    return sent, out


def test_old_wrong_places_move_by_new_rules(chat):
    chat.box["place"] = give(OLD)
    say(chat, 0, TEXT); s = settled(chat)
    assert len(els(s, 0)[0]) == 3
    seen = []
    chat.box["place"] = give([{"same": "Да"}] + NEW, seen)
    assert resort(chat, uid=555)[0] == [] and not seen                  # чужому нельзя
    sent, _ = resort(chat)
    assert [e["text"] for e in seen[0]["map"]] == ["Да"]                # прежних доводов ИИ не видит: они бы его сбили
    s = settled(chat, 0)
    args, examples, [pr] = els(s, 0)
    assert args == [] and examples == ["Порог упрощёнки снизили"] and people(s) == {"Да": 1}
    assert (pr["text"], pr["people"], [x["text"] for x in pr["problem"]]) == ("Исключение для разовых продаж", 1, ["Предприятие не продать без НДС"])
    assert s["msgs"][0]["text"] == TEXT and not any("ask" in x for x in s["states"].values()) and s["cards"] == []
    assert "предложение: «Исключение для разовых продаж»" in sent[0][0] and "Разложено заново: 1" in sent[0][1]


def test_failed_resort_leaves_map_alone(chat):
    chat.box["place"] = give(OLD)
    say(chat, 0, TEXT); before = settled(chat)["map"]
    chat.box["place"] = lambda p: {}
    private(chat, "/resort 1")
    time.sleep(0.5)
    assert get(chat)["map"] == before and get(chat)["states"]["1"]["s"] == "linked"


def test_resort_keeps_own_choice_and_taken_off(chat):
    chat.box["place"] = give([{"new": "position", "ref": "p", "text": "Нет"}])
    say(chat, 0, "нет"); settled(chat)
    chat.box["place"] = give(OLD)
    say(chat, 0, TEXT)
    a = next(x["ask"] for x in settled(chat, 0)["states"].values() if "ask" in x)
    chat.post("/api/d/1/chat/shift", json={"id": a["id"], "yes": True, "changed": True, "answer": "yes"}, headers=H(chat.p[0]))
    now = people(get(chat, 0))
    bad = next(p for p in get(chat, 0)["map"]["positions"] if p["text"] == "Да")["for"][0]
    chat.post("/api/d/1/chat/detach", json={"id": 2, "el": bad["id"]}, headers=H(chat.p[0]))
    old = give([{"new": "position", "ref": "p", "text": "Нет"}])
    chat.box["place"] = lambda p: {"messages": [old({**p, "new": p["new"][:1]})["messages"][0], give([{"same": "Да"}, *OLD[1:]])({**p, "new": p["new"][1:]})["messages"][0]]}
    chat.portal.call(__import__("app.chat", fromlist=["x"]).resort, 1)
    s = get(chat, 0)
    assert people(s) == now and [x for x in s["states"].values() if "ask" in x and x["ask"]["stage"] == "ask"] == []
    assert s["states"]["2"]["off"][0]["text"] == bad["text"] and bad["id"] not in s["states"]["2"]["els"]


def test_proposal_does_not_touch_position_and_author_hears_objection(chat):
    chat.box["place"] = give([{"new": "proposal", "ref": "r", "text": "Голосовать домом"}, {"new": "argument", "proposal": "r", "side": "for", "text": "Так честнее"}])
    say(chat, 0, "Предлагаю голосовать домом, так честнее"); s = settled(chat, 0)
    assert s["map"]["positions"] == [] and s["cards"] == []              # довод за предложение — не позиция
    pid = s["map"]["proposals"][0]["id"]
    chat.box["place"] = give([{"new": "argument", "proposal": pid, "side": "if", "text": "Если придёт половина"},
                              {"new": "argument", "proposal": pid, "side": "against", "text": "Дом не соберётся"}])
    say(chat, 1, "Не соберутся", parent_id=1); s = settled(chat, 0)
    p = s["map"]["proposals"][0]
    assert [a["text"] for a in p["if"] + p["against"]] == ["Если придёт половина", "Дом не соберётся"] and p["people"] == 1
    assert [k["kind"] for k in s["cards"]] == ["reply"]
    chat.box["place"] = give([{"element": pid}])
    say(chat, 2, "поддерживаю", parent_id=1)
    assert settled(chat)["map"]["proposals"][0]["people"] == 2


def test_condition_and_example_are_not_reasons_against(chat):
    chat.box["place"] = give([{"new": "position", "ref": "p", "text": "Да"}, {"new": "argument", "position": "p", "side": "if", "text": "Если проверят паспорт"}])
    say(chat, 0, "Да, если проверят паспорт"); s = settled(chat, 0)
    assert s["cards"] == [] and s["map"]["positions"][0]["if"][0]["text"] == "Если проверят паспорт"     # условие назвал — «почему» не спрашиваем
    chat.box["place"] = give([{"new": "position", "ref": "q", "text": "Нет"}, {"new": "argument", "ref": "a", "position": "q", "side": "for", "text": "Обманут"},
                              {"new": "argument", "argument": "a", "side": "example", "text": "Как в 2020"}])
    say(chat, 1, "Нет, обманут, как в 2020"); s = settled(chat, 0)
    a = next(p for p in s["map"]["positions"] if p["text"] == "Нет")["for"][0]
    assert [e["text"] for e in a["examples"]] == ["Как в 2020"] and a["objections"] == []
    assert [x["text"] for x in chat.get("/api/d/1/chat/more", headers=H(chat.p[0])).json()["more"]] == ["Обманут"]
