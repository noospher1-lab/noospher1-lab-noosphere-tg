"""База теста. Ответы хранятся по случайному id участника. Аккаунт Telegram лежит
отдельно, в delivery, и нужен только чтобы присылать вопросы: /forget и
/purge_links стирают эту связь."""

import json
import os
import secrets
import sqlite3
import time

from . import config

SCHEMA = """
create table if not exists participants(
  pid text primary key, nick text unique, agreed int default 0, joined_at real,
  round int default 0, step text default 'rules', scratch text default '{}',
  strikes int default 0, kicked int default 0);
create table if not exists delivery(pid text primary key, chat_id int unique);
create table if not exists invites(code text primary key, used int default 0);
create table if not exists rounds(n int primary key, status text, opened_at real, closed_at real);
create table if not exists turns(id integer primary key, pid text, round int, q int, role text, text text, at real);
create table if not exists cards(id integer primary key, pid text, round int, q int, text text,
  public int default 0, at real);
create table if not exists positions(id integer primary key, title text, summary text, opposite int,
  card_ids text default '[]', added_by text, at real);
create table if not exists stances(pid text primary key, position_id int, mode text, note text, at real);
create table if not exists changes(id integer primary key, pid text, from_pos int, to_pos int, reason text, at real);
create table if not exists options(id integer primary key, text text, by_ai int default 0);
create table if not exists ratings(pid text, option_id int, value text, note text, at real,
  primary key(pid, option_id));
create table if not exists progress(pid text, round int, done int default 0, primary key(pid, round));
create table if not exists kv(k text primary key, v text);
"""

_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        d = os.path.dirname(config.DB_PATH)
        if d:
            os.makedirs(d, exist_ok=True)
        _conn = sqlite3.connect(config.DB_PATH, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(SCHEMA)
    return _conn


def reset():
    global _conn
    if _conn is not None:
        _conn.close()
    _conn = None


def q(sql, *a):
    return [dict(r) for r in conn().execute(sql, a).fetchall()]


def one(sql, *a):
    r = conn().execute(sql, a).fetchone()
    return dict(r) if r else None


def ex(sql, *a):
    return conn().execute(sql, a)


# --- участники ---

ALPHA = "АБВГДЕЖЗИКЛМНПРСТУФХ"


def new_participant(chat_id: int) -> dict:
    pid = secrets.token_hex(8)
    while True:
        nick = "Участник " + "".join(secrets.choice(ALPHA) for _ in range(2)) + str(secrets.randbelow(90) + 10)
        if not one("select 1 from participants where nick=?", nick):
            break
    ex("insert into participants(pid,nick,joined_at) values(?,?,?)", pid, nick, time.time())
    ex("insert into delivery(pid,chat_id) values(?,?)", pid, chat_id)
    return by_pid(pid)


def by_chat(chat_id: int) -> dict | None:
    r = one("select p.* from participants p join delivery d on d.pid=p.pid where d.chat_id=?", chat_id)
    return _load(r)


def by_pid(pid: str) -> dict | None:
    return _load(one("select * from participants where pid=?", pid))


def chat_of(pid: str) -> int | None:
    r = one("select chat_id from delivery where pid=?", pid)
    return r["chat_id"] if r else None


def _load(r):
    if r:
        r["scratch"] = json.loads(r.get("scratch") or "{}")
    return r


def set_state(pid: str, round_: int | None = None, step: str | None = None, scratch: dict | None = None):
    p = by_pid(pid)
    ex("update participants set round=?, step=?, scratch=? where pid=?",
       p["round"] if round_ is None else round_, p["step"] if step is None else step,
       json.dumps(p["scratch"] if scratch is None else scratch, ensure_ascii=False), pid)


def forget(pid: str):
    for t in ("turns", "cards", "stances", "changes", "ratings", "progress", "delivery"):
        ex(f"delete from {t} where pid=?", pid)
    ex("delete from participants where pid=?", pid)


def active_pids() -> list[str]:
    return [r["pid"] for r in q("select p.pid from participants p join delivery d on d.pid=p.pid "
                               "where p.agreed=1 and p.kicked=0")]


def by_nick(nick: str) -> dict | None:
    return _load(one("select * from participants where lower(nick)=lower(?)", nick.strip()))


# --- приглашения ---

def make_invites(n: int) -> list[str]:
    out = []
    for _ in range(n):
        c = secrets.token_urlsafe(6)
        ex("insert into invites(code) values(?)", c)
        out.append(c)
    return out


def use_invite(code: str) -> bool:
    cur = ex("update invites set used=1 where code=? and used=0", code)
    return cur.rowcount == 1


# --- раунды ---

def round_status(n: int) -> str:
    r = one("select status from rounds where n=?", n)
    return r["status"] if r else "closed"


def open_round(n: int):
    ex("insert into rounds(n,status,opened_at) values(?,?,?) on conflict(n) do update set status='open', opened_at=excluded.opened_at",
       n, "open", time.time())


def close_round(n: int):
    ex("update rounds set status='closed', closed_at=? where n=?", time.time(), n)


def current_round() -> int | None:
    r = one("select n from rounds where status='open' order by n desc limit 1")
    return r["n"] if r else None


def mark_done(pid: str, n: int):
    ex("insert into progress(pid,round,done) values(?,?,1) on conflict(pid,round) do update set done=1", pid, n)


def is_done(pid: str, n: int) -> bool:
    return bool(one("select 1 from progress where pid=? and round=? and done=1", pid, n))


# --- тексты ---

def add_turn(pid, round_, qn, role, text):
    ex("insert into turns(pid,round,q,role,text,at) values(?,?,?,?,?,?)", pid, round_, qn, role, text, time.time())


def turns(pid, round_, qn):
    return q("select role,text from turns where pid=? and round=? and q=? order by id", pid, round_, qn)


def add_card(pid, round_, qn, text, public) -> int:
    return ex("insert into cards(pid,round,q,text,public,at) values(?,?,?,?,?,?)",
              pid, round_, qn, text, int(public), time.time()).lastrowid


def kv_get(k, default=None):
    r = one("select v from kv where k=?", k)
    return json.loads(r["v"]) if r else default


def kv_set(k, v):
    ex("insert into kv(k,v) values(?,?) on conflict(k) do update set v=excluded.v", k, json.dumps(v, ensure_ascii=False))
