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
CREATE INDEX IF NOT EXISTS messages_pending ON messages (ai_done) WHERE ai_done = 0;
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
    await _db.commit()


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
    for table, col in (("topics", "chat_id"), ("messages", "chat_id"), ("polls", "chat_id")):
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
