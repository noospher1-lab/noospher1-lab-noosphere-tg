"""«Моя история» и доводы, за которыми никого не осталось."""

from test_cards import TIME, act, ai, cards
from test_chat import ask_of, chat, get, say, settled, shift  # noqa: F401
from test_dialog import H, client, private  # noqa: F401


def mine(chat, who):
    r = chat.get("/api/d/1/chat/mine", headers=H(chat.p[who]))
    assert r.status_code == 200, r.text
    return r.json()


def more(chat, who):
    return [x["text"] for x in chat.get("/api/d/1/chat/more", headers=H(chat.p[who])).json()["more"]]


def test_argument_nobody_holds_is_not_brought(chat):
    chat.box["place"] = ai()
    say(chat, 0, "да: мои налоги"); settled(chat)
    say(chat, 1, "нет: мне неинтересно"); settled(chat)
    assert more(chat, 0) == ["мне неинтересно"]
    say(chat, 1, "да: передумал"); shift(chat, 1, ask_of(settled(chat, 1))["id"], True); settled(chat)
    assert more(chat, 0) == []
    say(chat, 2, "нет: мне неинтересно"); settled(chat)                     # появился живой человек
    assert more(chat, 0) == ["мне неинтересно"]


def test_open_card_goes_away_with_its_last_supporter(chat):
    chat.box["place"] = ai(TIME)
    say(chat, 0, "да: мои налоги"); settled(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    assert [c["kind"] for c in cards(chat, 1)] == ["against"]
    say(chat, 0, "нет: передумал"); shift(chat, 0, ask_of(settled(chat, 0))["id"], True); settled(chat)
    assert [c for c in cards(chat, 1) if c["kind"] == "against"] == []


def test_history_of_one_person(chat):
    chat.box["place"] = ai(TIME)
    a = say(chat, 0, "да: мои налоги").json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    k = next(x for x in cards(chat, 1) if x["kind"] == "against")
    say(chat, 1, "Налоги не дают права", parent_id=a, card=k["id"]); settled(chat)
    h = mine(chat, 0)
    assert h["changes"] == [] and h["won"] == 0 and [(x["text"], x["hits"], x["answered"]) for x in h["args"]] == [("мои налоги", 1, 0)]
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    act(chat, 0, id=k["id"], act="agree", to=k["moves"][0]["id"]); settled(chat)
    h = mine(chat, 0)
    c = h["changes"][0]
    assert (c["kind"], c["from_text"], c["to_text"], c["by_text"]) == ("shift", "да", "нет", "Налоги не дают права") and c["hour"] > 400000
    assert "мои налоги" not in [x["text"] for x in h["args"]]
    assert mine(chat, 1)["won"] == 1 and mine(chat, 1)["changes"] == [] and "nick" not in str(mine(chat, 1))


def test_history_shows_dropped_argument_and_answered_objection(chat):
    chat.box["place"] = ai(TIME)
    a = say(chat, 0, "да: мои налоги").json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    k = next(x for x in cards(chat, 1) if x["kind"] == "against")
    say(chat, 1, "Налоги не дают права", parent_id=a, card=k["id"]); settled(chat)
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    act(chat, 0, id=k["id"], act="agree")
    assert [(x["hits"], x["answered"]) for x in mine(chat, 0)["args"] if x["text"] == "мои налоги"] == [(1, 1)]
    private(chat, "/hide 1 1")
    assert "мои налоги" not in str(mine(chat, 0)) + str(mine(chat, 1))


def test_history_is_closed_until_first_answer(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_FIRST", 1)
    assert chat.get("/api/d/1/chat/mine", headers=H(chat.p[2])).status_code == 409
    assert chat.get("/api/d/1/chat/mine").status_code == 401
