"""Бот не уверен — спрашивает самого человека, а не решает за него. ИИ подменён."""

from test_cards import ai, cards
from test_chat import chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401

OWN = "Да, хочу решать про своих детей"


def brain(p):
    """«довод: x» — причина за «да», позиция не названа; «против: x»; «спрос: x»; «дети» — похоже на «да», но не точно; «мутно: x» — мысль неясна."""
    out, ids = ai()(p), {e["text"]: e["id"] for e in p["map"]}
    for m, r in zip(p["new"], out["messages"]):
        w, _, x = m["text"].partition(": ")
        if w in ("довод", "против", "мутно"):
            r["places"] = [{"new": "argument", "position": ids["да"], "side": "against" if w == "против" else "for", "text": x, **({"sure": False} if w == "мутно" else {})}]
        elif w == "спрос":
            r["places"] = [{"new": "question", "text": x}]
        elif w == "дети":
            r["places"] = [{"element": ids["да"], "sure": False, "text": OWN}, {"new": "argument", "position": ids["да"], "side": "for", "text": "Я мать"}]
    return out


def start(c):
    c.box["place"] = brain
    say(c, 0, "да: мои налоги"); say(c, 0, "вопрос: как?"); settled(c)


def ask(c, who):
    return next((x["ask"] for x in settled(c, who)["states"].values() if "ask" in x), None)


def answer(c, who, **b):
    return c.post("/api/d/1/chat/guess", json=b, headers=H(c.p[who]))


def test_reason_alone_does_not_make_a_supporter(chat):
    start(chat)
    say(chat, 1, "довод: снесли парк")
    q = ask(chat, 1)
    assert (q["stage"], q["to"]) == ("where", "да") and people(get(chat, 1)) == {"да": 1}
    assert ask(chat, 0) is None and ask(chat, 2) is None                # вопрос видит только он
    assert answer(chat, 2, id=q["id"], to=q["to_id"]).status_code == 409   # и ответить за него нельзя
    assert answer(chat, 1, id=q["id"], to=q["to_id"]).status_code == 200
    assert people(get(chat, 1)) == {"да": 2} and ask(chat, 1) is None
    assert answer(chat, 1, id=q["id"], to=None).status_code == 409


def test_answered_position_survives_and_is_not_asked_again(chat):
    start(chat)
    m = say(chat, 1, "довод: снесли парк").json()["id"]
    q = ask(chat, 1)
    answer(chat, 1, id=q["id"], to=q["to_id"])
    el = next(a["id"] for a in get(chat, 1)["map"]["positions"][0]["for"] if a["text"] == "снесли парк")
    chat.post("/api/d/1/chat/detach", json={"id": m, "el": el}, headers=H(chat.p[1]))
    assert people(get(chat, 1)) == {"да": 2}                            # снял довод, а позицию подтвердил сам
    say(chat, 1, "довод: и ещё"); assert ask(chat, 1) is None
    chat.post("/api/d/1/chat/detach", json={"id": m}, headers=H(chat.p[1]))
    assert people(get(chat, 1)) == {"да": 2}                            # второй довод держит её дальше


def test_skip_is_respected_and_naming_answers_it(chat):
    start(chat)
    say(chat, 1, "довод: раз"); q = ask(chat, 1)
    answer(chat, 1, id=q["id"], to=None)
    say(chat, 1, "довод: два")
    assert ask(chat, 1) is None and people(get(chat, 1)) == {"да": 1}
    say(chat, 2, "довод: три"); assert ask(chat, 2)
    say(chat, 2, "нет: нет времени")
    assert ask(chat, 2) is None and people(get(chat, 2)) == {"да": 1, "нет": 1}      # назвал сам: вопрос отпал, «передумали?» не спросили


def test_objector_is_asked_without_a_guess_and_asker_is_left_alone(chat):
    start(chat)
    say(chat, 1, "спрос: кто считает?"); assert ask(chat, 1) is None
    say(chat, 1, "против: обманут")
    q = ask(chat, 1)
    assert q["to_id"] is None
    assert answer(chat, 1, id=q["id"], to=999).status_code == 400
    answer(chat, 1, id=q["id"], to="undecided")
    s = get(chat, 1)
    assert people(s)["Пока не определился"] == 1 and s["map"]["moved"] == 0
    say(chat, 1, "довод: парк")                                          # не определился и привёл довод: сам не переезжает
    q = ask(chat, 1)
    assert q["to"] == "да" and people(get(chat, 1))["Пока не определился"] == 1
    answer(chat, 1, id=q["id"], to=q["to_id"])
    s = get(chat, 1)
    assert people(s) == {"да": 2, "Пока не определился": 0} and s["map"]["moved"] == 0


def test_similar_position_is_not_split_without_asking(chat):
    start(chat)
    say(chat, 1, "дети")
    q = ask(chat, 1)
    assert (q["to"], q["own"]) == ("да", OWN) and [p["text"] for p in get(chat, 1)["map"]["positions"]] == ["да"]
    answer(chat, 1, id=q["id"], to="own")
    ps = {p["text"]: p for p in get(chat, 1)["map"]["positions"]}
    assert ps[OWN]["people"] == 1 and [a["text"] for a in ps[OWN]["for"]] == ["Я мать"] and [a["text"] for a in ps["да"]["for"]] == ["мои налоги"]
    say(chat, 2, "дети"); q = ask(chat, 2)
    answer(chat, 2, id=q["id"], to=q["to_id"])
    assert people(get(chat, 2)) == {"да": 2, OWN: 1}


def test_unclear_thought_waits_for_its_author(chat):
    start(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    m = say(chat, 1, "мутно: так надо").json()["id"]
    q = ask(chat, 1)
    assert (q["stage"], q["to"], q["side"]) == ("read", "так надо", "for") and "так надо" not in str(get(chat, 0)["map"])
    answer(chat, 1, id=q["id"], yes=False)
    s = get(chat, 1)
    assert "так надо" not in str(s["map"]) and s["states"][str(m)]["off"][0]["text"] == "так надо"      # можно вернуть
    m = say(chat, 1, "мутно: вот так").json()["id"]
    q = ask(chat, 1)
    answer(chat, 1, id=q["id"], yes=True)
    s = get(chat, 1)
    assert "вот так" in str(s["map"]) and s["states"][str(m)]["ask"]["stage"] == "ask"      # довод за другую сторону: теперь «вы передумали?»


def test_hidden_message_asks_nothing_and_restart_keeps_the_question(chat):
    start(chat)
    say(chat, 1, "довод: парк"); q = ask(chat, 1)
    from app import chat as srv, stance
    chat.portal.call(stance.init)
    assert ask(chat, 1)["id"] == q["id"]
    chat.portal.call(srv.hide, 1, 3)
    assert ask(chat, 1) is None and answer(chat, 1, id=q["id"], to=q["to_id"]).status_code == 409


def test_resort_asks_nobody_and_keeps_answers(chat):
    start(chat)
    say(chat, 1, "довод: парк"); q = ask(chat, 1); answer(chat, 1, id=q["id"], to=q["to_id"])
    say(chat, 2, "довод: дорога"); q = ask(chat, 2); answer(chat, 2, id=q["id"], to=None)
    from app import chat as srv
    chat.portal.call(srv.resort, 1)
    assert ask(chat, 1) is None and ask(chat, 2) is None and people(get(chat, 1)) == {"да": 2}
