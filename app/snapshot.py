"""Снимок обсуждения одним файлом: те же экраны, что в Телеграме, но без сервера и только для чтения.

Нужен для прогонов: временная база стирается, а карту хочется посмотреть глазами. Файл открывается в браузере
сам по себе: внутри страница, стили, скрипты и данные, запросы наружу не уходят.
"""

import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
# страница берёт номер обсуждения и пропуск у Телеграма; в файле их нет
PATCH = [("S.id = dialogId();", "S.id = 1;"), ("S.passKey = await findPassKey();", 'S.passKey = "";'), ("S.pass = store.get(S.passKey);", 'S.pass = "снимок";')]

SERVER = """
"use strict";
(() => {
  const D = JSON.parse(document.getElementById("snapshot").textContent), PAGE = 80;
  const cut = (xs, older) => ({ msgs: xs, older, states: Object.fromEntries(xs.map(m => [m.id, D.states[m.id]])) });
  const answer = path => {
    const [p, q] = path.split("?"), a = new URLSearchParams(q || "");
    if (p === "/info") return D.info;
    if (p === "/me") return D.me;
    if (p === "/chat/mine") return D.mine;
    if (p === "/chat/more") return { more: [] };
    if (p === "/chat" && a.get("ids")) { const w = new Set(a.get("ids").split(",").map(Number)); return { msgs: D.msgs.filter(m => w.has(m.id)) }; }
    if (p === "/chat" && a.get("before")) { const xs = D.msgs.filter(m => m.id < +a.get("before")); return cut(xs.slice(-PAGE), xs.length > PAGE); }
    if (p === "/chat" && a.get("v")) return new Promise(() => {});       // нового не будет
    if (p === "/chat") return Object.assign({}, D.chat, cut(D.msgs.slice(-PAGE), D.msgs.length > PAGE));
    return null;
  };
  window.fetch = async (url, o) => {
    const path = String(url).replace(/^\\/api\\/d\\/1/, ""), r = (!o || !o.method || o.method === "GET") ? await answer(path) : null;
    return new Response(JSON.stringify(r || { detail: "Это снимок, здесь можно только смотреть." }), { status: r || path === "/log" ? 200 : 403, headers: { "Content-Type": "application/json" } });
  };
})();
"""


def _inline(s: str) -> str:
    return s.replace("</script", "<\\/script")


async def build(did: int, pid: str, note: str = "") -> str:
    """Обсуждение глазами одного участника. note — что сказать о снимке внизу чата."""
    from . import chat, dialog, dialog_db as ddb, feed, mine
    d = await ddb.get_dialog(did)
    s = await feed.get(did)
    p = await ddb._one("SELECT nick FROM d_participants WHERE dialog_id=? AND pid=?", (did, pid))
    states = s.states_for(pid, [r["id"] for r in s.rows])
    data = {
        "info": dict(await dialog.info(did), status="closed", voice=False, ai=False),
        "me": {"nick": p["nick"], "rules": True, "round": d["round"], "status": "closed", "closing": False, "statement": None, "draft": None, "turns": [], "proposals": [], "my_cards": [], "queue": [], "published": []},
        "msgs": [{k: v for k, v in chat._msg(r, pid).items() if k != "key"} for r in s.rows], "states": states,
        "chat": {"v": 1, "map": s.map_for(pid), "full": s.open_moves(pid), "cards": [], "stuck": False, "nick": p["nick"], "closed": True},
        "mine": await mine.build(did, pid),
    }
    html = (STATIC / "dialog.html").read_text(encoding="utf-8")
    html = html.replace("Обсуждение завершено. Чат и карта открыты для чтения.", " ".join(["Это снимок, только для просмотра.", note]).strip())
    html = re.sub(r'<script src="https://telegram[^>]*></script>\n?', "", html)
    html = re.sub(r'<link rel="stylesheet"[^>]*>', lambda m: "<style>" + (STATIC / re.search(r"/static/([\w.]+)", m[0])[1]).read_text(encoding="utf-8") + "</style>", html)

    def script(m):
        js = (STATIC / m[1]).read_text(encoding="utf-8")
        if m[1] == "dialog.js":
            for a, b in PATCH:
                if js.count(a) != 1:
                    raise RuntimeError(f"страница изменилась, снимок не собрать: {a}")
                js = js.replace(a, b)
        if m[1] == "chat.js":
            js = js.replace('LIVE = "/static/emoji/"', 'LIVE = ""')
        return "<script>" + _inline(js) + "</script>"
    html = re.sub(r'<script src="/static/([\w.]+)\?v=\d+"></script>', script, html)
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return html.replace("<script>", f'<script type="application/json" id="snapshot">{blob}</script>\n<script>{SERVER}</script>\n<script>', 1)
