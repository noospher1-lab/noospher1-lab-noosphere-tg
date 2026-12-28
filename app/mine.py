"""«Моя история»: где человека переубедили, что стало с его доводами, кого убедил он.

Собирается по нику этого обсуждения и отдаётся только ему самому. Кто прав, бот не судит: пишет, возразили ли
на довод и ответил ли человек. Кого убедил он сам — только число.
"""

from . import cards, dialog_db as ddb


async def build(did: int, pid: str) -> dict:
    b = await cards.Board.load(did, pid)
    text = {e["id"]: e["text"] for e in await ddb._all("SELECT id, text FROM d_chat_els WHERE dialog_id=?", (did,))}
    lost = {e["id"] for e in await ddb._all("SELECT id FROM d_chat_els WHERE dialog_id=? AND side='none'", (did,))}
    changes = [{"kind": "chose" if s["from_el"] in lost else "shift", "from": s["from_el"], "to": s["to_el"], "from_text": text.get(s["from_el"], ""),
                "to_text": text.get(s["to_el"], ""), "by": s["convinced"] if s["convinced"] in b.els else None, "by_text": text.get(s["convinced"], ""),
                "reason": s["reason"], "hour": s["hour"], "msg": s["msg_id"]}
               for s in await ddb._all("SELECT * FROM d_chat_shift WHERE dialog_id=? AND pid=? AND status='yes' ORDER BY id DESC", (did, pid))]
    drops = [{"kind": "drop", "el": d["el_id"], "text": text.get(d["el_id"], ""), "by": d["by_el"] if d["by_el"] in b.els else None,
              "by_text": text.get(d["by_el"], ""), "hour": d["hour"]}
             for d in await ddb._all("SELECT * FROM d_chat_drop WHERE dialog_id=? AND pid=? ORDER BY hour DESC, rowid DESC", (did, pid))]
    kids: dict[int, list[int]] = {}
    for i, e in b.els.items():
        kids.setdefault(e["parent_id"], []).append(i)
    args = []
    for i, e in b.els.items():
        if e["type"] not in ("argument", "proposal") or e["side"] in ("example", "about", "problem") or pid not in b.holds(i):
            continue
        sides = cards.OBJECTIONS if e["type"] == "argument" else ("against",)
        hits = [k for k in kids.get(i, ()) if b.els[k]["side"] in sides and b.holds(k) - {pid}]
        done = [k for k in hits if pid in b.people(k) or any(pid in b.people(x) for x in kids.get(k, ()))]
        args.append({"el": i, "text": e["text"], "kind": e["type"], "hits": len(hits), "answered": len(done)})
    args.sort(key=lambda a: (a["answered"] - a["hits"], -a["hits"], -a["el"]))       # сначала то, что ждёт ответа
    own = {i for i, ls in b.links.items() if any(l["pid"] == pid for l in ls)}
    won = {s["pid"] for s in await ddb._all("SELECT pid, convinced FROM d_chat_shift WHERE dialog_id=? AND status='yes'", (did,)) if s["convinced"] in own}
    won |= {d["pid"] for d in await ddb._all("SELECT pid, by_el FROM d_chat_drop WHERE dialog_id=?", (did,)) if d["by_el"] in own}
    return {"changes": changes + drops, "args": args, "won": len(won - {pid})}
