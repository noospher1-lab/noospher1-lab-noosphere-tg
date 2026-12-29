"""Отчёт о тесте одной страницей: открыть в браузере и читать. Всё под никами."""

import json
import time
from html import escape as h

from . import chat, dialog_db as ddb, guard, journal, react

SIDES = {"for": "довод за", "against": "довод против", "about": "к вопросу", "if": "условие", "problem": "проблема", "example": "пример", "false": "возражение: это не так",
         "offpoint": "возражение: не относится к делу", "doubt": "возражение"}
TYPES = {"position": "позиция", "question": "вопрос", "proposal": "предложение"}
STATES = {"pending": "ИИ ещё не разобрал", "ignored": "ИИ решил: не по делу", "detached": "автор снял с карты", "hidden": "скрыто организатором"}
WHAT = {"place": "Раскладка по карте", "check": "Проверка перед отправкой", "talk": "Разговор с ИИ", "summary": "Формулировка позиции", "other": "Прочее"}
PART = {"instruction": "Инструкция для ИИ", "map": "Карта", "text": "Сами сообщения", "near": "Соседние сообщения и справка", "think": "Размышление ИИ",
        "answer": "Ответ ИИ", "other": "Вход без разбивки (старые записи)"}
CARD = {"new": "не тронуто", "later": "«Подумаю»", "answered": "ответил", "agreed": "согласился", "skipped": "пропустил"}
CSS = """:root{--bg:#fff;--fg:#15191d;--hint:#66717c;--box:#f2f4f6;--line:#d9dee3;--bad:#c23b34;--accent:#2d74da}
@media(prefers-color-scheme:dark){:root{--bg:#17212b;--fg:#eef1f4;--hint:#93a2b1;--box:#0f171f;--line:#2b3947;--bad:#f06a62;--accent:#6aa7f5}}
*{box-sizing:border-box}body{margin:0 auto;max-width:900px;padding:20px 16px 60px;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
h1{font-size:26px;margin:0}h2{font-size:20px;margin:36px 0 10px}h3{font-size:16px;margin:22px 0 6px}p{margin:6px 0}.hint{color:var(--hint);font-size:14px}
nav{display:flex;flex-wrap:wrap;gap:6px 16px;margin:14px 0}a{color:var(--accent)}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:15px}td,th{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--hint);font-weight:500}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.item{background:var(--box);border-radius:12px;padding:10px 14px;margin:8px 0;overflow-wrap:anywhere}.item b{margin-right:8px}.txt{white-space:pre-wrap}
.map{font-size:14px;color:var(--hint);margin:3px 0 0}.bad{color:var(--bad)}details{margin:8px 0}summary{cursor:pointer}"""


def _table(head: list[str], rows: list[list], nums=()) -> str:
    c = lambda i: ' class="n"' if i in nums else ""
    return ('<div class="wrap"><table><tr>' + "".join(f"<th{c(i)}>{h(x)}</th>" for i, x in enumerate(head)) + "</tr>" +
            "".join("<tr>" + "".join(f"<td{c(i)}>{h(str(x))}</td>" for i, x in enumerate(r)) + "</tr>" for r in rows) + "</table></div>")


def _el(e: dict) -> str:
    on = f" — к «{e['up']}»" if e.get("up") and (e["type"] == "question" or e.get("side") in ("about", "false", "offpoint", "doubt")) else ""
    return f"{SIDES.get(e.get('side')) or TYPES.get(e['type'], 'довод')}: «{e['text']}»{on}"


async def build(d: dict) -> str:
    did = d["id"]
    q = lambda sql, *a: ddb._all(sql, (did, *a))
    people = await q("SELECT pid, nick, first_day FROM d_participants WHERE dialog_id=? ORDER BY nick")
    nick = {p["pid"]: p["nick"] for p in people}
    events = [dict(e, data=json.loads(e["data"])) for e in await q("SELECT * FROM d_events WHERE dialog_id=? ORDER BY id")]
    ai = await q("SELECT * FROM d_ai WHERE dialog_id=?")
    shares = journal.shares(ai)
    msgs = await q("SELECT * FROM d_chat WHERE dialog_id=? ORDER BY id")
    by_id = {m["id"]: m for m in msgs}
    links: dict[int, list] = {}
    for l in await q("SELECT l.msg_id, e.type, e.side, e.text, u.text AS up FROM d_chat_links l JOIN d_chat_els e ON e.id=l.el_id LEFT JOIN d_chat_els u ON u.id=e.parent_id WHERE e.dialog_id=? ORDER BY l.rowid"):
        links.setdefault(l["msg_id"], []).append(l)
    turns = await q("SELECT pid, role, text FROM d_turns WHERE dialog_id=? ORDER BY id")
    shifts = await q("SELECT s.*, f.text AS ft, t.text AS tt FROM d_chat_shift s JOIN d_chat_els f ON f.id=s.from_el "
                     "JOIN d_chat_els t ON t.id=s.to_el WHERE s.dialog_id=? ORDER BY s.id")
    cards = await q("SELECT c.*, e.text FROM d_chat_cards c LEFT JOIN d_chat_els e ON e.id=c.el_id WHERE c.dialog_id=? ORDER BY c.id")
    rules = {r["pid"] for r in await q("SELECT DISTINCT pid FROM d_rules WHERE dialog_id=?")}

    did_it = lambda kind: {e["pid"] for e in events if e["kind"] == kind and e["pid"]}
    count = lambda kind: sum(e["kind"] == kind for e in events)
    name = lambda pid: nick.get(pid, "до входа")
    days: dict[str, set] = {}
    for e in events:
        if e["kind"] == "open":
            days.setdefault(e["pid"], set()).add(time.strftime("%Y-%m-%d", time.localtime(e["hour"] * 3600)))
    wrote = {m["pid"] for m in msgs}
    replied = {m["pid"] for m in msgs if m["parent_id"] and by_id.get(m["parent_id"], m)["pid"] != m["pid"]}
    out = []

    def section(key, title, *parts):
        out.append((key, title, f'<h2 id="{key}">{h(title)}</h2>' + "".join(parts)))

    section("path", "Где люди отваливались", _table(["Шаг", "Людей"], [
        ["Получили пропуск", await ddb.issued_count(did)], ["Приняли правила", len(rules)],
        ["Увидели вопрос", len(did_it("first") | {t["pid"] for t in turns} | wrote)],
        ["Ответили ИИ", len({t["pid"] for t in turns if t["role"] == "user"})], ["Написали в общий чат", len(wrote)],
        ["Открывали карту", len(did_it("map"))], ["Ответили другому человеку", len(replied)],
        ["Вернулись в другой день", sum(len(x) > 1 for x in days.values())]], {1}),
        f'<p class="hint">Экран правил открывали {count("welcome")} раз, «Не согласен» нажали {count("no")}. '
        "Это открытия: до входа людей не различить.</p>")

    wrong, clicks = [], [e for e in events if e["kind"] == "wrong"]
    for e in clicks:        # одну и ту же ошибку нажимают по нескольку раз
        if not any((x["pid"], x["data"]) == (e["pid"], e["data"]) for x in wrong):
            wrong.append(e)
    refused = [s for s in shifts if s["status"] == "no"]
    ignored = [m for m in msgs if m["state"] == "ignored"]
    item = lambda who, text, *notes: (f'<div class="item"><b>{h(who)}</b><span class="txt">{h(text)}</span>' +
                                      "".join(f'<p class="map">{h(n)}</p>' for n in notes) + "</div>")
    section("wrong", "Где ошибся ИИ",
            f"<p>«Поняли не так» нажали {len(clicks)} раз, разных сообщений: {len({e["data"].get("msg") for e in clicks})} из {len(msgs)}.</p>",
            *[item(name(e["pid"]), by_id.get(e["data"].get("msg"), {"text": ""})["text"], *["ИИ понял так: " + _el(x) for x in e["data"].get("els", [])]) for e in wrong],
            f"<p>Решил, что человек передумал, а тот ответил «Нет»: {len(refused)}.</p>",
            *[item(name(s["pid"]), by_id.get(s["msg_id"], {"text": ""})["text"], f"ИИ понял как переход из «{s['ft']}» в «{s['tt']}»") for s in refused],
            f"<p>Сообщения, где ИИ не нашёл мысли по делу: {len(ignored)}. Проверьте, не пропустил ли он важное.</p>",
            *[item(name(m["pid"]), m["text"]) for m in ignored])

    holds = [e for e in events if e["kind"] == "hold"]
    told = await q("SELECT msg_id, reason, note FROM d_chat_report WHERE dialog_id=? ORDER BY rowid")
    section("holds", "Что останавливал бот", _table(["Что", "Раз"], [
        ["Проверено сообщений", sum(r["what"] == "check" and not r["err"] for r in ai)],
        ["Остановлено: адрес, контакт или личное", sum(e["data"].get("what") == "privacy" for e in holds)],
        ["«Изменить»: ИИ понял неправильно", sum(e["kind"] == "change" and e["data"].get("how") == "wrong" for e in events)],
        ["«Изменить»: больше так не считаю или передумал", sum(e["kind"] == "change" and e["data"].get("how") in ("drop", "moved") for e in events)],
        ["«Изменить»: скажу точнее", sum(e["kind"] == "change" and e["data"].get("how") == "reword" for e in events)],
        ["Сказали «я не это говорил» и исправили карту", sum(e["kind"] == "change" and e["data"].get("how") == "fix" for e in events)],
        ["Пожаловались: адрес или контакт", sum(e["kind"] == "flag" for e in events)],
        ["Из них бот скрыл сообщение", len({e["data"].get("msg") for e in events if e["kind"] == "flag" and e["data"].get("verdict") == "private"})],
        ["Остановлено: оскорбление", sum(e["data"].get("what") == "insult" for e in holds)],
        ["Приняли вариант бота", count("hold_fix")], ["Взялись править сами", count("hold_self")],
        ["Нажали «Бот ошибся»", count("hold_wrong")]], {1}),
        '<p class="hint">Тексты остановленных сообщений не сохраняются.</p>',
        *(["<h3>Жалобы участников</h3>"] if told else []),
        *[item(name(by_id[r["msg_id"]]["pid"]) + f", №{r['msg_id']}", by_id[r["msg_id"]]["text"], f"Жалоба: {guard.REASONS[r['reason']]}" + (f" — «{r['note']}»" if r["note"] else ""),
               *(["Сообщение скрыто"] if by_id[r["msg_id"]]["state"] == "hidden" else [])) for r in told if r["msg_id"] in by_id])

    moods, reacted = {}, {}
    for m in msgs:
        if m["mood"]:
            moods[m["mood"]] = moods.get(m["mood"], 0) + 1
    for x in (await react.total(did)).values():
        for k, n in x.items():
            reacted[k] = reacted.get(k, 0) + n
    if moods or reacted:
        section("react", "Смайлики", _table(["Интонация к своей мысли", "Раз"], [[react.TONES.get(k, k), n] for k, n in sorted(moods.items(), key=lambda x: -x[1])], {1}) if moods else "",
                _table(["Ответ на чужую", "Раз"], [[react.KINDS.get(k, k), n] for k, n in sorted(reacted.items(), key=lambda x: -x[1])], {1}) if reacted else "")

    brought = [c for c in cards if c["kind"] in ("against", "question")]
    why = [c for c in cards if c["kind"] == "why"]
    got = [c for c in cards if c["kind"] == "reply"]
    section("cards", "Карточки «Ждут вашего ответа»", _table(["Что сделал человек", "Спор или вопрос", "«Почему?»", "Ответ лично ему"], [
        [CARD[k], sum(c["status"] == k for c in brought), sum(c["status"] == k for c in why), sum(c["status"] == k for c in got)] for k in CARD], {1, 2, 3}),
        "<details><summary>Что кому приносили</summary>",
        *[item(name(c["pid"]), (by_id.get(c["at_msg"]) or {"text": "(взял сам из списка)"})["text"], f"Принесли: «{c['text']}»", "Итог: " + CARD[c["status"]]) for c in brought],
        "</details>")

    none = {"calls": 0, "usd": 0.0}
    rest = sum(v["usd"] for k, v in shares.items() if k not in nick)
    total = sum(v["usd"] for v in shares.values())
    line = lambda p: [p["nick"], sum(m["pid"] == p["pid"] for m in msgs), sum(t["pid"] == p["pid"] and t["role"] == "user" for t in turns),
                      shares.get(p["pid"], none)["calls"], f'{shares.get(p["pid"], none)["usd"]:.3f}', len(days.get(p["pid"], ())),
                      sum(s["pid"] == p["pid"] and s["status"] == "yes" for s in shifts),
                      sum(c["pid"] == p["pid"] and c["status"] in ("answered", "agreed") for c in cards), sum(e["pid"] == p["pid"] for e in wrong)]
    section("people", "Люди: сообщения и деньги",
            _table(["Ник", "В чат", "ИИ до чата", "Вызовов ИИ", "Долларов", "Дней", "Менял позицию", "Ответил на карточки", "«Поняли не так»"],
                   [line(p) for p in sorted(people, key=lambda p: -shares.get(p["pid"], none)["usd"])] +
                   ([["Общие расходы", "", "", "", f"{rest:.3f}", "", "", "", ""]] if rest else []) +
                   [["Всего", len(msgs), sum(t["role"] == "user" for t in turns), len(ai), f"{total:.3f}", "", "", "", ""]], set(range(1, 9))),
            '<p class="hint">Счёт идёт по никам: какой ник у какого аккаунта Telegram, сервер не знает. '
            "Один вызов ИИ может разобрать сообщения нескольких людей, тогда его цена делится между ними.</p>",
        *[item(name(s["pid"]), f"«{s['ft']}» → «{s['tt']}»", s["reason"] and "Причина: " + s["reason"] or "Причину не назвал") for s in shifts if s["status"] == "yes"])

    rows, unknown = [], set()
    for k, title in WHAT.items():
        rs = [r for r in ai if r["what"] == k]
        if not rs:
            continue
        cs = [journal.cost(r) for r in rs]
        unknown |= {r["model"] for r, c in zip(rs, cs) if c is None}
        usd = sum(c or 0 for c in cs)
        ok = sorted(r["ms"] for r in rs if not r["err"])
        rows.append([title, len(rs), sum(bool(r["err"]) for r in rs), f"{ok[len(ok) // 2] / 1000:.1f}" if ok else "", f"{ok[-1] / 1000:.1f}" if ok else "", f"{usd:.3f}"])
    used = {x for r in ai for x in r["pids"].split(",") if x}
    since = time.strftime("%d.%m, %H:00", time.localtime(min(r["hour"] for r in ai) * 3600)) if ai else ""
    money = lambda v: f"{v:.4f}"
    per = journal.by_message(ai)
    unpriced = [m for m in msgs if m["id"] not in per]
    whole: dict[str, float] = {}
    for r in ai:
        for k, v in journal.split(r).items():
            whole[k] = whole.get(k, 0) + v
    top = sorted((m for m in msgs if m["id"] in per), key=lambda m: -per[m["id"]]["usd"])[:10]

    def why(p):
        k = max(p["parts"], key=p["parts"].get, default=None)
        return f"{PART[k]}: {p['parts'][k] / p['usd'] * 100:.0f}%" if k and p["usd"] else ""
    sizes = []
    for lo, hi in ((0, 100), (100, 300), (300, 700), (700, 10 ** 9)):
        xs = [per[m["id"]]["usd"] for m in msgs if m["id"] in per and lo <= len(m["text"]) < hi]
        if xs:
            sizes.append([f"до {hi} знаков" if hi < 10 ** 9 else f"от {lo} знаков", len(xs), money(sum(xs) / len(xs))])
    tok = [[WHAT[k], *(f"{sum(r[c] for r in ai if r['what'] == k):,}".replace(",", " ") for c in ("tin", "cread", "cwrite", "think")),
            f"{sum(max(0, r['tout'] - r['think']) for r in ai if r['what'] == k):,}".replace(",", " ")] for k in WHAT if any(r["what"] == k for r in ai)]
    section("money", "Деньги и скорость",
            f"<p>С {since}: {len(ai)} вызовов ИИ, {len(used)} чел., всего ${total:.3f}" + (f", в среднем ${sum(v['usd'] for k, v in shares.items() if k) / len(used):.3f} на человека" if used else "") + ".</p>" if ai else "<p>ИИ ещё не вызывали.</p>",
            _table(["Работа ИИ", "Вызовов", "Сбоев", "Обычно, с", "Дольше всего, с", "Долларов"], rows, {1, 2, 3, 4, 5}),
            "<h3>На что уходят деньги</h3>", _table(["Часть", "Долларов", "Доля"], [
                [PART[k], money(v), f"{v / total * 100:.0f}%" if total else ""] for k, v in sorted(whole.items(), key=lambda x: -x[1]) if v], {1, 2}),
            "<h3>Самые дорогие сообщения</h3>", _table(["№", "Ник", "Знаков", "Карта, знаков", "Раз разбирали", "Долларов", "Больше всего"], [
                [m["id"], name(m["pid"]), len(m["text"]), per[m["id"]]["map"] or "", per[m["id"]]["times"], money(per[m["id"]]["usd"]), why(per[m["id"]])] for m in top], {0, 2, 3, 4, 5}) if top else "",
            "<h3>Цена и длина сообщения</h3>" + _table(["Длина", "Сообщений", "В среднем, долларов"], sizes, {1, 2}) if sizes else "",
            f"<p>Расход не записан у сообщений: {h(', '.join('№' + str(m['id']) for m in unpriced))}. Их разбирали до того, как бот начал записывать расход по сообщениям.</p>" if unpriced else "",
            "<details><summary>Токены</summary>", _table(["Работа ИИ", "Вход", "Из кэша", "Запись в кэш", "Размышление", "Ответ"], tok, {1, 2, 3, 4, 5}), "</details>",
            '<p class="hint">Суммы точные: расход токенов по прайсу Anthropic на 27.12.2026. Доли частей входа приблизительные, по их длине. '
            "Один вызов может разобрать несколько сообщений, тогда цена делится между ними поровну." +
            (f" Нет цены для: {h(', '.join(sorted(unknown)))}." if unknown else "") + "</p>")

    fails: dict[tuple, list] = {}
    for e in events:
        if e["kind"] == "error":
            fails.setdefault((e["data"].get("where", ""), e["data"].get("what", "")), []).append(e)
    for r in ai:
        if r["err"]:
            fails.setdefault(("ИИ: " + WHAT[r["what"]], r["err"]), []).append({"pid": None, "data": {}})
    section("errors", "Сбои", _table(["Где", "Что", "Раз", "Людей", "Телефон"], [
        [k[0], k[1], len(v), len({e["pid"] for e in v if e["pid"]}) or "", ", ".join(sorted({e["data"].get("app", "") for e in v} - {""}))[:80]]
        for k, v in sorted(fails.items(), key=lambda x: -len(x[1]))], {2, 3}) if fails else "<p>Не записано ни одного.</p>")

    def full(m):
        notes = [_el(e) for e in links.get(m["id"], [])] or [STATES.get(m["state"], "")]
        if m["parent_id"]:
            up = by_id.get(m["parent_id"])
            notes.insert(0, f"Ответ на №{m['parent_id']}" + (f" ({name(up['pid'])})" if up else "") + (f", на слова «{m['quote']}»" if m["quote"] else ""))
        return item(f"№{m['id']} {name(m['pid'])}", m["text"], *[n for n in notes if n])
    section("all", "Весь чат и как его понял ИИ", *[full(m) for m in msgs])
    talks = []
    for p in people:
        ts = [t for t in turns if t["pid"] == p["pid"]]
        if ts:
            talks.append(f"<details><summary>{h(p['nick'])}, реплик: {len(ts)}</summary>" +
                         "".join(item("ИИ" if t["role"] == "facilitator" else p["nick"], t["text"]) for t in ts) + "</details>")
    section("talks", "Разговоры с ИИ до чата", *talks)

    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Отчёт: {h(d['title'])}</title><style>{CSS}</style></head><body><h1>{h(d['title'])}</h1><p>{h(d['question'])}</p>"
            f'<p class="hint">Отчёт на {time.strftime("%d.%m.%Y %H:%M")} по часам компьютера с ботом (UTC{time.strftime("%z")[:3]}). Людей в чате: {len(wrote)}, сообщений: {len(msgs)}. '
            "Только для команды: здесь скрытые сообщения и разговоры с ИИ.</p><nav>" +
            "".join(f'<a href="#{k}">{h(t)}</a>' for k, t, _ in out) + "</nav>" + "".join(x for *_, x in out) + "</body></html>")
