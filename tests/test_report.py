"""Журнал и отчёт теста: ошибки ИИ, шаги, сбои, сообщения и деньги по людям. Лишнего не хранит."""

import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest

from test_chat import ask_of, by_text, chat, say, settled, shift  # noqa: F401
from test_dialog import H, client, private  # noqa: F401


def db(c, sql, *a):
    from app import dialog_db as ddb
    return c.portal.call(ddb._all, sql, a)


def log(c, who=None, **b):
    return c.post("/api/d/1/log", json=b, headers=H(c.p[who]) if who is not None else {})


def report(c):
    from app import dialog_db as ddb, report as r
    d = c.portal.call(ddb.get_dialog, 1)
    return c.portal.call(r.build, d)


def test_wrong_keeps_what_ai_thought(chat):
    chat.box["place"] = by_text
    m = say(chat, 0, "да, потому: мои налоги").json()["id"]
    settled(chat)
    chat.post("/api/d/1/chat/detach", json={"id": m}, headers=H(chat.p[0]))
    e = json.loads(db(chat, "SELECT data FROM d_events WHERE kind='wrong'")[0]["data"])
    assert e["msg"] == m and [x["text"] for x in e["els"]] == ["Да", "мои налоги"]
    page = report(chat)
    assert "ИИ понял так: довод за: «мои налоги»" in page and "нажали 1 раз" in page


def test_held_text_is_never_stored(chat):
    chat.box["hold"] = {"kind": "privacy", "why": "Серебрякова 34", "fix": "в районе"}
    say(chat, 0, "Живу на Серебрякова 34")
    from app import dialog_db as ddb
    everything = "".join(str(db(chat, f"SELECT * FROM {t['name']}")) for t in db(chat, "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'd_%'"))
    assert "Серебрякова" not in everything and "privacy" in everything and "Серебрякова" not in report(chat)


def test_client_log_takes_only_known_steps(chat, monkeypatch):
    from app import config
    assert log(chat, kind="welcome").json()["ok"] and not log(chat, kind="chat").json()["ok"]
    assert log(chat, 0, kind="open").json()["ok"] and not log(chat, 0, kind="typed", text="черновик").json()["ok"]
    log(chat, 0, kind="open", text="черновик")
    log(chat, 1, kind="error", where="/chat", what="<script>x</script>", app="android 8", text="черновик")
    assert "черновик" not in str(db(chat, "SELECT * FROM d_events"))
    assert "&lt;script&gt;" in report(chat) and "<script>" not in report(chat)
    monkeypatch.setattr(config, "RULES", True)               # до согласия ничего о нике не пишем
    assert not log(chat, 2, kind="open").json()["ok"]


def test_money_is_split_between_people(chat):
    from app import facil, journal
    for i in range(3):
        say(chat, i, f"мысль {i}")
    settled(chat)
    who = {r["text"]: r["pid"] for r in db(chat, "SELECT text, pid FROM d_chat")}
    a, b = who["мысль 0"], who["мысль 1"]

    async def spend():
        journal.FOR.set((1, (a, a, b)))
        await journal.ai("place", "claude-opus-5-5", time.monotonic(), NS(input_tokens=300_000, output_tokens=60_000, cache_read_input_tokens=1_000_000, cache_creation_input_tokens=80_000))
        journal.FOR.set((1, (b,)))
        await journal.ai("check", "claude-haiku-4-5", time.monotonic(), NS(input_tokens=100_000, output_tokens=0))
        await journal.ai("check", "новая-модель", time.monotonic(), None, "APIStatusError 529")
    chat.portal.call(spend)
    rows = db(chat, "SELECT * FROM d_ai")
    s = journal.shares(rows)          # 1.2 + 0.4 + 0.2 + 1.2 = 3.0
    assert round(s[a]["usd"], 6) == 2.0 and round(s[b]["usd"], 6) == 1.1 and s[a]["calls"] == 1 and s[b]["calls"] == 3
    page = report(chat)
    assert "всего $3.100" in page and "новая-модель" in page and "529" in page and "3.100" in page


def test_every_model_call_is_logged(monkeypatch):
    from app import config, facil, journal
    got = []

    async def ai(what, model, t0, usage=None, err=""):
        got.append((what, usage, err))
    monkeypatch.setattr(journal, "ai", ai)

    def answer(text, wait=0):
        async def create(**kw):
            await asyncio.sleep(wait)
            return NS(content=[NS(type="text", text=text)], stop_reason="end_turn", usage="u")
        monkeypatch.setattr(facil, "_client", NS(messages=NS(create=create)))
    answer('{"hold": null}')
    assert asyncio.run(facil.check_message("привет")) is None
    answer("нет")
    with pytest.raises(ValueError):
        asyncio.run(facil.place_messages({}))
    answer("{}", wait=5)

    async def slow():
        await asyncio.wait_for(facil.check_message("привет"), 0.05)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(slow())
    assert got[0] == ("check", "u", "") and [g[0] for g in got[1:3]] == ["place"] * 2 and "нечитаемый" in got[1][2]
    assert got[3] == ("check", None, "не успел ответить")


def test_report_command_is_for_admin(chat):
    from app import main
    sent = []

    async def doc(chat_id, name, data, caption="", mime=""):
        sent.append((name, data.decode(), mime))
    main.state["bot"].send_document = doc
    chat.box["place"] = by_text
    say(chat, 0, "да"); settled(chat); say(chat, 0, "нет")
    shift(chat, 0, ask_of(settled(chat, 0))["id"], True)
    private(chat, "/report 1", uid=555)
    assert not sent
    private(chat, "/report 1")
    for _ in range(100):
        if sent:
            break
        time.sleep(0.02)
    assert sent[0][0] == "report-1.html" and sent[0][2] == "text/html" and "«Да» → «Нет»" in sent[0][1]


def test_each_message_has_its_own_price(chat):
    from app import facil, journal
    chat.box["place"] = by_text
    a = say(chat, 0, "да, потому: " + "налоги " * 60).json()["id"]
    b = say(chat, 1, "нет").json()["id"]
    settled(chat)

    async def spend():
        journal.FOR.set((1, ("x", "y")))
        journal.MIDS.set((a, b))
        journal.PARTS.set({"instruction": 9000, "map": 3000, "text": 1000})
        await journal.ai("place", "claude-opus-5-6", time.monotonic(), NS(input_tokens=4000, output_tokens=1000, cache_read_input_tokens=5000, cache_creation_input_tokens=0,
                                                                         output_tokens_details=NS(thinking_tokens=800)))
        journal.FOR.set((1, ("y",))); journal.MIDS.set(()); journal.PARTS.set({"instruction": 100, "text": 100})
        await journal.ai("check", "claude-haiku-4-5", time.monotonic(), NS(input_tokens=1000, output_tokens=0))
        await journal.checked(1, "y", b)
    chat.portal.call(spend)
    rows = db(chat, "SELECT * FROM d_ai")
    s = journal.split(rows[0])
    assert {k: round(v, 6) for k, v in s.items()} == {"instruction": .001, "map": .012, "text": .004, "think": .016, "answer": .004}
    assert abs(sum(s.values()) - journal.cost(rows[0])) < 1e-9
    per = journal.by_message(rows)
    assert round(per[a]["usd"], 6) == .0185 and round(per[b]["usd"], 6) == .0195 and per[a]["map"] == 3000
    page = report(chat)
    assert "Размышление ИИ: 43%" in page and "до 700 знаков" in page and "Расход не записан" not in page
    assert "2 вызовов ИИ" in page and "$0.019 на человека" in page


def test_request_parts_are_measured_without_texts(monkeypatch):
    from app import facil, journal
    seen = []

    async def ai(*a):
        seen.append(dict(journal.PARTS.get()))
    monkeypatch.setattr(journal, "ai", ai)

    async def create(**kw):
        return NS(content=[NS(type="text", text="{}")], stop_reason="end_turn", usage=None)
    monkeypatch.setattr(facil, "_client", NS(messages=NS(create=create)))

    async def go():
        await facil.place_messages({"map": [{"id": 1, "text": "секрет"}], "new": [{"text": "тайна"}], "context": []})
    asyncio.run(go())
    assert set(seen[0]) == {"instruction", "map", "text"} and all(isinstance(v, int) for v in seen[0].values())
