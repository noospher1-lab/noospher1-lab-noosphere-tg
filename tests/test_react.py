"""Смайлики: интонация и ответ на чужую мысль."""

import re
from pathlib import Path

from app import facil, react
from test_cards import cards
from test_chat import chat, get, say, settled  # noqa: F401
from test_dialog import H, client  # noqa: F401

YES, NO = "Да, хочу", "Нет, не хочу"
WORDS = {"налоги": (YES, "Плачу налоги"), "глупо": (YES, "Глупо не хотеть"), "времени": (NO, "Нет времени"), "лень": (NO, "Лень")}


def brain(p):
    ids = {e["text"]: e["id"] for e in p["map"]}
    out = []
    for m in p["new"]:
        t, pl = m["text"].lower(), []
        el = lambda x, k: {"element": ids[x]} if x in ids else {"new": k, "ref": x, "text": x}
        if m.get("tone") != "шучу":
            pl += [el(YES, "position")] if t.startswith("да") else [el(NO, "position")] if t.startswith("нет") else []
            for w, (pos, x) in WORDS.items():
                if w in t:
                    pl.append({"element": ids[x]} if x in ids else {"new": "argument", "position": ids.get(pos, pos), "side": "for", "text": x})
            if "зачем" in t:
                pl.append({"new": "argument", "argument": ids["Плачу налоги"], "side": "doubt", "text": "Туристы тоже платят"})
            if "автобус" in t:
                pl.append(el("Пустить автобус", "proposal"))
        out.append({"id": m["id"], "places": pl})
    return {"messages": out}


def go(chat, who, mid, kind, **kw):
    return chat.post("/api/d/1/chat/react", json={"id": mid, "kind": kind, **kw}, headers=H(chat.p[who]))


def st(chat, who, mid):
    return get(chat, who)["states"][str(mid)]


def folk(chat, text):
    def walk(xs):
        for x in xs:
            yield x
            for k in ("for", "against", "if", "objections", "examples", "problem", "about"):
                yield from walk(x.get(k) or [])
    m = get(chat, 0)["map"]
    return next((x["people"] for x in walk(m["positions"] + m["proposals"] + m["questions"]) if x["text"] == text), 0)


def start(chat, *texts):
    chat.box["place"] = brain
    out = []
    for i, t in enumerate(texts):
        out.append(say(chat, i, t).json()["id"]); settled(chat)
    return out


def test_agree_signs_and_comes_back(chat):
    a, b = start(chat, "да", "да")
    c = say(chat, 0, "налоги").json()["id"]; settled(chat)
    assert folk(chat, "Плачу налоги") == 1
    assert go(chat, 1, c, "yes").json() == {"ok": True}
    assert folk(chat, "Плачу налоги") == 2 and st(chat, 1, c)["my"] == "yes"
    assert go(chat, 1, c, "").status_code == 200
    assert folk(chat, "Плачу налоги") == 1 and "re" not in st(chat, 1, c)


def test_number_is_seen_only_after_your_own(chat):
    a, b, c = start(chat, "да налоги", "да", "да")
    go(chat, 1, a, "got")
    assert st(chat, 1, a)["re"] == {"got": 1} and st(chat, 0, a)["re"] == {"got": 1}         # поставил сам; автор
    assert "re" not in st(chat, 2, a)
    say(chat, 2, "зачем", parent_id=a); settled(chat)
    assert st(chat, 2, a)["re"] == {"got": 1} and "my" not in st(chat, 2, a)                     # ответил словами
    v = get(chat, 2)["v"]
    go(chat, 1, a, "star")
    d = chat.get(f"/api/d/1/chat?after={c}&v={v}&d=1&m=1", headers=H(chat.p[1])).json()
    assert d["mine"][str(a)] == {"re": {"star": 1}, "my": "star"} and "re" not in str(d["states"])


def test_everyone_sees_the_authors_tone(chat):
    a, b = start(chat, "да", "нет")
    c = say(chat, 0, "налоги", mood="calm").json()["id"]
    s = settled(chat)
    assert s["states"][str(c)]["mood"] == "calm" and st(chat, 1, c)["mood"] == "calm"
    assert chat.box["calls"][-1]["new"][0]["tone"] == "спокойно" and "tone" not in chat.box["calls"][0]["new"][0]
    assert say(chat, 0, "просто", mood="<b>").status_code == 200 and "mood" not in settled(chat)["states"][str(c + 1)]


def test_joke_is_not_an_argument_even_later(chat):
    a, b = start(chat, "да", "нет")
    c = say(chat, 0, "налоги", mood="joke").json()["id"]; settled(chat)
    assert folk(chat, "Плачу налоги") == 0
    tone = lambda who, k: chat.post("/api/d/1/chat/tone", json={"id": c, "mood": k}, headers=H(chat.p[who])).status_code
    assert tone(1, "") == 404 and tone(0, "нет такой") == 400 and tone(0, "") == 200
    wait(chat, lambda: folk(chat, "Плачу налоги") == 1)
    assert tone(0, "joke") == 200
    wait(chat, lambda: folk(chat, "Плачу налоги") == 0)
    assert [m["text"] for m in get(chat, 1)["msgs"]] == ["да", "нет", "налоги"]


def wait(chat, ok):
    import time
    for _ in range(60):
        if ok():
            return
        time.sleep(.05)
    assert ok()


def test_joking_position_goes_away(chat):
    a, b = start(chat, "да", "нет")
    chat.post("/api/d/1/chat/tone", json={"id": b, "mood": "joke"}, headers=H(chat.p[1]))
    wait(chat, lambda: [p["text"] for p in get(chat, 0)["map"]["positions"]] == [YES])


def test_several_thoughts_person_chooses(chat):
    a, b = start(chat, "да налоги глупо", "да")
    x = go(chat, 1, a, "yes").json()["pick"]
    assert [i["text"] for i in x] == ["Плачу налоги", "Глупо не хотеть"] and "my" not in st(chat, 1, a)
    go(chat, 1, a, "yes", el=x[0]["el"])
    assert (folk(chat, "Плачу налоги"), folk(chat, "Глупо не хотеть")) == (2, 1)
    go(chat, 1, a, ""); go(chat, 1, a, "yes", el="all")
    assert (folk(chat, "Плачу налоги"), folk(chat, "Глупо не хотеть")) == (2, 2)
    go(chat, 1, a, "no")                    # передумал: подписи ушли
    assert (folk(chat, "Плачу налоги"), folk(chat, "Глупо не хотеть")) == (1, 1) and st(chat, 1, a)["re"] == {"no": 1}
    go(chat, 1, a, ""); go(chat, 1, a, "yes", el=0)
    assert folk(chat, "Плачу налоги") == 1 and st(chat, 1, a)["my"] == "yes"
    assert go(chat, 1, a, "yes", el=99999).status_code == 409


def test_nobody_is_moved_silently(chat):
    a, b = start(chat, "да налоги", "нет времени")
    x = go(chat, 1, a, "yes").json()["pick"]
    pos, arg = x
    assert pos["now"] == NO and [m["text"] for m in arg["moves"]] == [YES] and not pos["sure"] and not arg["sure"]
    assert go(chat, 1, a, "yes", el=pos["el"]).status_code == 409 and folk(chat, NO) == 1           # без явного «да» нельзя
    assert go(chat, 1, a, "yes", el="all").status_code == 200 and folk(chat, "Плачу налоги") == 1       # «со всем» такого не трогает
    go(chat, 1, a, "yes", el=arg["el"], sure=True)
    assert (folk(chat, NO), folk(chat, "Плачу налоги")) == (1, 2)                                   # согласен только с этим
    go(chat, 1, a, ""); go(chat, 1, a, "yes", el=arg["el"], sure=True, to=arg["moves"][0]["id"])
    assert (folk(chat, YES), folk(chat, NO), folk(chat, "Плачу налоги")) == (2, 0, 2)
    go(chat, 1, a, "")
    assert (folk(chat, YES), folk(chat, NO), folk(chat, "Плачу налоги"), folk(chat, "Нет времени")) == (1, 1, 1, 1)
    go(chat, 1, a, "yes", el=pos["el"], sure=True)
    assert (folk(chat, YES), folk(chat, NO)) == (2, 0)
    go(chat, 1, a, "")
    assert (folk(chat, YES), folk(chat, NO)) == (1, 1) and not any("ask" in s for s in get(chat, 1)["states"].values())


def test_changed_side_leaves_old_signature(chat):
    a, b, c = start(chat, "да налоги", "да", "нет времени")
    go(chat, 1, a, "yes")
    assert folk(chat, "Плачу налоги") == 2
    x = next(i for i in go(chat, 1, c, "yes").json()["pick"] if i["type"] == "position")
    go(chat, 1, c, "yes", el=x["el"], sure=True)
    p = next(p for p in get(chat, 1)["map"]["positions"] if p["text"] == YES)["for"][0]
    assert p["people"] == 1 and p["gave"][0]["n"] == 1


def test_disagree_asks_why_and_is_not_an_argument(chat):
    a, b = start(chat, "да налоги", "да")
    n = len(chat.box["calls"])
    go(chat, 1, a, "no")
    c = next(c for c in cards(chat, 1) if c["kind"] == "whynot")
    assert c["at"] == a and len(chat.box["calls"]) == n and not get(chat, 0)["map"]["positions"][0]["against"]
    assert not any(c["kind"] == "whynot" for c in cards(chat, 0))
    say(chat, 1, "зачем", parent_id=a, card=c["id"]); settled(chat)
    assert chat.box["calls"][-1]["new"][0]["reply_to"]["about"] == c["el"]
    assert not any(c["kind"] == "whynot" for c in cards(chat, 1)) and folk(chat, "Туристы тоже платят") == 1
    go(chat, 1, a, "half"); go(chat, 1, a, "got")
    assert not any(c["kind"] == "whynot" for c in cards(chat, 1))


def test_agreed_before_ai_has_read(chat):
    a, b = start(chat, "да", "да")
    real, facil.enabled = facil.enabled, lambda: False
    c = say(chat, 0, "налоги").json()["id"]; d = say(chat, 0, "глупо автобус").json()["id"]
    assert go(chat, 1, c, "yes").json() == {"ok": True} == go(chat, 1, d, "yes").json()
    facil.enabled = real
    get(chat, 0); settled(chat)
    assert folk(chat, "Плачу налоги") == 2 and folk(chat, "Глупо не хотеть") == 1
    x = [k for k in cards(chat, 1) if k["kind"] == "which"]
    assert [k["at"] for k in x] == [d]                       # мыслей две — спрашиваем, с какой
    p = go(chat, 1, d, "").json() and go(chat, 1, d, "yes").json()["pick"]
    assert len(p) == 2 and go(chat, 1, d, "yes", el="all").status_code == 200 and folk(chat, "Пустить автобус") == 2
    assert not [k for k in cards(chat, 1) if k["kind"] == "which"]


def test_limits(chat):
    a, b = start(chat, "да", "да")
    assert go(chat, 0, a, "yes").status_code == 400 and go(chat, 1, 999, "yes").status_code == 404 and go(chat, 1, a, "bomb").status_code == 400
    from app import config
    config.CHAT_FIRST = True                                             # вернёт фикстура
    assert go(chat, 2, a, "yes").status_code == 404                      # сам ещё не ответил
    config.CHAT_FIRST = False
    go(chat, 1, a, "heart")
    from app import chat as mod
    chat.portal.call(mod.hide, 1, a)
    assert "re" not in st(chat, 1, a) and go(chat, 1, a, "yes").status_code == 404
    react.PER_MINUTE, was = 3, react.PER_MINUTE
    try:
        assert [go(chat, 0, b, "got").status_code for _ in range(5)][-1] == 429
    finally:
        react.PER_MINUTE = was


def test_export_has_numbers_not_people(chat):
    a, b = start(chat, "да", "да")
    go(chat, 1, a, "got")
    from app import chat as mod, interop, report, dialog_db as ddb
    x = chat.portal.call(mod.export, 1)
    assert x["reactions"] == {a: {"got": 1}}
    g = chat.portal.call(interop.build, 1)["@graph"]
    assert [n["reactions"] for n in g if "reactions" in n] == [{"понял вас": 1}]
    d = chat.portal.call(ddb.get_dialog, 1)
    assert "понял вас" in chat.portal.call(report.build, d)


def test_same_words_in_page_and_server():
    root = Path(__file__).resolve().parent.parent
    js, css = (root / "static/chat.js").read_text(), (root / "static/emoji.css").read_text()
    for name, want in (("REACT", react.KINDS), ("TONE", react.TONES)):
        assert dict(re.findall(r'(\w+): "([^"]+)"', re.search(rf"const {name} = \{{(.*?)\}};", js)[1])) == want
    for k in {*react.KINDS, *react.TONES}:
        assert f".em-{k} " in css and (root / f"static/emoji/{k}.webp").exists()
