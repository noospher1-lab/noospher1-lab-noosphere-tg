"""Адреса, скрытые сообщения, жалобы и отказ от довода. ИИ подменён."""

import json

import pytest

from test_cards import TIME, act, ai, cards
from test_chat import ask_of, chat, get, people, say, settled, shift  # noqa: F401
from test_dialog import H, client, private  # noqa: F401

MINE, HIT = "мои налоги", "Налоги не дают права"


@pytest.mark.parametrize("text", ["Снести заброшку на Садовой, 5", "ул. Ленина 12", "вул. Соборна, 18-а", "проспект Мира, д. 7", "Центральный проспект 44",
                                  "на Большой Морской 15", "кв. 34", "улица 8 Марта, 5", "дом на Серебрякова 34"])
def test_filter_sees_addresses(client, text):
    from app import guard
    assert [x["kind"] for x in guard.find(text)][:1] == ["address"], text


@pytest.mark.parametrize("text", ["Порог 85 000 евро", "Нас было 300 человек", "Закон № 5655 плохой", "Живу тут 20 лет", "В 2021 году", "За 5 лет ничего", "Прошло 20 минут", "Иван, 20 лет", "На Рождество 25 человек", "Киев, 5 млн", "Заседание 15 марта", "Встреча в 18:30"])
def test_filter_leaves_plain_numbers(client, text):
    from app import guard
    assert not [x for x in guard.find(text) if x["kind"] != "address"] and guard.find(text) == [], text


def test_filter_phone_mail_and_same_address(client):
    from app import guard
    assert [x["kind"] for x in guard.find("Звоните +380 67 123-45-67 или a.b@mail.com")] == ["phone", "mail"]
    assert guard.key("ул. Садовая, д. 5") == guard.key("на Садовой 5") != guard.key("Садовая, 6")
    assert guard.key("Садовничья 5") != guard.key("Садовая 5")


def says(chat, spots=None, kind="", fix=""):
    chat.box["hold"] = {"kind": kind, "why": "", "fix": fix, "spots": spots or {}}


def test_address_goes_by_what_it_is(chat):
    t = "Снести заброшку на Садовой, 5 и сделать парк"
    says(chat, {"Садовой, 5": "public"})
    assert "id" in say(chat, 0, t).json()
    says(chat, {"Садовой, 5": "private"})
    assert say(chat, 0, t).json()["held"]["kind"] == "privacy"
    says(chat, {"Садовой, 5": "unclear"})
    h = say(chat, 0, t, force=True).json()["held"]                      # силой не пройти
    assert h["kind"] == "address" and h["place"] == "Садовой, 5"
    chat.box["hold"] = None                                             # ИИ про адрес промолчал: не пропускаем
    assert say(chat, 0, t).json()["held"]["kind"] == "address"
    assert say(chat, 0, "Мой номер 0671234567").json()["held"]["kind"] == "privacy"
    assert "id" in say(chat, 0, "Без всяких адресов").json()


def test_organizer_allows_address_for_one_dialog(chat):
    from app import alarm
    sent = []

    async def send(uid, text):
        sent.append(text)
    alarm._send = send
    try:
        says(chat, {"Полевой, 12": "unclear"})
        t = "Горсовет голосует за аренду на Полевой, 12"
        assert say(chat, 1, t).json()["held"]["place"] == "Полевой, 12"
        place = lambda who, x: chat.post("/api/d/1/chat/place", json={"text": x}, headers=H(chat.p[who]))
        assert place(1, "Полевой, 12").status_code == 200 and place(1, "Полевой, 12").status_code == 200
        assert place(1, "просто текст").status_code == 409
        assert len(sent) == 1 and "/place 1 Полевой, 12" in sent[0] and "Клён" not in sent[0]
        assert not private(chat, "/place 1 Полевая, 12", uid=555)       # чужим нельзя
        assert "held" in say(chat, 1, t).json()
        private(chat, "/place 1 ул. Полевая, 12")
        assert "id" in say(chat, 1, t).json()
        assert chat.box["asked"]["places"] and "Вопрос?" in chat.box["asked"]["topic"]
        settled(chat)
        assert [x["ok"] for x in get(chat, 1)["places"]] == [True] and get(chat, 0)["places"] == []
        says(chat, {"Полевой, 12": "private"})
        assert say(chat, 1, "Иван живёт на Полевой, 12").json()["held"]["kind"] == "privacy"   # кто там живёт, нельзя и с разрешением
        private(chat, "/noplace 1 Полевая, 12")
        says(chat, {"Полевой, 12": "unclear"})
        assert "held" in say(chat, 1, t).json()
        assert "Разрешённых адресов нет" in private(chat, "/place 1")[0]["text"]
    finally:
        alarm._send = None


def test_address_in_question_is_allowed(chat):
    private(chat, "/new Т | Отдавать ли в аренду участок на Полевой, 12?")
    from app import guard
    says(chat, {"Полевой 12": "unclear"})
    assert chat.portal.call(guard.judge, 2, "Нет, на Полевой 12 нужен парк") is None
    assert chat.portal.call(guard.judge, 1, "Нет, на Полевой 12 нужен парк")["kind"] == "address"


def test_retelling_brings_no_new_address(chat):
    chat.box["place"] = lambda p: {"messages": [{"id": p["new"][0]["id"], "places": [{"new": "proposal", "text": "Парк на Садовой, 5"}, {"new": "question", "text": "Что на Лесной, 9?"}]}]}
    says(chat, {"Садовой, 5": "public"})
    say(chat, 0, "Парк на Садовой, 5")
    m = settled(chat)["map"]
    assert m["proposals"][0]["text"] == "Парк на Садовой, 5" and m["questions"][0]["text"] == "Что на [адрес убран]?"


def base(chat):
    chat.box["place"] = ai((MINE, "нет времени"))
    a = say(chat, 0, "да: " + MINE).json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени"); settled(chat)
    k = next(x for x in cards(chat, 1) if x["kind"] == "against")
    o = say(chat, 1, HIT, parent_id=a, card=k["id"]).json()["id"]
    settled(chat)
    return a, o


def arg(s, pos="да", i=0):
    return next(p for p in s["map"]["positions"] if p["text"] == pos)["for"][i]


def everything(c):
    from app import interop
    return "".join(json.dumps(get(c, i), ensure_ascii=False) for i in range(3)) + json.dumps(c.portal.call(interop.build, 1), ensure_ascii=False)


def test_hidden_message_leaves_no_retelling(chat):
    a, o = base(chat)
    private(chat, f"/hide 1 {a}")
    s = settled(chat)
    assert MINE not in everything(chat)
    x = arg(s, "Скрыто вместе с сообщением")                              # позицию держал только он
    assert x["text"] == "Скрыто вместе с сообщением" and x["people"] == 0 and x["objections"][0]["text"] == HIT
    say(chat, 2, "нет: ещё одно"); settled(chat)
    assert MINE not in json.dumps(chat.box["calls"][-1]["map"], ensure_ascii=False)        # и ИИ его больше не видит
    private(chat, f"/show 1 {a}")
    x = arg(settled(chat))
    assert x["text"] == MINE and x["people"] == 1 and x["objections"][0]["text"] == HIT


def test_hidden_after_wrong_and_own_words_of_other(chat):
    a, o = base(chat)
    chat.post("/api/d/1/chat/detach", json={"id": a}, headers=H(chat.p[0]))
    private(chat, f"/hide 1 {a}")                                         # автор уже снял мысль, но она держалась на возражении
    assert MINE not in everything(chat)
    say(chat, 2, "нет: нет времени"); settled(chat)
    private(chat, "/hide 1 2")                                            # то же самое сказал и третий: его слова не трогаем
    assert arg(settled(chat), "нет")["text"] == "нет времени"


def test_messages_hidden_before_this_version(chat):
    from app import chat as srv, dialog_db as ddb
    a, o = base(chat)
    chat.portal.call(ddb._run, "DELETE FROM d_chat_links WHERE msg_id=?", (a,))
    chat.portal.call(ddb._run, "UPDATE d_chat SET state='hidden' WHERE id=?", (a,))
    chat.portal.call(ddb._run, "DROP TABLE d_chat_hid", ())
    chat.portal.call(srv.init)
    srv.bump(1)
    assert MINE not in everything(chat) and arg(settled(chat))["objections"][0]["text"] == HIT


def drop(chat):
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    assert k["mine"]["text"] == MINE
    return act(chat, 0, id=k["id"], act="agree", drop=True)


def test_agree_and_drop_own_argument(chat):
    a, o = base(chat)
    assert drop(chat).status_code == 200
    s = settled(chat)
    x = arg(s)
    assert (x["people"], x["gave"]) == (0, [{"to": None, "won": True, "n": 1}]) and people(s)["да"] == 1
    assert (x["objections"][0]["people"], x["objections"][0]["convinced"]) == (2, 1)
    el = x["id"]
    assert s["states"][str(a)]["gave"] == [{"id": el, "text": MINE}] and "gave" not in get(chat, 1)["states"][str(a)]
    x = arg(get(chat, 2))                                                 # третий ещё не выбрал: чужие переходы ему не показываем
    assert x["gave"] == [] and x["objections"][0]["convinced"] == 0
    keep = lambda who: chat.post("/api/d/1/chat/keep", json={"el": el}, headers=H(chat.p[who])).status_code
    assert (keep(1), keep(0), keep(0)) == (404, 200, 404)
    x = arg(get(chat, 0))
    assert (x["people"], x["gave"], x["objections"][0]["convinced"]) == (1, [], 0)


def test_said_it_again_after_drop(chat):
    a, o = base(chat)
    drop(chat)
    say(chat, 0, "да: " + MINE)
    x = arg(settled(chat))
    assert x["people"] == 1 and x["gave"] == []


def test_agree_but_keep_own_argument(chat):
    base(chat)
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    act(chat, 0, id=k["id"], act="agree")
    x = arg(settled(chat))
    assert x["people"] == 1 and x["objections"][0]["people"] == 2 and x["gave"] == []


def test_changed_position_says_where_to(chat):
    from app import dialog_db as ddb
    base(chat)
    k = next(x for x in cards(chat, 0) if x["kind"] == "reply")
    to = k["moves"][0]["id"]
    assert act(chat, 0, id=k["id"], act="agree", to=to, drop=True).status_code == 409
    act(chat, 0, id=k["id"], act="agree", to=to)
    x = arg(settled(chat))
    assert x["gave"] == [{"to": to, "won": True, "n": 1}] and x["objections"][0]["convinced"] == 1
    for t in ("d_chat_shift", "d_chat_agree"):
        assert chat.portal.call(ddb._one, f"SELECT hour FROM {t}", ())["hour"] > 400000


def test_date_of_plain_change(chat):
    from app import dialog_db as ddb
    base(chat)
    say(chat, 0, "нет: передумал")
    shift(chat, 0, ask_of(settled(chat, 0))["id"], True)
    x = arg(settled(chat))
    assert x["gave"][0]["won"] is False and x["gave"][0]["n"] == 1
    assert chat.portal.call(ddb._one, "SELECT hour FROM d_chat_shift", ())["hour"] > 400000


def test_signed_argument_stays_when_author_leaves(chat):
    chat.box["place"] = ai(TIME)
    a = say(chat, 0, "да: " + MINE).json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени")
    k = next(x for x in cards(chat, 1) if x["kind"] == "against")
    act(chat, 1, id=k["id"], act="agree")
    el = get(chat, 0)["states"][str(a)]["els"][1]
    chat.post("/api/d/1/chat/detach", json={"id": a, "el": el}, headers=H(chat.p[0]))
    x = arg(settled(chat))
    assert x["text"] == MINE and x["people"] == 1


def flag(chat, who, m):
    return chat.post("/api/d/1/chat/flag", json={"id": m}, headers=H(chat.p[who]))


def test_complaint_is_checked_not_obeyed(chat):
    from app import alarm
    sent = []

    async def send(uid, text):
        sent.append(text)
    alarm._send = send
    try:
        a, o = base(chat)
        assert flag(chat, 1, a).json()["verdict"] == "none" and chat.box["asked"]["again"] is True
        chat.box["hold"] = {"kind": "privacy", "why": "", "fix": ""}
        assert flag(chat, 1, a).json()["verdict"] == "none"              # второй раз тот же человек ничего не меняет и денег не тратит
        assert flag(chat, 2, a).json()["verdict"] == "none" and not sent
        assert flag(chat, 0, a).json()["verdict"] == "none" and "3 человека" in sent.pop()
        assert get(chat, 0)["msgs"][0]["text"] == "да: " + MINE
        assert flag(chat, 0, o).json()["verdict"] == "private"
        assert f"/show 1 {o}" in sent.pop() and HIT not in everything(chat)
        chat.box["hold"] = RuntimeError("нет связи")
        assert flag(chat, 0, 2).json()["verdict"] == "wait" and "/hide 1 2" in sent.pop()
        assert flag(chat, 0, 999).status_code == 404
        assert chat.post("/api/d/1/chat/flag", json={"id": 1}).status_code == 401
    finally:
        alarm._send = None


def test_complaints_have_a_limit(chat):
    chat.box["place"] = ai()
    ids = [say(chat, 0, f"да: {i}").json()["id"] for i in range(6)]
    settled(chat)
    assert [flag(chat, 1, i).status_code for i in ids] == [200] * 5 + [429]


def test_checkup_shows_only_mistakes(chat):
    import asyncio
    from app import guard

    async def run():
        return await guard.checkup()
    bad = chat.portal.call(run)
    want = {t: k for t, k in guard.EXAMPLES}
    assert all(want[t] != got for t, _, got in bad) and ("Звоните мне, 067 123 45 67" not in [b[0] for b in bad])
    assert private(chat, "/checkup", uid=555) == [] and get(chat)["msgs"] == []


def test_every_example_with_address_is_seen_by_filter(client):
    from app import guard
    for t, k in guard.EXAMPLES:
        assert bool(guard.find(t)) == any(w in t for w in ("Садовой,", "Лесн", "Мира,", "Полевой,", "Соборной,", "Вишнёвой,", "067", "@", "кварт")), t
