"""Прогон роста: /trial 3. Как меняется цена сообщения, когда карта разрастается.

1. Тридцать выдуманных людей пишут по одному сообщению. Реплики придумывает дешёвая модель, раскладывает настоящая.
2. Последние — пачками: так бывает, когда пишут многие сразу, и один вызов ИИ делится на всех.
3. Карту раздуваем готовыми мыслями до тысячи и до пяти тысяч и смотрим, сколько стоит сообщение на такой карте.
   То же самое отдельно и дёшево: /trial 4.
По этому считается, сколько стоила бы большая карта. Это оценка: живые люди повторяются не так, как выдуманные.
"""

import asyncio
import json
import math
import random
import time
from html import escape as h

from . import trial
from .trial import Stage

BUDGET = 5.0
SINGLE, BATCHES, PACK = 160, 4, 15
SIZES = (1000, 5000)
PEOPLE = [f"{a}, {b}, {c}, {d}" for a, b, c, d in zip(
    ["19 лет", "24 года", "31 год", "38 лет", "45 лет", "52 года", "60 лет", "68 лет", "27 лет", "35 лет"] * 3,
    ["студентка", "таксист", "учительница", "программист", "фермер", "медсестра", "пенсионер", "продавщица", "строитель", "владелец кафе", "бухгалтер", "водитель автобуса",
     "мать троих детей", "военный", "юрист", "журналист", "безработный", "инженер", "повар", "библиотекарь", "курьер", "врач", "охранник", "парикмахер", "агроном",
     "школьный завхоз", "дизайнер", "шахтёр", "соцработник", "предприниматель"],
    ["за: хочет решать сам", "против: не хочет решать сам", "за, но с условиями", "не определился", "против: не верит людям", "за: не верит политикам"] * 5,
    ["пишет коротко и с ошибками", "пишет подробно", "часто задаёт вопросы", "спорит", "приводит случаи из жизни", "предлагает, что сделать", "шутит и язвит"] * 5)]
THEMES = ["налоги", "больницы", "школы", "дороги", "пенсии", "земля", "армия и оборона", "суды", "экология", "жильё", "транспорт", "безопасность", "подсчёт голосов и подделки",
          "время и усталость людей", "ответственность за ошибки", "знания и компетентность", "малый бизнес", "село и город", "молодёжь и старики", "меньшинство против большинства"]
WRITER = """Ты придумываешь реплики для проверки чата. Люди обсуждают вопрос: «{q}»
Напиши {n} новых сообщений от людей из списка who. Пиши как живые люди в мессенджере: по-разному, просто, иногда с ошибками, от трёх слов до четырёх предложений, иногда по-украински. Каждый держится своего взгляда и своей манеры.
Примерно половина отвечает на сообщения из chat (reply — его id), остальные начинают своё (reply: null). Пусть встречаются доводы, возражения, вопросы, ответы на вопросы, предложения, примеры, согласие, повторы уже сказанного другими словами и иногда болтовня.
У кого first=true, тот пишет впервые: он сам отвечает на вопрос обсуждения и почему, reply: null, не короче 40 знаков.
Темы, которых стоит коснуться: {t}. Без адресов, телефонов, имён и оскорблений.
Ответ — только JSON: {{"messages": [{{"who": 3, "reply": 12, "text": "..."}}]}}"""


def spare(n: int) -> list[tuple[str, str]]:
    """Готовые мысли, чтобы раздуть карту, не тратя денег: (вид, текст)."""
    who = ["пенсионеры", "студенты", "фермеры", "врачи", "учителя", "водители", "жители сёл", "молодые семьи", "предприниматели", "рабочие", "военные", "арендаторы"]
    what = ["налоги", "дороги", "больницы", "школы", "пенсии", "вырубка леса", "цены на свет", "вывоз мусора", "детские сады", "ремонт дворов", "городской бюджет", "застройка парков",
            "зарплаты чиновников", "судьи", "водоснабжение", "автобусы", "льготы", "аренда земли", "кредиты", "экзамены"]
    say = [("argument", "{w} лучше политиков знают, что делать с темой «{x}»"), ("argument", "Если вопрос «{x}» решают {w}, расходы вырастут"), ("argument", "По теме «{x}» {w} проголосуют из личной выгоды"),
           ("argument", "Сейчас в теме «{x}» {w} ни на что не влияют"), ("argument", "Чтобы решать про «{x}», {w} должны потратить недели на документы"),
           ("argument", "В теме «{x}» ошибка обойдётся дорого, и {w} за неё не ответят"), ("question", "Как {w} проверят цифры по теме «{x}»?"), ("question", "Кто объяснит, как {w} будут решать вопрос «{x}»?"),
           ("proposal", "Пусть {w} раз в год голосуют по теме «{x}»"), ("proposal", "Публиковать все расходы по теме «{x}», чтобы {w} их видели")]
    more = ["", " в малых городах", " в столице", " зимой", " во время кризиса", " на уровне области", " на уровне страны", " в первый год", " без посредников", " через интернет"]
    out = [(k, t.format(w=w, x=x + m)[:150]) for m in more for t_ in [say] for k, t in t_ for w in who for x in what]
    random.Random(7).shuffle(out)
    return out[:n]


async def write(st: Stage, rnd: random.Random, chat: list, answered: set, n: int) -> list[dict]:
    from . import config, facil
    who = rnd.sample(range(len(PEOPLE)), min(n, len(PEOPLE)))
    data = {"who": [{"who": i, "person": PEOPLE[i], **({} if i in answered else {"first": True})} for i in who],
            "chat": [{"id": m, "who": w, "text": t[:300]} for m, w, t in chat[-14:]]}
    got = await facil._ask(WRITER.format(q=trial.QUESTION, n=n, t=", ".join(rnd.sample(THEMES, 4))), facil._data(data), 4000, model=config.MODEL_FAST, what="other")
    ok = {m for m, _, _ in chat}
    out = []
    for x in got.get("messages") or []:
        if isinstance(x, dict) and x.get("who") in range(len(PEOPLE)) and isinstance(x.get("text"), str) and len(x["text"].strip()) > 2:
            out.append({"who": x["who"], "reply": x.get("reply") if x.get("reply") in ok and x["who"] in answered else None, "text": x["text"].strip()[:1000]})
    return out


async def play(budget: float = BUDGET, single: int = SINGLE, batches: int = BATCHES, sizes=SIZES, title: str = "Прогон 3: рост карты") -> dict:
    from . import config, embed, journal
    rnd, chat, answered, queue = random.Random(5), [], set(), []
    points, probes, packs, lost, stop = [], [], [], 0, ""
    async with Stage(len(PEOPLE)) as st:
        ddb = st.ddb
        smart = bool(await embed.embed_texts(["проверка"]))        # без модели смысла ИИ каждый раз видит всю карту

        async def cost(seen: int) -> dict:
            rows = await ddb._all("SELECT * FROM d_ai WHERE id>? AND what IN ('place','check')", (seen,))
            place = [x for x in rows if x["what"] == "place"]
            return {"usd": sum(journal.cost(x) or 0 for x in rows), "map_chars": max((json.loads(x["parts"]).get("map", 0) for x in place), default=0),
                    "sec": sum(x["ms"] for x in place) / 1000}

        async def total() -> float:
            return sum(journal.cost(x) or 0 for x in await ddb._all("SELECT * FROM d_ai", ()))

        async def nxt() -> dict:
            while not queue:
                queue.extend(await write(st, rnd, chat, answered, 10))
            return queue.pop(0)

        async def post(x: dict) -> bool:
            if x["who"] not in answered:
                x["reply"] = None
            try:
                r = await st.api(x["who"], "/chat", {"text": x["text"], **({"parent_id": x["reply"]} if x["reply"] else {})})
            except RuntimeError as e:
                if "503" in str(e):
                    raise TimeoutError("ИИ не отвечает")
                return False                     # слишком короткий первый ответ и подобное
            if "held" in r:
                return False
            chat.append((r["id"], x["who"], x["text"]))
            answered.add(x["who"])
            return True

        async def ideas() -> int:
            return (await ddb._one("SELECT COUNT(*) AS n FROM d_chat_els e WHERE e.active=1 AND EXISTS (SELECT 1 FROM d_chat_links l WHERE l.el_id=e.id)", ()))["n"]

        async def full() -> None:
            nonlocal stop
            spent = await total()
            print(json.dumps({"messages": len(chat), "usd": round(spent, 2)}), flush=True)
            if spent >= budget:
                stop = f"потрачено ${spent:.2f}, это предел на прогон"

        try:
            while len(points) < single and not stop:
                x, seen, size = await nxt(), await st.last_ai(), await st.size()
                if not await post(x):
                    lost += 1
                    if lost > 60:
                        raise TimeoutError("слишком много реплик не проходит проверку")
                    continue
                await st.settle(seen)
                points.append({"n": len(chat), "map": size, "ideas": await ideas(), **await cost(seen)})
                if len(points) % 10 == 0:
                    await full()
                    if await total() > budget * .7:
                        break                    # остаток — на большую карту, ради неё всё и затеяно
            for _ in range(batches):
                if stop:
                    break
                xs = [await nxt() for _ in range(PACK)]
                seen, size, config.CHAT_DEBOUNCE = await st.last_ai(), await st.size(), 4.0
                sent = sum(await asyncio.gather(*(post(x) for x in xs)))
                await st.settle(seen)
                config.CHAT_DEBOUNCE = 0.0
                if sent:
                    packs.append({"sent": sent, "map": size, **await cost(seen)})
                await full()
                if await total() > budget * .85:
                    break
            grown = await ideas()
            top = await ddb._one("SELECT id FROM d_chat_els WHERE type='position' AND active=1 AND side IS NOT 'none' ORDER BY id LIMIT 1", ())
            for size in sizes:
                if stop or not top:
                    break
                have = await st.size()
                for kind, text in spare(size)[have:]:
                    await ddb._run("INSERT INTO d_chat_els (dialog_id, type, parent_id, side, text) VALUES (?,?,?,?,?)",
                                   (st.did, kind, top["id"] if kind == "argument" else None, "for" if kind == "argument" else None, text))
                got = []
                for _ in range(5):
                    x, seen, t0 = await nxt(), await st.last_ai(), time.monotonic()
                    if await post(x):
                        await st.settle(seen, 900)
                        got.append({**await cost(seen), "wall": time.monotonic() - t0})
                if got:
                    got = got[1:] or got         # первый раз считаются векторы всей карты, дальше они в памяти
                    probes.append({"map": await st.size(), "n": len(got), **{k: sum(x[k] for x in got) / len(got) for k in ("usd", "sec", "wall", "map_chars")}})
                await full()
        except TimeoutError as e:
            stop, grown = f"{e}", await ideas()
        r = await st.result(title, [], 0, stop)
        texts = await ddb._all("SELECT DISTINCT e.id, e.type, e.side, e.parent_id, e.text FROM d_chat_els e JOIN d_chat_links l ON l.el_id=e.id WHERE e.active=1 AND e.type<>'position'", ())
        r.update(growth=True, points=points, packs=packs, probes=probes, lost=lost, smart=smart, ideas=await ideas() if probes else grown, messages=len(chat), usd=await total(),
                 tree=await tree(st), twins=await twins([dict(x) for x in texts]), sample=[t for _, _, t in chat[:: max(1, len(chat) // 25)]][:25],
                 silent=(await ddb._one("SELECT COUNT(DISTINCT pid) AS n FROM d_chat m WHERE NOT EXISTS (SELECT 1 FROM d_chat_stance s WHERE s.pid=m.pid)", ()))["n"],
                 asked=(await ddb._one("SELECT COUNT(DISTINCT pid) AS n FROM d_chat_guess WHERE status='ask' AND kind='where'", ()))["n"],
                 doubts=(await ddb._one("SELECT COUNT(*) AS n FROM d_chat_guess WHERE kind='read'", ()))["n"],
                 kinds={x["type"]: x["n"] for x in await ddb._all("SELECT type, COUNT(DISTINCT e.id) AS n FROM d_chat_els e JOIN d_chat_links l ON l.el_id=e.id WHERE e.active=1 GROUP BY type", ())})
        return r


async def tree(st: Stage) -> list[list]:
    """Карта, какой её сложил ИИ, без раздутых мыслей: [глубина, вид, текст, людей]."""
    rows = [dict(x) for x in await st.ddb._all("SELECT e.id, e.type, e.side, e.parent_id, e.text, COUNT(DISTINCT m.pid) AS n FROM d_chat_els e JOIN d_chat_links l ON l.el_id=e.id "
                                               "JOIN d_chat m ON m.id=l.msg_id WHERE e.active=1 GROUP BY e.id ORDER BY n DESC, e.id", ())]
    here, kids, out = {x["id"] for x in rows}, {}, []
    for x in rows:
        kids.setdefault(x["parent_id"] if x["parent_id"] in here else None, []).append(x)

    def go(p, depth):
        for x in kids.get(p, ()):
            out.append([depth, trial.WORD.get(x["side"]) or trial.WORD[x["type"]], x["text"], x["n"]])
            go(x["id"], depth + 1)
    go(None, 0)
    return out


async def twins(els: list[dict]) -> list[list]:
    """Мысли, которые похожи на повторы друг друга: ИИ должен был их слить."""
    from . import embed
    vs = await embed.embed_texts([e["text"] for e in els])
    out = []
    for i in range(len(vs or [])):
        for j in range(i):
            if els[i]["type"] == els[j]["type"] and els[i]["side"] == els[j]["side"] and els[i]["parent_id"] == els[j]["parent_id"] and (c := embed.cos(vs[i], vs[j])) > .88:
                out.append([round(c, 2), els[j]["text"], els[i]["text"]])
    return sorted(out, reverse=True)[:30]


# --- что из этого следует --------------------------------------------------------------------------

def curve(points: list[dict]) -> tuple[float, float] | None:
    """Новых мыслей становится всё меньше: ideas ≈ k · n^b. b=1 — каждое сообщение новое, b=0 — всё уже сказано."""
    xs = [(math.log(p["n"]), math.log(p["ideas"])) for p in points if p["n"] >= max(20, len(points) // 5) and p["ideas"] > 0]
    if len(xs) < 20:
        return None
    mx, my = sum(x for x, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
    d = sum((x - mx) ** 2 for x, _ in xs)
    b = sum((x - mx) * (y - my) for x, y in xs) / d if d else 0.0
    return math.exp(my - b * mx), b


def num(x: float) -> str:
    return f"{round(x):,}".replace(",", " ")


def page(r: dict) -> str:
    from .report import CSS, _table
    ps, avg = r["points"], lambda xs, k: sum(x[k] for x in xs) / len(xs)
    step = max(10, math.ceil(len(ps) / 8 / 10) * 10)
    blocks = [ps[i:i + step] for i in range(0, len(ps), step)]
    rows = [[f"{b[0]['n']}–{b[-1]['n']}", num(avg(b, "map")), f"{avg(b, 'usd') * 100:.2f}", num(avg(b, "map_chars")), f"{avg(b, 'sec'):.1f}"] for b in blocks]
    one = (r["probes"] or [None])[-1]
    high = one["usd"] if one else avg(ps[-30:], "usd") if ps else None
    pack = sum(p["usd"] for p in r["packs"]) / sum(p["sent"] for p in r["packs"]) if r["packs"] else None
    k = curve(ps)
    guess = []
    for n in (1_000, 10_000, 100_000, 1_000_000):
        guess.append([num(n), num(k[0] * n ** k[1]) if k else "—", f"${num(n * high)}" if high else "—", f"${num(n * pack)}" if pack else "—"])
    draw = ""
    if len(blocks) > 1:
        top = max(avg(b, "usd") for b in blocks) * 1.15 or 1
        pts = " ".join(f"{20 + i * 560 / (len(blocks) - 1):.0f},{150 - avg(b, 'usd') / top * 130:.0f}" for i, b in enumerate(blocks))
        draw = (f'<svg viewBox="0 0 600 175" role="img" aria-label="Цена сообщения по ходу прогона" style="width:100%"><path d="M20 150H580" stroke="var(--line)"/><polyline points="{pts}" fill="none" stroke="var(--accent)" stroke-width="3"/>'
                f'<text x="20" y="170" fill="var(--hint)" font-size="13">начало</text><text x="580" y="170" text-anchor="end" fill="var(--hint)" font-size="13">сообщение {ps[-1]["n"]}</text></svg>')
    word = {"position": "позиций", "argument": "доводов", "question": "вопросов", "proposal": "предложений"}
    t = r["tokens"]
    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{h(r["title"])}</title><style>{CSS}</style></head><body>'
            f'<h1>{h(r["title"])}</h1><p>{r["messages"]} сообщений, на карте {r["ideas"]} мыслей: {h(", ".join(f"{word[k]} {n}" for k, n in r["kinds"].items() if k in word))}. Потрачено ${r["usd"]:.2f}, {r["sec"] / 60:.0f} мин.</p>'
            f'<p class="hint">{time.strftime("%d.%m.%Y %H:%M")}. Люди и реплики выдуманы, живое обсуждение не затронуто. Не прошли проверку и не вышли: {r["lost"]}.' + (f' Остановлен раньше: {h(r["stop"])}.' if r["stop"] else "") + "</p>" +
            f'<p>Позицию не назвали: {r["silent"]} чел., бот спросил об этом {r["asked"]}. Переспросил, верно ли понял мысль: {r["doubts"]}. Выдуманные люди на вопросы не отвечают, поэтому в сторонниках их нет.</p>' +
            ("" if r["smart"] else '<p class="bad">Модель смысла на этом компьютере не загрузилась: ИИ каждый раз видит всю карту, и цена растёт вместе с ней.</p>') +
            "<h2>Цена одного сообщения</h2>" + draw + _table(["Сообщения", "Мыслей на карте", "Центов за сообщение", "Знаков карты видел ИИ", "Секунд"], rows, {1, 2, 3, 4}) +
            ("<h2>Раздутая карта</h2>" + _table(["Мыслей на карте", "Центов за сообщение", "Знаков карты видел ИИ", "Секунд у ИИ", "Секунд всего"],
             [[num(p["map"]), f"{p['usd'] * 100:.2f}", num(p["map_chars"]), f"{p['sec']:.1f}", f"{p['wall']:.1f}"] for p in r["probes"]], {0, 1, 2, 3, 4}) if r["probes"] else "") +
            (f"<h2>Когда пишут многие сразу</h2><p>Пачками до {PACK} сообщений: {pack * 100:.2f} цента за сообщение.</p>" if pack else "") +
            "<h2>Сколько стоила бы большая карта</h2>" + _table(["Сообщений", "Мыслей на карте, примерно", "По одному", "Пачками"], guess, {0, 1, 2, 3}) +
            '<p class="hint">Это прикидка по этому прогону, а не измерение. Цена взята на самой большой проверенной карте. Число мыслей продолжено по кривой, а выдуманные люди повторяются не так, как живые.'
            + (f" Показатель роста {k[1]:.2f}: 1 — каждое сообщение приносит новое, 0 — всё уже сказано." if k else "") + "</p>"
            f"<h2>Похоже на повторы, которые ИИ не слил: {len(r['twins'])}</h2>" + ("".join(f'<div class="item"><p>{h(a)}</p><p>{h(b)}</p><p class="map">Сходство {c}</p></div>' for c, a, b in r["twins"]) or "<p>Не найдено.</p>") +
            (f"<h2>Карта, как её сложил ИИ</h2><details><summary>Мыслей: {len(r['tree'])}. Число — сколько людей за мыслью</summary>" +
             "".join(f'<p style="margin-left:{min(d, 8) * 14}px"><span class="hint">{h(w)}, {n}:</span> {h(x)}</p>' for d, w, x, n in r["tree"]) + "</details>" if r.get("tree") else "") +
            "<h2>Примеры реплик</h2>" + "".join(f'<div class="item"><p class="txt">{h(x)}</p></div>' for x in r["sample"]) +
            f'<p class="hint">Модели: {h(", ".join(r["models"]))}. Токены: вход {num(t["tin"])}, из кэша {num(t["cread"])}, запись в кэш {num(t["cwrite"])}, ответ {num(t["tout"])}, из них размышление {num(t["think"])}.</p></body></html>')


if __name__ == "__main__":
    import sys
    big = dict(budget=1.5, single=12, batches=0, title="Прогон 4: большая карта") if "big" in sys.argv else {}
    trial.write(asyncio.run(play(**big)))
