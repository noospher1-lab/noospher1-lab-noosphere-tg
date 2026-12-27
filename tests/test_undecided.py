"""«Пока не определился»: отдельное состояние, вопрос вместо «почему», доводы с обеих сторон сразу. ИИ подменён."""

from test_cards import act, ai, cards
from test_chat import chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401


def brain(p):
    out = ai()(p)
    for m, r in zip(p["new"], out["messages"]):
        if m["text"].startswith("не знаю"):
            r["places"] = [{"new": "undecided"}]
            if "?" in m["text"]:
                r["places"].append({"new": "question", "text": m["text"].split(": ")[1]})
        about = (m["reply_to"] or {}).get("about")
        if about and next(e for e in p["map"] if e["id"] == about).get("undecided"):
            r["places"] = [{"new": "question", "text": m["text"]}]
    return out


def pos(s, text):
    return next(p for p in s["map"]["positions"] if p["text"] == text)


def test_undecided_gets_question_and_both_sides(chat):
    chat.box["place"] = brain
    say(chat, 0, "да: мои налоги"); settled(chat)
    m = say(chat, 1, "не знаю").json()["id"]
    [k] = cards(chat, 1)                                                # довод пока с одной стороны: не склоняем
    assert k["kind"] == "why" and k["lost"] and k["msg"]["id"] == m
    say(chat, 2, "нет: нет времени"); settled(chat)
    ks = cards(chat, 1)
    assert sorted((x["side"], x["text"]) for x in ks if x["kind"] == "against") == [("да", "мои налоги"), ("нет", "нет времени")]
    assert len(cards(chat, 1)) == 3                                     # повторный вход новых не приносит
    from app import cards as srv
    chat.portal.call(srv.init)
    assert len(cards(chat, 1)) == 3                                     # и перезапуск их не убирает
    say(chat, 1, "Кто проверит голоса?", parent_id=m, card=k["id"])
    s = settled(chat, 1)
    assert [q["text"] for q in s["map"]["questions"]] == ["Кто проверит голоса?"] and "why" not in [x["kind"] for x in s["cards"]]
    p = pos(s, "Пока не определился")
    assert p["undecided"] and p["people"] == 1 and not pos(s, "да")["undecided"]


def test_choosing_a_side_is_not_changing_mind(chat):
    chat.box["place"] = brain
    say(chat, 0, "да: мои налоги"); settled(chat)
    say(chat, 1, "не знаю: кто проверит?"); s = settled(chat, 1)
    assert s["cards"] == []                                             # уже сказал, что ему нужно узнать
    m = say(chat, 1, "да: доверяю людям").json()["id"]
    s = settled(chat, 1)
    assert people(s)["да"] == 2 and s["map"]["moved"] == 0 and not any("ask" in x for x in s["states"].values())
    assert pos(s, "да")["came"][0]["n"] == 1
    chat.post("/api/d/1/chat/detach", json={"id": m}, headers=H(chat.p[1]))     # поняли не так: снова не определился
    assert people(get(chat, 1)) == {"да": 1, "Пока не определился": 1}


def test_decided_who_doubts_is_asked_as_usual(chat):
    chat.box["place"] = brain
    say(chat, 0, "да: мои налоги"); settled(chat)
    say(chat, 0, "не знаю")
    s = settled(chat, 0)
    assert people(s)["да"] == 1 and any("ask" in x for x in s["states"].values())


def test_agree_with_one_side_and_take_from_list(chat):
    chat.box["place"] = brain
    say(chat, 0, "да: мои налоги"); say(chat, 2, "нет: нет времени"); settled(chat)
    say(chat, 1, "не знаю")
    k = next(x for x in cards(chat, 1) if x["text"] == "мои налоги")
    assert [m["text"] for m in k["moves"]] == ["да"]
    act(chat, 1, id=k["id"], act="agree", to=k["moves"][0]["id"])
    assert people(settled(chat, 1)) == {"да": 2, "нет": 1, "Пока не определился": 0}
    r = chat.get("/api/d/1/chat/more", headers=H(chat.p[2])).json()
    assert not r["undecided"]
    got = act(chat, 2, act="take", el=r["more"][0]["el"]).json()["card"]
    assert got["text"] == "мои налоги" and got["msg"]["id"]             # сразу можно отвечать
