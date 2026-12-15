"""Бот-фасилитатор теста: разговор один на один в личке, раунды, «Кольцо»
(человек подтверждает, что понят верно), согласие на публикацию и карта позиций.

Шаги участника (participants.step):
  rules      — ждём согласия с правилами
  idle       — вопросов нет
  answer     — отвечает на основной вопрос или уточнение
  ring       — смотрит пересказ: «верно» / «поправить»
  privacy    — нет ли в пересказе данных, по которым его узнают
  strip      — пишет, что убрать
  consent    — согласен ли открыть текст другим участникам
  retell     — пересказывает чужую позицию
  pos_note   — пишет оговорку к позиции
  reason     — пишет, почему сменил позицию
  opt_note   — пишет, почему вариант «с условием» или «не приму»
"""

import asyncio
import logging
import random
import time

import httpx

from . import ai, config, db, rounds, voice

log = logging.getLogger("noo.facil")

state = {"bot": None, "me": None}
_locks: dict[int, asyncio.Lock] = {}


# ---------- отправка ----------

def kb(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


async def send(chat_id: int, text: str, markup: dict | None = None):
    for i in range(0, len(text), 4000):
        part = text[i:i + 4000]
        last = i + 4000 >= len(text)
        await state["bot"].call("sendMessage", chat_id=chat_id, text=part,
                                reply_markup=markup if last else None)


async def to(pid: str, text: str, markup: dict | None = None):
    chat = db.chat_of(pid)
    if chat is not None:
        await send(chat, text, markup)


async def typing(pid: str):
    chat = db.chat_of(pid)
    if chat is not None:
        try:
            await state["bot"].call("sendChatAction", chat_id=chat, action="typing")
        except Exception:
            pass


def is_admin(user_id: int | None) -> bool:
    return user_id in config.ADMIN_IDS


# ---------- вход ----------

async def handle_update(u: dict):
    if "callback_query" in u:
        cq = u["callback_query"]
        chat = (cq.get("message") or {}).get("chat") or {}
        if chat.get("type") != "private":
            return
        async with _locks.setdefault(chat["id"], asyncio.Lock()):
            try:
                await state["bot"].call("answerCallbackQuery", callback_query_id=cq["id"])
            except Exception:
                pass
            await on_button(chat["id"], cq.get("data") or "")
        return
    msg = u.get("message")
    if not msg or (msg.get("chat") or {}).get("type") != "private":
        return
    cid = msg["chat"]["id"]
    async with _locks.setdefault(cid, asyncio.Lock()):
        await on_message(cid, (msg.get("from") or {}).get("id"), msg)


async def on_message(cid: int, uid: int | None, msg: dict):
    text = (msg.get("text") or "").strip()
    if text.startswith("/"):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if is_admin(uid) and cmd in ADMIN:
            await ADMIN[cmd](cid, arg.strip())
            return
        await on_command(cid, cmd, arg.strip())
        return
    p = db.by_chat(cid)
    if not p:
        await send(cid, "Это бот закрытого теста Noosphere. Войти можно только по ссылке-приглашению.")
        return
    if p["kicked"]:
        await send(cid, KICKED_TEXT)
        return
    if msg.get("voice") or msg.get("audio"):
        text = await from_voice(cid, msg.get("voice") or msg.get("audio"))
        if not text:
            return
    if not text:
        await send(cid, "Я понимаю текст и голосовые.")
        return
    await on_text(p, text)


async def from_voice(cid: int, v: dict) -> str:
    if not voice.available():
        await send(cid, "Голосовые пока не принимаю, напиши, пожалуйста, текстом.")
        return ""
    f = await state["bot"].call("getFile", file_id=v["file_id"])
    url = f"https://api.telegram.org/file/bot{config.BOT_TOKEN}/{f['file_path']}"
    async with httpx.AsyncClient(timeout=60) as c:
        data = (await c.get(url)).content
    text = await voice.transcribe(data)
    if not text:
        await send(cid, "Не разобрал запись. Попробуешь ещё раз или напишешь?")
        return ""
    await send(cid, f"Расслышал так: «{text}»")
    return text


async def on_command(cid: int, cmd: str, arg: str):
    p = db.by_chat(cid)
    if cmd == "/start":
        if p:
            if not p["agreed"]:
                await send(cid, rounds.RULES, rules_kb())
            else:
                await send(cid, f"Ты уже в тесте, твой ник: {p['nick']}.")
            return
        if not arg or not db.use_invite(arg):
            await send(cid, "Это бот закрытого теста Noosphere. Нужна ссылка-приглашение от организатора, "
                            "эта уже использована или неверна.")
            return
        db.new_participant(cid)
        await send(cid, rounds.RULES, rules_kb())
    elif cmd == "/forget":
        if p:
            await send(cid, "Удалить все твои ответы и выйти из теста? Это не отменить.",
                       kb([[("Да, удалить", "forget:yes"), ("Нет", "forget:no")]]))
    elif cmd == "/positions":
        if not (p and p["agreed"] and (db.round_status(2) == "open" or db.is_done(p["pid"], 2))):
            await send(cid, "Карта позиций появится во втором раунде.")
        elif p["step"] != "idle":
            await send(cid, "Сначала закончим текущий вопрос, потом откроешь карту.")
        else:
            await show_positions(p["pid"])
    else:
        await send(cid, "Команды: /positions — карта позиций, /forget — удалить свои ответы и выйти.")


def rules_kb():
    return kb([[("Согласен", "agree"), ("Не согласен", "disagree")]])


# ---------- кнопки ----------

async def on_button(cid: int, data: str):
    p = db.by_chat(cid)
    if not p:
        return
    if p["kicked"] and not data.startswith("forget:"):
        await send(cid, KICKED_TEXT)
        return
    pid, sc = p["pid"], p["scratch"]

    if data == "forget:yes":
        db.forget(pid)
        await send(cid, "Готово: твои ответы и связь с аккаунтом удалены.")
        return
    if data == "forget:no":
        await send(cid, "Хорошо, продолжаем.")
        return
    if data == "agree" and not p["agreed"]:
        db.ex("update participants set agreed=1, step='idle' where pid=?", pid)
        await send(cid, f"Спасибо. Твой ник в тесте: {p['nick']}.")
        n = db.current_round()
        if n and not db.is_done(pid, n):
            await begin_round(pid, n)
        else:
            await send(cid, "Первый вопрос придёт, когда откроется раунд.")
        return
    if data == "disagree" and not p["agreed"]:
        db.forget(pid)
        await send(cid, "Понял. Тогда в тесте ты не участвуешь, твои данные удалены.")
        return

    step = p["step"]
    if data == "ring:ok" and step == "ring":
        db.set_state(pid, step="privacy")
        await send(cid, "В пересказе нет ничего, по чему тебя можно узнать: имён, мест, работы?",
                   kb([[("Да, ничего нет", "priv:yes"), ("Есть, надо убрать", "priv:no")]]))
    elif data == "ring:fix" and step == "ring":
        sc["clar"] = config.MAX_CLARIFY
        db.set_state(pid, step="answer", scratch=sc)
        await send(cid, "Что поправить? Напиши или скажи своими словами.")
    elif data == "priv:yes" and step == "privacy":
        db.set_state(pid, step="consent")
        await send(cid, "Согласен, чтобы этот текст увидели другие участники теста? Ник показан не будет.",
                   kb([[("Да", "pub:yes"), ("Нет, только для итогов", "pub:no")]]))
    elif data == "priv:no" and step == "privacy":
        db.set_state(pid, step="strip")
        await send(cid, "Что убрать?")
    elif data in ("pub:yes", "pub:no") and step == "consent":
        await save_card(p, data == "pub:yes")
    elif data.startswith(("pos:", "mode:")) and step != "idle":
        await send(cid, "Сначала закончим текущий вопрос, потом вернёмся к карте.")
    elif data.startswith("pos:") and p["agreed"]:
        await pick_position(p, data[4:])
    elif data.startswith("mode:") and p["agreed"]:
        _, mode, pos = data.split(":")
        if mode == "full":
            await set_stance(p, int(pos), "full", "")
        else:
            sc["pos"] = int(pos)
            db.set_state(pid, step="pos_note", scratch=sc)
            await send(cid, "С чем именно ты не согласен в этой позиции?")
    elif data == "reason:skip" and step == "reason":
        db.set_state(pid, step="idle")
        await send(cid, "Хорошо.")
        await after_stance(p["pid"])
    elif data.startswith("opt:") and step == "option":
        _, oid, val = data.split(":")
        db.ex("insert into ratings(pid,option_id,value,note,at) values(?,?,?,?,?) "
              "on conflict(pid,option_id) do update set value=excluded.value, at=excluded.at",
              pid, int(oid), val, "", time.time())
        if val == "accept":
            await next_option(pid)
        else:
            sc["oid"] = int(oid)
            db.set_state(pid, step="opt_note", scratch=sc)
            await send(cid, "Почему? Что должно быть иначе, чтобы ты его принял?",
                       kb([[("Пропустить", "note:skip")]]))
    elif data == "note:skip" and step == "opt_note":
        db.set_state(pid, step="option")
        await next_option(pid)


# ---------- текст ----------

async def on_text(p: dict, text: str):
    pid, step, sc = p["pid"], p["step"], p["scratch"]
    if not p["agreed"]:
        await to(pid, "Сначала ответь на правила.", rules_kb())
        return
    if step == "answer":
        await answer(p, text)
    elif step == "strip":
        await typing(pid)
        r = await ai.strip(sc["ring"], sc["card"], text)
        sc.update(r)
        db.set_state(pid, step="ring", scratch=sc)
        await to(pid, r["ring"], ring_kb())
    elif step == "retell":
        await retell(p, text)
    elif step == "pos_note":
        await set_stance(p, sc["pos"], "partial", text)
    elif step == "reason":
        db.ex("update changes set reason=? where id=(select max(id) from changes where pid=?)", text, pid)
        db.set_state(pid, step="idle")
        await to(pid, "Записал, спасибо.")
        await after_stance(pid)
    elif step == "opt_note":
        db.ex("update ratings set note=? where pid=? and option_id=?", text, pid, sc.get("oid"))
        db.set_state(pid, step="option")
        await next_option(pid)
    elif step in ("ring", "privacy", "consent", "option"):
        await to(pid, "Ответь, пожалуйста, кнопкой выше.")
    else:
        await to(pid, "Сейчас вопросов нет. Следующий придёт, когда откроется раунд.")


def ring_kb():
    return kb([[("Верно", "ring:ok"), ("Поправить", "ring:fix")]])


def question_of(n: int, sc: dict) -> str:
    if sc.get("missing"):
        return "Опиши свой вариант ответа на вопрос теста своими словами."
    return rounds.ROUNDS[n]["questions"][sc["q"]]


async def ask_question(pid: str, n: int, qi: int, extra: dict | None = None):
    sc = {"q": qi, "clar": 0, **(extra or {})}
    db.set_state(pid, round_=n, step="answer", scratch=sc)
    text = question_of(n, sc)
    db.add_turn(pid, n, qi, "bot", text)
    await to(pid, text)


async def answer(p: dict, text: str):
    pid, n, sc = p["pid"], p["round"], p["scratch"]
    qi = sc["q"] if not sc.get("missing") else 99
    db.add_turn(pid, n, qi, "person", text)
    await typing(pid)
    hist = [{"role": t["role"], "text": t["text"]} for t in db.turns(pid, n, qi)]
    try:
        r = await ai.talk(question_of(n, sc), hist, sc.get("clar", 0), sc.get("context", ""))
    except Exception:
        log.exception("talk failed")
        await to(pid, "У меня сбой, ответ сохранён. Я вернусь к тебе чуть позже.")
        return
    if r["action"] == "paraphrase":
        sc.update(ring=r["ring"], card=r["card"])
        db.set_state(pid, step="ring", scratch=sc)
        await to(pid, r["ring"] + "\n\nВерно я понял?", ring_kb())
        return
    if r["action"] == "rules":
        await strike(p, r["text"])
        return
    if r["action"] == "ask":
        sc["clar"] = sc.get("clar", 0) + 1
        db.set_state(pid, scratch=sc)
    db.add_turn(pid, n, qi, "bot", r["text"])
    await to(pid, r["text"] if r["action"] != "tech" else r["text"] + "\n\nА что думаешь ты?")


KICKED_TEXT = "Ты исключён из теста за нарушение правил. Удалить свои ответы: /forget"


async def strike(p: dict, reminder: str):
    """Ответ с оскорблением или пожеланием смерти в карточку не идёт. Сначала
    напоминание, на STRIKES_WARN — предупреждение и сигнал организатору,
    исключает организатор сам командой /kick."""
    pid = p["pid"]
    db.ex("update participants set strikes=strikes+1 where pid=?", pid)
    n = db.by_pid(pid)["strikes"]
    text = reminder or "Здесь договорились без оскорблений. Скажи то же самое без них, пожалуйста."
    if n >= config.STRIKES_WARN:
        text += "\n\nЭто уже не первое нарушение. Следующее — и организатор исключит тебя из теста."
        for a in config.ADMIN_IDS:
            try:
                await send(a, f"{p['nick']}: нарушений правил — {n}. Исключить: /kick {p['nick']}")
            except Exception:
                log.exception("admin notify")
    await to(pid, text)


async def save_card(p: dict, public: bool):
    pid, n, sc = p["pid"], p["round"], p["scratch"]
    qi = 99 if sc.get("missing") else sc["q"]
    cid = db.add_card(pid, n, qi, sc["card"], public)
    if sc.get("missing"):
        pos = None
        if public:
            pos = db.ex("insert into positions(title,summary,opposite,card_ids,added_by,at) values(?,?,?,?,?,?)",
                        sc["card"][:60], sc["card"], None, f"[{cid}]", pid, time.time()).lastrowid
        db.set_state(pid, step="idle", scratch={})
        await to(pid, "Спасибо, твой вариант добавлен на карту." if public
                 else "Спасибо. Вариант учтён в итогах, на карту он не попадёт.")
        if pos:
            await set_stance(db.by_pid(pid), pos, "missing", "", quiet=True)
        else:
            db.mark_done(pid, 2)
        return
    await to(pid, "Спасибо, записал." if public else "Спасибо. Учту в итогах, другим не покажу.")
    qs = rounds.ROUNDS[n].get("questions") or []
    if sc["q"] + 1 < len(qs):
        await ask_question(pid, n, sc["q"] + 1, {"context": sc.get("context", "")})
    else:
        await finish_round(pid, n)


async def finish_round(pid: str, n: int):
    db.mark_done(pid, n)
    db.set_state(pid, step="idle", scratch={})
    if n == 6:
        await to(pid, "Это был последний раунд. Спасибо, что прошёл тест до конца.")
    else:
        await to(pid, f"Раунд {n} готов. Следующий вопрос придёт через пару дней.")


# ---------- раунды ----------

async def begin_round(pid: str, n: int):
    kind = rounds.ROUNDS[n]["kind"]
    await to(pid, f"Раунд {n} из 6: {rounds.ROUNDS[n]['title']}.")
    if kind == "dialogue":
        await ask_question(pid, n, 0)
    elif kind == "summary":
        s = db.kv_get("summary_text")
        if s:
            await to(pid, s)
        await ask_question(pid, n, 0)
    elif kind == "positions":
        db.set_state(pid, round_=n, step="idle", scratch={})
        await show_positions(pid)
    elif kind == "retell":
        await start_retell(pid)
    elif kind == "options":
        db.set_state(pid, round_=n, step="option", scratch={"opt": 0})
        await to(pid, "Вот варианты, которые прозвучали у участников. Оцени каждый.")
        await next_option(pid, first=True)


def positions_list():
    return db.q("select * from positions order by id")


async def show_positions(pid: str):
    ps = positions_list()
    random.shuffle(ps)  # порядок случайный, числа скрыты до выбора: меньше якорения
    lines = ["Позиции участников. Сколько людей за каждую, покажу после твоего выбора.\n"]
    for i, ps_ in enumerate(ps, 1):
        lines.append(f"{i}. {ps_['title']}\n{ps_['summary']}\n")
    rows = [[("Моего варианта нет", "pos:missing")]] + [[(f"{i}. {x['title'][:40]}", f"pos:{x['id']}")]
                                                          for i, x in enumerate(ps, 1)]
    await to(pid, "\n".join(lines), kb(rows))


async def pick_position(p: dict, what: str):
    pid = p["pid"]
    if what == "missing":
        await ask_question(pid, 2, 0, {"missing": True})
        return
    pos = db.one("select * from positions where id=?", int(what))
    if not pos:
        return
    await to(pid, f"«{pos['title']}». Присоединяешься полностью или с оговорками?",
             kb([[("Полностью", f"mode:full:{pos['id']}"), ("С оговорками", f"mode:part:{pos['id']}")]]))


async def set_stance(p: dict, pos: int, mode: str, note: str, quiet: bool = False):
    pid = p["pid"]
    prev = db.one("select position_id from stances where pid=?", pid)
    db.ex("insert into stances(pid,position_id,mode,note,at) values(?,?,?,?,?) on conflict(pid) do update set "
          "position_id=excluded.position_id, mode=excluded.mode, note=excluded.note, at=excluded.at",
          pid, pos, mode, note, time.time())
    if prev and prev["position_id"] != pos:
        db.ex("insert into changes(pid,from_pos,to_pos,reason,at) values(?,?,?,?,?)",
              pid, prev["position_id"], pos, "", time.time())
        db.set_state(pid, step="reason")
        await to(pid, "Ты сменил позицию. Что тебя сдвинуло? Отвечать не обязательно.",
                 kb([[("Пропустить", "reason:skip")]]))
        return
    db.set_state(pid, step="idle")
    await after_stance(pid, quiet)


async def after_stance(pid: str, quiet: bool = False):
    db.mark_done(pid, 2)
    counts = {r["position_id"]: r["c"] for r in db.q("select position_id, count(*) c from stances group by position_id")}
    lines = ["Сейчас на карте:"] + [f"• {x['title']}: {counts.get(x['id'], 0)}" for x in positions_list()]
    lines.append("\nПозицию можно сменить в любой момент: /positions")
    await to(pid, "\n".join(lines))


async def start_retell(pid: str):
    st = db.one("select position_id from stances where pid=?", pid)
    ps = positions_list()
    target = None
    if st:
        mine = db.one("select * from positions where id=?", st["position_id"])
        if mine and mine["opposite"] is not None:
            target = db.one("select * from positions where id=?", mine["opposite"])
    if not target:
        others = [x for x in ps if not st or x["id"] != st["position_id"]]
        target = random.choice(others or ps) if (others or ps) else None
    if not target:
        await to(pid, "Позиций пока нет, раунд начнётся чуть позже.")
        return
    sc = {"pos": target["id"], "tries": 0, "context": f"Позиция другой стороны: {target['title']}. {target['summary']}"}
    db.set_state(pid, round_=3, step="retell", scratch=sc)
    await to(pid, f"Вот позиция, которая дальше всего от твоей:\n\n«{target['title']}»\n{target['summary']}\n\n"
                  "Перескажи её своими словами, как если бы объяснял тому, кто её не читал.")


async def retell(p: dict, text: str):
    pid, sc = p["pid"], p["scratch"]
    pos = db.one("select * from positions where id=?", sc["pos"])
    db.add_turn(pid, 3, -1, "person", text)
    await typing(pid)
    r = await ai.check_retell(f"{pos['title']}. {pos['summary']}", text)
    sc["tries"] = sc.get("tries", 0) + 1
    db.ex("insert into kv(k,v) values(?,?) on conflict(k) do update set v=excluded.v",
          f"retell:{pid}", '{"ok": %s, "tries": %d}' % ("true" if r["ok"] else "false", sc["tries"]))
    if not r["ok"] and sc["tries"] < config.MAX_RETELL:
        db.set_state(pid, scratch=sc)
        await to(pid, (r["feedback"] or "Кажется, что-то упущено.") + " Попробуешь ещё раз?")
        return
    if r["ok"]:
        await to(pid, "Точно передал.")
    else:
        await to(pid, "Не страшно. Вот как её формулируют сами сторонники:\n\n" + pos["summary"])
    await ask_question(pid, 3, 0, {"context": sc["context"]})


async def next_option(pid: str, first: bool = False):
    p = db.by_pid(pid)
    sc = p["scratch"]
    opts = db.q("select * from options order by id")
    i = 0 if first else sc.get("opt", 0) + 1
    if i >= len(opts):
        await finish_round(pid, 5)
        return
    sc["opt"] = i
    db.set_state(pid, step="option", scratch=sc)
    o = opts[i]
    await to(pid, f"Вариант {i + 1} из {len(opts)}:\n{o['text']}",
             kb([[("Приму", f"opt:{o['id']}:accept"), ("С условием", f"opt:{o['id']}:cond"),
                  ("Не приму", f"opt:{o['id']}:reject")]]))


# ---------- организатор ----------

async def a_invite(cid, arg):
    n = int(arg) if arg.isdigit() else 1
    me = state["me"]["username"]
    codes = db.make_invites(min(n, 100))
    await send(cid, "Ссылки-приглашения, каждая на одного человека:\n" +
               "\n".join(f"https://t.me/{me}?start={c}" for c in codes))


def _need(n: int) -> str | None:
    if n in (2, 3) and not positions_list():
        return "Сначала /build_positions."
    if n == 5 and not db.q("select 1 from options"):
        return "Сначала /build_options."
    if n == 6 and not db.kv_get("summary_text"):
        return "Сначала /build_summary."
    return None


async def a_open(cid, arg):
    if not arg.isdigit() or int(arg) not in rounds.ROUNDS:
        await send(cid, "Номер раунда: /open 1 … /open 6")
        return
    n = int(arg)
    if (why := _need(n)):
        await send(cid, why)
        return
    for r in db.q("select n from rounds where status='open'"):
        db.close_round(r["n"])
    db.open_round(n)
    sent = 0
    for pid in db.active_pids():
        if not db.is_done(pid, n):
            try:
                await begin_round(pid, n)
                sent += 1
            except Exception:
                log.exception("begin_round")
    await send(cid, f"Раунд {n} открыт, вопрос ушёл {sent} участникам.")


async def a_close(cid, arg):
    n = int(arg) if arg.isdigit() else db.current_round()
    if n:
        db.close_round(n)
    await send(cid, f"Раунд {n} закрыт.")


async def a_remind(cid, arg):
    n = db.current_round()
    if not n:
        await send(cid, "Открытого раунда нет.")
        return
    left = [pid for pid in db.active_pids() if not db.is_done(pid, n)]
    for pid in left:
        await to(pid, f"Напоминаю про раунд {n}. Ответь, когда будет минута.")
    await send(cid, f"Напомнил {len(left)} участникам.")


async def a_status(cid, arg):
    total = len(db.active_pids())
    lines = [f"Участников: {total}. Открытый раунд: {db.current_round() or 'нет'}."]
    for n in rounds.ROUNDS:
        done = db.one("select count(*) c from progress where round=? and done=1", n)["c"]
        lines.append(f"Раунд {n} ({rounds.ROUNDS[n]['title']}): {db.round_status(n)}, прошли {done}")
    counts = {r["position_id"]: r["c"] for r in db.q("select position_id, count(*) c from stances group by position_id")}
    if positions_list():
        lines.append("\nПозиции:")
        lines += [f"#{x['id']} {x['title']} — {counts.get(x['id'], 0)}" for x in positions_list()]
    await send(cid, "\n".join(lines))


async def a_build_positions(cid, arg):
    cards = db.q("select id, text from cards where round=1 and q=0 and public=1")
    if len(cards) < 2:
        await send(cid, f"Открытых карточек первого раунда пока {len(cards)}, мало для позиций.")
        return
    ps = await ai.cluster(cards)
    db.ex("delete from positions where added_by is null")
    ids = []
    for p in ps:
        ids.append(db.ex("insert into positions(title,summary,card_ids,at) values(?,?,?,?)",
                         p["title"], p["summary"], str(p["card_ids"]), time.time()).lastrowid)
    for p, pid_ in zip(ps, ids):
        if p["opposite"] is not None and p["opposite"] < len(ids):
            db.ex("update positions set opposite=? where id=?", ids[p["opposite"]], pid_)
    await send(cid, "Позиции:\n\n" + "\n\n".join(f"#{i} {p['title']}\n{p['summary']}" for i, p in zip(ids, ps)))


async def a_build_options(cid, arg):
    payload = {"positions": [{"title": x["title"], "summary": x["summary"]} for x in positions_list()],
               "future": [c["text"] for c in db.q("select text from cards where round=4 and public=1")],
               "other_side": [c["text"] for c in db.q("select text from cards where round=3 and public=1")]}
    opts = await ai.options(payload)
    db.ex("delete from options")
    for o in opts:
        db.ex("insert into options(text,by_ai) values(?,?)", o["text"], int(o["by_ai"]))
    await send(cid, "Варианты:\n" + "\n".join(f"• {o['text']}" + (" (добавил ИИ)" if o["by_ai"] else "") for o in opts))


def stats() -> dict:
    counts = {r["position_id"]: r["c"] for r in db.q("select position_id, count(*) c from stances group by position_id")}
    moved = db.one("select count(distinct pid) c from changes")["c"]
    retold = db.q("select v from kv where k like 'retell:%'")
    ratings = db.q("select o.text, r.value, count(*) c from ratings r join options o on o.id=r.option_id "
                   "group by o.id, r.value order by o.id")
    return {"positions": [{"title": x["title"], "people": counts.get(x["id"], 0)} for x in positions_list()],
            "changed_position": moved, "people": len(db.active_pids()), "retell_attempts": len(retold),
            "ratings": ratings}


async def a_build_summary(cid, arg):
    st = stats()
    s = await ai.summary({"stats": st, "cards": [c["text"] for c in db.q("select text from cards where public=1")]})
    lines = ["Что получилось за эти недели.\n", "Где согласны:"] + [f"• {x}" for x in s["agree"]]
    lines += ["\nГде расходимся:"] + [f"• {x}" for x in s["disagree"]]
    lines += [f"\nСменили позицию: {st['changed_position']} из {st['people']}."]
    text = "\n".join(lines)
    db.kv_set("summary_text", text)
    await send(cid, "Итог для участников (уйдёт с шестым раундом):\n\n" + text)


async def a_results(cid, arg):
    st = stats()
    lines = [f"Участников: {st['people']}, сменили позицию: {st['changed_position']}."]
    lines += [f"• {p['title']}: {p['people']}" for p in st["positions"]]
    if st["ratings"]:
        lines.append("\nОценки вариантов:")
        lines += [f"• {r['text'][:60]} — {r['value']}: {r['c']}" for r in st["ratings"]]
    reasons = db.q("select reason from changes where reason<>''")
    if reasons:
        lines.append("\nПочему меняли позицию:")
        lines += [f"• {r['reason'][:200]}" for r in reasons]
    await send(cid, "\n".join(lines))


async def a_kick(cid, arg):
    p = db.by_nick(arg) if arg else None
    if not p:
        await send(cid, "Кого исключить? /kick Участник АБ12")
        return
    chat = db.chat_of(p["pid"])
    db.ex("update participants set kicked=1, step='idle' where pid=?", p["pid"])
    db.ex("update cards set public=0 where pid=?", p["pid"])
    db.ex("delete from stances where pid=?", p["pid"])
    if chat is not None:
        await send(chat, KICKED_TEXT)
    await send(cid, f"{p['nick']} исключён: его карточки скрыты, голос на карте позиций снят.")


async def a_strikes(cid, arg):
    rows = db.q("select nick, strikes, kicked from participants where strikes>0 order by strikes desc")
    await send(cid, "\n".join(f"{r['nick']}: {r['strikes']}" + (" (исключён)" if r["kicked"] else "") for r in rows)
               or "Нарушений нет.")


async def a_purge_links(cid, arg):
    if arg != "да":
        await send(cid, "Это сотрёт связь ответов с аккаунтами Telegram, писать участникам станет нельзя. "
                        "Чтобы подтвердить: /purge_links да")
        return
    db.ex("delete from delivery")
    await send(cid, "Связь с аккаунтами стёрта.")


async def a_help(cid, arg):
    await send(cid, "/invite N — ссылки-приглашения\n/open N, /close N — раунды\n/remind — напомнить\n"
                    "/status — кто где\n/build_positions — после 1 раунда\n/build_options — после 4\n"
                    "/build_summary — после 5\n/results — цифры\n/strikes — нарушения\n/kick ник — исключить\n"
                    "/purge_links да — в конце теста")


ADMIN = {"/invite": a_invite, "/open": a_open, "/close": a_close, "/remind": a_remind, "/status": a_status,
         "/build_positions": a_build_positions, "/build_options": a_build_options,
         "/build_summary": a_build_summary, "/results": a_results, "/purge_links": a_purge_links, "/kick": a_kick, "/strikes": a_strikes,
         "/admin": a_help}
