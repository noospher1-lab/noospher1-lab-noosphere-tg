"""SQLite через aiosqlite. Одно соединение на процесс (воркер один)."""

import json
import os
import time

import aiosqlite

_db: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id         INTEGER PRIMARY KEY,
    title      TEXT,
    username   TEXT,
    type       TEXT,
    is_forum   INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS topics (
    chat_id    INTEGER NOT NULL,
    thread_id  INTEGER NOT NULL,      -- форум: id темы; иначе id якоря; 0 = общий поток
    title      TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    synth      TEXT,                  -- JSON сводки: позиции, вопросы, выводы
    synth_at   INTEGER NOT NULL DEFAULT 0,
    dirty      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, thread_id)
);
CREATE TABLE IF NOT EXISTS messages (
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    thread_id   INTEGER NOT NULL,
    parent_id   INTEGER,
    author_id   INTEGER NOT NULL,
    author_name TEXT NOT NULL,
    text        TEXT NOT NULL,
    date        INTEGER NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'argument',
    relation    TEXT NOT NULL DEFAULT 'none',
    summary     TEXT NOT NULL DEFAULT '',
    ai_done     INTEGER NOT NULL DEFAULT 0,
    edited      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS polls (
    poll_id    TEXT PRIMARY KEY,
    chat_id    INTEGER NOT NULL,
    thread_id  INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    question   TEXT NOT NULL,
    options    TEXT NOT NULL,         -- JSON [{text, votes}]
    total      INTEGER NOT NULL DEFAULT 0,
    closed     INTEGER NOT NULL DEFAULT 0,
    tracked    INTEGER NOT NULL DEFAULT 1, -- 0: опрос создал человек, счёт боту не виден
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS polls_chat ON polls (chat_id);
-- Карта темы как память: элементы с постоянными id и прикрепления к ним
CREATE TABLE IF NOT EXISTS elements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    thread_id   INTEGER NOT NULL,
    type        TEXT NOT NULL,        -- position | argument | crux | question | conclusion
    parent_id   INTEGER,              -- у довода: id варианта
    side        TEXT,                 -- у довода: for | against
    text        TEXT NOT NULL,
    fact        INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'active',  -- active | closed | merged | retracted
    merged_into INTEGER,
    poll_id     TEXT,
    poll_option INTEGER,
    vec         BLOB,                 -- эмбеддинг текста элемента
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS elements_topic ON elements (chat_id, thread_id, status);
CREATE TABLE IF NOT EXISTS links (
    chat_id    INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    element_id INTEGER NOT NULL,
    how        TEXT NOT NULL,         -- auto | router | model | answer
    PRIMARY KEY (chat_id, message_id, element_id)
);
CREATE INDEX IF NOT EXISTS links_element ON links (element_id);
CREATE INDEX IF NOT EXISTS messages_pending ON messages (ai_done) WHERE ai_done = 0;
-- Регион, который человек указал сам (общий для всех чатов), и голоса в карте
CREATE TABLE IF NOT EXISTS user_regions (
    user_id INTEGER PRIMARY KEY,
    regions TEXT NOT NULL,            -- JSON, 1–2 региона
    set_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS votes (
    poll_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    option  INTEGER NOT NULL,
    regions TEXT NOT NULL,            -- регионы на момент голоса: смена потом не переписывает итог
    at      INTEGER NOT NULL,
    PRIMARY KEY (poll_id, user_id)
);
CREATE INDEX IF NOT EXISTS messages_topic ON messages (chat_id, thread_id);
"""


def _now() -> int:
    return int(time.time())


async def init(path: str):
    global _db
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    _db = await aiosqlite.connect(path)
    _db.row_factory = aiosqlite.Row
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.executescript(SCHEMA)
    for table, col, ddl in MIGRATIONS:
        cur = await _db.execute(f"PRAGMA table_info({table})")
        if col not in {r[1] for r in await cur.fetchall()}:
            await _db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    await _db.execute("CREATE INDEX IF NOT EXISTS messages_map ON messages (chat_id, thread_id, map_state)")
    await _db.commit()


# Колонки, добавленные после первой версии: база на Railway уже существует
MIGRATIONS = [
    # none — ещё не размечено; pending — ждёт прикрепления; linked; inbox — новое
    # или важное, его разберёт сильная модель; ignored — для карты не нужно
    ("messages", "map_state", "TEXT NOT NULL DEFAULT 'none'"),
    ("messages", "inbox_at", "INTEGER"),
    ("messages", "promoted", "INTEGER NOT NULL DEFAULT 0"),
    ("topics", "summary", "TEXT"),
    ("topics", "map_at", "INTEGER NOT NULL DEFAULT 0"),
    ("topics", "consolidated_at", "INTEGER NOT NULL DEFAULT 0"),
    # telegram — обычный опрос Telegram; map — голосование в карте, с регионами
    ("polls", "source", "TEXT NOT NULL DEFAULT 'telegram'"),
    # настройки карты (JSON): у чата — по умолчанию, у темы — свои
    ("chats", "settings", "TEXT"),
    ("topics", "settings", "TEXT"),
    # режим региона на момент создания голосования; старые голосования требовали регион
    ("polls", "region_mode", "TEXT NOT NULL DEFAULT 'required'"),
]


async def close():
    global _db
    if _db:
        await _db.close()
        _db = None


def _c() -> aiosqlite.Connection:
    if _db is None:
        raise RuntimeError("база не открыта")
    return _db


# --- чаты -------------------------------------------------------------------

async def upsert_chat(chat: dict) -> bool:
    """True, если чат новый."""
    c = _c()
    cur = await c.execute("SELECT 1 FROM chats WHERE id = ?", (chat["id"],))
    existed = await cur.fetchone() is not None
    await c.execute(
        "INSERT INTO chats (id, title, username, type, is_forum, created_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET title = excluded.title, username = excluded.username, "
        "type = excluded.type, is_forum = excluded.is_forum",
        (chat["id"], chat.get("title") or "", chat.get("username"), chat.get("type"),
         1 if chat.get("is_forum") else 0, _now()))
    await c.commit()
    return not existed


async def get_chat(chat_id: int) -> dict | None:
    cur = await _c().execute("SELECT * FROM chats WHERE id = ?", (chat_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def migrate_chat(old: int, new: int):
    """Обычная группа стала супергруппой: у неё новый id, а сообщения те же."""
    c = _c()
    for table, col in (("topics", "chat_id"), ("messages", "chat_id"), ("polls", "chat_id"),
                       ("elements", "chat_id"), ("links", "chat_id")):
        await c.execute(f"UPDATE OR IGNORE {table} SET {col} = ? WHERE {col} = ?", (new, old))
    await c.execute("DELETE FROM chats WHERE id = ?", (old,))
    await c.commit()


# --- темы -------------------------------------------------------------------

async def ensure_topic(chat_id: int, thread_id: int, title: str | None = None, default: str = "Общий поток"):
    c = _c()
    await c.execute(
        "INSERT OR IGNORE INTO topics (chat_id, thread_id, title, created_at) VALUES (?,?,?,?)",
        (chat_id, thread_id, title or default, _now()))
    if title:
        await c.execute("UPDATE topics SET title = ? WHERE chat_id = ? AND thread_id = ?",
                        (title, chat_id, thread_id))
    await c.commit()


async def get_topic(chat_id: int, thread_id: int) -> dict | None:
    cur = await _c().execute("SELECT * FROM topics WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def set_chat_settings(chat_id: int, settings: dict):
    await _c().execute("UPDATE chats SET settings = ? WHERE id = ?",
                       (json.dumps(settings, ensure_ascii=False) if settings else None, chat_id))
    await _c().commit()


async def set_topic_settings(chat_id: int, thread_id: int, settings: dict):
    await _c().execute("UPDATE topics SET settings = ? WHERE chat_id = ? AND thread_id = ?",
                       (json.dumps(settings, ensure_ascii=False) if settings else None, chat_id, thread_id))
    await _c().commit()


async def mark_dirty(chat_id: int, thread_id: int):
    await _c().execute("UPDATE topics SET dirty = 1 WHERE chat_id = ? AND thread_id = ?", (chat_id, thread_id))
    await _c().commit()


async def dirty_topics(gap: int) -> list[dict]:
    cur = await _c().execute(
        "SELECT * FROM topics WHERE dirty = 1 AND synth_at <= ? ORDER BY synth_at LIMIT 20",
        (_now() - gap,))
    return [dict(r) for r in await cur.fetchall()]


async def save_synth(chat_id: int, thread_id: int, data: dict):
    await _c().execute(
        "UPDATE topics SET synth = ?, synth_at = ?, dirty = 0 WHERE chat_id = ? AND thread_id = ?",
        (json.dumps(data, ensure_ascii=False), _now(), chat_id, thread_id))
    await _c().commit()


# --- сообщения --------------------------------------------------------------

async def lookup(chat_id: int, message_id: int):
    """Чем является message_id: якорем темы или сообщением на карте."""
    c = _c()
    cur = await c.execute("SELECT thread_id FROM topics WHERE chat_id = ? AND thread_id = ?", (chat_id, message_id))
    if await cur.fetchone():
        return ("topic", message_id)
    cur = await c.execute("SELECT thread_id FROM messages WHERE chat_id = ? AND message_id = ?", (chat_id, message_id))
    row = await cur.fetchone()
    return ("msg", row["thread_id"]) if row else None


async def insert_message(chat_id: int, rec: dict, labels: dict, ai_done: bool):
    await _c().execute(
        "INSERT OR IGNORE INTO messages (chat_id, message_id, thread_id, parent_id, author_id, author_name, "
        "text, date, kind, relation, summary, ai_done) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (chat_id, rec["message_id"], rec["thread_id"], rec["parent_id"], rec["author_id"], rec["author_name"],
         rec["text"], rec["date"], labels["kind"], labels["relation"], labels["summary"], 1 if ai_done else 0))
    await _c().commit()


async def update_text(chat_id: int, message_id: int, text: str, labels: dict, ai_done: bool) -> bool:
    cur = await _c().execute(
        "UPDATE messages SET text = ?, kind = ?, relation = ?, summary = ?, ai_done = ?, edited = 1 "
        "WHERE chat_id = ? AND message_id = ?",
        (text, labels["kind"], labels["relation"], labels["summary"], 1 if ai_done else 0, chat_id, message_id))
    await _c().commit()
    return cur.rowcount > 0


async def get_message(chat_id: int, message_id: int) -> dict | None:
    cur = await _c().execute("SELECT * FROM messages WHERE chat_id = ? AND message_id = ?", (chat_id, message_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def pending(limit: int = 40) -> list[dict]:
    cur = await _c().execute("SELECT * FROM messages WHERE ai_done = 0 ORDER BY date LIMIT ?", (limit,))
    return [dict(r) for r in await cur.fetchall()]


async def set_labels(chat_id: int, message_id: int, kind: str, relation: str, summary: str):
    await _c().execute(
        "UPDATE messages SET kind = ?, relation = ?, summary = ?, ai_done = 1 WHERE chat_id = ? AND message_id = ?",
        (kind, relation, summary, chat_id, message_id))
    await _c().commit()


async def topic_messages(chat_id: int, thread_id: int, limit: int = 300) -> list[dict]:
    cur = await _c().execute(
        "SELECT * FROM (SELECT * FROM messages WHERE chat_id = ? AND thread_id = ? ORDER BY date DESC LIMIT ?) "
        "ORDER BY date", (chat_id, thread_id, limit))
    return [dict(r) for r in await cur.fetchall()]


async def chat_map(chat_id: int, limit: int = 2000) -> tuple[list[dict], list[dict]]:
    c = _c()
    cur = await c.execute("SELECT * FROM topics WHERE chat_id = ? ORDER BY created_at", (chat_id,))
    topics = [dict(r) for r in await cur.fetchall()]
    cur = await c.execute(
        "SELECT * FROM (SELECT * FROM messages WHERE chat_id = ? ORDER BY date DESC LIMIT ?) ORDER BY date",
        (chat_id, limit))
    return topics, [dict(r) for r in await cur.fetchall()]


# --- опросы -----------------------------------------------------------------

async def insert_poll(chat_id: int, thread_id: int, message_id: int, poll: dict, tracked: bool):
    opts = [{"text": o.get("text", ""), "votes": o.get("voter_count", 0)} for o in poll.get("options", [])]
    await _c().execute(
        "INSERT OR IGNORE INTO polls (poll_id, chat_id, thread_id, message_id, question, options, total, closed, "
        "tracked, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (poll["id"], chat_id, thread_id, message_id, poll.get("question", ""), json.dumps(opts, ensure_ascii=False),
         poll.get("total_voter_count", 0), 1 if poll.get("is_closed") else 0, 1 if tracked else 0, _now()))
    await _c().commit()


async def update_poll(poll: dict) -> dict | None:
    opts = [{"text": o.get("text", ""), "votes": o.get("voter_count", 0)} for o in poll.get("options", [])]
    await _c().execute(
        "UPDATE polls SET options = ?, total = ?, closed = ? WHERE poll_id = ?",
        (json.dumps(opts, ensure_ascii=False), poll.get("total_voter_count", 0),
         1 if poll.get("is_closed") else 0, poll["id"]))
    await _c().commit()
    return await get_poll(poll["id"])


async def get_poll(poll_id: str) -> dict | None:
    cur = await _c().execute("SELECT * FROM polls WHERE poll_id = ?", (poll_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def topic_polls(chat_id: int, thread_id: int) -> list[dict]:
    cur = await _c().execute("SELECT * FROM polls WHERE chat_id = ? AND thread_id = ? ORDER BY created_at",
                             (chat_id, thread_id))
    return [dict(r) for r in await cur.fetchall()]


async def chat_polls(chat_id: int) -> list[dict]:
    cur = await _c().execute("SELECT * FROM polls WHERE chat_id = ? ORDER BY created_at", (chat_id,))
    return [dict(r) for r in await cur.fetchall()]


# --- карта темы: элементы, прикрепления, входящие ------------------------------

async def set_map_state(chat_id: int, message_id: int, state: str):
    await _c().execute(
        "UPDATE messages SET map_state = ?, inbox_at = CASE WHEN ? = 'inbox' THEN ? ELSE inbox_at END "
        "WHERE chat_id = ? AND message_id = ?", (state, state, _now(), chat_id, message_id))
    await _c().commit()


async def messages_in_state(state: str, limit: int = 200) -> list[dict]:
    cur = await _c().execute("SELECT * FROM messages WHERE map_state = ? ORDER BY date LIMIT ?", (state, limit))
    return [dict(r) for r in await cur.fetchall()]


async def inbox(chat_id: int, thread_id: int, limit: int = 60) -> list[dict]:
    cur = await _c().execute(
        "SELECT * FROM messages WHERE chat_id = ? AND thread_id = ? AND map_state = 'inbox' ORDER BY date LIMIT ?",
        (chat_id, thread_id, limit))
    return [dict(r) for r in await cur.fetchall()]


async def inbox_topics() -> list[dict]:
    cur = await _c().execute(
        "SELECT m.chat_id, m.thread_id, COUNT(*) AS n, MIN(m.inbox_at) AS oldest, t.map_at, t.title "
        "FROM messages m JOIN topics t ON t.chat_id = m.chat_id AND t.thread_id = m.thread_id "
        "WHERE m.map_state = 'inbox' GROUP BY m.chat_id, m.thread_id")
    return [dict(r) for r in await cur.fetchall()]


async def add_element(chat_id: int, thread_id: int, type_: str, text: str, parent_id: int | None = None,
                      side: str | None = None, fact: bool = False) -> int:
    cur = await _c().execute(
        "INSERT INTO elements (chat_id, thread_id, type, parent_id, side, text, fact, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)", (chat_id, thread_id, type_, parent_id, side, text, 1 if fact else 0, _now(), _now()))
    await _c().commit()
    return cur.lastrowid


async def update_element(element_id: int, **fields):
    if not fields:
        return
    fields["updated_at"] = _now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    await _c().execute(f"UPDATE elements SET {cols} WHERE id = ?", (*fields.values(), element_id))
    await _c().commit()


async def elements(chat_id: int, thread_id: int, active_only: bool = True) -> list[dict]:
    q = "SELECT * FROM elements WHERE chat_id = ? AND thread_id = ?"
    if active_only:
        q += " AND status = 'active'"
    cur = await _c().execute(q + " ORDER BY id", (chat_id, thread_id))
    return [dict(r) for r in await cur.fetchall()]


async def link(chat_id: int, message_id: int, element_id: int, how: str):
    await _c().execute("INSERT OR IGNORE INTO links (chat_id, message_id, element_id, how) VALUES (?,?,?,?)",
                       (chat_id, message_id, element_id, how))
    await _c().commit()


async def unlink_message(chat_id: int, message_id: int):
    await _c().execute("DELETE FROM links WHERE chat_id = ? AND message_id = ?", (chat_id, message_id))
    await _c().commit()


async def move_links(from_id: int, into_id: int):
    await _c().execute("UPDATE OR IGNORE links SET element_id = ? WHERE element_id = ?", (into_id, from_id))
    await _c().execute("DELETE FROM links WHERE element_id = ?", (from_id,))
    await _c().execute("UPDATE elements SET parent_id = ? WHERE parent_id = ?", (into_id, from_id))
    await _c().commit()


async def topic_links(chat_id: int, thread_id: int) -> list[dict]:
    cur = await _c().execute(
        "SELECT l.element_id, l.message_id, l.how, m.author_id, m.date FROM links l "
        "JOIN messages m ON m.chat_id = l.chat_id AND m.message_id = l.message_id "
        "WHERE l.chat_id = ? AND m.thread_id = ? AND m.kind <> 'noise'", (chat_id, thread_id))
    return [dict(r) for r in await cur.fetchall()]


async def topic_authors(chat_id: int, thread_id: int) -> list[int]:
    """Авторы по существу, в порядке первого сообщения: из этого — псевдонимы У1, У2."""
    cur = await _c().execute(
        "SELECT author_id, MIN(date) AS d FROM messages WHERE chat_id = ? AND thread_id = ? AND kind <> 'noise' "
        "GROUP BY author_id ORDER BY d", (chat_id, thread_id))
    return [r["author_id"] for r in await cur.fetchall()]


async def reply_counts(chat_id: int, thread_id: int) -> dict[int, int]:
    cur = await _c().execute(
        "SELECT parent_id, COUNT(*) AS n FROM messages WHERE chat_id = ? AND thread_id = ? AND parent_id IS NOT NULL "
        "AND kind <> 'noise' GROUP BY parent_id", (chat_id, thread_id))
    return {r["parent_id"]: r["n"] for r in await cur.fetchall()}


async def set_topic_map(chat_id: int, thread_id: int, summary: str | None = None, consolidated: bool = False):
    sets, vals = ["map_at = ?"], [_now()]
    if summary is not None:
        sets.append("summary = ?"); vals.append(summary)
    if consolidated:
        sets.append("consolidated_at = ?"); vals.append(_now())
    await _c().execute(f"UPDATE topics SET {', '.join(sets)} WHERE chat_id = ? AND thread_id = ?",
                       (*vals, chat_id, thread_id))
    await _c().commit()


async def topics_for_consolidation(every: int) -> list[dict]:
    cur = await _c().execute(
        "SELECT * FROM topics WHERE map_at > consolidated_at AND consolidated_at <= ?", (_now() - every,))
    return [dict(r) for r in await cur.fetchall()]


async def messages_by_ids(chat_id: int, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    cur = await _c().execute(f"SELECT * FROM messages WHERE chat_id = ? AND message_id IN ({q})", (chat_id, *ids))
    return [dict(r) for r in await cur.fetchall()]


# --- регионы и голоса ------------------------------------------------------------

async def get_regions(user_id: int) -> dict | None:
    cur = await _c().execute("SELECT * FROM user_regions WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    return {"regions": json.loads(row["regions"]), "set_at": row["set_at"]} if row else None


async def set_regions(user_id: int, regions: list[str], at: int | None = None):
    await _c().execute(
        "INSERT INTO user_regions (user_id, regions, set_at) VALUES (?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET regions = excluded.regions, set_at = excluded.set_at",
        (user_id, json.dumps(regions, ensure_ascii=False), at or _now()))
    await _c().commit()


async def regions_of(user_ids) -> dict[int, list[str]]:
    ids = list(set(user_ids))
    out = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ",".join("?" * len(part))
        cur = await _c().execute(f"SELECT user_id, regions FROM user_regions WHERE user_id IN ({q})", part)
        for r in await cur.fetchall():
            out[r["user_id"]] = json.loads(r["regions"])
    return out


async def create_map_poll(chat_id: int, thread_id: int, message_id: int, question: str, options: list[str],
                          region_mode: str = "off") -> str:
    poll_id = "map-" + os.urandom(6).hex()
    await _c().execute(
        "INSERT INTO polls (poll_id, chat_id, thread_id, message_id, question, options, total, closed, tracked, "
        "created_at, source, region_mode) VALUES (?,?,?,?,?,?,0,0,1,?,'map',?)",
        (poll_id, chat_id, thread_id, message_id, question,
         json.dumps([{"text": o, "votes": 0} for o in options], ensure_ascii=False), _now(), region_mode))
    await _c().commit()
    return poll_id


async def cast_vote(poll_id: str, user_id: int, option: int, regions: list[str]):
    await _c().execute(
        "INSERT INTO votes (poll_id, user_id, option, regions, at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(poll_id, user_id) DO UPDATE SET option = excluded.option, regions = excluded.regions, at = excluded.at",
        (poll_id, user_id, option, json.dumps(regions, ensure_ascii=False), _now()))
    await _c().commit()


async def poll_votes(poll_id: str) -> list[dict]:
    cur = await _c().execute("SELECT user_id, option, regions FROM votes WHERE poll_id = ?", (poll_id,))
    return [{"user_id": r["user_id"], "option": r["option"], "regions": json.loads(r["regions"])}
            for r in await cur.fetchall()]


async def my_votes(chat_id: int, user_id: int) -> dict[str, int]:
    cur = await _c().execute(
        "SELECT v.poll_id, v.option FROM votes v JOIN polls p ON p.poll_id = v.poll_id "
        "WHERE p.chat_id = ? AND v.user_id = ?", (chat_id, user_id))
    return {r["poll_id"]: r["option"] for r in await cur.fetchall()}
