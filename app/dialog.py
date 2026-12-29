"""Обсуждение с ИИ-фасилитатором: анонимный пропуск, разговор, позиции, карточки, раунды.

Как идёт обсуждение
  Раунд 1. Каждый наедине говорит с фасилитатором (текстом или голосом). Когда
  позиция ясна, ИИ формулирует её тезисами — «как я вас понял». Человек
  подтверждает или поправляет. Без подтверждения позиция никуда не идёт.
  Закрытие раунда (организатор, /round). Похожие позиции собираются в карточки.
  Карта раунда публикуется целиком, с хэшем: в карточке столько сторонников,
  сколько людей подтвердили, что это их позиция.
  Раунд 2 и дальше. Человек подтверждает или отклоняет карточку, куда отнесли
  его позицию (отклонил — остаётся отдельной карточкой). Потом проходит чужие
  карточки в случайном для него порядке: сначала пересказывает своими словами,
  ИИ сверяет пересказ с карточкой, затем отвечает — согласен, частично или нет,
  и почему. Свою позицию можно уточнить в любом раунде.

Анонимность
  Пропуск выдаётся через Telegram по одному на человека, но подписывается
  вслепую (blind.py): сервер не знает, какой пропуск выдал. Все запросы
  обсуждения идут с пропуском и без данных Telegram. Пока раунд не закрыт,
  чужие ответы не видны никому, кроме организаторов на время теста (/export).
"""

import asyncio
import hashlib
import hmac
import io
import json
import logging
import random
import re
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse

from . import auth, blind, config, dialog_db as ddb, facil, journal, voice, remind

log = logging.getLogger("noo.dialog")
router = APIRouter()
STATIC = Path(__file__).resolve().parent.parent / "static"

_known: dict[tuple, dict] = {}   # проверенные пропуска; только в памяти, на диск не пишутся
_live: dict[str, str] = {}        # реплика ИИ, которая сейчас пишется
_saying: dict[str, asyncio.Lock] = {}
_bg: set = set()                  # долгие команды организатора
_closing: set[int] = set()        # обсуждения, у которых сейчас закрывается раунд
_keys: dict[int, int] = {}        # модули ключей, чтобы не читать базу на каждый запрос


# --- общие проверки ---------------------------------------------------------------

async def _dialog(dialog_id: int) -> dict:
    d = await ddb.get_dialog(dialog_id)
    if not d:
        raise HTTPException(404, "Обсуждение не найдено.")
    return d


def _key_n(d: dict) -> int:
    n = _keys.get(d["id"])
    if n is None:
        n = _keys[d["id"]] = int(d["key_n"])
    return n


def _parse_pass(raw: str | None) -> tuple[bytes, int]:
    try:
        tok_hex, sig_hex = (raw or "").split(".", 1)
        token = bytes.fromhex(tok_hex)
        sig = int(sig_hex, 16)
    except ValueError:
        raise HTTPException(401, "Нет пропуска.")
    if len(token) != 32:
        raise HTTPException(401, "Пропуск повреждён.")
    return token, sig


NOUNS = ["Клён", "Ясень", "Граб", "Дуб", "Явор", "Вяз", "Кедр", "Тис", "Бук", "Самшит", "Миндаль", "Каштан",
         "Орех", "Жасмин", "Вереск", "Ковыль", "Чабрец", "Тимьян", "Шалфей", "Базилик", "Барвинок", "Мох",
         "Папоротник", "Камыш", "Ирис", "Лотос", "Пион", "Тюльпан", "Шиповник", "Можжевельник", "Кипарис",
         "Платан", "Тополь", "Ольха", "Осокорь", "Ячмень", "Лён", "Хмель", "Мак", "Ромашка"]


async def _nick_for(dialog_id: int, pid: str) -> str:
    h = int(pid[:16], 16)
    for i in range(50):
        x = h + i * 7919
        nick = f"{NOUNS[x % len(NOUNS)]}-{(x // len(NOUNS)) % 90 + 10}"
        if not await ddb.nick_taken(dialog_id, nick):
            return nick
    return f"Участник-{pid[:6]}"


async def _me(d: dict, x_pass: str | None) -> dict:
    """Участник по пропуску. Пропуск проверяется подписью ключа обсуждения."""
    known = _known.get((d["id"], x_pass))
    if known:                    # подпись уже проверена, ник не меняется
        return dict(known)
    token, sig = _parse_pass(x_pass)
    if not blind.verify(_key_n(d), token, sig):
        raise HTTPException(401, "Пропуск не подходит к этому обсуждению.")
    pid = blind.pass_id(token)
    p = await ddb.participant(d["id"], pid)
    if not p:
        p = await ddb.add_participant(d["id"], pid, await _nick_for(d["id"], pid))
    if len(_known) >= 20_000:
        _known.clear()
    _known[(d["id"], x_pass)] = p
    return dict(p)


RULES_V = 3        # изменились правила — поднять число, и их покажут всем заново


async def _agreed(d: dict, pid: str) -> bool:
    return not config.RULES or d["status"] == "closed" or bool(await ddb._one(
        "SELECT 1 FROM d_rules WHERE dialog_id=? AND pid=? AND v=?", (d["id"], pid, RULES_V)))


async def _author(d: dict, x_pass: str | None) -> dict:
    """Участник, который собирается что-то написать: сначала правила."""
    p = await _me(d, x_pass)
    if not await _agreed(d, p["pid"]):
        raise HTTPException(403, "Сначала примите правила: закройте и откройте обсуждение заново.")
    return p


def _writable(d: dict):
    if d["status"] == "closed":
        raise HTTPException(409, "Обсуждение завершено. Карта открыта для чтения.")
    if d["id"] in _closing:
        raise HTTPException(409, "Раунд сейчас закрывается. Попробуйте через минуту.")


def _need_ai():
    if not facil.enabled():
        raise HTTPException(503, "ИИ на сервере не подключён.")


def _text(body: dict, key: str, limit: int, required: bool = True) -> str:
    t = str(body.get(key) or "").strip()
    if required and not t:
        raise HTTPException(400, "Пустой текст.")
    if len(t) > limit:
        raise HTTPException(413, f"Слишком длинно: до {limit} знаков.")
    return t


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        raise HTTPException(400, "Плохой запрос.")
    if not isinstance(b, dict):
        raise HTTPException(400, "Плохой запрос.")
    return b


def _key(b: dict) -> str:
    k = b.get("key")
    return k if isinstance(k, str) and 8 <= len(k) <= 40 else ""


async def _ai(coro):
    try:
        return await coro
    except HTTPException:
        raise
    except Exception:
        log.exception("ошибка ИИ")
        raise HTTPException(502, "ИИ сейчас не ответил. Ваш текст сохранён, попробуйте ещё раз.")


# --- страница и открытые данные ---------------------------------------------------

@router.get("/dialog")
async def page():
    return FileResponse(STATIC / "dialog.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/d/{dialog_id}/info")
async def info(dialog_id: int):
    d = await _dialog(dialog_id)
    return {"id": d["id"], "title": d["title"], "question": d["question"], "intro": d["intro"],
            "status": d["status"], "round": d["round"], "access": d["access"], "mode": d["mode"],
            "key_n": format(_key_n(d), "x"), "voice": voice.available(), "ai": facil.enabled()}


@router.get("/api/d/{dialog_id}/map")
async def public_map(dialog_id: int):
    """Опубликованные карты раундов. Открыты для чтения всем, как и решения."""
    await _dialog(dialog_id)
    return {"rounds": [{"round": s["round"], "hash": s["hash"], "data": json.loads(s["data"])}
                       for s in await ddb.snapshots(dialog_id)]}


# --- пропуск -----------------------------------------------------------------------

def _user_hash(dialog_id: int, user_id: int) -> str:
    return hmac.new(config.dialog_secret(), f"{dialog_id}:{user_id}".encode(), hashlib.sha256).hexdigest()


def _code_hash(code: str) -> str:
    norm = "".join(ch for ch in code.upper() if ch.isalnum())
    return hashlib.sha256(b"noo-invite" + norm.encode()).hexdigest()


@router.post("/api/d/{dialog_id}/pass")
async def issue_pass(dialog_id: int, request: Request, x_init_data: str | None = Header(None)):
    """Единственный запрос, где сервер видит Telegram. Подписывает вслепую:
    пропуск, который потом придёт, с этим запросом не связать."""
    d = await _dialog(dialog_id)
    try:
        user = auth.check(x_init_data or "", config.BOT_TOKEN)["user"]
    except auth.AuthError as e:
        raise HTTPException(401, f"Откройте обсуждение из Telegram ({e}).")
    is_admin = user["id"] in config.ADMIN_IDS
    if d["status"] == "closed":
        raise HTTPException(409, "Обсуждение завершено.")
    if d["status"] == "draft" and not is_admin:
        raise HTTPException(409, "Обсуждение ещё не открыто.")
    b = await _body(request)
    try:
        blinded = int(str(b.get("blinded") or ""), 16)
    except ValueError:
        raise HTTPException(400, "Плохой запрос.")
    n = _key_n(d)
    if not 1 < blinded < n:
        raise HTTPException(400, "Плохой запрос.")
    code = str(b.get("code") or "").strip()
    need_code = d["access"] == "invite" and not is_admin
    if need_code and not code:
        raise HTTPException(428, "Нужен код приглашения.")
    uh = _user_hash(dialog_id, user["id"])
    res = await ddb.issue(dialog_id, uh, _code_hash(code) if need_code else None)
    if res == "already":
        raise HTTPException(409, "Пропуск в это обсуждение вы уже получили. Если он потерян, "
                                 "восстановите его резервным кодом. Второй пропуск выдать нельзя: "
                                 "иначе у одного человека было бы два голоса.")
    if res == "bad_code":
        raise HTTPException(403, "Код не подходит или уже использован.")
    try:
        s = blind.sign_blinded(d["key_pem"], blinded)
    except Exception:
        await ddb.unissue(dialog_id, uh)
        log.exception("подпись пропуска")
        raise HTTPException(500, "Не удалось выдать пропуск, попробуйте ещё раз.")
    await remind.add(dialog_id, user["id"])
    return {"blind_sig": format(s, "x")}


# --- состояние участника ------------------------------------------------------------

def _order(pid: str, rnd: int, ids: list[int]) -> list[int]:
    """Свой порядок чужих карточек у каждого участника и в каждом раунде:
    против эффекта первого впечатления."""
    rng = random.Random(f"{pid}:{rnd}")
    ids = list(ids)
    rng.shuffle(ids)
    return ids


def _title_from(text: str, limit: int = 110) -> str:
    """Заголовок карточки из первого тезиса: по границе слова, без обрыва посреди."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text.rstrip(".")
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:—- ") + "…"


def _card_out(c: dict) -> dict:
    return {"id": c["id"], "title": c["title"], "theses": c["theses"], "replies": c["replies"]}


@router.post("/api/d/{dialog_id}/rules")
async def rules(dialog_id: int, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    p = await _me(d, x_pass)
    await ddb._run("INSERT OR IGNORE INTO d_rules (dialog_id, pid, v) VALUES (?,?,?)", (dialog_id, p["pid"], RULES_V))
    return {"ok": True}


@router.post("/api/d/{dialog_id}/log")
async def client_log(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Шаги и сбои с телефона для журнала теста. Текстов здесь нет. До согласия с правилами — без ника."""
    d = await _dialog(dialog_id)
    b = await _body(request)
    pid = (await _me(d, x_pass))["pid"] if x_pass else ""
    if pid and not await _agreed(d, pid):
        return {"ok": False}
    return {"ok": await journal.from_client(dialog_id, pid, b)}


@router.get("/api/d/{dialog_id}/me")
async def me(dialog_id: int, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    p = await _me(d, x_pass)
    pid, rnd = p["pid"], d["round"]
    st = await ddb.current_statement(dialog_id, pid)
    dr = await ddb.draft(dialog_id, pid, rnd)
    cards = await ddb.cards(dialog_id)
    by_id = {c["id"]: c for c in cards}
    mine_links = await ddb.links_of(st["id"]) if st else []
    mine = {l["card_id"] for l in mine_links if l["status"] in ("accepted", "proposed")}
    proposals = [dict(_card_out(by_id[l["card_id"]]), statement_id=st["id"])
                 for l in mine_links if l["status"] == "proposed" and l["card_id"] in by_id]
    my_cards = [_card_out(by_id[c]) for c in mine if c in by_id]
    done = {r["card_id"]: r for r in await ddb.my_responses(dialog_id, pid, rnd)}
    others = [c for c in _order(pid, rnd, [c["id"] for c in cards if c["id"] not in mine])]
    return {
        "nick": p["nick"], "rules": await _agreed(d, pid), "round": rnd, "status": d["status"], "closing": dialog_id in _closing,
        "statement": {"id": st["id"], "theses": st["theses"], "round": st["round"]} if st else None,
        "draft": {"id": dr["id"], "theses": dr["theses"]} if dr else None,
        "turns": [{"role": t["role"], "text": t["text"]} for t in await ddb.turns(dialog_id, pid, rnd)],
        "proposals": proposals,
        "my_cards": my_cards,
        "queue": [dict(_card_out(by_id[cid]),
                       state=("replied" if done.get(cid, {}).get("stance") else
                              "paraphrased" if cid in done else "new"),
                       para_ok=done[cid]["para_ok"] if cid in done else None)
                  for cid in others],
        "published": [s["round"] for s in await ddb.snapshots(dialog_id)],
    }


# --- разговор с фасилитатором --------------------------------------------------------

def _opener(previous: list[str] | None) -> str:
    if previous:
        return ("Вы уже сформулировали свою позицию. Если после чужих карточек что-то в ней изменилось "
                "или хочется что-то добавить, расскажите: что именно?")
    return ("Здравствуйте. Я помогу вам сформулировать вашу позицию так, чтобы её точно поняли другие. "
            "Здесь нет правильных ответов, и торопиться некуда. Что вы думаете по этому вопросу и почему?")


@router.post("/api/d/{dialog_id}/start")
async def start(dialog_id: int, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    _writable(d)
    p = await _author(d, x_pass)
    if not await ddb.turns(dialog_id, p["pid"], d["round"]):
        st = await ddb.current_statement(dialog_id, p["pid"])
        await ddb.add_turn(dialog_id, p["pid"], d["round"], "facilitator", _opener(st["theses"] if st else None))
    return {"turns": [{"role": t["role"], "text": t["text"]} for t in await ddb.turns(dialog_id, p["pid"], d["round"])]}


@router.post("/api/d/{dialog_id}/say")
async def say(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    _writable(d)
    _need_ai()
    p = await _author(d, x_pass)
    b = await _body(request)
    async with _saying.setdefault(p["pid"], asyncio.Lock()):
        return await _reply(d, p, b)


async def _reply(d: dict, p: dict, b: dict) -> dict:
    """again — ИИ не ответил на уже сохранённое. key — метка с телефона: то же сообщение второй раз не сохраняем."""
    dialog_id, pid, rnd, key = d["id"], p["pid"], d["round"], _key(b)
    past = await ddb.turns(dialog_id, pid, rnd)
    at = next((i for i, t in enumerate(past) if key and t["key"] == key), None)
    if b.get("again") is True and past and past[-1]["role"] == "user":
        at = len(past) - 1
    if at is not None:
        said = next((t for t in past[at + 1:] if t["role"] == "facilitator"), None)
        if said:
            return {"reply": said["text"]}
        return await _answer(d, pid)
    text = _text(b, "text", 4000)
    if await ddb.count_user_turns(dialog_id, pid, rnd) >= config.DIALOG_TURNS_PER_ROUND:
        raise HTTPException(429, "На этот раунд разговор исчерпан. Сформулируйте позицию по сказанному.")
    await ddb.add_turn(dialog_id, pid, rnd, "user", text, key)
    return await _answer(d, pid)


@router.get("/api/d/{dialog_id}/say/live")
async def say_live(dialog_id: int, n: int = 0, x_pass: str | None = Header(None)):
    """Реплика ИИ по мере написания. Длинный опрос: поток через бесплатный туннель не проходит."""
    p = await _me(await _dialog(dialog_id), x_pass)
    for _ in range(100):
        t = _live.get(p["pid"])
        if t is None or len(t) > n or len(t) < n:
            break
        await asyncio.sleep(0.15)
    t = _live.get(p["pid"])
    return {"text": t or "", "on": t is not None}


async def _answer(d: dict, pid: str) -> dict:
    dialog_id, rnd = d["id"], d["round"]
    history = [{"role": t["role"], "text": t["text"]} for t in await ddb.turns(dialog_id, pid, rnd)]
    st = await ddb.current_statement(dialog_id, pid)
    if d["mode"] == "chat":
        from . import chat
        d = dict(d, before_chat=not await chat.has_posted(dialog_id, pid))
    journal.FOR.set((dialog_id, (pid,)))
    _live[pid] = ""
    facil.LIVE.set(lambda text: _live.__setitem__(pid, text))
    try:
        out = await facil.facilitate(d, history, st["theses"] if st else None)
    except Exception:
        log.exception("ИИ не ответил в разговоре")
        raise HTTPException(502, "ИИ пока не ответил.", headers={"X-Saved": "1"})      # само сообщение дошло
    finally:
        _live.pop(pid, None)
    await ddb.add_turn(dialog_id, pid, rnd, "facilitator", out["reply"])
    return out


@router.post("/api/d/{dialog_id}/summary")
async def summary(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    _writable(d)
    _need_ai()
    p = await _author(d, x_pass)
    b = await _body(request)
    correction = _text(b, "correction", 2000, required=False) or None
    pid, rnd = p["pid"], d["round"]
    history = [{"role": t["role"], "text": t["text"]} for t in await ddb.turns(dialog_id, pid, rnd)]
    if not any(t["role"] == "user" for t in history):
        raise HTTPException(400, "Сначала расскажите, что вы думаете.")
    prev = await ddb.draft(dialog_id, pid, rnd)
    journal.FOR.set((dialog_id, (pid,)))
    theses = await _ai(facil.summarize(d, history, correction, prev["theses"] if prev and correction else None))
    sid = await ddb.save_draft(dialog_id, pid, rnd, theses)
    return {"id": sid, "theses": theses}


@router.post("/api/d/{dialog_id}/confirm")
async def confirm(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """«Да, меня поняли верно». Если человек поправил тезисы руками,
    сохраняются его слова: правка человека важнее формулировки ИИ."""
    d = await _dialog(dialog_id)
    _writable(d)
    p = await _author(d, x_pass)
    b = await _body(request)
    dr = await ddb.draft(dialog_id, p["pid"], d["round"])
    if not dr or dr["id"] != b.get("id"):
        raise HTTPException(409, "Формулировка устарела, обновите экран.")
    edited = b.get("theses")
    if edited is not None:
        theses = [str(t).strip()[:300] for t in edited if str(t).strip()] if isinstance(edited, list) else []
        if not theses or len(theses) > 6:
            raise HTTPException(400, "Нужно от одного до шести тезисов.")
        await ddb.save_draft(dialog_id, p["pid"], d["round"], theses)
        dr = await ddb.draft(dialog_id, p["pid"], d["round"])
    if d["mode"] == "chat":      # позиция уйдёт в общий чат, правила те же, что у сообщения
        from . import chat
        held = await chat.check(dialog_id, p["pid"], "\n".join(dr["theses"]))
        if held and held["kind"] == "privacy":
            raise HTTPException(422, f"По этому тексту вас или другого могут узнать: {held['why'] or 'личные данные'}. "
                                     "Нажмите «Исправить вручную» и уберите это.")
    await ddb.confirm(dr["id"], dialog_id, p["pid"])
    if d["mode"] == "chat":      # одна карта на всех: позиция приходит на неё через чат
        from . import chat
        mid = await chat.post(dialog_id, p["pid"], "\n".join(dr["theses"]), via_ai=True)
        await journal.checked(dialog_id, p["pid"], mid)
    return {"ok": True}


# --- карточки ------------------------------------------------------------------

@router.post("/api/d/{dialog_id}/link")
async def link(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Согласие на слияние: «да, эта карточка — моя позиция» или «нет, отдельно»."""
    d = await _dialog(dialog_id)
    _writable(d)
    p = await _author(d, x_pass)
    b = await _body(request)
    st = await ddb.current_statement(dialog_id, p["pid"])
    cid = b.get("card_id")
    if not st or not any(l["card_id"] == cid and l["status"] == "proposed" for l in await ddb.links_of(st["id"])):
        raise HTTPException(409, "Это предложение уже неактуально, обновите экран.")
    if b.get("accept") is True:
        await ddb.set_link(st["id"], cid, "accepted")
    else:
        await ddb.set_link(st["id"], cid, "rejected")
        own = await ddb.add_card(dialog_id, _title_from(st["theses"][0]), st["theses"], d["round"])
        await ddb.set_link(st["id"], own, "accepted")
    return {"ok": True}


async def _queue_card(d: dict, pid: str, cid) -> dict:
    c = await ddb.get_card(cid) if isinstance(cid, int) else None
    if not c or c["dialog_id"] != d["id"] or not c["active"]:
        raise HTTPException(404, "Карточка не найдена.")
    st = await ddb.current_statement(d["id"], pid)
    if st and any(l["card_id"] == cid and l["status"] != "rejected" for l in await ddb.links_of(st["id"])):
        raise HTTPException(400, "Это ваша карточка.")
    return c


@router.post("/api/d/{dialog_id}/paraphrase")
async def paraphrase(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    _writable(d)
    _need_ai()
    p = await _author(d, x_pass)
    b = await _body(request)
    c = await _queue_card(d, p["pid"], b.get("card_id"))
    text = _text(b, "text", 2000)
    used = len(await ddb.my_responses(dialog_id, p["pid"], d["round"]))
    if used >= config.DIALOG_CHECKS_PER_ROUND:
        raise HTTPException(429, "На этот раунд проверок больше нет.")
    res = await _ai(facil.check_paraphrase(c, text))
    await ddb.save_paraphrase(dialog_id, p["pid"], d["round"], c["id"], text, res["ok"], res["note"])
    return res


@router.post("/api/d/{dialog_id}/reply")
async def reply(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    d = await _dialog(dialog_id)
    _writable(d)
    p = await _author(d, x_pass)
    b = await _body(request)
    c = await _queue_card(d, p["pid"], b.get("card_id"))
    stance = b.get("stance")
    if stance not in ("agree", "partly", "disagree"):
        raise HTTPException(400, "Выберите: согласен, частично или не согласен.")
    text = _text(b, "text", 3000, required=False)
    if not await ddb.save_reply(dialog_id, p["pid"], d["round"], c["id"], stance, text):
        raise HTTPException(409, "Сначала перескажите карточку своими словами.")
    return {"ok": True}


# --- голос -----------------------------------------------------------------------

@router.post("/api/d/{dialog_id}/voice")
async def voice_in(dialog_id: int, request: Request, x_pass: str | None = Header(None)):
    """Запись приходит в теле запроса и живёт только в памяти до расшифровки."""
    d = await _dialog(dialog_id)
    _writable(d)
    await _author(d, x_pass)
    if not voice.available():
        raise HTTPException(503, "Голос на сервере выключен, напишите текстом.")
    audio = await request.body()
    if not audio:
        raise HTTPException(400, "Пустая запись.")
    if len(audio) > config.VOICE_MAX_BYTES:
        raise HTTPException(413, "Запись слишком длинная.")
    try:
        text = await voice.transcribe(audio)
    except ValueError as e:
        raise HTTPException(413, str(e).capitalize() + ".")
    except Exception:
        log.exception("расшифровка")
        raise HTTPException(502, "Не получилось расшифровать запись. Попробуйте ещё раз или напишите.")
    finally:
        del audio
    if not text:
        raise HTTPException(422, "В записи не слышно речи.")
    return {"text": text}


# --- закрытие раунда ---------------------------------------------------------------

async def close_round(dialog_id: int, final: bool = False) -> dict:
    """Собрать карточки из новых позиций, свести ответы, опубликовать карту раунда
    и открыть следующий. Возвращает короткий отчёт для организатора."""
    d = await _dialog(dialog_id)
    if dialog_id in _closing:
        raise RuntimeError("раунд уже закрывается")
    if d["status"] == "closed":
        raise RuntimeError("обсуждение уже завершено")
    _closing.add(dialog_id)
    journal.FOR.set((dialog_id, ()))
    try:
        rnd = d["round"]
        cards = await ddb.cards(dialog_id)
        statements = await ddb.confirmed_statements(dialog_id)
        links = await ddb.all_links(dialog_id)
        placed = {l["statement_id"] for l in links if l["status"] in ("accepted", "proposed")}
        new = [s for s in statements if s["id"] not in placed]
        not_with = [(l["statement_id"], l["card_id"]) for l in links if l["status"] == "rejected"]
        made = 0
        if new:
            if facil.enabled():
                plan = await facil.build_cards(new, cards, not_with)
            else:
                plan = {"assign": [], "updates": {},
                        "new_cards": [{"title": _title_from(s["theses"][0]), "theses": s["theses"], "sids": [s["id"]]}
                                      for s in new]}
            by_sid = {s["id"]: s for s in new}
            for sid, cid in plan["assign"]:
                await ddb.set_link(sid, cid, "proposed")
            for nc in plan["new_cards"]:
                cid = await ddb.add_card(dialog_id, nc["title"], nc["theses"], rnd)
                made += 1
                single = len(nc["sids"]) == 1 and nc["theses"] == by_sid[nc["sids"][0]]["theses"]
                for sid in nc["sids"]:
                    await ddb.set_link(sid, cid, "accepted" if single else "proposed")
            for c in cards:
                add = [t for t in plan["updates"].get(c["id"], []) if t not in c["theses"]]
                if add:
                    await ddb.update_card(c["id"], theses=(c["theses"] + add)[:8])
        # что ответили на карточки в этом раунде
        responses = await ddb.round_responses(dialog_id, rnd)
        by_card: dict[int, list[dict]] = {}
        for r in responses:
            by_card.setdefault(r["card_id"], []).append(
                {"id": r["id"], "pid": r["pid"], "stance": r["stance"], "text": r["reply"] or ""})
        for c in await ddb.cards(dialog_id):
            rs = by_card.get(c["id"])
            if not rs:
                continue
            groups = []
            texts = [r for r in rs if len(r["text"]) >= 3]
            if texts and facil.enabled():
                try:
                    groups = await facil.group_replies(c, texts)
                except Exception:
                    log.exception("сводка ответов на карточку %s", c["id"])
            tally = {s: len({r["pid"] for r in rs if r["stance"] == s}) for s in ("agree", "partly", "disagree")}
            await ddb.update_card(c["id"], replies=[{"tally": tally, "round": rnd}] + groups)
        # сторонники — только подтвердившие; карточка без единого человека уходит
        links = await ddb.all_links(dialog_id)
        support: dict[int, set] = {}
        pending: dict[int, set] = {}
        for l in links:
            if l["status"] == "accepted":
                support.setdefault(l["card_id"], set()).add(l["pid"])
            elif l["status"] == "proposed":
                pending.setdefault(l["card_id"], set()).add(l["pid"])
        out_cards = []
        for c in await ddb.cards(dialog_id):
            s, pn = len(support.get(c["id"], ())), len(pending.get(c["id"], ()))
            if not s and not pn:
                await ddb.update_card(c["id"], active=0)
                continue
            tally = next((r["tally"] for r in c["replies"] if "tally" in r and r.get("round") == rnd), None)
            out_cards.append({"id": c["id"], "title": c["title"], "theses": c["theses"], "supporters": s,
                              "pending": pn, "tally": tally,
                              "replies": [r for r in c["replies"] if "text" in r]})
        out_cards.sort(key=lambda x: (-x["supporters"], -x["pending"], x["id"]))
        snapshot = {"dialog": dialog_id, "title": d["title"], "question": d["question"], "round": rnd,
                    "participants": len(await ddb.participants(dialog_id)),
                    "positions": len(await ddb.confirmed_statements(dialog_id)),
                    "responses": len(responses), "cards": out_cards}
        data = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        h = hashlib.sha256(data.encode()).hexdigest()
        await ddb.save_snapshot(dialog_id, rnd, data, h)
        if final:
            await ddb.set_dialog(dialog_id, status="closed")
        else:
            await ddb.set_dialog(dialog_id, round=rnd + 1)
        return {"round": rnd, "new_positions": len(new), "new_cards": made, "cards": len(out_cards),
                "responses": len(responses), "hash": h}
    finally:
        _closing.discard(dialog_id)


# --- команды организатора в личке бота --------------------------------------------

def _gen_code() -> str:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return raw[:4] + "-" + raw[4:]


def open_button(dialog_id: int, label: str = "Ответить на вопрос") -> dict:
    return {"inline_keyboard": [[{"text": label,
                                  "web_app": {"url": f"{config.PUBLIC_URL}/dialog?d={dialog_id}"}}]]}


ADMIN_HELP = """Команды организатора:
/new Заголовок | Вопрос | Вводный текст (необязательно) — создать обсуждение (черновик)
/open N — открыть обсуждение N для участников
/invites N 20 — выдать 20 одноразовых кодов приглашения
/access N open|invite — вход по коду или свободный
/mode N chat|rounds — общий чат (по умолчанию) или раунды с карточками
/hide N 45 — скрыть сообщение №45 в чате и его пересказ на карте
/show N 45 — вернуть скрытое по ошибке
/intro N текст — поменять вводный текст
/round N — закрыть раунд: собрать карточки, опубликовать карту, открыть следующий
/finish N — закрыть последний раунд и завершить обсуждение
/dialogs — список обсуждений
/report N — отчёт о тесте: где отваливались, где ошибся ИИ, сбои, сообщения и деньги по людям
/resort N [№] — разложить сообщения по карте заново: все или одно
/speed N — сравнить быструю и вдумчивую раскладку на последних сообщениях; карту не меняет, стоит денег
/interop N — выгрузка для других платформ в формате Metagov: чат и карта под никами, без личного
/export N — все разговоры и ответы файлом (только на время теста)
/checkup — проверить на 21 примере, что бот пропускает и что останавливает: адреса, телефоны, аккаунты. Стоит пару центов
/trial 1 — прогон логики диалога: выдуманные люди переписываются, настоящий ИИ раскладывает, в ответ отчёт с ошибками и ценой
/trial 2 — прогон кнопок: они же жмут всё подряд. Живой чат оба не трогают, каждый до $1.5 и минут на пять
/trial 3 — рост карты: сотни выдуманных сообщений, как меняется цена. До $5, минут тридцать
/trial 4 — только большая карта: цена при тысяче и пяти тысячах мыслей. Центов 80, минут десять
/trial 1 sonnet или /trial 1 haiku — та же логика на модели подешевле
/emoji — завести в Телеграме наборы Noosphere: 46 живых смайликов и столько же стикеров, прислать ссылки; если наборы уже есть — добавить новые
/emoji nos — то же про нашего героя Носа: 19 стикеров вместе со сферой и 16 смайликов
/voicetest — проверить, распознаёт ли телефон речь сам
/group — подключить карту к группе
Ссылка для участников: t.me/{bot}?start=dN
Кто нажал «Старт» без ссылки, попадает в последнее открытое обсуждение."""


async def handle_private(msg: dict, bot, me: dict, send) -> bool:
    """Команды обсуждения в личке бота. True — сообщение обработано здесь."""
    text = (msg.get("text") or "").strip()
    uid = (msg.get("from") or {}).get("id")
    chat_id = msg["chat"]["id"]
    by_link = text.startswith("/start d") and text[8:].isdigit()
    if by_link or text == "/start":
        # просто «Старт», без ссылки, — человек попадает в открытое сейчас обсуждение
        d = await ddb.get_dialog(int(text[8:])) if by_link else await ddb.latest_open()
        if not d and not by_link:
            return False
        if not d or (d["status"] == "draft" and uid not in config.ADMIN_IDS):
            await send(chat_id, "Это обсуждение не найдено или ещё не открыто.")
            return True
        if await ddb._one("SELECT 1 FROM d_issued WHERE dialog_id=? AND user_hash=?", (d["id"], _user_hash(d["id"], uid))):
            await remind.add(d["id"], uid)      # вошёл ещё до того, как появилась сводка
        await send(chat_id, f"<b>{_esc(d['question'])}</b>\n\n"
                            "Мы стараемся сделать обсуждение максимально анонимным, но гарантировать этого не можем. "
                            "Подробности и правила увидите при входе. " +
                            ("Сначала вы сами отвечаете на вопрос, потом открывается общий чат. "
                             "Другие видят ваши сообщения под случайным ником."
                             if d["mode"] == "chat" else
                             "Ответы видны другим только в опубликованной карте "
                             "раунда, под псевдонимом не подписываются.") +
                            ("\n\nВход по кодам приглашения: код дал тот, кто вас позвал." if d["access"] == "invite" else "") +
                            ("\n\nПосле входа раз в день, если есть новое, сюда придёт короткая сводка. Не присылать: /stop" if d["mode"] == "chat" and d["status"] == "open" else ""),
                   markup=open_button(d["id"]), html=True)
        return True
    if await remind.handle(text, chat_id, send):
        return True
    if not text.startswith("/") or uid not in config.ADMIN_IDS:
        return False
    head, _, arg = text.partition(" ")
    cmd = head[1:].split("@")[0].lower()
    arg = arg.strip()
    if cmd not in ("new", "open", "invites", "access", "mode", "hide", "show", "intro", "round", "finish", "dialogs", "export", "report", "resort", "speed", "interop", "dhelp", "voicetest", "checkup", "trial", "emoji"):
        return False
    try:
        await _admin(cmd, arg, chat_id, bot, me, send)
    except _Usage as e:
        await send(chat_id, str(e))
    return True


class _Usage(Exception):
    pass


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _report(send, bot, chat_id, d, caption):
    from . import report
    page = (await report.build(d)).encode()
    if hasattr(bot, "send_document"):
        await bot.send_document(chat_id, f"report-{d['id']}.html", page, caption=caption, mime="text/html")
    else:
        await send(chat_id, "Выгрузка файлом недоступна.")


_packs_on = False


async def _packs(send, bot, chat_id, username, who=""):
    from . import packs
    global _packs_on
    lines = []
    for what, title in ((who + "emoji", "Смайлики (ставить их в сообщения может тот, у кого Telegram Premium)"),
                        (who + "stickers", "Стикеры (для всех)")):
        try:
            link, n = await packs.create(bot, chat_id, username, what)
            lines.append(f"{title}, добавлено {n}:\n{link}")
        except Exception as e:
            lines.append(f"{title}: не вышло. Телеграм ответил: {_esc(str(e) or type(e).__name__)}")
    _packs_on = False
    lines.append("Что значат: " + ", ".join(f"{e} {m}" for _, e, m in (packs.NOS if who else packs.MEAN)) + ".")
    await send(chat_id, "\n\n".join(lines))


async def _checkup(send, chat_id):
    from . import guard
    bad = await guard.checkup()
    word = {"": "пропустить", "privacy": "остановить: личное", "insult": "остановить: оскорбление"}
    n = len(guard.EXAMPLES)
    await send(chat_id, "\n\n".join([f"Верно {n - len(bad)} из {n}."] + [
        f"«{_esc(t)}»\nНадо: {word[want]}. Вышло: {word.get(got, got)}." for t, want, got in bad])[:4000])


_trial_on = False


async def _trial(send, bot, chat_id, which, model=""):
    """Прогон идёт отдельным процессом: у него своя база, живое обсуждение он не видит."""
    global _trial_on
    from . import trial
    try:
        r, why = await asyncio.to_thread(trial.run, which, model)
        if not r:
            await send(chat_id, "Прогон не вышел: " + _esc(why))
            return
        done = [x for x in r["rows"] if x["verdict"] != "skip"]
        text = f"Прогон {which} закончен. {r['messages']} сообщений, {r['ideas']} мыслей на карте, потрачено ${r['usd']:.2f}." if which > 2 else f"Прогон {which}{' ' + model if model else ''} закончен. Верно {sum(x['verdict'] == 'ok' for x in done)} из {len(done)}, потрачено ${r['usd']:.2f}." + (f" Остановлен раньше: {r['stop']}." if r["stop"] else "")
        await bot.send_document(chat_id, f"trial-{which}{'-' + model if model else ''}.html", trial.page(r).encode(), caption=text, mime="text/html")
        if r.get("view"):
            await bot.send_document(chat_id, f"map-{which}{'-' + model if model else ''}.html", r["view"].encode(), caption="Карта и чат этого прогона. Откройте в браузере и листайте, как в боте.", mime="text/html")
    except Exception as e:
        log.warning("прогон не вышел", exc_info=True)
        await send(chat_id, f"Прогон не вышел: {type(e).__name__}.")
    finally:
        _trial_on = False


async def _speed(send, chat_id, d):
    from . import chat, report
    try:
        res = await chat.compare(d["id"])
    except Exception as e:
        log.warning("сравнение не вышло", exc_info=True)
        await send(chat_id, f"Не вышло: ИИ не ответил ({type(e).__name__}).")
        return
    if not res:
        await send(chat_id, "На карте пока нет сообщений.")
        return
    word = lambda k: report.SIDES.get(k) or report.TYPES.get(k) or "довод"
    name = {"medium": "Как сейчас", "low": "Быстрее"}
    lines = [f"<b>{name[r['effort']]}</b>: {r['sec']:.0f} с, ${r['usd']:.3f}" for r in res]
    a, b = res
    diff = [i for i in sorted(set(a["got"]) | set(b["got"])) if sorted(k for k, _ in a["got"].get(i, [])) != sorted(k for k, _ in b["got"].get(i, []))]
    n = len(set(a["got"]) | set(b["got"]))
    lines.append(f"\nПо видам мыслей совпали {n - len(diff)} из {n} сообщений.")
    for i in diff:
        for r in res:
            lines.append(f"\n№{i}, {name[r['effort']].lower()}: " + (_esc("; ".join(f"{word(k)}: {t}" for k, t in r["got"].get(i, []))) or "ничего"))
    await send(chat_id, "\n".join(lines)[:4000])


async def _resort(send, bot, chat_id, d, only):
    from . import chat
    try:
        n = await chat.resort(d["id"], only)
        if n:
            await _report(send, bot, chat_id, d, f"Разложено заново: {n}. Куда легло каждое сообщение, видно в разделе «Весь чат и как его понял ИИ».")
        else:
            await send(chat_id, "Нечего раскладывать: такого сообщения на карте нет.")
    except Exception as e:
        log.warning("разложить заново не вышло", exc_info=True)
        await send(chat_id, f"Не вышло: ИИ не ответил ({type(e).__name__}). Карта осталась прежней, попробуйте ещё раз.")


async def _num_dialog(arg: str) -> tuple[dict, str]:
    first, _, rest = arg.partition(" ")
    if not first.isdigit():
        raise _Usage("Укажите номер обсуждения: например /round 1")
    d = await ddb.get_dialog(int(first))
    if not d:
        raise _Usage("Нет такого обсуждения. Список: /dialogs")
    return d, rest.strip()


async def _admin(cmd: str, arg: str, chat_id: int, bot, me: dict, send):
    if cmd == "dhelp":
        await send(chat_id, ADMIN_HELP.replace("{bot}", me["username"]))
    elif cmd == "checkup":
        if not facil.enabled():
            await send(chat_id, "ИИ не подключён, проверять нечем.")
        else:
            await send(chat_id, "Проверяю. Это займёт до минуты.")
            t = asyncio.create_task(_checkup(send, chat_id))
            _bg.add(t); t.add_done_callback(_bg.discard)
    elif cmd == "trial":
        global _trial_on
        if not facil.enabled():
            await send(chat_id, "ИИ не подключён, прогонять нечем.")
        elif not re.fullmatch(r"([1-4]?|1 (sonnet|haiku))", arg):
            raise _Usage("Прогоны: /trial 1 — логика диалога, /trial 2 — кнопки, /trial 3 — рост карты и цена, /trial 4 — только большая карта. "
                         "Логика на модели подешевле: /trial 1 sonnet, /trial 1 haiku.")
        elif _trial_on:
            await send(chat_id, "Прогон уже идёт. Отчёт придёт сюда.")
        else:
            _trial_on = True
            await send(chat_id, f"Запустил прогон {arg or 1}. Это минут {'тридцать' if arg == '3' else 'пять'}, отчёт придёт сюда. Живой чат работает как обычно, бота пока не перезапускайте.")
            t = asyncio.create_task(_trial(send, bot, chat_id, int(arg[:1] or 1), arg[2:]))
            _bg.add(t); t.add_done_callback(_bg.discard)
    elif cmd == "emoji":
        global _packs_on
        if arg not in ("", "nos"):
            raise _Usage("/emoji — планета, /emoji nos — Нос")
        if _packs_on:
            return await send(chat_id, "Уже завожу, ссылки придут сюда.")
        _packs_on = True
        await send(chat_id, "Завожу наборы, это несколько минут. Ссылки пришлю сюда.")
        t = asyncio.create_task(_packs(send, bot, chat_id, me["username"], "nos_" if arg else ""))
        _bg.add(t); t.add_done_callback(_bg.discard)
    elif cmd == "voicetest":
        await send(chat_id, "Проверка: распознаёт ли ваш телефон речь сам, без сервера. Модель весит от 80 до 760 МБ, откройте по Wi-Fi.",
                   markup={"inline_keyboard": [[{"text": "Проверить голос", "web_app": {"url": f"{config.PUBLIC_URL}/voicetest"}}]]})
    elif cmd == "new":
        parts = [x.strip() for x in arg.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise _Usage("Формат: /new Заголовок | Вопрос | Вводный текст")
        pem, n = await asyncio.to_thread(blind.new_key)
        did = await ddb.create_dialog(parts[0][:120], parts[1][:600], (parts[2] if len(parts) > 2 else "")[:2000],
                                      "invite", pem, n, "chat")
        await send(chat_id, f"Создано обсуждение {did} (черновик, вход по кодам, общий чат).\n"
                            f"Проверить самому: t.me/{me['username']}?start=d{did}\n"
                            f"Коды: /invites {did} 20 · Открыть: /open {did}")
    elif cmd == "dialogs":
        rows = await ddb.list_dialogs()
        if not rows:
            await send(chat_id, "Обсуждений пока нет. Создать: /new Заголовок | Вопрос")
            return
        lines = []
        for r in rows:
            total, used = await ddb.invite_stats(r["id"])
            lines.append(f"{r['id']}. {r['title']} — {r['status']}, раунд {r['round']}, вход {r['access']}, "
                         f"пропусков {await ddb.issued_count(r['id'])}, кодов {used}/{total}")
        await send(chat_id, "\n".join(lines))
    else:
        d, rest = await _num_dialog(arg)
        if cmd == "open":
            await ddb.set_dialog(d["id"], status="open")
            await send(chat_id, f"Обсуждение {d['id']} открыто. Ссылка: t.me/{me['username']}?start=d{d['id']}")
        elif cmd == "invites":
            k = int(rest) if rest.isdigit() else 0
            if not 1 <= k <= 500:
                raise _Usage("Сколько кодов: /invites 1 20 (от 1 до 500)")
            codes = [_gen_code() for _ in range(k)]
            await ddb.add_invites(d["id"], [_code_hash(c) for c in codes])
            await send(chat_id, f"Коды для обсуждения {d['id']}, каждый на одного человека. "
                                "Сервер хранит только их хэши, этот список больше нигде не появится:\n\n" +
                       "\n".join(codes))
        elif cmd == "access":
            if rest not in ("open", "invite"):
                raise _Usage("Формат: /access 1 open  или  /access 1 invite")
            await ddb.set_dialog(d["id"], access=rest)
            await send(chat_id, f"Вход в обсуждение {d['id']}: {'свободный' if rest == 'open' else 'по кодам'}.")
        elif cmd == "mode":
            if rest not in ("chat", "rounds"):
                raise _Usage("Формат: /mode 1 chat  или  /mode 1 rounds")
            await ddb.set_dialog(d["id"], mode=rest)
            await send(chat_id, f"Обсуждение {d['id']}: {'общий чат' if rest == 'chat' else 'раунды с карточками'}.")
        elif cmd == "hide":
            from . import chat
            if not rest.isdigit() or not await chat.hide(d["id"], int(rest)):
                raise _Usage("Нет такого сообщения. Формат: /hide 1 45 (номер виден под сообщением)")
            await send(chat_id, f"Сообщение {rest} скрыто, его пересказ убран с карты. Ответы других людей остались. Вернуть: /show {d['id']} {rest}")
        elif cmd == "show":
            from . import chat
            if not rest.isdigit() or not await chat.show(d["id"], int(rest)):
                raise _Usage("Такого скрытого сообщения нет. Формат: /show 1 45")
            await send(chat_id, f"Сообщение {rest} снова видно. ИИ разложит его по карте заново.")
        elif d["mode"] == "chat" and cmd == "round":
            raise _Usage("В общем чате раундов нет, карта растёт сама. Завершить обсуждение: "
                         f"/finish {d['id']}. Включить раунды: /mode {d['id']} rounds")
        elif d["mode"] == "chat" and cmd == "finish":
            from . import chat
            await ddb.set_dialog(d["id"], status="closed")
            chat.bump(d["id"])
            await send(chat_id, "Обсуждение завершено. Чат и карта остались открыты для чтения.")
        elif cmd == "intro":
            await ddb.set_dialog(d["id"], intro=rest[:2000])
            await send(chat_id, "Вводный текст обновлён.")
        elif cmd in ("round", "finish"):
            await send(chat_id, f"Закрываю раунд {d['round']} обсуждения {d['id']}. Это займёт до пары минут.")
            asyncio.create_task(_close_and_report(d["id"], cmd == "finish", chat_id, send))
        elif cmd == "resort":
            only = int(rest) if rest.isdigit() else None
            if d["mode"] != "chat" or not facil.enabled():
                await send(chat_id, "Раскладывать нечего.")
            else:
                await send(chat_id, "Раскладываю заново. Пришлю отчёт, когда закончу.")
                t = asyncio.create_task(_resort(send, bot, chat_id, d, only))
                _bg.add(t); t.add_done_callback(_bg.discard)
        elif cmd == "interop":
            from . import interop
            if d["mode"] != "chat" or not hasattr(bot, "send_document"):
                await send(chat_id, "Выгружать нечего.")
            else:
                data = json.dumps(await interop.build(d["id"]), ensure_ascii=False, indent=1).encode()
                await bot.send_document(chat_id, f"noosphere-{d['id']}.jsonld", data, caption="Чат и карта в общем формате Metagov. "
                                        "Личных разговоров с ИИ, скрытых сообщений и данных о расходах здесь нет.", mime="application/ld+json")
        elif cmd == "speed":
            if d["mode"] != "chat" or not facil.enabled():
                await send(chat_id, "Сравнивать нечего.")
            else:
                await send(chat_id, "Сравниваю. Это займёт минуту-две, карта не изменится.")
                t = asyncio.create_task(_speed(send, chat_id, d))
                _bg.add(t); t.add_done_callback(_bg.discard)
        elif cmd == "report":
            await _report(send, bot, chat_id, d, "Отчёт о тесте. Откройте файл в браузере. Только для команды.")
        elif cmd == "export":
            from . import chat
            data = json.dumps(dict(await ddb.export(d["id"]), chat=await chat.export(d["id"])), ensure_ascii=False, indent=1).encode()
            if hasattr(bot, "send_document"):
                await bot.send_document(chat_id, f"dialog-{d['id']}.json", data,
                                        caption="Сырые разговоры. Только для проверки на время теста.")
            else:
                await send(chat_id, "Выгрузка файлом недоступна.")


async def _close_and_report(dialog_id: int, final: bool, chat_id: int, send):
    try:
        r = await close_round(dialog_id, final)
        await send(chat_id, f"Раунд {r['round']} закрыт. Новых позиций: {r['new_positions']}, новых карточек: "
                            f"{r['new_cards']}, карточек на карте: {r['cards']}, ответов: {r['responses']}.\n"
                            f"Хэш карты: {r['hash'][:16]}…" + ("\nОбсуждение завершено." if final else ""))
    except Exception as e:
        log.exception("закрытие раунда")
        await send(chat_id, f"Раунд не закрыт: {e}. Карта не опубликована и раунд не сменился. "
                            "Можно повторить: уже собранные карточки не задвоятся.")
