"""«Ждут вашего ответа»: кого с кем сводим и что делают кнопки. ИИ подменён."""

from test_chat import chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401


def ai(bring=None):
    """«да: довод», «нет: довод», «вопрос: текст». Ответ на карточку — возражение под тем доводом, о котором она."""
    def f(p):
        ids, out = {e["text"]: e["id"] for e in p["map"]}, []
        for m in p["new"]:
            w, _, arg = m["text"].partition(": ")
            about, places = (m["reply_to"] or {}).get("about"), []
            if about:
                q = next(e for e in p["map"] if e["id"] == about)["type"] == "question"
                places = [{"new": "argument", "question" if q else "argument": about, "side": "doubt", "text": m["text"]}]
            elif w in ("да", "нет"):
                places = [{"element": ids[w]} if w in ids else {"new": "position", "ref": w, "text": w}]
                if arg:
                    places.append({"new": "argument", "position": ids.get(w, w), "side": "for", "text": arg})
            elif w == "вопрос":
                places = [{"new": "question", "text": arg}]
            out.append({"id": m["id"], "places": places, "bring": ids.get(bring)})
        return {"messages": out}
    return f


def cards(c, who):
    settled(c, who)
    return get(c, who)["cards"]


def act(c, who, **b):
    return c.post("/api/d/1/chat/card", json=b, headers=H(c.p[who]))


def start(c):
    c.box["place"] = ai()
    say(c, 1, "нет: нет времени"); settled(c)
    say(c, 0, "да: мои налоги"); settled(c)


def test_newcomer_meets_other_side_and_talk_goes_on_between_people(chat):
    start(chat)
    [k] = cards(chat, 0)
    assert (k["kind"], k["text"], k["msg"]["text"]) == ("against", "нет времени", "нет: нет времени") and k["at"] == 2
    assert cards(chat, 2) == []                                        # чужих карточек не видно
    m = say(chat, 0, "Время найдётся", parent_id=k["msg"]["id"], card=k["id"]).json()["id"]
    assert cards(chat, 0) == []
    assert chat.box["calls"][-1]["new"][0]["reply_to"]["about"] == k["el"]
    no = next(p for p in settled(chat)["map"]["positions"] if p["text"] == "нет")
    assert no["for"][0]["objections"][0]["text"] == "Время найдётся"
    r = next(x for x in cards(chat, 1) if x["kind"] == "reply")        # автору довода пришёл ответ
    assert r["msg"]["id"] == m
    assert chat.get("/api/d/1/chat/more", headers=H(chat.p[1])).json()["more"] == []      # второй раз то же не предлагаем
    say(chat, 1, "Откуда?", parent_id=m); settled(chat)                # ответил прямо в чате, без карточки
    assert not [x for x in cards(chat, 1) if x["kind"] == "reply"]


def test_first_comer_gets_card_when_returns(chat):
    start(chat)
    assert [k["text"] for k in cards(chat, 1)] == ["мои налоги"]


def test_ai_pick_is_checked(chat):
    start(chat)
    act(chat, 0, id=cards(chat, 0)[0]["id"], act="skip")
    chat.box["place"] = ai(bring="мои налоги")                          # свой же довод
    say(chat, 0, "да: ещё довод")
    assert cards(chat, 0) == []
    chat.box["place"] = ai(bring="нет времени")                         # уже приносили и пропущено
    say(chat, 0, "да: и ещё")
    assert cards(chat, 0) == []
    chat.box["place"] = ai()
    say(chat, 2, "нет: людьми легко управлять"); settled(chat, 2)
    chat.box["place"] = ai(bring="людьми легко управлять")
    n = say(chat, 0, "да: люди умнее").json()["id"]
    assert [(k["text"], k["at"]) for k in cards(chat, 0)] == [("людьми легко управлять", n)]


def test_cards_do_not_block_and_later_keeps(chat):
    start(chat)
    a = cards(chat, 0)[0]
    assert act(chat, 0, id=a["id"], act="later").status_code == 200
    say(chat, 2, "нет: людьми легко управлять"); settled(chat)
    chat.box["place"] = ai(bring="людьми легко управлять")
    say(chat, 0, "да: люди умнее")
    assert [(k["text"], k["status"]) for k in cards(chat, 0)] == [("нет времени", "later"), ("людьми легко управлять", "new")]
    # пока человек думал, на довод ответил кто-то ещё
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [
        {"new": "argument", "argument": a["el"], "side": "false", "text": "Время есть"}]}]}
    say(chat, 2, "x")
    assert cards(chat, 0)[0]["answers"] == ["Время есть"]
    assert act(chat, 1, id=a["id"], act="skip").status_code == 409      # чужая карточка


def test_agree_partly_and_fully(chat):
    start(chat)
    k = cards(chat, 0)[0]
    assert [m["text"] for m in k["moves"]] == ["нет"]
    assert act(chat, 0, id=k["id"], act="agree", to=999).status_code == 409
    act(chat, 0, id=k["id"], act="agree")
    s = settled(chat, 0)
    assert people(s) == {"нет": 1, "да": 1}                             # позиция прежняя, подпись под доводом есть
    assert next(p for p in s["map"]["positions"] if p["text"] == "нет")["for"][0]["people"] == 2
    k = cards(chat, 1)[0]
    act(chat, 1, id=k["id"], act="agree", to=k["moves"][0]["id"])
    s = settled(chat, 1)
    assert people(s) == {"нет": 0, "да": 2} and s["map"]["moved"] == 1
    yes = next(p for p in s["map"]["positions"] if p["text"] == "да")
    assert yes["for"][0]["people"] == 2 and yes["for"][0]["convinced"] == 1
    a = next(x["ask"] for x in s["states"].values() if "ask" in x)
    assert a["stage"] == "why"
    chat.post("/api/d/1/chat/why", json={"id": a["id"], "reason": "", "public": False}, headers=H(chat.p[1]))
    s = settled(chat, 1)
    assert next(p for p in s["map"]["positions"] if p["text"] == "да")["for"][0]["convinced"] == 1


def test_question_goes_to_someone_who_can_answer(chat):
    start(chat)
    say(chat, 2, "да"); say(chat, 2, "вопрос: кто считает голоса?"); settled(chat)
    chat.box["place"] = ai(bring="кто считает голоса?")
    say(chat, 0, "да: я работал наблюдателем")
    k = next(x for x in cards(chat, 0) if x["kind"] == "question")
    assert not k["agree"]
    say(chat, 0, "Наблюдатели", parent_id=k["msg"]["id"], card=k["id"])
    assert settled(chat)["map"]["questions"][0]["about"][0]["text"] == "Наблюдатели"
    assert any(x["kind"] == "reply" for x in cards(chat, 2))


def test_hidden_message_takes_card_away_and_more_list(chat):
    start(chat)
    say(chat, 2, "нет: людьми легко управлять"); settled(chat)
    more = chat.get("/api/d/1/chat/more", headers=H(chat.p[0])).json()["more"]
    assert [x["text"] for x in more] == ["людьми легко управлять"]
    assert act(chat, 0, act="take", el=more[0]["el"]).status_code == 200
    assert act(chat, 0, act="take", el=more[0]["el"]).status_code == 409
    assert len(cards(chat, 0)) == 2
    private(chat, "/hide 1 1")
    assert [k["text"] for k in cards(chat, 0)] == ["людьми легко управлять"]
