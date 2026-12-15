"""Сквозной прогон теста: приглашение, правила, шесть раундов, «Кольцо»,
согласие на публикацию, карта позиций, смена позиции, варианты, итог, /forget.
Telegram и модель подменены."""

import asyncio
import importlib

import pytest

ADMIN = 1000


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FACIL_BOT_TOKEN", "1:T")
    monkeypatch.setenv("FACIL_DB_PATH", str(tmp_path / "f.db"))
    monkeypatch.setenv("ADMIN_IDS", str(ADMIN))
    monkeypatch.setenv("WHISPER_MODEL", "")
    from facil import config, db, ai, bot
    importlib.reload(config)
    db.reset()
    for m in (db, ai, bot):
        m.config = config

    sent = []

    class FakeBot:
        async def call(self, method, **p):
            if method == "sendMessage":
                sent.append((p["chat_id"], p["text"], p.get("reply_markup")))
            return {"message_id": 1}

    bot.state["bot"] = FakeBot()
    bot.state["me"] = {"username": "noo_test_bot"}

    async def talk(question, history, clarified, context=""):
        people = [h for h in history if h["role"] == "person"]
        if "дурак" in people[-1]["text"]:
            return {"action": "rules", "text": "Давай без оскорблений."}
        if "техническ" in people[-1]["text"]:
            return {"action": "tech", "text": "заготовка"}
        if clarified == 0 and len(people) == 1:
            return {"action": "ask", "text": "А на каком примере?"}
        joined = " ".join(h["text"] for h in people)
        return {"action": "paraphrase", "ring": "Если я правильно понял, " + joined, "card": "Я считаю: " + joined}

    async def strip(ring, card, what):
        return {"ring": ring.replace("Киев", ""), "card": card.replace("Киев", "")}

    async def cluster(cards):
        ids = [c["id"] for c in cards]
        return [{"title": "Могут, если разберутся", "summary": "Люди справятся.", "card_ids": ids[:1], "opposite": 1},
                {"title": "Не могут, нужны профессионалы", "summary": "Слишком сложно.", "card_ids": ids[1:], "opposite": 0}]

    async def check_retell(position, text):
        return {"ok": "сложно" in text, "feedback": "Упущено главное."}

    async def options(payload):
        return [{"text": "Местные вопросы решают жители", "by_ai": False}, {"text": "Смешанная модель", "by_ai": True}]

    async def summary(payload):
        return {"agree": ["Нужна информация"], "disagree": ["Кто решает войну"]}

    for name, fn in dict(talk=talk, strip=strip, cluster=cluster, check_retell=check_retell,
                         options=options, summary=summary).items():
        monkeypatch.setattr(ai, name, fn)
    yield db, bot, sent
    db.reset()


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def msg(bot, chat, text):
    run(bot.handle_update({"message": {"chat": {"id": chat, "type": "private"}, "from": {"id": chat}, "text": text}}))


def btn(bot, chat, data):
    run(bot.handle_update({"callback_query": {"id": "q", "data": data,
                                              "message": {"chat": {"id": chat, "type": "private"}}}}))


def last(sent, chat):
    return [s for s in sent if s[0] == chat][-1]


def buttons(sent, chat):
    mk = last(sent, chat)[2] or {}
    return [b["callback_data"] for row in mk.get("inline_keyboard", []) for b in row]


def confirm(bot, chat, public=True):
    btn(bot, chat, "ring:ok")
    btn(bot, chat, "priv:yes")
    btn(bot, chat, "pub:yes" if public else "pub:no")


def test_full_flow(env):
    db, bot, sent = env
    A, B, C = 11, 12, 13

    # без приглашения не пускает
    msg(bot, A, "/start")
    assert "приглашение" in last(sent, A)[1]

    msg(bot, ADMIN, "/invite 3")
    codes = [l.split("start=")[1] for l in last(sent, ADMIN)[1].splitlines() if "start=" in l]
    assert len(codes) == 3
    for chat, code in zip((A, B, C), codes):
        msg(bot, chat, f"/start {code}")
        assert "Согласен с правилами" in last(sent, chat)[1]
    # приглашение одноразовое
    msg(bot, 99, f"/start {codes[0]}")
    assert "использована" in last(sent, 99)[1]

    btn(bot, A, "agree")
    btn(bot, B, "agree")
    btn(bot, C, "disagree")
    assert db.by_chat(C) is None  # не согласен — данных нет

    # раунд 1
    msg(bot, ADMIN, "/open 1")
    assert "2 участникам" in last(sent, ADMIN)[1]
    msg(bot, A, "Да, могут")
    assert last(sent, A)[1] == "А на каком примере?"
    msg(bot, A, "В Киев мы сами решили про парк")
    assert last(sent, A)[1].startswith("Если я правильно понял")
    # убрать данные, по которым можно узнать
    btn(bot, A, "ring:ok")
    btn(bot, A, "priv:no")
    msg(bot, A, "убери город")
    assert "Киев" not in last(sent, A)[1]
    confirm(bot, A)
    # второй вопрос раунда
    assert "случай" in last(sent, A)[1]
    msg(bot, A, "а как это техническое будет работать?")
    assert "заготовка" in last(sent, A)[1]
    msg(bot, A, "Был случай с двором")
    msg(bot, A, "подробнее")
    btn(bot, A, "ring:fix")
    msg(bot, A, "не двор, а парк")
    confirm(bot, A, public=False)
    assert db.is_done(db.by_chat(A)["pid"], 1)

    msg(bot, B, "Нет, это сложно")
    msg(bot, B, "законы сложные")
    confirm(bot, B)
    msg(bot, B, "опыт")
    msg(bot, B, "ещё")
    confirm(bot, B)

    assert db.one("select count(*) c from cards where public=1")["c"] == 3

    # раунд 2: без позиций не открывается
    msg(bot, ADMIN, "/open 2")
    assert "build_positions" in last(sent, ADMIN)[1]
    msg(bot, ADMIN, "/build_positions")
    msg(bot, ADMIN, "/open 2")
    ps = db.q("select * from positions order by id")
    assert len(ps) == 2 and ps[0]["opposite"] == ps[1]["id"]
    assert "покажу после" in last(sent, A)[1]  # чисел до выбора нет
    btn(bot, A, f"pos:{ps[0]['id']}")
    btn(bot, A, f"mode:full:{ps[0]['id']}")
    assert "Сейчас на карте" in last(sent, A)[1]
    btn(bot, B, "pos:missing")
    msg(bot, B, "Пусть решают выборочно")
    msg(bot, B, "по жребию")
    confirm(bot, B)
    assert db.one("select count(*) c from positions")["c"] == 3

    # раунд 3: пересказ самой далёкой позиции
    msg(bot, ADMIN, "/open 3")
    assert "Не могут, нужны профессионалы" in last(sent, A)[1]
    msg(bot, A, "они против")
    assert "Упущено" in last(sent, A)[1]
    msg(bot, A, "говорят, что это сложно")
    assert "Что в этой позиции" in last(sent, A)[1]
    msg(bot, A, "верно что сложно")
    msg(bot, A, "но учиться можно")
    confirm(bot, A)
    assert db.is_done(db.by_chat(A)["pid"], 3)

    # смена позиции с причиной
    msg(bot, A, "/positions")
    btn(bot, A, f"pos:{ps[1]['id']}")
    btn(bot, A, f"mode:part:{ps[1]['id']}")
    msg(bot, A, "кроме законов")
    assert "сдвинуло" in last(sent, A)[1]
    msg(bot, A, "пересказ чужой позиции")
    assert db.one("select reason from changes")["reason"] == "пересказ чужой позиции"

    # раунды 4–6
    msg(bot, ADMIN, "/open 4")
    msg(bot, A, "референдум")
    msg(bot, A, "онлайн")
    confirm(bot, A)
    msg(bot, ADMIN, "/build_options")
    msg(bot, ADMIN, "/open 5")
    o = db.q("select id from options order by id")
    btn(bot, A, f"opt:{o[0]['id']}:accept")
    btn(bot, A, f"opt:{o[1]['id']}:cond")
    msg(bot, A, "если есть контроль")
    assert db.is_done(db.by_chat(A)["pid"], 5)
    msg(bot, ADMIN, "/build_summary")
    msg(bot, ADMIN, "/open 6")
    assert any("Где согласны" in s[1] for s in sent if s[0] == A)
    for _ in range(2):
        msg(bot, A, "да, сдвинулось")
        msg(bot, A, "пересказ")
        confirm(bot, A)
    assert "последний раунд" in last(sent, A)[1]

    msg(bot, ADMIN, "/results")
    assert "сменили позицию: 1" in last(sent, ADMIN)[1]

    # нарушения: напоминание, предупреждение с сигналом организатору, исключение
    msg(bot, ADMIN, "/invite 1")
    code = last(sent, ADMIN)[1].split("start=")[1].strip()
    D = 14
    msg(bot, D, f"/start {code}")
    btn(bot, D, "agree")
    nick = db.by_chat(D)["nick"]
    msg(bot, D, "да")  # открыт раунд 6, первый вопрос
    msg(bot, D, "все дураки")
    assert last(sent, D)[1] == "Давай без оскорблений."
    msg(bot, D, "ну дураки же")
    assert "исключит" in last(sent, D)[1]
    assert f"/kick {nick}" in last(sent, ADMIN)[1]
    assert not db.q("select 1 from cards where pid=?", db.by_chat(D)["pid"])
    msg(bot, ADMIN, f"/kick {nick}")
    assert "исключён" in last(sent, D)[1]
    msg(bot, D, "а я ещё скажу")
    assert "исключён" in last(sent, D)[1]
    assert db.by_chat(D)["pid"] not in db.active_pids()

    # /forget стирает всё
    pid = db.by_chat(A)["pid"]
    msg(bot, A, "/forget")
    btn(bot, A, "forget:yes")
    assert db.by_pid(pid) is None and not db.q("select 1 from cards where pid=?", pid)
