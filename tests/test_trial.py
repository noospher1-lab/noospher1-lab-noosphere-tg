"""Прогон логики диалога (/trial). ИИ подменён: проверяется сам прогон, а не то, как модель понимает людей."""

import asyncio
import json

import pytest

from test_dialog import client, private  # noqa: F401


def oracle(broken=()):
    """Раскладывает ровно так, как ждёт сценарий. broken — реплики, где вопрос превращается в довод."""
    from app import trial
    by_text = {s["text"]: s for s in trial.SCRIPT}

    async def place(p):
        ids, out = {e["text"].rstrip("?"): e["id"] for e in p["map"]}, []
        for m in p["new"]:
            s, places = by_text[m["text"]], []
            for w in sorted((ws[0] for ws in s["want"]), key=lambda w: w.get("type") not in ("position", "proposal")):
                name, to = w.get("same") or w.get("name") or f"{s['key']} {len(places)}", w.get("to")
                ref = ids.get(to, to)
                if name in ids:
                    places.append({"element": ids[name]})
                elif "same" in w:
                    continue            # опорная мысль на карту не попала
                elif w["type"] == "position":
                    places.append({"new": "undecided"} if name == "не знаю" else {"new": "position", "ref": name, "text": name})
                elif w["type"] == "question" and s["key"] not in broken:
                    places.append({"new": "question", "text": name + "?", **({"to": ref} if to else {})})
                elif w["type"] == "proposal":
                    places.append({"new": "proposal", "ref": name, "text": name})
                else:
                    side = (w.get("sides") or ("against",))[0]
                    kind = {"about": "question", "false": "argument", "offpoint": "argument", "doubt": "argument"}.get(side) or ("position" if to in ("да", "нет") else "proposal")
                    places.append({"new": "argument", kind: ref, "side": side, "text": name})
            if s["where"] == "или":
                places.append({"element": ids["да"], "sure": False, "text": "Да, хочу решать за детей"})
            if s["fix"] in ids:
                places.append({"new": "fix", "element": ids[s["fix"]], "text": s["fix"] + " необязательно"})
            out.append({"id": m["id"], "places": places})
        return {"messages": out}
    return place


@pytest.fixture()
def play(tmp_path, monkeypatch):
    from app import chat, config, dialog, facil, trial
    for x in (dialog._keys, dialog._known, chat._vec, chat._inside, chat._ver, chat._tasks, chat._locks, chat._stuck, chat.feed._cache if hasattr(chat.feed, "_cache") else {}):
        x.clear()           # память прошлых обсуждений: в жизни у прогона свой процесс

    async def check(text, *a, **k):
        return None
    monkeypatch.setattr(facil, "check_message", check)
    monkeypatch.setattr(facil, "enabled", lambda: True)
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "trial.db"))
    for k in ("CHAT_DEBOUNCE", "CHAT_PER_MINUTE", "CHAT_PER_HOUR"):
        monkeypatch.setattr(config, k, getattr(config, k))      # play меняет их сам, вернуть после теста

    def go(place):
        monkeypatch.setattr(facil, "place_messages", place)
        return asyncio.run(trial.play())
    return go


def test_a_perfect_ai_gets_every_line_right(play):
    from app import trial
    r = play(oracle())
    assert [(x["key"], x["notes"]) for x in r["rows"] if x["verdict"] != "ok"] == [] and len(r["rows"]) == len(trial.SCRIPT) and not r["stop"]
    page = trial.page(json.loads(json.dumps(r)))
    assert f"Верно {len(trial.SCRIPT)} из {len(trial.SCRIPT)} (100%)" in page


def test_one_mistake_is_one_mistake(play):
    from app import trial
    v = {x["key"]: x for x in play(oracle(broken=("b4",)))["rows"]}
    assert v["b4"]["verdict"] == "bad" and any("Нет: вопрос" in n for n in v["b4"]["notes"])
    assert v["a3"]["verdict"] == "skip" and v["d2"]["verdict"] == "skip"          # опорная легла не туда: эти не засчитываются
    assert [k for k, x in v.items() if x["verdict"] == "bad"] == ["b4"]


def test_hopeless_run_stops_early(play):
    async def nothing(p):
        return {"messages": [{"id": m["id"], "places": []} for m in p["new"]]}
    r = play(nothing)
    assert len(r["rows"]) <= 12 and "ошибок в начале" in r["stop"]


def buttons_brain(p):
    """Раскладка для прогона кнопок: как разложил бы внимательный человек."""
    ids = {e["text"]: e["id"] for e in p["map"]}
    yes, no = "Да, хочу решать сам", "Нет, не хочу решать сам"

    def pos(t):
        return {"element": ids[t]} if t in ids else {"new": "position", "ref": t, "text": t}

    def why(t, text):
        return {"new": "argument", "position": ids.get(t, t), "side": "for", "text": text}
    out = []
    for m in p["new"]:
        t, r = m["text"], m["reply_to"] or {}
        hit = r.get("about") or next(iter([i for i in r.get("elements", []) if next(e for e in p["map"] if e["id"] == i)["type"] == "argument"]), None)
        if m.get("position_unchanged"):
            pl = [{"new": "argument", "position": m["position_now"], "side": "against", "text": "Пусть лучше решают депутаты"}]
        elif t.startswith("Честно"):
            pl = [{"new": "undecided"}, {"new": "question", "text": "Кто будет отвечать за ошибки?"}]
        elif t.startswith("Потому что"):
            pl = [why(yes, "Мне с этими решениями жить")]
        elif t.startswith(("Не все забывают", "Один принимает", "Это и сейчас")):
            pl = [{"new": "argument", "argument": hit, "side": "doubt", "text": t}]
        elif t.startswith(("Хотя нет", "Нет, не")):
            pl = [pos(no)] + ([why(no, t.split(". ", 1)[1])] if ". " in t else [])
        elif t.startswith(("Да, ", "Нет, всё-таки")):
            pl = [pos(yes)] + ([why(yes, t.split(". ", 1)[1])] if ". " in t else [])
        else:
            pl = []
        out.append({"id": m["id"], "places": pl})
    return {"messages": out}


def test_buttons_run_goes_through_every_step(play, monkeypatch):
    from app import facil, trial, trial_buttons
    monkeypatch.setattr(trial, "play", trial_buttons.play)

    async def check(text, *a, **k):
        kind = "privacy" if "Садовой" in text else "insult" if "баран" in text else ""
        return {"kind": kind, "why": "", "fix": "", "spots": {}} if kind else None
    monkeypatch.setattr(facil, "check_message", check)

    async def place(p):
        return buttons_brain(p)
    r = play(place)
    assert "\n".join(f"{x['who']} {x['text']}: {x['verdict']} {x['notes']} {x['fine']}" for x in r["rows"] if x["verdict"] != "ok") == ""
    assert len(r["rows"]) == trial_buttons.STEPS and "Прогон 2" in trial.page(r)
    v = r["view"]                 # карта прогона открывается сама по себе, без сервера и без Телеграма
    assert 'id="snapshot"' in v and "Люди и реплики выдуманы" in v and "/static/" not in v and "telegram.org" not in v


def test_command_runs_it_and_sends_the_page(client, monkeypatch):
    from app import facil, trial
    monkeypatch.setattr(facil, "enabled", lambda: False)
    assert "не подключён" in private(client, "/trial")[0]["text"]
    monkeypatch.setattr(facil, "enabled", lambda: True)
    monkeypatch.setattr(trial, "run", lambda which, model="": (None, "нет связи"))
    out = private(client, "/trial")
    assert "Запустил" in out[0]["text"]
    import time
    time.sleep(.3)
    assert any("нет связи" in p.get("text", "") for m, p in client.sent)


def test_real_process_never_sees_the_bot_token(monkeypatch):
    """Настоящий запуск отдельным процессом, без ключа: должен закончиться сам и объяснить почему."""
    from app import trial
    seen = {}
    real = trial.subprocess.run

    def run(cmd, **kw):
        seen.update(kw["env"])
        return real(cmd, **kw)
    monkeypatch.setattr(trial.subprocess, "run", run)
    r, why = trial.run()
    assert seen["BOT_TOKEN"] == "0:trial" and seen["DB_PATH"].endswith("trial.db")
    assert r and r["stop"], why


def test_big_map_alone_is_cheap(play, monkeypatch):
    import numpy as np

    from app import embed, facil, trial, trial_growth

    async def write(system, messages, *a, **k):
        return {"messages": [{"who": w["who"], "reply": None, "text": f"Реплика {w['who']}, потому что мне так кажется правильным"} for w in json.loads(messages[0]["content"])["who"]]}

    async def vec(texts):
        return [np.eye(4, dtype="float32")[len(t) % 4] for t in texts]
    monkeypatch.setattr(facil, "_ask", write)
    monkeypatch.setattr(embed, "embed_texts", vec)
    monkeypatch.setattr(embed, "status", lambda: "ready")
    monkeypatch.setattr(trial, "play", lambda: trial_growth.play(budget=1.5, single=12, batches=0, title="Прогон 4: большая карта"))

    async def place(p):
        return {"messages": [{"id": m["id"], "places": [{"new": "position", "ref": "p", "text": "Да"}, {"new": "argument", "position": "p", "side": "for", "text": m["text"]}]} for m in p["new"]]}
    r = play(place)
    assert not r["stop"] and [p["map"] > n * .9 for p, n in zip(r["probes"], (1000, 5000))] == [True, True] and r["messages"] <= 22
    assert 'id="snapshot"' in r["view"]
    assert "Прогон 4" in trial.page(json.loads(json.dumps(r)))


def test_growth_run_measures_price_and_survives_big_map(play, monkeypatch):
    import numpy as np

    from app import embed, facil, trial, trial_growth
    n = [0]

    async def write(system, messages, *a, **k):
        d = json.loads(messages[0]["content"])
        n[0] += 1
        return {"messages": [{"who": w["who"], "reply": d["chat"][-1]["id"] if d["chat"] and i % 2 else None, "text": f"Реплика {n[0]}-{i}, потому что мне так кажется правильным"} for i, w in enumerate(d["who"])]}

    async def vec(texts):
        out = [np.random.default_rng(abs(hash(t)) % 2**32).normal(size=16).astype("float32") for t in texts]
        return [v / np.linalg.norm(v) for v in out]
    monkeypatch.setattr(facil, "_ask", write)
    monkeypatch.setattr(embed, "embed_texts", vec)
    monkeypatch.setattr(embed, "status", lambda: "ready")
    monkeypatch.setattr(trial, "play", lambda: trial_growth.play(single=60, batches=1, sizes=(1000,)))
    shown = []

    async def place(p):
        shown.append(len(p["map"]))
        return {"messages": [{"id": m["id"], "places": [{"new": "position", "ref": "p", "text": "Да"}, {"new": "argument", "position": "p", "side": "for", "text": m["text"]}, {"new": "question", "text": m["text"] + "?"}]} for m in p["new"]]}
    r = play(place)
    assert not r["stop"] and len(r["points"]) == 60 and r["messages"] >= 75 and r["probes"][0]["map"] > 1000
    assert max(shown) < 160                 # карта в тысячу мыслей, а ИИ видит только близкое
    assert "Сколько стоила бы большая карта" in trial.page(json.loads(json.dumps(r)))
    assert r["tree"][0][3] >= 1 and "Карта, как её сложил ИИ" in trial.page(r)


def test_correcting_oneself_may_also_answer_the_question():
    from app import trial
    s = next(x for x in trial.SCRIPT if x["key"] == "c6")
    e = {"id": 9, "type": "argument", "side": "about", "text": "Не обязательно", "parent_id": 5, "up": "Что делать?"}
    assert trial.judge(s, [e], {}, False, set())[0] == "ok"
    assert trial.judge(s, [dict(e, side="for")], {}, False, set())[0] == "bad"


def test_cheaper_model_goes_only_to_the_trial(client, monkeypatch):
    import time

    from app import facil, trial
    asked = []
    monkeypatch.setattr(facil, "enabled", lambda: True)
    monkeypatch.setattr(trial, "run", lambda which, model="": asked.append((which, model)) or (None, "стоп"))
    for t in ("/trial 1 sonnet", "/trial 4", "/trial 1 gpt"):
        private(client, t)
        time.sleep(.3)
    assert asked == [(1, "sonnet"), (4, "")]


def test_process_gets_the_model_and_the_mode(monkeypatch):
    from app import trial
    env = {}
    monkeypatch.setattr(trial.subprocess, "run", lambda cmd, **kw: env.update(kw["env"], cmd=cmd) or type("P", (), {"stderr": b"", "returncode": 1}))
    trial.run(1, "sonnet")
    assert env["MODEL_CHAT_MAP"] == trial.MODELS["sonnet"]
    trial.run(4)
    assert env["cmd"][-1] == "big"
