(function () {
  "use strict";
  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    tg.ready(); tg.expand();
    try { tg.disableVerticalSwipes(); } catch (e) { /* старые клиенты */ }
  }
  const qs = new URLSearchParams(location.search);
  const init = (tg && tg.initData) || "";
  const dev = qs.get("dev_chat");
  const authQ = init ? "init=" + encodeURIComponent(init) : (dev ? "dev_chat=" + encodeURIComponent(dev) : "");

  const REL = { support: "за", refute: "против", qualify: "уточнение", answer: "ответ", question: "вопрос" };
  const KIND = { argument: "довод", question: "вопрос", info: "справка", noise: "реплика" };

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  let chat = null;
  const topics = new Map();   // id -> topic
  const msgs = new Map();     // id -> node
  let sel = "all";
  let highlight = null;       // Set of message ids
  const fresh = new Set();

  // ---------- данные ----------
  function children() {
    const c = new Map();
    for (const m of msgs.values()) if (m.parent != null && msgs.has(m.parent)) {
      if (!c.has(m.parent)) c.set(m.parent, []);
      c.get(m.parent).push(m);
    }
    return c;
  }
  function isOpenQuestion(m, ch) {
    if (m.kind !== "question") return false;
    return !(ch.get(m.id) || []).some((x) => x.kind !== "noise");
  }
  function openCount(tid, ch) {
    let n = 0;
    for (const m of msgs.values()) if (m.topic === tid && isOpenQuestion(m, ch)) n++;
    return n;
  }
  function color(m) {
    if (m.relation && REL[m.relation]) return "var(--c-" + m.relation + ")";
    if (m.kind === "question") return "var(--c-question)";
    return "var(--c-none)";
  }
  function ago(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "только что";
    if (s < 3600) return Math.floor(s / 60) + " мин назад";
    if (s < 86400) return Math.floor(s / 3600) + " ч назад";
    return new Date(ts * 1000).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
  }
  function short(t, n) { t = (t || "").replace(/\s+/g, " ").trim(); return t.length > n ? t.slice(0, n - 1) + "…" : t; }

  // ---------- граф ----------
  const svg = d3.select("#svg");
  const root = svg.append("g");
  const gLinks = root.append("g");
  const gNodes = root.append("g");
  const zoom = d3.zoom().scaleExtent([0.25, 4]).on("zoom", (e) => root.attr("transform", e.transform));
  svg.call(zoom).on("dblclick.zoom", null);
  const simNodes = new Map();  // key -> sim object (сохраняет координаты между перерисовками)
  const sim = d3.forceSimulation()
    .force("link", d3.forceLink().id((d) => d.key).distance((l) => l.source.topicNode ? 70 : 34).strength(0.7))
    .force("charge", d3.forceManyBody().strength((d) => d.topicNode ? -420 : -70))
    .force("collide", d3.forceCollide().radius((d) => d.r + 3))
    .force("x", d3.forceX(0).strength(0.04))
    .force("y", d3.forceY(0).strength(0.06))
    .on("tick", tick);
  let linkSel = gLinks.selectAll("line"), nodeSel = gNodes.selectAll("g.node");
  let fitted = false;

  function size() { const r = $("graph").getBoundingClientRect(); return [r.width, r.height]; }

  function build() {
    const ch = children();
    const showTopic = (tid) => sel === "all" || sel === tid;
    const nodes = [], links = [];
    for (const t of topics.values()) {
      if (!showTopic(t.id)) continue;
      const has = [...msgs.values()].some((m) => m.topic === t.id);
      if (!has && sel === "all") continue;
      const key = "t" + t.id;
      const o = simNodes.get(key) || { key, x: (Math.random() - 0.5) * 200, y: (Math.random() - 0.5) * 200 };
      Object.assign(o, { topicNode: true, tid: t.id, title: t.title, r: 15 });
      simNodes.set(key, o); nodes.push(o);
    }
    for (const m of msgs.values()) {
      if (!showTopic(m.topic)) continue;
      const key = "m" + m.id;
      const p = m.parent != null && msgs.has(m.parent) ? simNodes.get("m" + m.parent) : simNodes.get("t" + m.topic);
      const o = simNodes.get(key) || { key, x: (p ? p.x : 0) + (Math.random() - 0.5) * 30, y: (p ? p.y : 0) + (Math.random() - 0.5) * 30 };
      const kids = (ch.get(m.id) || []).length;
      Object.assign(o, { topicNode: false, m, r: m.kind === "noise" ? 3.5 : 5.5 + Math.min(7, kids * 1.4), open: isOpenQuestion(m, ch) });
      simNodes.set(key, o); nodes.push(o);
      const src = m.parent != null && msgs.has(m.parent) ? "m" + m.parent : "t" + m.topic;
      if (simNodes.has(src)) links.push({ source: src, target: key, rel: m.relation });
    }
    const keep = new Set(nodes.map((n) => n.key));
    linkSel = gLinks.selectAll("line").data(links, (d) => d.source + ">" + d.target)
      .join("line").attr("class", (d) => "link " + (d.rel === "refute" ? "refute" : ""));
    nodeSel = gNodes.selectAll("g.node").data(nodes, (d) => d.key).join((enter) => {
      const g = enter.append("g").attr("class", "node").on("click", (e, d) => onNode(d));
      g.append("circle").attr("class", "ring");
      g.append("circle").attr("class", "body");
      g.append("text").attr("text-anchor", "middle");
      g.call(d3.drag()
        .on("start", (e, d) => { if (!e.active) sim.alphaTarget(0.2).restart(); d.fx = d.x; d.fy = d.y; })
        .on("drag", (e, d) => { d.fx = e.x; d.fy = e.y; })
        .on("end", (e, d) => { if (!e.active) sim.alphaTarget(0); d.fx = null; d.fy = null; }));
      return g;
    });
    nodeSel
      .attr("class", (d) => "node" + (d.topicNode ? " topic" : "") + (d.open ? " open" : "") +
        (!d.topicNode && d.m.kind === "noise" ? " noise" : "") + (!d.topicNode && fresh.has(d.m.id) ? " fresh" : "") +
        (highlight && !d.topicNode && !highlight.has(d.m.id) ? " dim" : ""))
      .attr("tabindex", 0)
      .attr("aria-label", (d) => d.topicNode ? "Тема " + d.title : (d.m.author + ": " + short(d.m.text, 80)));
    nodeSel.select("circle.body").attr("r", (d) => d.r).style("fill", (d) => d.topicNode ? null : color(d.m));
    nodeSel.select("circle.ring").attr("r", (d) => d.r + 4).attr("display", (d) => d.open ? null : "none");
    nodeSel.select("text").text((d) => d.topicNode ? short(d.title, 28) : "").attr("dy", (d) => d.r + 15);
    for (const k of [...simNodes.keys()]) if (!keep.has(k) && !msgs.has(+k.slice(1)) && !topics.has(+k.slice(1))) simNodes.delete(k);
    sim.nodes(nodes);
    sim.force("link").links(links);
    sim.alpha(fitted ? 0.35 : 1).restart();
    $("empty").hidden = msgs.size > 0;
  }

  function tick() {
    linkSel.attr("x1", (d) => d.source.x).attr("y1", (d) => d.source.y)
      .attr("x2", (d) => d.target.x).attr("y2", (d) => d.target.y);
    nodeSel.attr("transform", (d) => "translate(" + d.x + "," + d.y + ")");
    if (!fitted && sim.alpha() < 0.12) { fit(); fitted = true; }
  }

  function fit(animate) {
    const ns = sim.nodes(); if (!ns.length) return;
    const [w, h] = size();
    const xs = ns.map((n) => n.x), ys = ns.map((n) => n.y);
    const x0 = Math.min(...xs) - 30, x1 = Math.max(...xs) + 30, y0 = Math.min(...ys) - 30, y1 = Math.max(...ys) + 40;
    const k = Math.min(2, 0.92 * Math.min(w / (x1 - x0), h / (y1 - y0)));
    const t = d3.zoomIdentity.translate(w / 2, h / 2).scale(k).translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
    (animate ? svg.transition().duration(400) : svg).call(zoom.transform, t);
  }

  function onNode(d) {
    if (d.topicNode) { select(d.tid); return; }
    openSheet(d.m);
  }

  // ---------- темы и панель ----------
  function renderChips() {
    const ch = children();
    const nav = $("chips"); nav.textContent = "";
    const all = el("button", "chip"); all.type = "button";
    all.append(el("span", null, "Все темы"), el("small", null, String(msgs.size)));
    all.setAttribute("aria-pressed", sel === "all"); all.onclick = () => select("all");
    nav.append(all);
    for (const t of topics.values()) {
      const n = [...msgs.values()].filter((m) => m.topic === t.id).length;
      if (!n && t.id === 0) continue;
      const b = el("button", "chip"); b.type = "button";
      b.append(el("span", null, t.title), el("small", null, String(n)));
      const q = openCount(t.id, ch);
      if (q) b.append(el("b", "q", String(q)));
      b.setAttribute("aria-pressed", sel === t.id); b.onclick = () => select(t.id);
      nav.append(b);
    }
  }

  function section(title) { const s = el("div", "sec"); s.append(el("h3", null, title)); return s; }

  function renderPanel() {
    const p = $("panel"); p.textContent = "";
    const ch = children();
    if (sel === "all") {
      const s = section("Темы"); const list = el("div", "list");
      const ts = [...topics.values()].filter((t) => t.id !== 0 || [...msgs.values()].some((m) => m.topic === 0));
      if (!ts.length) s.append(el("p", "muted", "Тем пока нет. Откройте первую командой /topic Название в чате."));
      for (const t of ts) {
        const n = [...msgs.values()].filter((m) => m.topic === t.id).length;
        const q = openCount(t.id, ch);
        const row = el("button", "row"); row.type = "button";
        const g = el("span", "grow"); g.append(el("span", null, t.title));
        const sub = t.synth && t.synth.summary ? short(t.synth.summary, 120) : (q ? "Открытых вопросов: " + q : "");
        if (sub) g.append(el("span", "sub", sub));
        row.append(el("span", "bar" + (q ? " q" : "")), g, el("span", "num", n + " сообщ."));
        row.onclick = () => select(t.id);
        list.append(row);
      }
      s.append(list); p.append(s);
      return;
    }
    const t = topics.get(sel); if (!t) return;
    const head = el("div", "sec");
    head.append(el("h2", "topic", t.title));
    if (t.link) { const a = el("button", "topiclink", "Открыть тему в чате"); a.type = "button"; a.onclick = () => openLink(t.link); head.append(a); }
    p.append(head);
    const s = t.synth;
    if (s && s.summary) { const sec = section("Где сейчас спор"); sec.append(el("p", "summary", s.summary)); p.append(sec); }
    if (s && s.positions && s.positions.length) {
      const sec = section("Позиции"); const list = el("div", "list");
      for (const pos of s.positions) {
        const row = el("button", "row"); row.type = "button";
        const on = highlight && pos.message_ids.every((i) => highlight.has(i)) && highlight.size === pos.message_ids.length;
        row.setAttribute("aria-pressed", !!on);
        const g = el("span", "grow"); g.append(el("span", null, pos.title));
        row.append(el("span", "bar"), g, el("span", "num", pos.people + " чел."));
        row.onclick = () => { highlight = on ? null : new Set(pos.message_ids); build(); renderPanel(); };
        list.append(row);
      }
      sec.append(list); p.append(sec);
    }
    const open = (s && s.source === "ai" && s.open_questions) ? s.open_questions.filter((q) => msgs.has(q.message_id))
      : [...msgs.values()].filter((m) => m.topic === sel && isOpenQuestion(m, ch)).map((m) => ({ text: m.text, message_id: m.id }));
    const qs2 = section("Без ответа"); const ql = el("div", "list");
    if (!open.length) qs2.append(el("p", "muted", "Открытых вопросов нет."));
    for (const q of open) {
      const m = msgs.get(q.message_id);
      const row = el("button", "row"); row.type = "button";
      const g = el("span", "grow"); g.append(el("span", null, short(q.text, 160)));
      if (m) g.append(el("span", "sub", m.author + " · " + ago(m.date)));
      row.append(el("span", "bar q"), g);
      row.onclick = () => m && openSheet(m);
      ql.append(row);
    }
    qs2.append(ql); p.append(qs2);
    if (s && s.conclusions && s.conclusions.length) {
      const sec = section("Согласились"); const list = el("div", "list");
      for (const c of s.conclusions) {
        const row = el("button", "row"); row.type = "button";
        const g = el("span", "grow"); g.append(el("span", null, c.text));
        row.append(el("span", "bar c"), g);
        row.onclick = () => { highlight = new Set(c.message_ids); build(); };
        list.append(row);
      }
      sec.append(list); p.append(sec);
    }
    if (!s || (s.source !== "ai" && !open.length)) {
      p.append(el("p", "muted", "Позиции и выводы появятся, когда в теме наберётся несколько сообщений."));
    }
  }

  function select(id) {
    sel = id; highlight = null; fitted = false;
    renderChips(); renderPanel(); build();
  }

  // ---------- карточка сообщения ----------
  let sheetMsg = null;
  function openSheet(m) {
    sheetMsg = m;
    $("sheetAuthor").textContent = m.author;
    $("sheetTime").textContent = ago(m.date) + (m.edited ? " · изменено" : "");
    const tags = $("sheetTags"); tags.textContent = "";
    if (REL[m.relation]) tags.append(el("span", "tag " + m.relation, REL[m.relation]));
    if (KIND[m.kind] && m.kind !== "argument") tags.append(el("span", "tag", KIND[m.kind]));
    if (isOpenQuestion(m, children())) tags.append(el("span", "tag question", "ждёт ответа"));
    const par = m.parent != null ? msgs.get(m.parent) : null;
    $("sheetParent").hidden = !par;
    if (par) { $("sheetParent").textContent = "в ответ " + par.author + ": " + short(par.text, 140); $("sheetParent").onclick = () => openSheet(par); }
    $("sheetText").textContent = m.text;
    $("sheetOpen").hidden = !m.link; $("sheetNoLink").hidden = !!m.link;
    $("sheet").hidden = false;
    if (tg && tg.HapticFeedback) try { tg.HapticFeedback.selectionChanged(); } catch (e) {}
  }
  function closeSheet() { $("sheet").hidden = true; sheetMsg = null; }
  document.querySelectorAll("[data-close]").forEach((x) => x.addEventListener("click", closeSheet));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
  $("sheetOpen").onclick = () => sheetMsg && sheetMsg.link && openLink(sheetMsg.link);
  if (tg && tg.BackButton) tg.onEvent("backButtonClicked", closeSheet);

  function openLink(url) {
    if (tg && tg.openTelegramLink && url.startsWith("https://t.me/")) tg.openTelegramLink(url);
    else window.open(url, "_blank", "noopener");
  }

  // ---------- загрузка и онлайн ----------
  function showError(text) { const e = $("error"); e.textContent = text; e.hidden = false; }

  function applyNode(n, isNew) {
    msgs.set(n.id, n);
    if (isNew) { fresh.add(n.id); setTimeout(() => { fresh.delete(n.id); }, 1500); }
  }

  let redraw = null;
  function scheduleRedraw() {
    if (redraw) return;
    redraw = setTimeout(() => { redraw = null; renderChips(); renderPanel(); build(); }, 120);
  }

  async function load() {
    if (!authQ) { showError("Откройте карту кнопкой «Открыть карту» в чате Telegram."); return; }
    let r;
    try { r = await fetch("/api/map?" + (dev ? authQ : ""), { headers: init ? { "X-Init-Data": init } : {} }); }
    catch (e) { showError("Нет связи с сервером."); return; }
    if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) {} showError(d.detail || "Карта не открылась."); return; }
    const data = await r.json();
    chat = data.chat;
    $("title").textContent = chat.title || "Карта обсуждения";
    for (const t of data.topics) topics.set(t.id, t);
    for (const n of data.nodes) applyNode(n, false);
    renderChips(); renderPanel(); build();
    stream();
  }

  function setLive(s, text) { const l = $("live"); l.dataset.state = s; l.querySelector("span").textContent = text; }

  function stream() {
    const es = new EventSource("/api/stream?" + authQ);
    es.onopen = () => setLive("on", "онлайн");
    es.onerror = () => setLive("off", "переподключаюсь");
    es.onmessage = (e) => {
      let ev; try { ev = JSON.parse(e.data); } catch (x) { return; }
      if (ev.type === "node") applyNode(ev.node, !msgs.has(ev.node.id));
      else if (ev.type === "topic") topics.set(ev.topic.id, Object.assign(topics.get(ev.topic.id) || {}, ev.topic));
      else if (ev.type === "synth") { const t = topics.get(ev.topic); if (t) t.synth = ev.synth; }
      scheduleRedraw();
    };
  }

  window.addEventListener("resize", () => fit(true));
  load();
})();
