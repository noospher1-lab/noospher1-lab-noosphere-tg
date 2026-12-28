"""«Изменить» с тремя причинами, вопрос ответившему и напоминание при возврате к старому мнению."""

import json

from test_cards import TIME, act, ai, cards
from test_chat import ask_of, chat, get, people, say, settled, shift  # noqa: F401
from test_dialog import H, client, private  # noqa: F401
from test_mine import mine

OLD, HIT = "мои налоги", "Налоги не дают права"


def base(chat):
    chat.box["place"] = ai((OLD, "нет времени"))
    a = say(chat, 0, "да: " + OLD).json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    k = next(x for x in cards(chat, 1) if x["kind"] == "against")
    o = say(chat, 1, HIT, parent_id=a, card=k["id"]).json()["id"]
    s = settled(chat)
    return a, o, s["states"][str(a)]["els"][1]


def change(chat, who, ok=200, **b):
    r = chat.post("/api/d/1/chat/change", json=b, headers=H(chat.p[who]))
    assert r.status_code == ok, r.text
    return r.json()


def fors(s, pos="да"):
    return next(p for p in s["map"]["positions"] if p["text"] == pos)["for"]


def still(chat, who=1):
    return next((c for c in cards(chat, who) if c["kind"] == "still"), None)


def test_ai_was_wrong_author_writes_himself(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги", to="same")
    s = settled(chat)
    [x] = fors(s)
    assert (x["text"], x["people"], x["own"], x["objections"]) == ("Хочу знать, куда идут налоги", 1, True, [])
    assert [(p["text"], [q["text"] for q in p["objections"]]) for p in x["prior"]] == [(OLD, [HIT])]        # возражение не пропало
    assert people(s) == {"да": 1, "нет": 1} and len(s["msgs"]) == 3 and s["msgs"][0]["text"] == "да: " + OLD
    c = still(chat)
    assert (c["was"], c["now"], c["text"], c["fits"], c["at"]) == (OLD, "Хочу знать, куда идут налоги", HIT, True, o)
    assert still(chat, 0) is None and "swap" not in get(chat, 1)["states"][str(a)]
    assert act(chat, 1, id=c["id"], act="fits").status_code == 200
    [x] = fors(settled(chat))
    assert [q["text"] for q in x["objections"]] == [HIT] and "prior" not in x and still(chat) is None


def test_reply_no_longer_fits_and_can_be_returned(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    act(chat, 1, id=still(chat)["id"], act="unfit")
    s = settled(chat, 1)
    assert "prior" not in fors(s)[0] and s["states"][str(o)]["off"][0]["text"] == HIT and len(s["msgs"]) == 3


def test_reply_in_other_words_replaces_the_old_one(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    c = still(chat)
    say(chat, 1, "Знать можно и без голосования", parent_id=a, card=c["id"])
    [x] = fors(settled(chat))
    assert [q["text"] for q in x["objections"]] == ["Знать можно и без голосования"] and "prior" not in x


def test_silence_changes_nothing(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    act(chat, 1, id=still(chat)["id"], act="skip")
    assert still(chat) is None and fors(settled(chat))[0]["prior"][0]["objections"][0]["text"] == HIT


def test_undo_brings_everything_back(chat):
    a, o, el = base(chat)
    before = get(chat, 2)["map"]
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    w = get(chat, 0)["states"][str(a)]["swap"][0]
    assert (w["was"], w["now"]) == (OLD, "Хочу знать, куда идут налоги")
    change(chat, 1, 404, how="undo", id=w["id"])
    act(chat, 1, id=still(chat)["id"], act="fits")
    change(chat, 0, how="undo", id=w["id"])
    assert settled(chat, 2)["map"] == before and still(chat) is None
    change(chat, 0, 404, how="undo", id=w["id"])


def test_moved_to_other_place_on_map(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Кто считает, куда идут налоги?", to="question")
    s = settled(chat)
    [q] = s["map"]["questions"]
    assert q["text"].startswith("Кто считает") and q["prior"][0]["objections"][0]["text"] == HIT and fors(s) == []
    c = still(chat)
    assert c["fits"] is False and act(chat, 1, id=c["id"], act="fits").status_code == 409


def test_say_it_better_goes_to_chat(chat):
    a, o, el = base(chat)
    n = len(chat.box["calls"])
    r = change(chat, 0, msg=a, el=el, how="reword", text="Кто платит, тот и контролирует", key="k" * 24)
    assert change(chat, 0, msg=a, el=el, how="reword", text="Кто платит, тот и контролирует", key="k" * 24)["id"] == r["id"]      # повтор не плодит
    s = settled(chat)
    m = s["msgs"][-1]
    assert (m["id"], m["text"], m["reply"]["id"]) == (r["id"], "Кто платит, тот и контролирует", a) and len(chat.box["calls"]) == n      # ИИ не нужен
    [x] = fors(s)
    assert (x["text"], x["people"], x["msgs"]) == (m["text"], 1, [r["id"]]) and still(chat)["msg"]["id"] == r["id"]
    w = get(chat, 0)["states"][str(a)]["swap"][0]
    change(chat, 0, how="undo", id=w["id"])
    [x] = fors(settled(chat))
    assert x["text"] == OLD and x["people"] == 1 and x["objections"][0]["text"] == HIT


def test_twice_in_a_row_asks_once_about_the_last(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Первая правка слов")
    el2 = get(chat, 0)["states"][str(a)]["els"][-1]
    change(chat, 0, msg=a, el=el2, how="wrong", text="Вторая правка слов")
    assert [(c["was"], c["now"]) for c in cards(chat, 1) if c["kind"] == "still"] == [(OLD, "Вторая правка слов")]
    [x] = fors(settled(chat))
    assert x["prior"][0]["objections"][0]["text"] == HIT and len(get(chat, 0)["states"][str(a)]["swap"]) == 1
    el3 = get(chat, 0)["states"][str(a)]["els"][-1]
    change(chat, 0, msg=a, el=el3, how="wrong", text=OLD)                      # вернулся к исходным словам сам
    [x] = fors(settled(chat))
    assert x["text"] == OLD and x["objections"][0]["text"] == HIT and still(chat) is None


def test_argument_shared_with_others_stays_theirs(chat):
    a, o, el = base(chat)
    say(chat, 2, "да: " + OLD); settled(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    xs = {x["text"]: x for x in fors(settled(chat))}
    assert xs[OLD]["people"] == 1 and xs[OLD]["objections"][0]["text"] == HIT and "prior" not in xs["Хочу знать, куда идут налоги"]
    assert still(chat) is None                                               # спор с третьим продолжается, спрашивать не о чем


def test_no_longer_think_so(chat):
    a, o, el = base(chat)
    hit = fors(get(chat, 0))[0]["objections"][0]["id"]
    change(chat, 0, 400, msg=a, el=el, how="drop", by=99999)
    change(chat, 0, msg=a, el=el, how="drop", by=hit)
    [x] = fors(settled(chat))
    assert (x["people"], x["gave"], x["objections"][0]["convinced"]) == (0, [{"to": None, "won": True, "n": 1}], 1) and people(get(chat))["да"] == 1
    assert mine(chat, 0)["changes"][0]["by_text"] == HIT and mine(chat, 1)["won"] == 1
    chat.post("/api/d/1/chat/keep", json={"el": el}, headers=H(chat.p[0]))
    change(chat, 0, msg=a, el=el, how="drop", by=None)
    assert fors(settled(chat))[0]["gave"] == [{"to": None, "won": False, "n": 1}]


def test_position_wrong_or_changed(chat):
    a, o, el = base(chat)
    s = get(chat, 0)
    yes, no = (next(p["id"] for p in s["map"]["positions"] if p["text"] == t) for t in ("да", "нет"))
    change(chat, 0, 400, msg=a, el=yes, how="drop")
    change(chat, 0, msg=a, el=yes, how="moved", to=no)
    s = settled(chat, 0)
    assert people(s) == {"да": 0, "нет": 2} and s["map"]["moved"] == 1 and any(x.get("ask", {}).get("stage") == "why" for x in s["states"].values())
    change(chat, 0, 409, msg=a, el=yes, how="moved", to=no)


def test_position_misread_is_not_a_change_of_mind(chat):
    chat.box["place"] = ai()
    a = say(chat, 0, "да").json()["id"]; settled(chat)
    say(chat, 1, "нет"); s = settled(chat, 0)
    yes, no = (next(p["id"] for p in s["map"]["positions"] if p["text"] == t) for t in ("да", "нет"))
    change(chat, 0, msg=a, el=yes, how="wrong", to=no)
    s = settled(chat, 0)
    assert people(s) == {"нет": 2} and s["map"]["moved"] == 0 and mine(chat, 0)["changes"] == []


def test_only_own_and_clean_words(chat):
    a, o, el = base(chat)
    change(chat, 1, 404, msg=a, el=el, how="wrong", text="чужое не трогаем")
    change(chat, 0, 404, msg=o, el=el, how="wrong", text="не моё сообщение")
    change(chat, 0, 400, msg=a, el=el, how="wrong", text=OLD)
    change(chat, 0, 400, msg=a, el=el, how="wrong", text="Нормально", to={"position": 777})
    assert change(chat, 0, msg=a, el=el, how="wrong", text="Звоните 0671234567")["held"]["kind"] == "privacy"
    assert change(chat, 0, msg=a, el=el, how="reword", text="Живу на Садовой, 5")["held"]["kind"] == "privacy"
    assert fors(get(chat))[0]["text"] == OLD and len(get(chat)["msgs"]) == 3


def test_hidden_words_are_gone_everywhere(chat):
    from app import interop
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    assert HIT in json.dumps(chat.portal.call(interop.build, 1), ensure_ascii=False)
    private(chat, f"/hide 1 {a}")
    all_ = "".join(json.dumps(get(chat, i), ensure_ascii=False) for i in range(3))
    assert OLD not in all_ and "куда идут налоги" not in all_ and HIT in all_


def test_resort_and_new_messages_respect_the_author(chat):
    a, o, el = base(chat)
    change(chat, 0, msg=a, el=el, how="wrong", text="Хочу знать, куда идут налоги")
    private(chat, "/resort 1")
    x = next(x for x in fors(settled(chat)) if x.get("own"))
    assert x["text"] == "Хочу знать, куда идут налоги" and x["people"] == 1
    say(chat, 2, "нет: ещё"); settled(chat)
    assert OLD not in [e["text"] for e in chat.box["calls"][-1]["map"]]      # прежние слова ИИ больше не предлагаем


def test_return_to_old_opinion_reminds_what_convinced(chat):
    a, o, el = base(chat)
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    act(chat, 0, id=k["id"], act="agree", to=k["moves"][0]["id"])
    s = settled(chat, 0)
    w = next(x["ask"] for x in s["states"].values() if "ask" in x)
    assert "before" not in w
    chat.post("/api/d/1/chat/why", json={"id": w["id"], "reason": "", "convinced": None}, headers=H(chat.p[0]))
    say(chat, 0, "да"); s = settled(chat, 0)
    assert "before" not in ask_of(s)
    shift(chat, 0, ask_of(s)["id"], True)
    s = get(chat, 0)
    w = next(x["ask"] for x in s["states"].values() if "ask" in x)
    assert w["stage"] == "why" and w["before"]["text"] == HIT and w["before"]["hour"] > 400000
    assert "before" not in json.dumps(get(chat, 1)["states"])
