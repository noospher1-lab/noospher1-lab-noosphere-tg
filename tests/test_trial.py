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
                elif w["type"] == "position":
                    places.append({"new": "undecided"} if name == "не знаю" else {"new": "position", "ref": name, "text": name})
                elif w["type"] == "question" and s["key"] not in broken:
                    places.append({"new": "question", "text": name + "?", **({"to": ref} if to else {})})
                elif w["type"] == "proposal":
                    places.append({"new": "proposal", "ref": name, "text": name})
                else:
                    side = (w.get("sides") or ("against",))[0]
                    kind = {"about": "question", "false": "argument"}.get(side) or ("position" if to in ("да", "нет") else "proposal")
                    places.append({"new": "argument", kind: ref, "side": side, "text": name})
            out.append({"id": m["id"], "places": places})
        return {"messages": out}
    return place


@pytest.fixture()
def play(tmp_path, monkeypatch):
    from app import chat, config, dialog, facil, trial
    for x in (dialog._keys, dialog._known, chat._inside, chat._ver, chat._tasks, chat._locks, chat._stuck, chat.feed._cache if hasattr(chat.feed, "_cache") else {}):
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


def test_command_runs_it_and_sends_the_page(client, monkeypatch):
    from app import facil, trial
    monkeypatch.setattr(facil, "enabled", lambda: False)
    assert "не подключён" in private(client, "/trial")[0]["text"]
    monkeypatch.setattr(facil, "enabled", lambda: True)
    monkeypatch.setattr(trial, "run", lambda: (None, "нет связи"))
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
