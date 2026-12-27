"""Хранилище обсуждений с фасилитатором. То же соединение SQLite, что и у карты.

Где лежит связь с человеком и где её нет:
  d_issued      — кто из Telegram получил пропуск: хэш Telegram ID с секретом
                  сервера. Без времени и без самого пропуска.
  d_participants и всё ниже — только id пропуска (хэш), без Telegram ID.
Двух этих таблиц нечем соединить: пропуск подписан вслепую. Время первого
входа хранится с точностью до дня, чтобы не сопоставлять по минутам.
"""

import json
import time

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS d_dialogs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    question     TEXT NOT NULL,
    intro        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft',   -- draft | open | closed
    round        INTEGER NOT NULL DEFAULT 1,
    access       TEXT NOT NULL DEFAULT 'invite',  -- invite | open
    mode         TEXT NOT NULL DEFAULT 'rounds',  -- chat: общий чат | rounds: раунды с карточками
    key_pem      TEXT NOT NULL,
    key_n        TEXT NOT NULL,                   -- модуль ключа, десятичной строкой
    created_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS d_invites (
    dialog_id  INTEGER NOT NULL,
    code_hash  TEXT NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (dialog_id, code_hash)
);
CREATE TABLE IF NOT EXISTS d_issued (
    dialog_id  INTEGER NOT NULL,
    user_hash  TEXT NOT NULL,
    PRIMARY KEY (dialog_id, user_hash)
);
CREATE TABLE IF NOT EXISTS d_participants (
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    nick       TEXT NOT NULL,
    first_day  TEXT NOT NULL,
    PRIMARY KEY (dialog_id, pid)
);
-- кто принял правила: id пропуска и версия правил
CREATE TABLE IF NOT EXISTS d_rules (
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    v          INTEGER NOT NULL,
    PRIMARY KEY (dialog_id, pid, v)
);
-- разговор с фасилитатором: реплики по раундам
CREATE TABLE IF NOT EXISTS d_turns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    round      INTEGER NOT NULL,
    role       TEXT NOT NULL,          -- user | facilitator
    text       TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    key        TEXT NOT NULL DEFAULT ''   -- метка с телефона: повтор не сохраняется второй раз
);
CREATE INDEX IF NOT EXISTS d_turns_p ON d_turns (dialog_id, pid, round);
-- позиция участника, как её понял ИИ и подтвердил человек
CREATE TABLE IF NOT EXISTS d_statements (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    pid        TEXT NOT NULL,
    round      INTEGER NOT NULL,
    theses     TEXT NOT NULL,          -- JSON [строка]
    status     TEXT NOT NULL DEFAULT 'draft',  -- draft | confirmed | replaced
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS d_statements_p ON d_statements (dialog_id, pid);
-- карточки позиций
CREATE TABLE IF NOT EXISTS d_cards (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL,
    title      TEXT NOT NULL,
    theses     TEXT NOT NULL,          -- JSON [строка]
    replies    TEXT NOT NULL DEFAULT '[]',  -- JSON [{text, stance, n}] — что отвечают другие
    round      INTEGER NOT NULL,       -- раунд, после которого карточка появилась
    active     INTEGER NOT NULL DEFAULT 1
);
-- довод в карточке: предложено ИИ, принято или отклонено автором
CREATE TABLE IF NOT EXISTS d_links (
    statement_id INTEGER NOT NULL,
    card_id      INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'proposed',  -- proposed | accepted | rejected
    PRIMARY KEY (statement_id, card_id)
);
-- ответ на чужую карточку: пересказ, его проверка, ответ
CREATE TABLE IF NOT EXISTS d_responses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id    INTEGER NOT NULL,
    pid          TEXT NOT NULL,
    round        INTEGER NOT NULL,
    card_id      INTEGER NOT NULL,
    paraphrase   TEXT NOT NULL,
    para_ok      INTEGER,               -- 1 понял, 0 упустил главное, NULL ещё не проверено
    para_note    TEXT NOT NULL DEFAULT '',
    stance       TEXT,                  -- agree | partly | disagree
    reply        TEXT,
    created_at   INTEGER NOT NULL,
    UNIQUE (dialog_id, pid, round, card_id)
);
-- опубликованная карта раунда: снимок и его хэш
CREATE TABLE IF NOT EXISTS d_snapshots (
    dialog_id  INTEGER NOT NULL,
    round      INTEGER NOT NULL,
    data       TEXT NOT NULL,
    hash       TEXT NOT NULL,
    PRIMARY KEY (dialog_id, round)
);
"""


def _now() -> int:
    return int(time.time())


def _c():
    return db._c()


async def add_column(table: str, name: str, kind: str):
    """Новое поле в старой базе. Записанное раньше не меняется."""
    if not any(r["name"] == name for r in await _all(f"PRAGMA table_info({table})")):
        await _c().execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


async def init():
    await _c().executescript(SCHEMA)
    if not any(r["name"] == "mode" for r in await _all("PRAGMA table_info(d_dialogs)")):
        await _c().execute("ALTER TABLE d_dialogs ADD COLUMN mode TEXT NOT NULL DEFAULT 'rounds'")
    if not any(r["name"] == "key" for r in await _all("PRAGMA table_info(d_turns)")):
        await _c().execute("ALTER TABLE d_turns ADD COLUMN key TEXT NOT NULL DEFAULT ''")
    await _c().commit()


async def _one(sql, args=()) -> dict | None:
    cur = await _c().execute(sql, args)
    r = await cur.fetchone()
    return dict(r) if r else None


async def _all(sql, args=()) -> list[dict]:
    cur = await _c().execute(sql, args)
    return [dict(r) for r in await cur.fetchall()]


async def _run(sql, args=()) -> int:
    cur = await _c().execute(sql, args)
    await _c().commit()
    return cur.lastrowid


# --- обсуждения ---------------------------------------------------------------

async def create_dialog(title: str, question: str, intro: str, access: str, key_pem: str, key_n: int,
                        mode: str = "rounds") -> int:
    return await _run("INSERT INTO d_dialogs (title, question, intro, access, key_pem, key_n, created_at, mode) "
                      "VALUES (?,?,?,?,?,?,?,?)", (title, question, intro, access, key_pem, str(key_n), _now(), mode))


async def get_dialog(dialog_id: int) -> dict | None:
    return await _one("SELECT * FROM d_dialogs WHERE id=?", (dialog_id,))


async def latest_open() -> dict | None:
    return await _one("SELECT * FROM d_dialogs WHERE status='open' ORDER BY id DESC LIMIT 1")


async def list_dialogs() -> list[dict]:
    return await _all("SELECT id, title, status, round, access, mode FROM d_dialogs ORDER BY id DESC LIMIT 30")


async def set_dialog(dialog_id: int, **fields):
    keys = [k for k in fields if k in ("status", "round", "intro", "access", "title", "question", "mode")]
    if keys:
        await _run(f"UPDATE d_dialogs SET {', '.join(k + '=?' for k in keys)} WHERE id=?",
                   (*[fields[k] for k in keys], dialog_id))
        from . import chat
        chat.bump(dialog_id)             # кто сейчас в чате, увидит это сразу


# --- приглашения и пропуска ---------------------------------------------------

async def add_invites(dialog_id: int, code_hashes: list[str]):
    await _c().executemany("INSERT OR IGNORE INTO d_invites (dialog_id, code_hash) VALUES (?,?)",
                           [(dialog_id, h) for h in code_hashes])
    await _c().commit()


async def invite_stats(dialog_id: int) -> tuple[int, int]:
    r = await _one("SELECT COUNT(*) AS n, COALESCE(SUM(used),0) AS u FROM d_invites WHERE dialog_id=?", (dialog_id,))
    return r["n"], r["u"]


async def issue(dialog_id: int, user_hash: str, code_hash: str | None) -> str:
    """Отметить выдачу пропуска. Возвращает ok | already | bad_code.
    Приглашение и отметка о выдаче пишутся одной транзакцией."""
    c = _c()
    if await _one("SELECT 1 FROM d_issued WHERE dialog_id=? AND user_hash=?", (dialog_id, user_hash)):
        return "already"
    if code_hash is not None:
        cur = await c.execute("UPDATE d_invites SET used=1 WHERE dialog_id=? AND code_hash=? AND used=0",
                              (dialog_id, code_hash))
        if cur.rowcount != 1:
            await c.rollback()
            return "bad_code"
    await c.execute("INSERT INTO d_issued (dialog_id, user_hash) VALUES (?,?)", (dialog_id, user_hash))
    await c.commit()
    return "ok"


async def unissue(dialog_id: int, user_hash: str):
    """Подпись не удалась после отметки — снять отметку, чтобы человек мог повторить.
    Приглашение не возвращается: код уже показан, второй раз им не войти."""
    await _run("DELETE FROM d_issued WHERE dialog_id=? AND user_hash=?", (dialog_id, user_hash))


async def issued_count(dialog_id: int) -> int:
    r = await _one("SELECT COUNT(*) AS n FROM d_issued WHERE dialog_id=?", (dialog_id,))
    return r["n"]


# --- участники ------------------------------------------------------------------

async def participant(dialog_id: int, pid: str) -> dict | None:
    return await _one("SELECT * FROM d_participants WHERE dialog_id=? AND pid=?", (dialog_id, pid))


async def add_participant(dialog_id: int, pid: str, nick: str) -> dict:
    await _run("INSERT OR IGNORE INTO d_participants (dialog_id, pid, nick, first_day) VALUES (?,?,?,?)",
               (dialog_id, pid, nick, time.strftime("%Y-%m-%d", time.gmtime())))
    return await participant(dialog_id, pid)


async def participants(dialog_id: int) -> list[dict]:
    return await _all("SELECT pid, nick FROM d_participants WHERE dialog_id=?", (dialog_id,))


async def nick_taken(dialog_id: int, nick: str) -> bool:
    return bool(await _one("SELECT 1 FROM d_participants WHERE dialog_id=? AND nick=?", (dialog_id, nick)))


# --- разговор с фасилитатором ---------------------------------------------------

async def add_turn(dialog_id: int, pid: str, rnd: int, role: str, text: str, key: str = "") -> int:
    return await _run("INSERT INTO d_turns (dialog_id, pid, round, role, text, created_at, key) VALUES (?,?,?,?,?,?,?)",
                      (dialog_id, pid, rnd, role, text, _now(), key))


async def turns(dialog_id: int, pid: str, rnd: int) -> list[dict]:
    return await _all("SELECT id, role, text, key FROM d_turns WHERE dialog_id=? AND pid=? AND round=? ORDER BY id",
                      (dialog_id, pid, rnd))


async def count_user_turns(dialog_id: int, pid: str, rnd: int) -> int:
    r = await _one("SELECT COUNT(*) AS n FROM d_turns WHERE dialog_id=? AND pid=? AND round=? AND role='user'",
                   (dialog_id, pid, rnd))
    return r["n"]


# --- позиции --------------------------------------------------------------------

async def save_draft(dialog_id: int, pid: str, rnd: int, theses: list[str]) -> int:
    await _run("DELETE FROM d_statements WHERE dialog_id=? AND pid=? AND round=? AND status='draft'",
               (dialog_id, pid, rnd))
    return await _run("INSERT INTO d_statements (dialog_id, pid, round, theses, created_at) VALUES (?,?,?,?,?)",
                      (dialog_id, pid, rnd, json.dumps(theses, ensure_ascii=False), _now()))


async def draft(dialog_id: int, pid: str, rnd: int) -> dict | None:
    return _st(await _one("SELECT * FROM d_statements WHERE dialog_id=? AND pid=? AND round=? AND status='draft' "
                          "ORDER BY id DESC LIMIT 1", (dialog_id, pid, rnd)))


async def confirm(statement_id: int, dialog_id: int, pid: str):
    """Подтверждённая позиция заменяет прежнюю: у человека одна текущая позиция.
    Прежняя уходит из карточек, новая встанет на карту при закрытии раунда."""
    c = _c()
    old = await _all("SELECT id FROM d_statements WHERE dialog_id=? AND pid=? AND status='confirmed'",
                     (dialog_id, pid))
    for o in old:
        await c.execute("UPDATE d_statements SET status='replaced' WHERE id=?", (o["id"],))
        await c.execute("DELETE FROM d_links WHERE statement_id=?", (o["id"],))
    await c.execute("UPDATE d_statements SET status='confirmed' WHERE id=? AND pid=?", (statement_id, pid))
    await c.commit()


async def current_statement(dialog_id: int, pid: str) -> dict | None:
    return _st(await _one("SELECT * FROM d_statements WHERE dialog_id=? AND pid=? AND status='confirmed' "
                          "ORDER BY id DESC LIMIT 1", (dialog_id, pid)))


async def confirmed_statements(dialog_id: int) -> list[dict]:
    return [_st(r) for r in await _all("SELECT * FROM d_statements WHERE dialog_id=? AND status='confirmed' ORDER BY id",
                                       (dialog_id,))]


def _st(r):
    if r:
        r["theses"] = json.loads(r["theses"])
    return r


# --- карточки -----------------------------------------------------------------

async def add_card(dialog_id: int, title: str, theses: list[str], rnd: int) -> int:
    return await _run("INSERT INTO d_cards (dialog_id, title, theses, round) VALUES (?,?,?,?)",
                      (dialog_id, title, json.dumps(theses, ensure_ascii=False), rnd))


async def update_card(card_id: int, **fields):
    sets, args = [], []
    for k in ("title", "active"):
        if k in fields:
            sets.append(k + "=?")
            args.append(fields[k])
    for k in ("theses", "replies"):
        if k in fields:
            sets.append(k + "=?")
            args.append(json.dumps(fields[k], ensure_ascii=False))
    if sets:
        await _run(f"UPDATE d_cards SET {', '.join(sets)} WHERE id=?", (*args, card_id))


async def cards(dialog_id: int, active_only: bool = True) -> list[dict]:
    rows = await _all("SELECT * FROM d_cards WHERE dialog_id=?" + (" AND active=1" if active_only else "") +
                      " ORDER BY id", (dialog_id,))
    for r in rows:
        r["theses"] = json.loads(r["theses"])
        r["replies"] = json.loads(r["replies"])
    return rows


async def get_card(card_id: int) -> dict | None:
    r = await _one("SELECT * FROM d_cards WHERE id=?", (card_id,))
    if r:
        r["theses"] = json.loads(r["theses"])
        r["replies"] = json.loads(r["replies"])
    return r


async def set_link(statement_id: int, card_id: int, status: str):
    await _run("INSERT INTO d_links (statement_id, card_id, status) VALUES (?,?,?) "
               "ON CONFLICT(statement_id, card_id) DO UPDATE SET status=excluded.status",
               (statement_id, card_id, status))


async def links_of(statement_id: int) -> list[dict]:
    return await _all("SELECT * FROM d_links WHERE statement_id=?", (statement_id,))


async def all_links(dialog_id: int) -> list[dict]:
    return await _all("SELECT l.statement_id, l.card_id, l.status, s.pid FROM d_links l "
                      "JOIN d_statements s ON s.id=l.statement_id "
                      "WHERE s.dialog_id=? AND s.status='confirmed'", (dialog_id,))


# --- ответы на чужие карточки ---------------------------------------------------

async def response(dialog_id: int, pid: str, rnd: int, card_id: int) -> dict | None:
    return await _one("SELECT * FROM d_responses WHERE dialog_id=? AND pid=? AND round=? AND card_id=?",
                      (dialog_id, pid, rnd, card_id))


async def save_paraphrase(dialog_id: int, pid: str, rnd: int, card_id: int, text: str, ok: bool | None, note: str):
    await _run("INSERT INTO d_responses (dialog_id, pid, round, card_id, paraphrase, para_ok, para_note, created_at) "
               "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(dialog_id, pid, round, card_id) DO UPDATE SET "
               "paraphrase=excluded.paraphrase, para_ok=excluded.para_ok, para_note=excluded.para_note",
               (dialog_id, pid, rnd, card_id, text, None if ok is None else int(ok), note, _now()))


async def save_reply(dialog_id: int, pid: str, rnd: int, card_id: int, stance: str, reply: str) -> bool:
    cur = await _c().execute("UPDATE d_responses SET stance=?, reply=? WHERE dialog_id=? AND pid=? AND round=? "
                             "AND card_id=?", (stance, reply, dialog_id, pid, rnd, card_id))
    await _c().commit()
    return cur.rowcount == 1


async def my_responses(dialog_id: int, pid: str, rnd: int) -> list[dict]:
    return await _all("SELECT card_id, para_ok, stance FROM d_responses WHERE dialog_id=? AND pid=? AND round=?",
                      (dialog_id, pid, rnd))


async def round_responses(dialog_id: int, rnd: int) -> list[dict]:
    return await _all("SELECT id, pid, card_id, stance, reply FROM d_responses WHERE dialog_id=? AND round=? "
                      "AND reply IS NOT NULL", (dialog_id, rnd))


# --- снимки ---------------------------------------------------------------------

async def save_snapshot(dialog_id: int, rnd: int, data: str, h: str):
    await _run("INSERT OR REPLACE INTO d_snapshots (dialog_id, round, data, hash) VALUES (?,?,?,?)",
               (dialog_id, rnd, data, h))


async def snapshots(dialog_id: int) -> list[dict]:
    return await _all("SELECT round, data, hash FROM d_snapshots WHERE dialog_id=? ORDER BY round", (dialog_id,))


# --- выгрузка для организаторов на время теста ---------------------------------

async def export(dialog_id: int) -> dict:
    return {
        "participants": await _all("SELECT pid, nick, first_day FROM d_participants WHERE dialog_id=?", (dialog_id,)),
        "turns": await _all("SELECT pid, round, role, text FROM d_turns WHERE dialog_id=? ORDER BY id", (dialog_id,)),
        "statements": [_st(r) for r in await _all(
            "SELECT id, pid, round, theses, status FROM d_statements WHERE dialog_id=? ORDER BY id", (dialog_id,))],
        "cards": await cards(dialog_id, active_only=False),
        "links": await _all("SELECT l.* FROM d_links l JOIN d_statements s ON s.id=l.statement_id "
                            "WHERE s.dialog_id=?", (dialog_id,)),
        "responses": await _all("SELECT pid, round, card_id, paraphrase, para_ok, para_note, stance, reply "
                                "FROM d_responses WHERE dialog_id=? ORDER BY id", (dialog_id,)),
    }
