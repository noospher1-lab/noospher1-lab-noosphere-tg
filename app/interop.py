"""Выгрузка обсуждения в общем формате Metagov (Deliberation Interoperability Project), JSON-LD.

Схема: https://github.com/metagov/ontology, ontology/data/src/lib.rs, состояние на 26.01.2026. Это ещё не
выпущенная версия, поэтому всё, что от неё зависит, собрано здесь, в одном файле.

Наше обсуждение в их словах:
  обсуждение → Project, участник → Person (ник), сообщение → Statement от Participant,
  мысль на карте → Statement от Algorithm: её формулирует ИИ, inResponseTo — к чему она относится.
Чего в их схеме нет, стоит отдельно, под нашим именем noo: вид связи (relation), какие сообщения стоят за мыслью
(expressedBy), сколько людей за ней и сколько перешло. Чужая программа это просто пропустит.

Файл можно отдавать наружу. В нём нет: разговоров с ИИ наедине, скрытых сообщений, снятых мыслей, журнала и денег,
времени сообщений и того, кто именно передумал.
"""

import uuid

from . import chat, config, dialog_db as ddb, react

DELIB, NOO = "http://deliberation.org/ontology#", "https://noosphere.live/ns/deliberation#"
SCHEMA = "metagov/ontology@2026-01-26"
ref = lambda name: {"@id": DELIB + name, "@type": "@id"}
CONTEXT = {
    "schema": "https://schema.org/", "deliberation": DELIB, "noo": NOO,
    "Person": "schema:Person", "Project": "schema:Project", "name": "schema:name", "description": "schema:description",
    "Statement": DELIB + "Statement", "content": DELIB + "content", "role": DELIB + "role", "madeBy": DELIB + "madeBy",
    "inResponseTo": ref("inResponseTo"), "roleClassifiedBy": DELIB + "roleClassifiedBy",
    "Participant": ref("Participant"), "Host": ref("Host"), "Algorithm": ref("Algorithm"),
    "AlgorithmDescriptor": DELIB + "AlgorithmDescriptor", "kind": DELIB + "kind", "model": NOO + "model",
    "project": {"@id": NOO + "project", "@type": "@id"}, "relation": NOO + "relation", "quote": NOO + "quote",
    "expressedBy": {"@id": NOO + "expressedBy", "@type": "@id", "@container": "@set"},
    "supporters": NOO + "supporters", "movedFrom": {"@id": NOO + "movedFrom", "@container": "@set"}, "count": NOO + "count",
    "position": {"@id": NOO + "position", "@type": "@id"}, "undecided": NOO + "undecided", "priorWording": NOO + "priorWording", "firstAnswer": NOO + "firstAnswer",
    "generator": NOO + "generator", "schemaVersion": NOO + "schemaVersion", "tone": NOO + "tone", "reactions": {"@id": NOO + "reactions", "@container": "@index"}, "graph": "@graph",
}
ROLE = {"position": "Belief", "question": "Question", "proposal": "Proposal"}
SIDE = {"for": "Evidence", "example": "Evidence", "problem": "Evidence", "about": "Belief", "if": "Belief",
        "against": "Refutation", "false": "Refutation", "offpoint": "Refutation", "doubt": "Refutation"}
RELATION = {"for": "supports", "against": "opposes", "if": "condition", "example": "example", "problem": "problem", "about": "answers",
            "false": "disputesPremise", "offpoint": "disputesInference", "doubt": "objects"}


async def build(did: int) -> dict:
    d = await ddb.get_dialog(did)
    root = uuid.uuid5(uuid.NAMESPACE_URL, f"{NOO}{d['key_n']}")          # ключ обсуждения уникален: номера разных серверов не столкнутся
    iri = lambda kind, x="": f"urn:uuid:{uuid.uuid5(root, f'{kind}:{x}')}"
    ai = {"Algorithm": iri("algorithm")}
    rows = await ddb._all(chat.SELECT + "AND m.state<>'hidden' ORDER BY m.id", (did,))
    seen = {r["id"] for r in rows}
    m = await chat.build_map(did)
    graph = [{"@id": iri("project"), "@type": "Project", "name": d["question"], **({"description": d["intro"]} if d["intro"] else {})},
             {"@id": iri("algorithm"), "@type": "AlgorithmDescriptor", "kind": "llm-argument-mapping", "model": config.MODEL_CHAT_MAP}]
    people: dict[str, str] = {}
    for r in rows:
        people.setdefault(r["nick"], iri("person", r["pid"]))
    graph += [{"@id": i, "@type": "Person", "name": n} for n, i in sorted(people.items())]

    roles: dict[int, set] = {}
    thoughts = []

    def add(e, role, parent=None, side=None, **more):
        for x in e["msgs"]:
            roles.setdefault(x, set()).add(role)
        thoughts.append({"@id": iri("element", e["id"]), "@type": "Statement", "content": e["text"], "role": role, "madeBy": ai, "roleClassifiedBy": ai,
                         **({"inResponseTo": iri("element", parent), "relation": RELATION[side]} if parent else {}),
                         "project": iri("project"), "expressedBy": [iri("message", x) for x in e["msgs"] if x in seen], "supporters": e["people"], **more})
        for a in e.get("objections", []) + e.get("examples", []):
            add(a, SIDE[a["side"]], e["id"], a["side"])
        for old in e.get("prior", []):          # отвечали на прежние слова автора
            for a in old["objections"]:
                add(a, SIDE[a["side"]], e["id"], a["side"], priorWording=old["text"])

    for p in m["positions"]:
        add(p, "Belief", **({"undecided": True} if p["undecided"] else {}),
            **({"movedFrom": [{"position": iri("element", c["id"]), "count": c["n"]} for c in p["came"]]} if p["came"] else {}))
    for q in m["questions"]:
        add(q, "Question", **({"inResponseTo": iri("element", q["on"]), "relation": "asks"} if q["on"] else {}))
    for x in m["proposals"]:
        add(x, "Proposal")
    for p in m["positions"] + m["proposals"] + m["questions"]:
        for side in ("problem", "for", "against", "if", "about"):
            for a in p.get(side, []):
                add(a, SIDE[side], p["id"], side)

    said, tones = await react.total(did), {r["id"]: r["mood"] for r in await ddb._all("SELECT id, mood FROM d_chat WHERE dialog_id=? AND mood<>''", (did,))}
    for r in rows:
        what = roles.get(r["id"], set())
        graph.append({"@id": iri("message", r["id"]), "@type": "Statement", "content": r["text"], "role": next(iter(what)) if len(what) == 1 else "Belief",
                      "madeBy": {"Participant": people[r["nick"]]}, "roleClassifiedBy": ai, "project": iri("project"),
                      **({"inResponseTo": iri("message", r["rid"])} if r["rid"] in seen else {}),
                      **({"quote": r["quote"]} if r["quote"] and r["rid"] in seen else {}), **({"firstAnswer": True} if r["first"] else {}),
                      **({"tone": react.TONES[tones[r["id"]]]} if tones.get(r["id"]) in react.TONES else {}), **({"reactions": {react.KINDS[k]: n for k, n in said[r["id"]].items() if k in react.KINDS}} if r["id"] in said else {})})
    return {"@context": CONTEXT, "generator": "Noosphere", "schemaVersion": SCHEMA, "@graph": graph + thoughts}
