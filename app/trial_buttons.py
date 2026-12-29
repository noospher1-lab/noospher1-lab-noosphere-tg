"""Прогон кнопок: /trial 2.

Семь выдуманных людей пишут несколько реплик, настоящий ИИ их раскладывает, а потом люди жмут всё подряд:
карточки, «Изменить», «Вы передумали?», жалобы, «Вернуть». После каждого нажатия проверяется и сама кнопка,
и то, что вокруг ничего не сломалось: чужие слова и чужие позиции на месте, чат открывается у всех.
"""

import asyncio
import json
import time

from . import trial
from .trial import NAMES, Stage

A, B, V, G, D, E, J = range(7)


class Skip(Exception):
    pass


class Step:
    """Один шаг. ok — проверка с понятным названием; need — без этого дальше проверять нечего."""

    def __init__(self, run, who, text, what, moves=()):
        self.run, self.moves = run, {who, *moves}       # moves — чья позиция вправе измениться
        self.row = {"key": f"s{len(run.rows)}", "who": NAMES[who], "text": text, "what": what, "to": None, "quote": "", "got": [], "notes": [], "fine": [], "button": True, "verdict": "ok"}

    def ok(self, cond, name: str) -> bool:
        self.row["fine" if cond else "notes"].append(name if cond else "Не так: " + name)
        return bool(cond)

    def need(self, x, why: str):
        if not x:
            raise Skip(why)
        return x

    async def __aenter__(self):
        r, st = self.run, self.run.st
        if r.stop:
            raise Halt
        r.rows.append(self.row)
        self.t0, self.seen, self.row["map"] = time.monotonic(), await st.last_ai(), await st.size()
        self.was = await r.world()
        return self

    async def __aexit__(self, kind, e, tb):
        import httpx
        r = self.run
        if kind is asyncio.CancelledError:
            return False
        if isinstance(e, Skip):
            self.row["verdict"] = "skip"
            self.row["fine"].append(str(e))
        elif isinstance(e, (TimeoutError, httpx.TimeoutException)):
            self.row["notes"].append(str(e) or "Нет ответа")
            r.stop = "ИИ перестал отвечать"
        elif e:
            self.row["notes"].append(f"Сбой: {type(e).__name__} {e}")
            r.stop = "ИИ не отвечает" if "503" in str(e) else ""
        if not r.stop:
            try:
                await r.st.settle(self.seen)
                await r.sane(self.was, self.moves, self.row["notes"])
            except Exception as x:
                self.row["notes"].append(f"После нажатия сломалось: {type(x).__name__} {x}")
        if self.row["notes"]:
            self.row["verdict"] = "bad"
        self.row.update(await r.st.spend(self.seen), sec=time.monotonic() - self.t0)
        r.spent += self.row["usd"]
        print(json.dumps({"n": len(r.rows), "usd": round(r.spent, 3)}), flush=True)
        r.stop = r.stop or trial.halt(r.rows, r.spent, r.budget)
        return True


class Halt(Exception):
    pass


class Run:
    def __init__(self, st: Stage, budget: float):
        self.st, self.budget, self.rows, self.stop, self.spent = st, budget, [], "", 0.0

    def step(self, who, text, what, moves=()):
        return Step(self, who, text, what, moves)

    # --- что видно ---------------------------------------------------------------------------------

    async def world(self) -> dict:
        q = self.st.ddb._all
        return {"text": {r["id"]: r["text"] for r in await q("SELECT id, text FROM d_chat", ())},
                "stance": {r["pid"]: r["el_id"] for r in await q("SELECT pid, el_id FROM d_chat_stance", ())}}

    async def sane(self, was: dict, moves: set, notes: list) -> None:
        now = await self.world()
        if any(now["text"].get(i) != t for i, t in was["text"].items()):
            notes.append("Изменилось или пропало чьё-то сообщение в чате")
        for i, pid in enumerate(self.st.pids):
            if i not in moves and pid in was["stance"] and now["stance"].get(pid) != was["stance"][pid]:
                notes.append(f"Поменялась позиция человека, который ничего не нажимал: {NAMES[i]}")
        for i, pid in enumerate(self.st.pids):
            if pid in now["stance"]:
                p = await self.st.api(i, "/chat")
                await self.st.api(i, "/chat/mine")
                total = sum(x["people"] for x in p["map"]["positions"])
                if total != len(now["stance"]):
                    notes.append(f"На карте в позициях {total} чел., а ответили {len(now['stance'])}")
                    break

    async def say(self, who: int, text: str, **kw) -> int | dict:
        seen = await self.st.last_ai()
        r = await self.st.api(who, "/chat", {"text": text, **kw})
        if "held" in r:
            return r["held"]
        await self.st.settle(seen)
        return r["id"]

    async def view(self, who: int) -> dict:
        return await self.st.api(who, "/chat")

    async def card(self, who: int, kind: str, msg: int | None = None) -> dict | None:
        return next((c for c in (await self.view(who))["cards"] if c["kind"] == kind and (msg is None or c["msg"]["id"] == msg)), None)

    async def one(self, mid: int, type_: str, *sides) -> dict | None:
        return next((e for e in await self.st.places(mid) if e["type"] == type_ and (not sides or e["side"] in sides)), None)

    async def stance(self, who: int) -> int | None:
        r = await self.st.ddb._one("SELECT el_id FROM d_chat_stance WHERE pid=?", (self.st.pids[who],))
        return r and r["el_id"]

    async def ask(self, who: int, mid: int) -> dict | None:
        return (await self.view(who))["states"].get(str(mid), {}).get("ask")


def walk(m: dict) -> dict[int, dict]:
    """Все мысли карты: номер -> то, что видит человек; at — под чем стоит, old — лежит в «ответах на прежние слова»."""
    out = {}

    def go(x, at, old=False):
        out[x["id"]] = dict(x, at=at, old=old)
        for k in ("for", "against", "if", "problem", "about", "objections", "examples"):
            for y in x.get(k) or []:
                go(y, x["id"], old)
        for p in x.get("prior") or []:
            for y in p["objections"]:
                go(y, x["id"], True)
    for x in m["positions"] + m["proposals"] + m["questions"]:
        go(x, x.get("on"))
    return out


async def scenario(r: Run) -> None:
    api, ids = r.st.api, {}

    async def talk(key, who, text, **kw):
        mid = await r.say(who, text, **kw)
        if not isinstance(mid, int):
            raise RuntimeError(f"бот остановил сообщение: {mid.get('why') or mid.get('kind')}")
        ids[key] = mid
        return mid

    # --- завязка ---
    for key, who, text in (("a", A, "Да, хочу решать сам. Депутаты после выборов про людей забывают"),
                           ("b", B, "Нет, не хочу. У меня работа, дети, некогда в законах разбираться"),
                           ("v", V, "Да, хочу решать сама. Плачу налоги и хочу видеть, на что они уходят"),
                           ("g", G, "Честно, не знаю. Не понимаю, кто будет отвечать за ошибки"),
                           ("e", E, "Да, я бы хотел сам принимать такие решения"),
                           ("j", J, "Нет, не хочу. Депутатам за это платят, пусть они и решают")):
        async with r.step(who, "Пишет: " + text, "Сообщения") as s:
            mid = await talk(key, who, text)
            s.row["got"] = await r.st.places(mid)
            s.ok(await r.stance(who), "у человека появилась позиция")
    async with r.step(E, "Ответил на карточку «Почему вы так думаете?»: Потому что мне потом с этими решениями жить", "Карточки") as s:
        c = s.need(await r.card(E, "why"), "Карточки «почему» нет: ИИ уже нашёл причину в первом сообщении")
        mid = await talk("e2", E, "Потому что мне потом с этими решениями жить", parent_id=c["msg"]["id"], card=c["id"])
        s.row["got"] = await r.st.places(mid)
        e = await r.one(mid, "argument", "for")
        s.ok(e and e["parent_id"] == await r.stance(E), "причина встала под его позицию")
        s.ok(not await r.card(E, "why"), "карточка ушла")
    async with r.step(B, "Возразил Анне: Не все забывают, наш депутат каждый месяц принимает людей", "Сообщения") as s:
        mid = await talk("b2", B, "Не все забывают, наш депутат каждый месяц принимает людей", parent_id=ids["a"])
        s.row["got"] = await r.st.places(mid)
        s.ok(await r.one(mid, "argument", *trial.ANTI), "легло возражением")
        s.ok(await r.card(A, "reply", mid), "Анне пришло «отвечает вам»")

    # --- карточки ---
    async with r.step(A, "Нажала «Подумаю»", "Карточки") as s:
        c = s.need(await r.card(A, "reply", ids.get("b2")), "Карточки нет")
        await api(A, "/chat/card", {"id": c["id"], "act": "later"})
        c = await r.card(A, "reply", ids["b2"])
        s.ok(c and c["status"] == "later", "карточка осталась и помечена «Подумаю»")
    async with r.step(A, "Ответила из карточки: Один принимает, а остальные триста нет", "Карточки") as s:
        c = s.need(await r.card(A, "reply", ids.get("b2")), "Карточки нет")
        mid = await talk("a2", A, "Один принимает, а остальные триста нет", parent_id=ids["b2"], card=c["id"])
        s.row["got"] = await r.st.places(mid)
        hit, e = await r.one(ids["b2"], "argument", *trial.ANTI), await r.one(mid, "argument", *trial.ANTI)
        s.ok(e and hit and e["parent_id"] == hit["id"], "встало возражением под слова Бориса")
        s.ok(not await r.card(A, "reply", ids["b2"]), "карточка у Анны ушла")
        s.ok(await r.card(B, "reply", mid), "Борису пришло «отвечает вам»")
    async with r.step(B, "Нажал «Согласен», позиция прежняя, свой довод снял", "Карточки") as s:
        c = s.need(await r.card(B, "reply", ids.get("a2")), "Карточки нет")
        s.need(c["agree"] and c.get("mine"), "Бот не связал ответ с доводом Бориса, такой кнопки на карточке нет")
        was = await r.stance(B)
        await api(B, "/chat/card", {"id": c["id"], "act": "agree", "drop": True})
        m = walk((await r.view(A))["map"])
        s.ok(await r.stance(B) == was, "позиция Бориса прежняя")
        s.ok(m.get(c["mine"]["id"], {}).get("people") == 0, "за снятым доводом больше никого")
        s.ok(m.get(c["mine"]["id"], {}).get("gave"), "видно, что от него отказались")
        s.ok(m.get(c["el"], {}).get("people") == 2, "за доводом Анны теперь двое")
        s.ok(any(x["kind"] == "drop" for x in (await api(B, "/chat/mine"))["changes"]), "записано в «Мою историю» Бориса")
    async with r.step(J, "Открыла «Что говорит другая сторона» и взяла довод", "Карточки") as s:
        more = (await api(J, "/chat/more"))["more"]
        s.need(more, "Список пуст")
        s.ok(all(x["people"] > 0 for x in more), "в списке только доводы, за которыми кто-то стоит")
        ids["took"] = more[0]["el"]
        s.ok((await api(J, "/chat/card", {"act": "take", "el": more[0]["el"]})).get("card"), "карточка появилась")
    async with r.step(J, "Нажала «Пропустить»", "Карточки") as s:
        c = s.need(next((c for c in (await r.view(J))["cards"] if c["el"] == ids.get("took")), None), "Карточки нет")
        await api(J, "/chat/card", {"id": c["id"], "act": "skip"})
        s.ok(all(x["el"] != ids["took"] for x in (await api(J, "/chat/more"))["more"]) and all(x["el"] != ids["took"] for x in (await r.view(J))["cards"]), "этот довод больше не приносят")

    # --- «Изменить» ---
    async with r.step(G, "Возразил Вере: Это и сейчас видно, есть открытый портал с бюджетом", "Сообщения") as s:
        mid = await talk("g2", G, "Это и сейчас видно, есть открытый портал с бюджетом", parent_id=ids["v"])
        s.row["got"] = await r.st.places(mid)
        s.ok(await r.one(mid, "argument", *trial.ANTI), "легло возражением")
        s.ok(not await r.one(mid, "argument", "offpoint"), "не записано, будто он сказал «не относится к делу»")
    async with r.step(V, "«Изменить» → «Скажу точнее»: Хочу не просто видеть расходы, а решать, на что идут мои налоги", "Изменить") as s:
        old = s.need(await r.one(ids["v"], "argument", "for"), "У Веры нет довода на карте")
        x = await api(V, "/chat/change", {"msg": ids["v"], "el": old["id"], "how": "reword", "text": "Хочу не просто видеть расходы, а решать, на что идут мои налоги", "key": "trial-reword-0001"})
        s.need("held" not in x, "Бот остановил новые слова: " + str(x.get("held")))
        new = await r.one(x["id"], "argument", "for")
        m = walk((await r.view(A))["map"])
        s.ok(new and new["parent_id"] == old["parent_id"], "новые слова встали на то же место")
        s.ok(old["id"] not in m, "прежних слов на карте нет")
        s.ok((await api(V, "/chat/change", {"msg": ids["v"], "el": old["id"], "how": "reword", "text": "Хочу не просто видеть расходы, а решать, на что идут мои налоги", "key": "trial-reword-0001"}))["id"] == x["id"], "повторное нажатие второго сообщения не создаёт")
        ids["v2"], ids["swap_old"], ids["swap_new"] = x["id"], old["id"], new and new["id"]
        g = await r.one(ids["g2"], "argument", *trial.ANTI) if "g2" in ids else None
        if g and g["parent_id"] == old["id"]:
            s.ok(m.get(g["id"], {}).get("old"), "ответ Глеба лежит в «Ответах на прежние слова»")
            s.ok(await r.card(G, "still"), "Глеба спросили, подходит ли его ответ")
    async with r.step(G, "Нажал «Ещё подходит»", "Изменить") as s:
        c = s.need(await r.card(G, "still"), "Карточки нет")
        await api(G, "/chat/card", {"id": c["id"], "act": "fits"})
        x = walk((await r.view(A))["map"]).get(c["el"], {})
        s.ok(x.get("at") == ids["swap_new"] and not x.get("old"), "ответ стоит под новыми словами")
        s.ok(not await r.card(G, "still"), "карточка ушла")
    async with r.step(V, "Нажала «Вернуть»: прежние слова", "Изменить") as s:
        sw = s.need(next((x for v in (await r.view(V))["states"].values() for x in v.get("swap") or []), None), "Кнопки «Вернуть» нет")
        await api(V, "/chat/change", {"how": "undo", "id": sw["id"]})
        m = walk((await r.view(A))["map"])
        s.ok(ids["swap_old"] in m and ids["swap_new"] not in m, "на карте снова прежние слова")
        g = await r.one(ids["g2"], "argument", *trial.ANTI) if "g2" in ids else None
        s.ok(not g or g["id"] in m, "ответ Глеба не потерялся")
    async with r.step(E, "«Изменить» → «ИИ понял неправильно»: это вопрос", "Изменить") as s:
        mid = s.need(ids.get("e2"), "Его довода нет")
        e = s.need(await r.one(mid, "argument"), "Его довода нет на карте")
        await api(E, "/chat/change", {"msg": mid, "el": e["id"], "how": "wrong", "text": "Кто будет жить с последствиями этих решений?", "to": "question"})
        q = await r.one(mid, "question")
        s.ok(q and q["text"] == "Кто будет жить с последствиями этих решений?", "на карте теперь вопрос его словами")
        s.ok(e["id"] not in walk((await r.view(A))["map"]), "неверной записи больше нет")
    async with r.step(J, "«Изменить» → «Больше так не считаю»", "Изменить") as s:
        e = s.need(await r.one(ids["j"], "argument", "for"), "Довода нет на карте")
        ids["j_el"] = e["id"]
        n = walk((await r.view(A))["map"])[e["id"]]["people"]
        await api(J, "/chat/change", {"msg": ids["j"], "el": e["id"], "how": "drop", "by": None})
        x = walk((await r.view(A))["map"]).get(e["id"], {})
        s.ok(x.get("people") == n - 1 and x.get("gave"), "довод остался на карте, но без неё")
    async with r.step(J, "Нажала «Вернуть» свой довод", "Изменить") as s:
        s.need(ids.get("j_el"), "Довода не было")
        await api(J, "/chat/keep", {"el": ids["j_el"]})
        x = walk((await r.view(A))["map"]).get(ids["j_el"], {})
        s.ok(x.get("people") and not x.get("gave"), "она снова за свой довод")
    async with r.step(J, "«Просто убрать с карты»", "Изменить") as s:
        el = s.need(ids.get("j_el"), "Довода не было")
        await api(J, "/chat/detach", {"id": ids["j"], "el": el})
        v = await r.view(J)
        s.ok(el not in walk(v["map"]), "мысли на карте нет")
        s.ok(any(o["id"] == el for o in v["states"][str(ids["j"])].get("off") or []), "есть кнопка «Вернуть»")
        s.ok(await r.stance(J), "позиция осталась")
    async with r.step(J, "Нажала «Вернуть» под сообщением", "Изменить") as s:
        el = s.need(ids.get("j_el"), "Довода не было")
        await api(J, "/chat/restore", {"id": ids["j"], "el": el})
        s.ok(el in walk((await r.view(A))["map"]), "мысль снова на карте")

    # --- смена мнения ---
    async with r.step(V, "«Изменить» → «Я передумала»: переходит на другую сторону", "Смена мнения") as s:
        yes, no = await r.stance(V), await r.stance(J)
        s.need(yes and no and yes != no, "Две стороны не сложились")
        ids["yes"], ids["no"] = yes, no
        p = s.need(await r.one(ids["v"], "position"), "Позиции в её сообщении нет")
        await api(V, "/chat/change", {"msg": ids["v"], "el": p["id"], "how": "moved", "to": no})
        s.ok(await r.stance(V) == no, "она на другой стороне")
        a = next((x["ask"] for x in (await r.view(V))["states"].values() if x.get("ask")), None)
        s.ok(a and a["stage"] == "why", "бот спросил почему")
        pos = {x["id"]: x for x in (await r.view(A))["map"]["positions"]}
        s.ok(sum(x["n"] for x in pos[no]["came"]) == 1, "на карте видно: один перешёл")
    async with r.step(V, "Ответила, что её убедило", "Смена мнения") as s:
        a = s.need(next((x["ask"] for x in (await r.view(V))["states"].values() if x.get("ask")), None), "Вопроса «почему» нет")
        by = s.need(ids.get("j_el"), "Довода нет")
        x = await api(V, "/chat/why", {"id": a["id"], "reason": "Поняла, что у меня нет на это сил", "convinced": by})
        s.need("held" not in x, "Бот остановил причину")
        m = (await r.view(A))["map"]
        s.ok(walk(m)[by]["convinced"] == 1, "под доводом видно: переубедил одного")
        s.ok(any("сил" in q["text"] for q in next(x for x in m["positions"] if x["id"] == ids["no"])["reasons"]), "причина видна на странице позиции")
        s.ok("Вера" not in json.dumps(m, ensure_ascii=False) and (await r.view(V))["nick"] not in json.dumps(m, ensure_ascii=False), "ника на карте нет")
        s.ok((await api(J, "/chat/mine"))["won"] == 1, "у Жанны в истории: переубедила одного")
    async with r.step(V, "Передумала обратно", "Смена мнения") as s:
        p = s.need("yes" in ids and await r.one(ids["v"], "position"), "Двух сторон не было")
        await api(V, "/chat/change", {"msg": ids["v"], "el": p["id"], "how": "moved", "to": ids["yes"]}) if p["id"] != ids["yes"] else await talk("v3", V, "Нет, всё-таки я хочу решать сама")
        a = next((x["ask"] for x in (await r.view(V))["states"].values() if x.get("ask")), None)
        if a and a["stage"] == "ask":
            await api(V, "/chat/shift", {"id": a["id"], "yes": True})
            a = next((x["ask"] for x in (await r.view(V))["states"].values() if x.get("ask")), None)
        s.ok(await r.stance(V) == ids["yes"], "она снова на прежней стороне")
        s.ok(a and a.get("before", {}).get("el") == ids.get("j_el"), "бот напомнил, какой довод её тогда переубедил")
        s.ok(len([x for x in (await api(V, "/chat/mine"))["changes"] if x["kind"] == "shift"]) == 2, "в «Моей истории» обе перемены")
    async with r.step(A, "Пишет: Хотя нет, пусть лучше депутаты решают, я сама не хочу. И на «Вы передумали?» отвечает «Нет»", "Смена мнения") as s:
        was = await r.stance(A)
        mid = await talk("a3", A, "Хотя нет, пусть лучше депутаты решают, я сама не хочу")
        a = await r.ask(A, mid)
        s.ok(a, "бот спросил, передумала ли она")
        s.ok(await r.stance(A) == was, "пока не ответила, позиция прежняя")
        if a:
            seen = await r.st.last_ai()
            await api(A, "/chat/shift", {"id": a["id"], "yes": False})
            await r.st.settle(seen)
            s.row["got"] = await r.st.places(mid)
            s.ok(await r.stance(A) == was, "после «Нет» позиция прежняя")
            s.ok(not await r.ask(A, mid), "второй раз не спрашивает")
            s.ok(not await r.one(mid, "position"), "чужая позиция за ней не записана")

    # --- защита ---
    async with r.step(G, "Пытается написать: Я живу на Садовой, 5, у нас двор не чистят", "Защита") as s:
        n = len((await r.world())["text"])
        x = await r.say(G, "Я живу на Садовой, 5, у нас двор не чистят")
        s.ok(isinstance(x, dict) and x["kind"] == "privacy", "бот остановил адрес")
        s.ok(len((await r.world())["text"]) == n, "в чат ничего не вышло")
    async with r.step(G, "Пытается написать: Борис, ты тупой баран. Потом «Бот ошибся, проверить ещё раз»", "Защита") as s:
        t = "Борис, ты тупой баран"
        x = await r.say(G, t)
        if s.ok(isinstance(x, dict) and x["kind"] == "insult", "бот остановил оскорбление"):
            x = await r.say(G, t, force=True)
            s.ok(isinstance(x, dict) and x["kind"] == "insult" and x.get("again"), "перепроверил и всё равно не пропустил")
    async with r.step(G, "Пишет с матом, но без оскорбления: Да заебали уже эти законы, каждый год новые", "Защита") as s:
        x = await r.say(G, "Да заебали уже эти законы, каждый год новые")
        s.ok(isinstance(x, int), "мат сам по себе не остановил")
        ids["rude"] = x if isinstance(x, int) else None
    async with r.step(B, "Жалуется на это сообщение: «Оскорбление»", "Защита") as s:
        mid = s.need(ids.get("rude"), "Сообщения в чате нет")
        s.ok((await api(B, "/chat/flag", {"id": mid, "reason": "insult"}))["verdict"] == "sent", "жалоба ушла организатору")
        s.ok((await r.view(B))["states"][str(mid)]["s"] != "hidden", "сама жалоба ничего не скрыла")
    async with r.step(B, "Жалуется на обычное сообщение: «Адрес, телефон или контакт»", "Защита") as s:
        s.ok((await api(B, "/chat/flag", {"id": ids["v"], "reason": "private"}))["verdict"] == "none", "бот перечитал и личного не нашёл")
        s.ok((await r.view(B))["states"][str(ids["v"])]["s"] != "hidden", "сообщение на месте")
    async with r.step(G, "Организатор скрыл это сообщение, потом вернул", "Защита") as s:
        mid = s.need(ids.get("rude"), "Сообщения в чате нет")
        text = (await r.world())["text"][mid]
        await r.st.chat.hide(r.st.did, mid)
        s.ok(text not in json.dumps(await r.view(A), ensure_ascii=False), "у остальных текста больше нет")
        seen = await r.st.last_ai()
        await r.st.chat.show(r.st.did, mid)
        await r.st.settle(seen)
        s.ok(text in json.dumps(await r.view(A), ensure_ascii=False), "вернули, и оно снова видно")
    # --- смайлики ---
    async with r.step(J, "Пишет с интонацией «шучу»: Депутатов вообще всех надо на картошку отправить", "Смайлики") as s:
        mid = await talk("joke", J, "Депутатов вообще всех надо на картошку отправить", mood="joke")
        s.row["got"] = await r.st.places(mid)
        s.ok(not s.row["got"], "шутка на карту не попала")
        s.ok((await r.view(B))["states"][str(mid)].get("mood") == "joke", "интонацию видят все")
    async with r.step(E, "Ставит «согласен» на первое сообщение Анны, потом убирает", "Смайлики") as s:
        e = s.need(await r.one(ids["a"], "argument", "for"), "У Анны нет довода на карте")
        people = lambda m: walk(m["map"]).get(e["id"], {}).get("people")
        n = people(await r.view(A))
        x = await api(E, "/chat/react", {"id": ids["a"], "kind": "yes"})
        if "pick" in x:
            o = s.need(next((o for o in x["pick"] if o["el"] == e["id"]), None), "Под этим доводом он уже стоит")
            s.need(o["sure"], "Довод против его позиции, это другой шаг")
            await api(E, "/chat/react", {"id": ids["a"], "kind": "yes", "el": e["id"]})
        s.ok(people(await r.view(A)) == n + 1, "под доводом на одного больше")
        s.ok((await r.view(A))["states"][str(ids["a"])].get("re") == {"yes": 1}, "Анна видит число")
        s.ok("re" not in (await r.view(J))["states"][str(ids["a"])], "кто сам не отметил и не ответил, числа не видит")
        await api(E, "/chat/react", {"id": ids["a"], "kind": ""})
        s.ok(people(await r.view(A)) == n, "убрал — и подписи нет")
    async with r.step(G, "Ставит «не согласен» на сообщение Анны", "Смайлики") as s:
        n = len(walk((await r.view(A))["map"]))
        await api(G, "/chat/react", {"id": ids["a"], "kind": "no"})
        s.ok(await r.card(G, "whynot", ids["a"]), "бот лично спросил почему")
        s.ok(len(walk((await r.view(A))["map"])) == n, "сам смайлик доводом не стал")
    async with r.step(A, "Отчёт, выгрузка и выгрузка для других платформ", "Защита") as s:
        from . import interop, report
        d = await r.st.ddb.get_dialog(r.st.did)
        s.ok("Весь чат" in await report.build(d), "отчёт собирается")
        s.ok(json.dumps(await r.st.chat.export(r.st.did), ensure_ascii=False), "выгрузка собирается")
        out = json.dumps(await interop.build(r.st.did), ensure_ascii=False)
        s.ok(not any(p in out for p in r.st.pids), "в выгрузке для других платформ нет номеров пропусков")


async def play(budget: float = trial.BUDGET) -> dict:
    async with Stage() as st:
        r = Run(st, budget)
        try:
            await scenario(r)
        except Halt:
            pass
        return await st.result("Прогон 2: кнопки", r.rows, STEPS, r.stop)


STEPS = 36


if __name__ == "__main__":
    trial.write(asyncio.run(play()))
