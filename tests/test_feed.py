"""Один снимок на всех: изменения, наложенные по одному, дают ровно то же, что полная загрузка. И выгрузка для других."""

import asyncio
import json
import random

import pytest

SEED = int(__import__("os").environ.get("SEED", 7))

from test_cards import CROWD, TIME, ai
from test_chat import chat, get, say, settled  # noqa: F401
from test_dialog import H, client, private  # noqa: F401


class Phone:
    """То же, что делает chat.js."""

    def __init__(self, c, who):
        self.c, self.who = c, who
        self.x = get(c, who)

    def pull(self):
        x = self.x
        last = x["msgs"][-1]["id"] if x["msgs"] else 0
        r = self.c.get(f"/api/d/1/chat?after={last}&v={x['v']}&d=1&m={int(x['full'])}", headers=H(self.c.p[self.who])).json()
        if r.get("same"):
            return
        assert r["delta"]
        self.size = len(json.dumps(r["map"]["set"])) + len(json.dumps(r["states"]))
        states = {k: {"s": s["s"], "els": s["els"]} for k, s in x["states"].items()}
        states.update(r["states"])
        for k, m in r["mine"].items():
            states[k] = {**states[k], **m}
        known = {p["id"]: p for g in r["map"]["order"] for p in x["map"][g]} | {int(k): p for k, p in r["map"]["set"].items()}
        hid, back = "Сообщение скрыто.", {m["id"]: m for m in r["again"]}
        x["msgs"] = [back.get(m["id"], m) for m in x["msgs"]]
        for m in x["msgs"] + r["msgs"]:
            if states[str(m["id"])]["s"] == "hidden":
                m["text"] = hid
            if m["reply"] and states.get(str(m["reply"]["id"]), {}).get("s") == "hidden":
                m["reply"].update(text=hid, part=False)
        self.x = dict(r, msgs=x["msgs"] + r["msgs"], states=states,
                      map={"people": r["map"]["people"], "moved": r["map"]["moved"], **{g: [known[i] for i in o] for g, o in r["map"]["order"].items()}})


def same(a, b):
    for k in ("msgs", "states", "map", "cards", "nick", "closed", "stuck", "full"):
        assert a[k] == b[k], k


def test_changes_add_up_to_full_state(chat, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CHAT_WAIT", 0.05)
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 999)
    chat.box["place"] = ai(TIME, CROWD)
    for i in range(3):
        say(chat, i, ["да: мои налоги", "нет: нет времени", "вопрос: кто считает?"][i])
    settled(chat)
    phones = [Phone(chat, i) for i in range(3)]
    rnd = random.Random(SEED)
    texts = ["да", "нет", "да: люди умнее", "нет: людьми легко управлять", "вопрос: кто проверит?", "болтовня", "нет: некогда"]
    for step in range(60):
        who, h = rnd.randrange(3), None
        h = H(chat.p[who])
        s = get(chat, who)
        act = rnd.choice(["say", "say", "say", "detach", "restore", "ask", "card", "card", "hide", "show", "keep", "more", "change", "change", "undo", "still"])
        mine = [m["id"] for m in s["msgs"] if m["mine"]]
        if act == "say":
            say(chat, who, rnd.choice(texts))
        elif act == "detach" and mine:
            i = rnd.choice(mine)
            els = s["states"][str(i)]["els"]
            chat.post("/api/d/1/chat/detach", json={"id": i, "el": rnd.choice(els) if els and rnd.random() < .5 else None}, headers=h)
        elif act == "restore":
            for i, st in s["states"].items():
                for o in st.get("off", [])[:1]:
                    chat.post("/api/d/1/chat/restore", json={"id": int(i), "el": o["id"]}, headers=h)
        elif act == "ask":
            for st in s["states"].values():
                if "ask" in st:
                    a = st["ask"]
                    chat.post("/api/d/1/chat/shift" if a["stage"] == "ask" else "/api/d/1/chat/why",
                              json={"id": a["id"], "yes": rnd.random() < .6, "reason": "", "convinced": None}, headers=h)
                    break
        elif act == "card" and s["cards"]:
            c = rnd.choice(s["cards"])
            chat.post("/api/d/1/chat/card", json={"id": c["id"], "act": rnd.choice(["later", "skip", "agree"]), "to": None, "drop": "mine" in c and rnd.random() < .6}, headers=h)
        elif act == "change" and mine:
            i = rnd.choice(mine)
            els = s["states"][str(i)]["els"]
            if els:
                chat.post("/api/d/1/chat/change", json={"msg": i, "el": rnd.choice(els), "how": rnd.choice(["wrong", "wrong", "reword", "drop", "moved"]),
                                                        "text": rnd.choice(["слова раз", "слова два", "мои налоги"]), "by": None,
                                                        "to": rnd.choice(["same", "question", "proposal"] + [p["id"] for p in s["map"]["positions"]])}, headers=h)
        elif act == "undo":
            for st in s["states"].values():
                for o in st.get("swap", [])[:1]:
                    chat.post("/api/d/1/chat/change", json={"how": "undo", "id": o["id"]}, headers=h)
        elif act == "still":
            for c in s["cards"]:
                if c["kind"] == "still":
                    chat.post("/api/d/1/chat/card", json={"id": c["id"], "act": rnd.choice(["fits", "unfit", "later"])}, headers=h)
        elif act == "keep":
            for st in s["states"].values():
                for o in st.get("gave", [])[:1]:
                    chat.post("/api/d/1/chat/keep", json={"el": o["id"]}, headers=h)
        elif act == "show":
            for i, st in list(s["states"].items())[::-1]:
                if st["s"] == "hidden":
                    private(chat, f"/show 1 {i}")
                    break
        elif act == "more":
            for x in chat.get("/api/d/1/chat/more", headers=h).json()["more"][:1]:
                chat.post("/api/d/1/chat/card", json={"act": "take", "el": x["el"]}, headers=h)
        elif act == "hide" and rnd.random() < .3 and s["msgs"]:
            private(chat, f"/hide 1 {rnd.choice(s['msgs'])['id']}")
        if rnd.random() < .5:                                   # телефоны обновляются вразнобой
            phones[rnd.randrange(3)].pull()
        if step % 10 == 9:
            settled(chat)
            for i, p in enumerate(phones):
                fresh = get(chat, i)
                p.pull(); p.pull()
                same(p.x, fresh)
    from app import chat as srv
    fresh = chat.portal.call(srv.build_map, 1)                  # снимок не отстаёт от базы
    assert json.loads(json.dumps(phones[0].x["map"])) == json.loads(json.dumps(fresh)) or not phones[0].x["full"]


def test_only_changes_travel(chat, monkeypatch):
    from app import config, feed
    monkeypatch.setattr(config, "CHAT_WAIT", 0.05)
    monkeypatch.setattr(config, "CHAT_PER_MINUTE", 999)
    chat.box["place"] = ai()
    for k in range(25):
        say(chat, k % 3, f"{'да' if k % 2 else 'нет'}: довод номер {k}")
    settled(chat)
    p = Phone(chat, 0)
    say(chat, 1, "вопрос: кто считает голоса?"); settled(chat)
    p.pull()
    assert p.size < 700 < len(json.dumps(p.x["map"])) / 3
    was = feed.builds
    for i in range(3):
        get(chat, i); get(chat, i)
    assert feed.builds == was                                   # никто ничего не менял — собирать нечего


def test_opening_moves_shows_whole_map(chat, monkeypatch):
    """Человек без позиции не видит чужих переходов. Как только позиция появилась, карта приходит целиком."""
    from app import config
    monkeypatch.setattr(config, "CHAT_WAIT", 0.05)
    chat.box["place"] = ai()
    say(chat, 0, "да: мои налоги"); settled(chat); say(chat, 0, "нет"); s = settled(chat, 0)
    a = next(x["ask"] for x in s["states"].values() if "ask" in x)
    chat.post("/api/d/1/chat/shift", json={"id": a["id"], "yes": True}, headers=H(chat.p[0]))
    say(chat, 1, "болтовня"); settled(chat)
    p = Phone(chat, 1)
    assert not p.x["full"] and p.x["map"]["moved"] == 0 and not any(x["came"] or x["left"] for x in p.x["map"]["positions"])
    say(chat, 1, "нет: некогда"); settled(chat)
    p.pull(); p.pull()
    assert p.x["full"] and p.x["map"]["moved"] == 1
    same(p.x, get(chat, 1))


def test_interop_file(chat):
    from app import interop
    chat.box["place"] = ai(TIME)
    a = say(chat, 0, "да: мои налоги").json()["id"]; settled(chat)
    say(chat, 1, "нет: нет времени"); say(chat, 2, "вопрос: кто считает?"); settled(chat)
    chat.post("/api/d/1/chat", json={"text": "Почему?", "parent_id": a, "quote": "мои"}, headers=H(chat.p[2])); settled(chat)
    bad = say(chat, 1, "скрытое сообщение").json()["id"]; settled(chat); private(chat, f"/hide 1 {bad}")
    x = chat.portal.call(interop.build, 1)
    raw = json.dumps(x, ensure_ascii=False)
    g = {n["@id"]: n for n in x["@graph"]}
    assert len(g) == len(x["@graph"]) and "скрытое сообщение" not in raw and "place" not in raw
    for n in g.values():
        if n["@type"] == "Statement":
            assert n["role"] in {"Question", "Belief", "Fact", "Evidence", "Refutation", "Summary", "Proposal", "Decision"}
            assert n.get("inResponseTo") is None or n["inResponseTo"] in g
            assert next(iter(n["madeBy"].values())) in g and all(i in g for i in n.get("expressedBy", []))
    arg = next(n for n in g.values() if n.get("content") == "мои налоги")
    assert arg["role"] == "Evidence" and arg["relation"] == "supports" and g[arg["inResponseTo"]]["content"] == "да"
    said = next(n for n in g.values() if n.get("content") == "Почему?")
    assert said["quote"] == "мои" and g[said["inResponseTo"]]["content"] == "да: мои налоги"
    from app import dialog_db as ddb
    pids = [r["pid"] for r in chat.portal.call(ddb._all, "SELECT pid FROM d_participants")]
    assert not any(p in raw for p in pids)
    jsonld = pytest.importorskip("pyld").jsonld
    flat = jsonld.expand(x)                                     # каждое поле понятно чужой программе, ничего не потерялось
    nodes = {n["@id"]: n for n in (flat[0]["@graph"] if "@graph" in flat[0] else flat)}
    assert len(nodes) == len(g) and all(len(nodes[i]) == len(g[i]) for i in g)
    assert nodes[arg["@id"]]["http://deliberation.org/ontology#content"][0]["@value"] == "мои налоги"
