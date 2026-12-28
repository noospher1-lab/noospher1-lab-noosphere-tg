"""«Я не это говорил»: бот предлагает автору исправить его мысль, меняет её только он сам."""

from test_cards import cards
from test_change import change
from test_chat import chat, get, say, settled  # noqa: F401
from test_dialog import H, client  # noqa: F401


def brain(p):
    ids = {e["text"]: e["id"] for e in p["map"]}
    out = []
    for m in p["new"]:
        t = m["text"]
        pl = [{"new": "position", "ref": "p", "text": "Да"}, {"new": "argument", "position": "p", "side": "if", "text": "Только с телефона"}] if t == "начало" else \
            [{"new": "fix", "element": ids["Только с телефона"], "text": "Удобнее с телефона"}] if t.startswith("не то") else \
            [{"new": "argument", "argument": ids["Только с телефона"], "side": "doubt", "text": "Не у всех есть"}] if t == "спор" else [{"new": "position", "text": "Нет"}]
        out.append({"id": m["id"], "places": pl})
    return {"messages": out}


def act(chat, who, cid, what):
    return chat.post("/api/d/1/chat/card", json={"id": cid, "act": what}, headers=H(chat.p[who]))


def conds(s):
    return [x["text"] for p in s["map"]["positions"] for x in p["if"]]


def test_author_agrees_and_can_undo(chat):
    chat.box["place"] = brain
    a = say(chat, 0, "начало").json()["id"]; settled(chat)
    say(chat, 1, "спор", parent_id=a); settled(chat)
    b = say(chat, 0, "не то я говорил").json()["id"]
    assert chat.box["place"] and conds(settled(chat)) == ["Только с телефона"]        # пока не спросили, ничего не меняется
    c = next(c for c in cards(chat, 0) if c["kind"] == "fix")
    assert (c["was"], c["now"], c["at"]) == ("Только с телефона", "Удобнее с телефона", b)
    assert act(chat, 1, c["id"], "fix").status_code == 409                             # чужую карточку не нажать
    assert act(chat, 0, c["id"], "fix").status_code == 200
    s = settled(chat)
    assert conds(s) == ["Удобнее с телефона"] and s["states"][str(b)]["s"] == "linked"
    assert [m["text"] for m in s["msgs"]] == ["начало", "спор", "не то я говорил"]
    assert "still" in [c["kind"] for c in cards(chat, 1)]                              # возразившего спросили, подходит ли его ответ
    sw = next(x for v in get(chat, 0)["states"].values() for x in v.get("swap") or [])
    change(chat, 0, how="undo", id=sw["id"])
    assert conds(settled(chat)) == ["Только с телефона"]


def test_author_declines(chat):
    chat.box["place"] = brain
    say(chat, 0, "начало"); settled(chat); say(chat, 0, "не то я говорил"); settled(chat)
    c = next(c for c in cards(chat, 0) if c["kind"] == "fix")
    act(chat, 0, c["id"], "skip")
    assert conds(settled(chat)) == ["Только с телефона"] and not cards(chat, 0)


def test_someone_elses_words_are_never_offered(chat):
    chat.box["place"] = brain
    say(chat, 0, "начало"); settled(chat); say(chat, 1, "нет"); settled(chat); say(chat, 1, "не то он говорил"); settled(chat)
    assert all(c["kind"] != "fix" for i in (0, 1) for c in cards(chat, i))


def test_ai_knows_which_words_are_his(chat):
    chat.box["place"] = brain
    say(chat, 0, "начало"); settled(chat); say(chat, 0, "не то я говорил"); settled(chat)
    p = chat.box["calls"][-1]
    assert [e["text"] for e in p["map"] if e["id"] in p["new"][0]["mine"]] == ["Только с телефона"]
