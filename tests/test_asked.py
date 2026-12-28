"""Вопрос к чужому предложению или доводу: стоит под ним, автор его получает, ответ встаёт к вопросу."""

from test_cards import ai, cards
from test_change import change, still
from test_chat import chat, get, people, say, settled  # noqa: F401
from test_dialog import H, client  # noqa: F401

P, Q = "Пусть решают депутаты", "Почему депутаты решат в вашу пользу?"


def brain(p):
    ids = {e["text"]: e["id"] for e in p["map"]}
    out = []
    for m in p["new"]:
        t = m["text"]
        out.append({"id": m["id"], "places": [{"new": "proposal", "text": P}] if t == "предлагаю" else [{"new": "question", "to": ids[P], "text": Q}] if t == "почему?" else
                    [{"new": "argument", "proposal": ids[P], "side": "against", "text": "Непонятно, почему в вашу пользу"}] if t == "ошибка" else
                    [{"new": "argument", "question": m["reply_to"]["about"], "text": t}] if m["reply_to"] and m["reply_to"].get("about") else []})
    return {"messages": out}


def start(chat):
    chat.box["place"] = brain
    a = say(chat, 0, "предлагаю").json()["id"]; settled(chat)
    return a


def test_question_goes_to_the_proposal_and_its_author(chat):
    a = start(chat)
    q = say(chat, 1, "почему?", parent_id=a).json()["id"]
    s = settled(chat)
    [x] = s["map"]["questions"]
    assert x["text"] == Q and x["on"] == s["map"]["proposals"][0]["id"] and s["map"]["proposals"][0]["against"] == []
    [c] = cards(chat, 0)
    assert (c["kind"], c["msg"]["id"], c["agree"]) == ("reply", q, False)
    say(chat, 0, "Потому что их выбирали мы", parent_id=q, card=c["id"])
    s = settled(chat)
    assert [y["text"] for y in s["map"]["questions"][0]["about"]] == ["Потому что их выбирали мы"] and cards(chat, 0) == []
    say(chat, 2, "просто так"); settled(chat)
    assert next(e for e in chat.box["calls"][-1]["map"] if e["text"] == Q)["to"] == x["on"]


def test_wrongly_mapped_question_is_fixed_by_its_author(chat):
    a = start(chat)
    m = say(chat, 1, "ошибка", parent_id=a).json()["id"]
    el = settled(chat)["states"][str(m)]["els"][0]
    change(chat, 1, msg=m, el=el, how="wrong", text=Q, to="question")
    s = settled(chat)
    assert s["map"]["proposals"][0]["against"] == [] and [(x["text"], x["on"]) for x in s["map"]["questions"]] == [(Q, s["map"]["proposals"][0]["id"])]


def test_question_follows_new_words_of_the_author(chat):
    a = start(chat)
    say(chat, 1, "почему?", parent_id=a); s = settled(chat)
    change(chat, 0, msg=a, el=s["map"]["proposals"][0]["id"], how="wrong", text="Пусть решают депутаты округа")
    m = settled(chat)["map"]
    assert [p["text"] for p in m["proposals"]] == ["Пусть решают депутаты округа"] and m["questions"][0]["on"] == m["proposals"][0]["id"] and still(chat) is None


def test_question_to_nobody_is_still_a_question(chat):
    chat.box["place"] = lambda p: {"messages": [{"id": m["id"], "places": [{"new": "question", "to": 999, "text": "Кто считает?"}]} for m in p["new"]]}
    say(chat, 0, "кто?")
    assert [(x["text"], x["on"]) for x in settled(chat)["map"]["questions"]] == [("Кто считает?", None)]


def test_question_to_a_position_does_not_call_everyone_who_holds_it(chat):
    def brain(p):
        ids = {e["text"]: e["id"] for e in p["map"]}
        return {"messages": [{"id": m["id"], "places": [{"new": "question", "to": ids["Да"], "text": "Кто проверит?"}] if m["text"] == "вопрос" else
                              [{"element": ids["Да"]} if "Да" in ids else {"new": "position", "text": "Да"}]} for m in p["new"]]}
    chat.box["place"] = brain
    a = say(chat, 0, "да").json()["id"]; settled(chat); say(chat, 1, "тоже да"); settled(chat)
    say(chat, 2, "вопрос", parent_id=a); s = settled(chat)
    assert s["map"]["questions"][0]["on"] == s["map"]["positions"][0]["id"]
    assert [c["kind"] for c in cards(chat, 0)].count("reply") == 1 and all(c["kind"] != "reply" for c in cards(chat, 1))
