"""Обсуждение с фасилитатором: пропуск вслепую, разговор, позиция, карточки, раунды.
ИИ подменён: проверяется логика сервера, а не модель."""

import json
import re
import sqlite3
import time
import urllib.parse

import pytest

TOKEN = "123456:TEST-token"
ADMIN = 7


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    monkeypatch.setenv("PUBLIC_URL", "https://example.test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("AI_WORKER", "0")
    monkeypatch.setenv("ADMIN_IDS", str(ADMIN))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("VOICE", "off")
    import importlib
    from app import config, main, ai, dialog, facil, voice
    importlib.reload(config)
    for m in (main, ai, dialog, facil, voice):
        m.config = config
    dialog._keys.clear()

    async def facilitate(d, history, previous):
        n = sum(1 for t in history if t["role"] == "user")
        return {"reply": f"Вопрос {n}: почему вы так думаете?", "ready": n >= 2}

    async def summarize(d, history, correction=None, prev=None):
        said = [t["text"] for t in history if t["role"] == "user"]
        theses = [said[0]] + ([f"Исправлено: {correction}"] if correction else [])
        return theses

    async def check_paraphrase(card, text):
        return {"ok": "суть" in text, "note": "" if "суть" in text else "Упущена главная мысль."}

    async def build_cards(statements, cards, not_with):
        # «мир» и «переговоры» — одна карточка, остальное отдельно
        groups: dict[str, list] = {}
        for s in statements:
            key = "peace" if "мир" in s["theses"][0] else f"s{s['id']}"
            groups.setdefault(key, []).append(s)
        return {"assign": [], "updates": {},
                "new_cards": [{"title": g[0]["theses"][0][:50], "theses": g[0]["theses"],
                               "sids": [s["id"] for s in g]} for g in groups.values()]}

    async def group_replies(card, replies):
        return [{"text": "Сводка ответов", "stance": "partly", "n": len({r["pid"] for r in replies})}]

    for name, fn in dict(facilitate=facilitate, summarize=summarize, check_paraphrase=check_paraphrase,
                         build_cards=build_cards, group_replies=group_replies).items():
        monkeypatch.setattr(facil, name, fn)

    from app import config as cfg
    monkeypatch.setattr(cfg, "RULES", False)      # правила проверяются отдельно, в test_rules.py
    sent = []

    class FakeBot:
        async def call(self, method, **p):
            sent.append((method, p))
            if method == "getMe":
                return {"id": 42, "username": "noo_bot", "is_bot": True}
            if method == "sendMessage":
                return {"message_id": len(sent)}
            return True

        async def send_document(self, chat_id, filename, data, caption=""):
            sent.append(("sendDocument", {"chat_id": chat_id, "data": data}))

        async def close(self):
            pass

    async def ping():
        pass
    monkeypatch.setattr(facil, "ping", ping)          # тесты в сеть не ходят
    monkeypatch.setattr(main, "make_bot", lambda: FakeBot())
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.sent = sent
        c.db_path = str(tmp_path / "t.db")
        yield c


_uid = [1000]


def private(c, text, uid=ADMIN):
    from app import config
    _uid[0] += 1
    u = {"update_id": _uid[0], "message": {"message_id": _uid[0], "date": int(time.time()), "text": text,
                                           "chat": {"id": uid, "type": "private"}, "from": {"id": uid, "first_name": "A"}}}
    n = len(c.sent)
    r = c.post("/tg/webhook", json=u, headers={"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret()})
    assert r.status_code == 200
    for _ in range(100):
        if len(c.sent) > n:
            break
        time.sleep(0.02)
    return [p for m, p in c.sent[n:] if m == "sendMessage"]


def init_for(uid):
    from app import auth
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": uid, "first_name": "U"})}
    return urllib.parse.urlencode({**f, "hash": auth.sign(f, TOKEN)})


def get_pass(c, did, uid, code=""):
    from app import blind
    n = int(c.get(f"/api/d/{did}/info").json()["key_n"], 16)
    import os
    token = os.urandom(32)
    blinded, r_inv = blind.blind(n, token)
    r = c.post(f"/api/d/{did}/pass", json={"blinded": format(blinded, "x"), "code": code},
               headers={"X-Init-Data": init_for(uid)})
    if r.status_code != 200:
        return r
    sig = blind.unblind(n, int(r.json()["blind_sig"], 16), r_inv)
    assert blind.verify(n, token, sig)
    return token.hex() + "." + format(sig, "x")


def H(p):
    return {"X-Pass": p}


def new_dialog(c):
    out = private(c, "/new Как закончить войну | Как вы видите конец войны? | Говорим спокойно")
    did = int(re.search(r"Создано обсуждение (\d+)", out[0]["text"]).group(1))
    out = private(c, f"/invites {did} 3")
    codes = re.findall(r"[A-Z0-9]{4}-[A-Z0-9]{4}", out[0]["text"])
    assert len(codes) == 3
    private(c, f"/mode {did} rounds")
    private(c, f"/open {did}")
    return did, codes


def wait_round(c, did, rnd, tries=200):
    for _ in range(tries):
        m = c.get(f"/api/d/{did}/map").json()
        if any(x["round"] == rnd for x in m["rounds"]):
            return m
        time.sleep(0.02)
    raise AssertionError("раунд не закрылся")


def speak(c, did, p, first, second="потому что так"):
    assert c.post(f"/api/d/{did}/start", headers=H(p)).status_code == 200
    assert c.post(f"/api/d/{did}/say", json={"text": first}, headers=H(p)).json()["ready"] is False
    assert c.post(f"/api/d/{did}/say", json={"text": second}, headers=H(p)).json()["ready"] is True
    d = c.post(f"/api/d/{did}/summary", json={}, headers=H(p)).json()
    assert d["theses"][0] == first
    assert c.post(f"/api/d/{did}/confirm", json={"id": d["id"]}, headers=H(p)).status_code == 200


def test_pass_rules(client):
    c = client
    did, codes = new_dialog(c)
    assert get_pass(c, did, 101).status_code == 428            # без кода нельзя
    assert get_pass(c, did, 101, "ZZZZ-ZZZZ").status_code == 403
    p = get_pass(c, did, 101, codes[0])
    assert isinstance(p, str)
    assert get_pass(c, did, 101, codes[1]).status_code == 409   # второй пропуск тому же человеку — нет
    assert get_pass(c, did, 102, codes[0]).status_code == 403   # код одноразовый
    assert c.get(f"/api/d/{did}/me", headers=H(p)).status_code == 200
    # подделка и чужой ключ не проходят
    tok, sig = p.split(".")
    bad = tok + "." + format(int(sig, 16) + 1, "x")
    assert c.get(f"/api/d/{did}/me", headers=H(bad)).status_code == 401
    assert c.get(f"/api/d/{did}/me").status_code == 401
    did2, _ = new_dialog(c)
    assert c.get(f"/api/d/{did2}/me", headers=H(p)).status_code == 401
    # без Telegram пропуск не выдаётся
    r = c.post(f"/api/d/{did}/pass", json={"blinded": "ff", "code": codes[2]})
    assert r.status_code == 401
    # в базе нет связи между Telegram ID и участником
    con = sqlite3.connect(c.db_path)
    issued = [r[0] for r in con.execute("SELECT user_hash FROM d_issued")]
    assert issued and all("101" not in h for h in issued)
    cols = {r[1] for r in con.execute("PRAGMA table_info(d_participants)")}
    assert cols == {"dialog_id", "pid", "nick", "first_day"}
    assert not [r for r in con.execute("PRAGMA table_info(d_issued)") if r[1] in ("created_at", "pid")]


def test_draft_needs_admin(client):
    c = client
    out = private(c, "/new Черновик | Вопрос?")
    did = int(re.search(r"Создано обсуждение (\d+)", out[0]["text"]).group(1))
    assert get_pass(c, did, 300).status_code == 409
    assert isinstance(get_pass(c, did, ADMIN), str)            # организатор проверяет сам, без кода
    # не-организатору команды не отвечают
    assert all("Закрываю" not in m["text"] for m in private(c, f"/round {did}", uid=300))


def test_rounds_flow(client):
    c = client
    did, codes = new_dialog(c)
    a, b, z = (get_pass(c, did, 201, codes[0]), get_pass(c, did, 202, codes[1]), get_pass(c, did, 203, codes[2]))
    speak(c, did, a, "Нужен мир через переговоры")
    speak(c, did, b, "Нужен мир, но с гарантиями")
    speak(c, did, z, "Сначала вернуть территории")
    # пока раунд не закрыт, карты нет и чужих карточек нет
    assert c.get(f"/api/d/{did}/map").json()["rounds"] == []
    assert c.get(f"/api/d/{did}/me", headers=H(a)).json()["queue"] == []

    private(c, f"/round {did}")
    m = wait_round(c, did, 1)["rounds"][0]
    cards = m["data"]["cards"]
    assert len(cards) == 2 and m["data"]["participants"] == 3
    peace = next(x for x in cards if "мир" in x["title"])
    assert peace["supporters"] == 0 and peace["pending"] == 2     # объединённое ждёт согласия
    solo = next(x for x in cards if x is not peace)
    assert solo["supporters"] == 1                                # своя карточка — сразу своя
    import hashlib
    assert hashlib.sha256(json.dumps(m["data"], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest() == m["hash"]

    # раунд 2: согласие на слияние
    ma = c.get(f"/api/d/{did}/me", headers=H(a)).json()
    assert ma["round"] == 2 and ma["proposals"][0]["id"] == peace["id"]
    assert c.post(f"/api/d/{did}/link", json={"card_id": peace["id"], "accept": True}, headers=H(a)).status_code == 200
    assert c.post(f"/api/d/{did}/link", json={"card_id": peace["id"], "accept": False}, headers=H(b)).status_code == 200
    mb = c.get(f"/api/d/{did}/me", headers=H(b)).json()
    assert mb["proposals"] == [] and len(mb["my_cards"]) == 1 and mb["my_cards"][0]["id"] != peace["id"]

    # чужие карточки: своей в очереди нет, ответ только после пересказа
    mz = c.get(f"/api/d/{did}/me", headers=H(z)).json()
    q = [x["id"] for x in mz["queue"]]
    assert solo["id"] not in q and peace["id"] in q
    assert c.post(f"/api/d/{did}/reply", json={"card_id": peace["id"], "stance": "agree"},
                  headers=H(z)).status_code == 409
    assert c.post(f"/api/d/{did}/paraphrase", json={"card_id": solo["id"], "text": "своя карточка"},
                  headers=H(z)).status_code == 400
    r = c.post(f"/api/d/{did}/paraphrase", json={"card_id": peace["id"], "text": "Они хотят мира"}, headers=H(z))
    assert r.json() == {"ok": False, "note": "Упущена главная мысль."}
    r = c.post(f"/api/d/{did}/paraphrase", json={"card_id": peace["id"], "text": "суть: мир через переговоры"},
               headers=H(z))
    assert r.json()["ok"] is True
    assert c.post(f"/api/d/{did}/reply", json={"card_id": peace["id"], "stance": "disagree",
                                               "text": "Без гарантий это пауза"}, headers=H(z)).status_code == 200
    assert c.get(f"/api/d/{did}/me", headers=H(z)).json()["queue"][q.index(peace["id"])]["state"] == "replied"

    private(c, f"/round {did}")
    m2 = wait_round(c, did, 2)["rounds"][1]["data"]
    p2 = next(x for x in m2["cards"] if x["id"] == peace["id"])
    assert p2["supporters"] == 1 and p2["pending"] == 0
    assert p2["tally"] == {"agree": 0, "partly": 0, "disagree": 1}
    assert p2["replies"][0]["text"] == "Сводка ответов"
    assert len(m2["cards"]) == 3                                  # отказавшийся — отдельной карточкой

    # уточнение позиции заменяет прежнюю и снимает её с карточек
    speak(c, did, a, "Теперь думаю: мир только с гарантиями")
    ma = c.get(f"/api/d/{did}/me", headers=H(a)).json()
    assert ma["my_cards"] == [] and ma["statement"]["theses"][0].startswith("Теперь")

    # выгрузка для организатора и завершение
    private(c, f"/export {did}")
    doc = next(p for m_, p in c.sent if m_ == "sendDocument")
    exp = json.loads(doc["data"])
    assert len(exp["participants"]) == 3 and exp["turns"]
    private(c, f"/finish {did}")
    wait_round(c, did, 3)
    assert c.post(f"/api/d/{did}/start", headers=H(a)).status_code == 409


def test_start_link_and_correction(client):
    c = client
    did, codes = new_dialog(c)
    out = private(c, f"/start d{did}", uid=555)
    assert out and out[0]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"].endswith(f"/dialog?d={did}")
    p = get_pass(c, did, 555, codes[0])
    c.post(f"/api/d/{did}/start", headers=H(p))
    c.post(f"/api/d/{did}/say", json={"text": "Моя мысль"}, headers=H(p))
    d = c.post(f"/api/d/{did}/summary", json={"correction": "я про другое"}, headers=H(p)).json()
    assert d["theses"] == ["Моя мысль", "Исправлено: я про другое"]
    # правка руками сохраняется словами человека
    r = c.post(f"/api/d/{did}/confirm", json={"id": d["id"], "theses": ["Сам написал"]}, headers=H(p))
    assert r.status_code == 200
    me = c.get(f"/api/d/{did}/me", headers=H(p)).json()
    assert me["statement"]["theses"] == ["Сам написал"] and me["draft"] is None


def test_voicetest_page(client):
    assert "Голос прямо на телефоне" in client.get("/voicetest").text
    assert client.get("/voicetest/worker.js").headers["cross-origin-embedder-policy"] == "require-corp"
    assert private(client, "/voicetest")[0]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == "https://example.test/voicetest"
