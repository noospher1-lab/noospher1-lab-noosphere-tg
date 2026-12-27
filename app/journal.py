"""Журнал теста: где люди застревают, где ошибся ИИ, что сломалось и сколько это стоит.

Чего здесь нет намеренно: набранного и не отправленного текста (он не уходит с телефона) и текста
сообщений, которые остановила проверка (в них как раз чужие адреса). От остановленного остаются
только вид и то, что человек сделал дальше. Время — с точностью до часа.
"""

import contextvars
import json
import logging
import time

from . import config, dialog_db as ddb

log = logging.getLogger("noo.journal")
# К какому обсуждению и к чьим сообщениям относится вызов ИИ. Автор двух сообщений в порции назван дважды.
MIDS: contextvars.ContextVar[tuple] = contextvars.ContextVar("mids", default=())      # номера разбираемых сообщений
PARTS: contextvars.ContextVar[dict] = contextvars.ContextVar("parts", default={})    # из чего состоял запрос, в знаках
FOR: contextvars.ContextVar[tuple] = contextvars.ContextVar("for", default=(0, ()))

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,             -- пусто, если человек ещё не вошёл
    kind       TEXT NOT NULL,
    data       TEXT NOT NULL DEFAULT '{}',
    hour       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS d_events_d ON d_events (dialog_id, kind);
CREATE TABLE IF NOT EXISTS d_ai (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pids       TEXT NOT NULL DEFAULT '',   -- чьи сообщения, через запятую; цена делится поровну
    what       TEXT NOT NULL,             -- place | check | talk | summary | other
    model      TEXT NOT NULL,
    ms         INTEGER NOT NULL,
    tin        INTEGER NOT NULL DEFAULT 0,
    tout       INTEGER NOT NULL DEFAULT 0,
    cread      INTEGER NOT NULL DEFAULT 0,
    cwrite     INTEGER NOT NULL DEFAULT 0,
    err        TEXT NOT NULL DEFAULT '',
    think      INTEGER NOT NULL DEFAULT 0,  -- сколько из tout ушло на размышление
    mids       TEXT NOT NULL DEFAULT '',    -- номера сообщений чата через запятую
    parts      TEXT NOT NULL DEFAULT '{}',  -- {instruction, map, text, near}: знаков в запросе
    hour       INTEGER NOT NULL
);
"""
# Доллары за миллион: вход, запись в кэш, чтение из кэша, выход. Прайс Anthropic на 27.12.2026.
PRICES = {"claude-opus-5-6": (4, 5, .2, 20), "claude-opus-5-5": (4, 5, .2, 20), "claude-sonnet-5-6": (2, 2.5, .1, 10),
          "claude-sonnet-4-5": (3, 3.75, .3, 15), "claude-haiku-5-5": (.1, .125, .01, .5), "claude-haiku-4-5": (1, 1.25, .1, 5)}
OUTSIDE = {"welcome", "no", "error"}                              # до входа
INSIDE = {"open", "first", "chat", "map", "waits", "part", "error", "hold_fix", "hold_self", "hold_force", "hold_wrong", "hold_ask"}
MAX_EVENTS = 50_000


async def init():
    await ddb._c().executescript(SCHEMA)
    have = {r["name"] for r in await ddb._all("PRAGMA table_info(d_ai)")}
    for col, kind in (("think", "INTEGER NOT NULL DEFAULT 0"), ("mids", "TEXT NOT NULL DEFAULT ''"), ("parts", "TEXT NOT NULL DEFAULT '{}'")):
        if col not in have:
            await ddb._c().execute(f"ALTER TABLE d_ai ADD COLUMN {col} {kind}")
    await ddb._c().commit()


async def event(did: int, pid: str, kind: str, **data):
    """Журнал не должен мешать обсуждению: не записалось — не беда."""
    try:
        await ddb._run("INSERT INTO d_events (dialog_id, pid, kind, data, hour) VALUES (?,?,?,?,?)",
                       (did, pid, kind, json.dumps(data, ensure_ascii=False), int(time.time()) // 3600))
    except Exception:
        log.warning("событие не записано", exc_info=True)


async def from_client(did: int, pid: str, b: dict) -> bool:
    kind = b.get("kind")
    if kind not in (INSIDE if pid else OUTSIDE):
        return False
    n = await ddb._one("SELECT COUNT(*) AS n FROM d_events WHERE dialog_id=? AND pid=?", (did, pid))
    if n["n"] >= (5000 if pid else MAX_EVENTS):
        return False
    data = {k: str(b[k])[:200] for k in ("what", "where", "app") if b.get(k)} if kind == "error" else {}
    await event(did, pid, kind, **data)
    return True


async def ai(what: str, model: str, t0: float, usage=None, err: str = ""):
    u = lambda k: int(getattr(usage, k, 0) or 0)
    try:
        await ddb._run("INSERT INTO d_ai (dialog_id, pids, what, model, ms, tin, tout, cread, cwrite, err, think, mids, parts, hour) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (FOR.get()[0], ",".join(FOR.get()[1]), what, model, int((time.monotonic() - t0) * 1000), u("input_tokens"), u("output_tokens"),
                        u("cache_read_input_tokens"), u("cache_creation_input_tokens"), err[:200],
                        int(getattr(getattr(usage, "output_tokens_details", None), "thinking_tokens", 0) or 0),
                        ",".join(map(str, MIDS.get())), json.dumps(PARTS.get()), int(time.time()) // 3600))
    except Exception:
        log.warning("вызов ИИ не записан", exc_info=True)


async def checked(did: int, pid: str, mid: int):
    """Проверка идёт до публикации, когда номера ещё нет. Сообщение вышло — приписать её к нему."""
    await ddb._run("UPDATE d_ai SET mids=? WHERE id=(SELECT MAX(id) FROM d_ai WHERE dialog_id=? AND pids=? AND what='check') AND mids=''",
                   (str(mid), did, pid))


def _price(r: dict):
    return next((v for k, v in PRICES.items() if r["model"].startswith(k)), None)


def split(r: dict) -> dict[str, float]:
    """На что ушли деньги одного вызова. Кэшируется только инструкция; остальной вход делится по длине частей,
    поэтому доли частей приблизительные, а сумма точная."""
    p, out = _price(r), {}
    if p is None:
        return out
    parts = {k: v for k, v in json.loads(r["parts"] or "{}").items() if v}
    cached = r["cread"] * p[2] + r["cwrite"] * p[1]
    if cached and "instruction" in parts:
        out["instruction"] = cached / 1e6
        parts.pop("instruction")
    elif cached:
        out["other"] = cached / 1e6
    n = sum(parts.values())
    for k, v in (parts or {"other": 1}).items():
        out[k] = out.get(k, 0) + r["tin"] * p[0] / 1e6 * (v / n if n else 1)
    out["think"] = r["think"] * p[3] / 1e6
    out["answer"] = max(0, r["tout"] - r["think"]) * p[3] / 1e6
    return out


def by_message(rows: list[dict]) -> dict[int, dict]:
    """Сколько стоило каждое сообщение чата и на что ушли деньги. Общий вызов делится поровну."""
    res: dict[int, dict] = {}
    for r in rows:
        mids = [int(x) for x in r["mids"].split(",") if x]
        for mid in mids:
            m = res.setdefault(mid, {"usd": 0.0, "times": 0, "map": 0, "parts": {}})
            m["usd"] += (cost(r) or 0) / len(mids)
            for k, v in split(r).items():
                m["parts"][k] = m["parts"].get(k, 0) + v / len(mids)
            if r["what"] == "place":
                m["times"] += 1
                m["map"] = json.loads(r["parts"] or "{}").get("map", 0)
    return res


def cost(r: dict) -> float | None:
    p = _price(r)
    return None if p is None else (r["tin"] * p[0] + r["cwrite"] * p[1] + r["cread"] * p[2] + r["tout"] * p[3]) / 1e6


def shares(rows: list[dict]) -> dict[str, dict]:
    """Сколько вызовов ИИ и долларов пришлось на каждого: цена общего вызова делится по сообщениям."""
    out: dict[str, dict] = {}
    for r in rows:
        pids = r["pids"].split(",") if r["pids"] else [""]
        for pid in pids:
            out.setdefault(pid, {"calls": 0, "usd": 0.0})["usd"] += (cost(r) or 0) / len(pids)
        for pid in set(pids):
            out[pid]["calls"] += 1
    return out


async def export(did: int) -> dict:
    return {"events": await ddb._all("SELECT pid, kind, data, hour FROM d_events WHERE dialog_id=? ORDER BY id", (did,)),
            "ai": await ddb._all("SELECT * FROM d_ai WHERE dialog_id=? ORDER BY id", (did,))}
