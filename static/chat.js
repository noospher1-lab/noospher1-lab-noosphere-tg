/* Общий чат: все пишут под никами и видят друг друга, над чатом живая карта.
 * Мысль, которая встала на карту, на глазах вылетает из сообщения к своему ответу.
 * Чужой текст выводится только через textContent. */
"use strict";

const Talk = (() => {
  const T = { v: 0, msgs: new Map(), states: {}, map: null, els: new Map(), older: false, reply: null, closed: false, panels: new Map(), cards: [], card: null, agreeing: null, loop: 0, sending: false, out: [], stuck: false };
  const list = () => $("talkMsgs"), pane = () => $("talkScroll");
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const people = n => `${n} ${plural(n, "человек", "человека", "человек")}`;
  const ids = () => [...T.msgs.keys()];
  const hue = s => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

  // --- вход и обновления ----------------------------------------------------------

  async function open() {
    const my = ++T.loop;
    if (!T.map) busy("Открываю чат…");
    let r;
    try { r = await api("/chat"); }
    catch (e) {
      if (S.screen === "talk") toast(e.message, 5000); else { $("offlineWhy").textContent = e.message; show("offline"); }
      return;
    }
    finally { busy(""); }
    if (my !== T.loop) return;
    S.gate = !!r.gate;
    if (r.gate) { gate(r.answered); return; }
    show("talk"); track("chat");
    if (!T.sending) T.out = Out.load("chat").map(o => Object.assign(o, { st: "failed" }));
    $("talkInput").dispatchEvent(new Event("input"));     // высота поля считается, только когда оно видно
    $("talkQuestion").textContent = S.info.question;
    reset(r);
    if (T.fromEnd) { const h = T.fromEnd; T.fromEnd = 0; requestAnimationFrame(() => { pane().scrollTop = pane().scrollHeight - h; }); }
    poll(my);
  }

  /** Первый ответ: сервер пока не отдаёт ни чат, ни карту. */
  function gate(answered) {
    if (S.history.some(t => t.role === "user")) { resume(); return; }     // уже ответил, разговор не закончен
    $("firstQuestion").textContent = S.info.question;
    $("firstCount").textContent = answered ? `Уже ответили: ${people(answered)}` : "Вы отвечаете первым.";
    show("first"); track("first");
    $("firstInput").dispatchEvent(new Event("input"));
  }

  function resume() {
    $("chatQuestion").textContent = S.info.question;
    show("chat"); renderMessages(S.history);
  }

  /** Первый ответ уходит к ИИ: он уточнит детали и ответит на вопросы. В чат пока ничего не попадает. */
  function toAi() {
    const text = $("firstInput").value.trim();
    if (!text) { $("firstInput").focus(); return; }
    $("firstInput").value = ""; $("firstHold").hidden = true;
    S.history = []; resume();
    $("chatInput").value = text;
    sendChat();
  }

  /** Без ИИ: в чат уходят собственные слова человека, с обычной проверкой перед отправкой. */
  function skipAi() {
    $("firstQuestion").textContent = S.info.question;
    $("firstCount").textContent = "";
    show("first");
    $("firstInput").value = S.history.filter(t => t.role === "user").map(t => t.text).join("\n").slice(0, 1500);
    $("firstInput").dispatchEvent(new Event("input"));
    $("firstSend").textContent = "Отправить в чат";
    T.own = true;
  }

  async function answer(force) {
    const input = $("firstInput"), text = input.value.trim(), btn = $("firstSend");
    if (T.sending) return;
    if (!text) { input.focus(); return; }
    T.sending = true; btn.disabled = true; $("firstHold").hidden = true; $("firstFail").hidden = true;
    if (T.firstText !== text) { T.firstText = text; T.firstKey = newKey(); }
    btn.textContent = "Отправляю…";
    try {
      const r = await api("/chat", { method: "POST", wait: 45000, body: { text, key: T.firstKey, force: !!force } });
      if (r.held) { hold(r.held, "firstHold", "firstInput", answer); return; }
      input.value = ""; T.own = false; haptic("success");
      await open();
    } catch (e) { $("firstFail").textContent = `Не отправлено. ${e.message} Текст остался здесь.`; $("firstFail").hidden = false; }
    finally { T.sending = false; btn.disabled = false; btn.textContent = T.own ? "Отправить в чат" : "Ответить"; }
  }

  /** Уходим из чата: запомнить место, чтобы вернуть туда же. */
  function leave() { T.loop++; T.fromEnd = atEnd() ? 0 : pane().scrollHeight - pane().scrollTop; }

  async function poll(my) {
    let fail = 0;
    while (my === T.loop) {
      try {
        const all = ids(), r = T.v
          ? await api(`/chat?after=${all.length ? all[all.length - 1] : 0}&v=${T.v}&d=1&m=${T.full ? 1 : 0}`)
          : await api("/chat");
        if (my !== T.loop) return;
        fail = 0; $("talkOff").hidden = true;
        if (!r.same) {
          const x = r.delta ? merge(r) : r;
          if (!x) { T.v = 0; continue; }        // чего-то не хватает: взять всё целиком
          T.v ? update(x) : reset(x);
        }
      } catch (e) {
        if (my !== T.loop) return;
        if (e.status === 401 || e.status === 409 || e.status === 404) { toast(e.message, 5000); return; }
        $("talkOff").hidden = false;
        await new Promise(f => setTimeout(f, Math.min(10000, 1000 * 2 ** fail++)));
      }
    }
  }

  /** Организатор скрыл сообщение: убрать его слова и отсюда, вместе с цитатами в чужих ответах. */
  function forget(states) {
    const HID = "Сообщение скрыто.";
    for (const m of T.msgs.values()) {
      if ((states[m.id] || {}).s === "hidden") m.text = HID;
      if (m.reply && (states[m.reply.id] || {}).s === "hidden" && m.reply.text !== HID) {
        m.reply.text = HID; m.reply.part = false;
        const n = node(m.id); if (n) n.replaceWith(view(m));
      }
    }
    if (T.replyTo && (states[T.replyTo.id] || {}).s === "hidden") setReply(null);
  }

  /** Пришли только изменения: наложить их на то, что уже есть. Личное приходит целиком. */
  function merge(r) {
    const states = {}, known = new Map();
    for (const [id, st] of Object.entries(T.states)) states[id] = { s: st.s, els: st.els };
    Object.assign(states, r.states);
    for (const [id, mine] of Object.entries(r.mine)) if (states[id]) states[id] = Object.assign({}, states[id], mine);
    const map = { people: r.map.people, moved: r.map.moved };
    for (const g of Object.keys(r.map.order)) for (const p of T.map[g]) known.set(p.id, p);
    for (const [id, p] of Object.entries(r.map.set)) known.set(+id, p);
    for (const [g, order] of Object.entries(r.map.order)) {
      map[g] = order.map(id => known.get(id));
      if (map[g].some(p => !p)) return null;
    }
    return Object.assign({}, r, { states, map });
  }

  function keepArg(a, chip) {
    T.els.set(a.id, { text: a.text, chip, side: a.side });
    a.objections.concat(a.examples).forEach(o => keepArg(o, chip));
  }

  function takeMap(r) {
    T.stuck = !!r.stuck; T.full = !!r.full; T.map = r.map; T.v = r.v; T.closed = r.closed; T.cards = r.cards || [];
    placeNews(r.places || []);
    T.els = new Map();
    for (const p of r.map.positions) {
      T.els.set(p.id, { text: p.text, chip: p.id, lost: p.undecided });
      for (const a of [...p.for, ...p.against, ...p.if, ...p.examples]) keepArg(a, p.id);
    }
    for (const p of r.map.proposals) {
      T.els.set(p.id, { text: p.text, chip: "pr" });
      for (const a of [...p.problem, ...p.for, ...p.against, ...p.if, ...p.examples]) keepArg(a, "pr");
    }
    for (const q of r.map.questions) {
      T.els.set(q.id, { text: q.text, chip: "q" });
      for (const a of q.about) keepArg(a, "q");
    }
    $("talkComposer").hidden = r.closed; $("talkClosed").hidden = !r.closed;
    $("talkPeople").textContent = r.map.people ? people(r.map.people) : "";
    drawStrip();
    if (S.screen === "talkmap") drawMap(); else $("talkmapBody").replaceChildren();
    if (S.screen === "waits") drawWaits();
    $("talkWaits").hidden = !T.cards.length; $("talkWaitsN").textContent = T.cards.length;
  }

  function reset(r) {
    T.msgs = new Map(r.msgs.map(m => [m.id, m])); T.states = r.states; T.older = r.older;
    takeMap(r);
    list().replaceChildren(...r.msgs.map(view)); drawOut();
    $("talkOlder").hidden = !T.older;
    empty(); toEnd();
  }

  function update(r) {
    const stick = atEnd(), was = T.states, wasStuck = T.stuck;
    const fresh = r.msgs.filter(m => !T.msgs.has(m.id));
    T.states = r.states;
    for (const m of r.again || []) if (T.msgs.has(m.id)) { T.msgs.set(m.id, m); const n = node(m.id); if (n) n.replaceWith(view(m)); }
    forget(r.states);
    const flying = [], hadCard = (inline() || {}).at;
    for (const [id, st] of Object.entries(r.states)) {
      const old = was[id];
      if (T.msgs.has(+id) && old && old.s === "pending" && st.s === "linked") st.els.forEach(e => flying.push([+id, e]));
    }
    const before = chipCounts();
    takeMap(r);
    for (const id of T.msgs.keys()) {
      const a = was[id], b = r.states[id];
      if (!a || !b || a.s !== b.s || a.els.join() !== b.els.join() || askKey(a) !== askKey(b) || offKey(a) !== offKey(b)) refresh(id);
      else if (b.els.length || b.s === "pending" && wasStuck !== T.stuck) foot(id);      // формулировка на карте могла смениться
    }
    if (hadCard && hadCard !== (inline() || {}).at && T.msgs.has(hadCard)) foot(hadCard);
    for (const m of fresh) { T.msgs.set(m.id, m); list().append(view(m)); }
    drawOut();
    empty();
    if (stick || fresh.some(m => m.mine)) toEnd(); else if (fresh.length) $("talkDown").hidden = false;
    if (S.screen === "talk") fly(flying, before);
  }

  async function older() {
    const first = ids()[0];
    if (!first || !T.older) return false;
    const r = await api(`/chat?before=${first}`);
    const h = pane().scrollHeight;
    T.msgs = new Map([...r.msgs.map(m => [m.id, m]), ...T.msgs]);
    Object.assign(T.states, r.states); T.older = r.older;
    list().prepend(...r.msgs.map(view));
    $("talkOlder").hidden = !T.older;
    pane().scrollTop += pane().scrollHeight - h;
    return true;
  }

  // --- сообщения --------------------------------------------------------------------

  const node = id => list().querySelector(`[data-id="${id}"]`);
  const atEnd = () => pane().scrollHeight - pane().scrollTop - pane().clientHeight < 80;
  // --- отправка: видно, ушло сообщение или нет. Само повторно ничего не уходит ----------

  function drawOut() {
    const here = new Set([...T.msgs.values()].map(m => m.key).filter(Boolean));
    T.out = T.out.filter(o => !here.has(o.key));       // дошло: теперь оно в чате
    keepOut();
    $("talkOut").replaceChildren(...T.out.map(o => el("div", { class: "tmsg me out" },
      el("div", { class: "bub" }, o.to ? el("div", { class: "quote" }, el("b", null, o.to.nick), el("span", null, o.quote || o.to.text)) : null, el("div", { class: "txt" }, o.text)),
      o.st === "sending" ? el("div", { class: "sendst" }, "Отправляется…") : o.st === "sent" ? el("div", { class: "sendst" }, "Отправлено") :
        el("div", { class: "sendst bad" }, el("span", null, "Не отправлено" + (o.why ? ". " + o.why : "")),
          el("button", { type: "button", onclick: () => push(o, false) }, "Отправить ещё раз"),
          el("button", { type: "button", onclick: () => { T.out = T.out.filter(x => x !== o); drawOut(); } }, "Убрать")))));
    empty();
  }

  function keepOut() { Out.save("chat", T.out.filter(o => o.st !== "sent").map(o => ({ key: o.key, text: o.text, to: o.to, quote: o.quote, card: o.card, why: o.why }))); }

  async function push(o, force) {
    if (T.sending) return;
    T.sending = true; $("talkSend").disabled = true; $("talkHold").hidden = true;
    o.st = "sending"; o.why = ""; drawOut(); toEnd();
    try {
      const r = await api("/chat", { method: "POST", wait: 45000, body: { text: o.text, key: o.key, parent_id: o.to ? o.to.id : null, quote: o.quote || null, card: o.card || null, force: !!force } });
      if (r.held) {       // вернуть текст в поле, чтобы человек поправил
        T.out = T.out.filter(x => x !== o); drawOut();
        const input = $("talkInput"), typed = input.value.trim();
        input.value = typed ? o.text + "\n" + typed : o.text; input.dispatchEvent(new Event("input"));
        if (o.to) setReply(o.to, o.quote, o.card);
        T.sending = false;
        hold(r.held, "talkHold", "talkInput", send); return;
      }
      o.st = "sent";
    } catch (e) { o.st = "failed"; o.why = e.status ? e.message : "Нет связи."; haptic("error"); }
    finally { T.sending = false; $("talkSend").disabled = false; }
    drawOut();
    if (atEnd() || o.st === "failed") toEnd();
  }

  function toEnd() { $("talkDown").hidden = true; requestAnimationFrame(() => { pane().scrollTop = pane().scrollHeight; }); }
  function empty() { $("talkEmpty").hidden = T.msgs.size + T.out.length > 0; }

  function view(m) {
    const hidden = (T.states[m.id] || {}).s === "hidden";
    const box = el("div", { class: "tmsg" + (m.mine ? " me" : "") + (hidden ? " gone" : ""), "data-id": m.id },
      el("div", { class: "bub" },
        m.mine ? null : el("b", { class: "from", style: `--h:${hue(m.nick)}` }, m.nick),
        m.reply ? el("button", { class: "quote" + (m.reply.part ? " part" : ""), type: "button", onclick: () => goTo(m.reply.id, m.reply.part && m.reply.text) },
          el("b", null, m.reply.nick), el("span", null, m.reply.text)) : null,
        m.via_ai || m.first ? el("span", { class: "via" }, [m.first && "первый ответ, ещё без чужих мнений", m.via_ai && "собран с ИИ"].filter(Boolean).join(" · ")) : null,
        el("div", { class: "txt" }, hidden ? "Сообщение скрыто." : m.text)),
      el("div", { class: "tfoot" }));
    fillFoot(box.lastChild, m, T.states[m.id]);
    return box;
  }

  /** Каждая мысль подписана словом: человеку сразу видно, чем её посчитал ИИ. */
  const KIND = { for: "За", against: "Против", if: "Условие", example: "Пример", problem: "Проблема", about: "К вопросу", false: "Возражение", offpoint: "Возражение", doubt: "Возражение" };
  const brief = id => { const t = (T.els.get(id) || { text: "" }).text; return t.length > 30 ? t.slice(0, 28).trim() + "…" : t; };
  /** Довод без позиции рядом непонятно за что: тогда называем её. */
  function kindName(e, on) {
    const own = typeof e.chip === "number" ? T.els.get(e.chip) : null;
    if (own && own.lost && e.side === "for") return "Чего не хватает: ";
    if (own && e.side === "for") return on.includes(e.chip) ? "Почему: " : `За «${brief(e.chip)}»: `;
    if (own && e.side === "against") return `Против «${brief(e.chip)}»: `;
    return kindWord(e);
  }
  const kindWord = e => (e.side ? (e.chip === "pr" && { for: "За предложение", against: "Против предложения" }[e.side] || KIND[e.side]) : e.chip === "q" ? "Вопрос" : e.chip === "pr" ? "Предложение" : "Позиция") + ": ";
  const offKey = st => ((st && st.off) || []).map(o => o.id).join() + "/" + ((st && st.gave) || []).map(o => o.id).join();
  const askKey = st => st && st.ask ? st.ask.id + st.ask.stage : "";

  function fillFoot(f, m, st) {
    f.replaceChildren();
    if (!st || st.s === "hidden") return;
    const left = (st.gave || []).map(o => o.id), on = st.els.filter(id => T.els.has(id) && !left.includes(id)), mayFix = m.mine && st.s === "linked" && !T.closed;
    for (const id of on) {
      const e = T.els.get(id);
      f.append(el("button", { class: "onmap", type: "button", onclick: () => openMap(id) },
        el("i", { class: "k " + (e.side || (e.chip === "q" || e.chip === "pr" ? e.chip : "p")) }), el("span", null, el("b", null, kindName(e, on)), e.text)));
      // мыслей несколько — каждую можно снять отдельно
      if (mayFix && on.length > 1) f.append(el("button", { class: "wrong", type: "button", onclick: () => detach(m.id, id) }, "Поняли не так"));
    }
    if (st.off && !T.closed) f.append(el("div", { class: "off" }, el("span", null, "Вы сняли с карты. Само сообщение осталось в чате."),
      ...st.off.map(o => el("div", null, el("s", null, o.text), el("button", { type: "button", onclick: e => restore(m.id, o.id, e.target) }, "Вернуть")))));
    if (st.gave) f.append(el("div", { class: "off" }, el("span", null, "Вы больше не защищаете этот довод. На карте это видно без вашего ника."),
      ...st.gave.map(o => el("div", null, el("s", null, o.text), T.closed ? null : el("button", { type: "button", onclick: e => keepArgument(o.id, e.target) }, "Вернуть")))));
    if (st.ask && !T.closed) f.append(askPanel(st.ask));
    const c = inline();
    if (c && c.at === m.id && !st.ask && !T.closed) f.append(cardBox(c));
    if (st.s === "pending") f.append(T.stuck ? el("span", { class: "only" }, m.mine ? "Ещё не разобрано: ИИ сейчас не отвечает. Разберём позже сами, писать заново не нужно." : "Ещё не разобрано") : el("span", { class: "reading" }, "ИИ читает"));
    const row = el("div", { class: "row" });
    if (!T.closed) row.append(el("button", { type: "button", onclick: () => setReply(m) }, "Ответить"));
    if (mayFix && on.length < 2) row.append(el("button", { type: "button", onclick: () => detach(m.id) }, "Поняли не так"));
    if (m.mine) row.append(el("span", null, "Отправлено"));
    else row.append(el("button", { type: "button", onclick: () => askFlag(m, row) }, "Личные данные?"));
    row.append(el("span", null, "№" + m.id));
    f.append(row);
  }

  /** Жалоба сама ничего не убирает: бот перечитает сообщение и скроет его, если там правда личное. */
  function askFlag(m, row) {
    if (row.parentNode.querySelector(".flagbox")) return;
    const box = el("div", { class: "flagbox" }), done = text => box.replaceChildren(el("span", { class: "only" }, text));
    const go = async () => {
      done("Проверяем…");
      try {
        const { verdict } = await api("/chat/flag", { method: "POST", wait: 60000, body: { id: m.id } });
        done({ private: "Да, личное. Сообщение скрыто.", none: "Проверили: личных данных не нашли.",
          unclear: "Бот не уверен. Решит организатор, ему уже написали.", wait: "Проверка сейчас не отвечает. Организатору написали." }[verdict]);
      } catch (e) { done(e.message); }
    };
    box.append(el("span", null, "Здесь чей-то дом, телефон или имя частного человека?"),
      el("button", { type: "button", onclick: go }, "Да, проверить"), el("button", { type: "button", onclick: () => box.remove() }, "Нет"));
    row.after(box);
  }

  async function keepArgument(id, btn) {
    btn.disabled = true;
    try { await api("/chat/keep", { method: "POST", body: { el: id } }); toast("Довод снова ваш"); } catch (e) { btn.disabled = false; toast(e.message); }
  }

  /** Организатор ответил про адрес: сказать один раз. */
  function placeNews(xs) {
    const key = "noo_places", id = x => S.id + ":" + x.id;
    let seen; try { seen = JSON.parse(store.get(key) || "[]"); } catch (e) { seen = []; }
    const x = xs.find(y => !seen.includes(id(y)));
    if (!x || S.screen !== "talk" || !$("talkHold").hidden) return;
    const box = $("talkHold");
    box.replaceChildren(el("b", null, x.ok ? "Организатор разрешил этот адрес" : "Организатор не разрешил этот адрес"),
      el("p", null, x.ok ? `«${x.text}»: сообщение с ним можно отправить. Кто там живёт, писать всё равно нельзя.` : "Напишите без него: мысль останется понятной."),
      el("div", { class: "acts" }, el("button", { class: "secondary", type: "button", onclick: () => { store.set(key, JSON.stringify([...seen, id(x)].slice(-200))); box.hidden = true; placeNews(xs); } }, "Понятно")));
    box.hidden = false;
  }

  function foot(id) {
    const n = node(id), f = n && n.querySelector(".tfoot");
    // человек сейчас пишет причину под сообщением: не выбивать у него клавиатуру
    if (!f || (f.contains(document.activeElement) && document.activeElement.tagName === "TEXTAREA" && askKey(T.states[id]) === T.typing)) return;
    fillFoot(f, T.msgs.get(id), T.states[id]);
  }

  // --- «вы передумали?» — видит только сам человек ------------------------------------

  /** Вопрос хранится целиком: перерисовка чата не должна стирать начатый ответ. */
  function askPanel(a) {
    const key = a.id + a.stage;
    if (!T.panels.has(key)) T.panels.set(key, a.stage === "ask" ? askMoved(a) : askWhy(a, key));
    return T.panels.get(key);
  }

  async function answerAsk(path, body, box) {
    box.querySelectorAll("button").forEach(b => { b.disabled = true; });
    try {
      const r = await api(path, { method: "POST", body });
      if (r.held) { toast(`На карту так нельзя: ${r.held.why || "личные данные или оскорбление"}. Поправьте или нажмите «Пропустить».`, 6000); return false; }
      haptic("success");
      if (document.activeElement && box.contains(document.activeElement)) document.activeElement.blur();
      return true;
    } catch (e) { toast(e.message, 5000); return false; }
    finally { box.querySelectorAll("button").forEach(b => { b.disabled = false; }); }
  }

  function askMoved(a) {
    const box = el("div", { class: "ask" });
    const go = yes => answerAsk("/chat/shift", { id: a.id, yes }, box);
    box.append(el("b", null, "Вы передумали?"),
      el("p", null, `Ваша позиция: «${a.from}». Теперь: «${a.to}»?`),
      el("div", { class: "acts" },
        el("button", { class: "primary", type: "button", onclick: () => go(true) }, "Да, передумал(а)"),
        el("button", { class: "secondary", type: "button", onclick: () => go(false) }, "Нет, позиция прежняя")),
      el("p", { class: "only" }, "Этот вопрос видите только вы. Пока вы не ответили, позиция прежняя."));
    return box;
  }

  function askWhy(a, key) {
    const box = el("div", { class: "ask" }), t = el("textarea", { rows: 2, maxlength: 300, placeholder: "Можно не отвечать", "aria-label": "Почему передумали" });
    t.addEventListener("focus", () => { T.typing = key; });
    const byId = id => T.map.positions.find(p => p.id === id);
    const args = [...((byId(a.to_id) || {}).for || []), ...((byId(a.from_id) || {}).against || [])]
      .filter(x => x.msgs.some(id => !T.msgs.has(id) || !T.msgs.get(id).mine)).slice(0, 5);
    let pick = null;
    const pills = args.map(x => {
      const b = el("button", { class: "pill", type: "button", "aria-pressed": "false" }, x.text);
      b.onclick = () => {
        pick = pick === x.id ? null : x.id;
        pills.forEach((q, i) => q.setAttribute("aria-pressed", String(args[i].id === pick)));
      };
      return b;
    });
    const go = reason => answerAsk("/chat/why", { id: a.id, reason, convinced: pick }, box);
    box.append(...[el("b", null, `Вы теперь здесь: «${a.to}». Что изменило ваше мнение?`),
      args.length ? el("p", null, "Чей-то довод?") : null, ...pills, t,
      el("div", { class: "acts" },
        el("button", { class: "primary", type: "button", onclick: () => (t.value.trim() || pick ? go(t.value.trim()) : t.focus()) }, "Показать на карте"),
        el("button", { class: "secondary", type: "button", onclick: () => { pick = null; go(""); } }, "Пропустить")),
      el("p", { class: "only" }, "Причина будет видна всем на карте, без ника. Довод, который вас убедил, получит +1.")].filter(Boolean));
    autosize(t);
    return box;
  }

  // --- «ждут вашего ответа»: довод другой стороны или ответ лично вам -------------------

  /** В чате под своим сообщением видна только последняя новая карточка, остальные ждут в списке. */
  const inline = () => T.cards.filter(c => c.status === "new" && c.at).pop();

  async function cardAct(body, box) {
    box.querySelectorAll("button").forEach(b => { b.disabled = true; });
    try { const r = await api("/chat/card", { method: "POST", body }); haptic("success"); return r; }
    catch (e) { toast(e.message, 5000); return false; }
    finally { box.querySelectorAll("button").forEach(b => { b.disabled = false; }); }
  }

  function cardBox(c) {
    const box = el("article", { class: "ask bring", "data-card": c.id });
    const btn = (cls, text, f) => el("button", { class: cls, type: "button", onclick: f }, text);
    if (T.agreeing === c.id) {
      box.append(el("b", null, c.lost ? "Согласны. Вы определились?" : "Согласны. Что это меняет?"), el("p", { class: "fix" }, c.text),
        el("div", { class: "acts" }, ...c.moves.map(p => btn("secondary", `Да, теперь: «${p.text}»`, () => cardAct({ id: c.id, act: "agree", to: p.id }, box))),
          c.mine ? btn("secondary", `Позиция прежняя, но свой довод «${c.mine.text}» снимаю`, () => cardAct({ id: c.id, act: "agree", drop: true }, box)) : null,
          btn("primary", c.mine ? "Замечание верное, но мой довод в силе" : "Нет, согласен только с этим", () => cardAct({ id: c.id, act: "agree" }, box)),
          btn("link small", "Назад", () => { T.agreeing = null; redraw(c); })));
      return box;
    }
    const title = { against: c.side ? `Довод за «${c.side}». Что вы скажете?` : c.yours ? "Здесь вы расходитесь. Что вы ответите?" : `${c.msg.nick} думает иначе. Что вы ответите?`, question: "На это пока никто не ответил. Может быть, вы?", why: c.lost ? "Что вам нужно узнать, чтобы решить?" : "Почему вы так думаете?", reply: `${c.msg.nick} отвечает вам` }[c.kind];
    box.append(...[el("b", null, title),
      c.yours ? el("div", { class: "yours" }, el("b", null, "Вы"), el("span", null, c.yours)) : null,
      c.kind === "why" ? el("p", null, c.lost ? "Вы пока не определились, и это нормально. Ваш вопрос встанет на карту, и другие смогут на него ответить." : `Ваша позиция: «${c.text}». Причину вы пока не назвали.`) : null,
      c.kind === "why" ? null : el("button", { class: "quote", type: "button", onclick: () => goTo(c.msg.id) },
        el("b", null, c.msg.nick), el("span", null, c.kind === "reply" ? c.msg.text : c.text)),
      c.answers.length ? el("details", null, el("summary", null, `На это уже ответили: ${c.answers.length}`), c.answers.map(a => el("p", null, a))) : null,
      el("div", { class: "acts two" },
        btn("primary", "Ответить", () => { show("talk"); setReply(T.msgs.get(c.msg.id) || c.msg, null, c.id); }),
        c.agree ? btn("secondary", "Согласен", () => { T.agreeing = c.id; if (c.moves.length || c.mine) redraw(c); else cardAct({ id: c.id, act: "agree" }, box); }) : null,
        c.status === "new" ? btn("secondary", "Подумаю", async () => { if (await cardAct({ id: c.id, act: "later" }, box)) toast("Отложено. Лежит в «Ждут вашего ответа», срока нет."); }) : null,
        btn("secondary", "Пропустить", () => cardAct({ id: c.id, act: "skip" }, box))),
      c.kind === "reply" ? null : el("p", { class: "only" }, c.kind === "why" ? "Вопрос видите только вы. Ответ уйдёт в общий чат." : "Эту карточку видите только вы. Ответ уйдёт в общий чат.")].filter(Boolean));
    return box;
  }

  function redraw(c) { if (S.screen === "waits") drawWaits(); else if (c.at) foot(c.at); }

  function drawWaits() {
    const body = $("waitsBody"), cs = [...T.cards].reverse();
    body.replaceChildren(...cs.map(cardBox));
    waitsTitle();
  }

  /** Никто не ждёт — так и не пишем: сразу показываем, что говорят другие. */
  function waitsTitle() {
    const some = T.cards.length, more = $("waitsMore").querySelector(".morerow");
    $("waitsTitle").textContent = some ? "Ждут вашего ответа" : T.lost ? "Доводы, чтобы определиться" : "Что говорит другая сторона";
    $("waitsHint").hidden = !some;
    const h = $("waitsMore").querySelector("h3"); if (h) h.hidden = !some;
    const none = $("waitsNone"); if (none) none.hidden = !!(some || more);
  }

  /** Сами приносим по одному, но всё остальное человек может взять сам. */
  async function openWaits() {
    show("waits"); drawWaits(); track("waits");
    const box = $("waitsMore"); box.replaceChildren();
    if (T.closed) return;
    try {
      const { more, undecided } = await api("/chat/more");
      T.lost = undecided;
      box.append(el("p", { class: "empty", id: "waitsNone", hidden: true }, "Здесь появятся доводы других людей, на которые вы ещё не отвечали."));
      if (more.length) box.append(el("h3", null, undecided ? "Доводы, чтобы определиться" : "Что говорит другая сторона"), ...more.map(x => {
        const row = el("div", { class: "morerow" });
        row.append(el("p", null, x.text), el("button", { class: "secondary", type: "button", onclick: async () => {
          const r = await cardAct({ act: "take", el: x.el }, row);
          if (r) { show("talk"); setReply(T.msgs.get(r.card.msg.id) || r.card.msg, null, r.card.id); }
        } }, "Ответить"));
        return row;
      }));
      waitsTitle();
    } catch (e) { toast(e.message); }
  }

  function refresh(id) {
    if (T.states[id] && T.states[id].s === "hidden") { const n = node(id); if (n) n.replaceWith(view(T.msgs.get(id))); }
    else foot(id);
  }

  async function goTo(id, part) {
    show("talk");
    try { while (!T.msgs.has(id) && await older()); } catch (e) { toast(e.message); }
    const n = node(id);
    if (!n) { toast("Сообщение не найдено."); return; }
    n.scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
    n.classList.add("hot"); setTimeout(() => n.classList.remove("hot"), 1800);
    const t = n.querySelector(".txt"), text = T.msgs.get(id).text, at = part ? text.indexOf(part) : -1;
    if (at >= 0 && t.textContent === text) {
      t.replaceChildren(text.slice(0, at), el("mark", null, part), text.slice(at + part.length));
      setTimeout(() => { if (t.textContent === text) t.textContent = text; }, 5000);
    }
  }

  // --- ответ на часть сообщения -------------------------------------------------------

  /** Что выделено: кусок одного сообщения, до 300 знаков. */
  function selected() {
    const s = getSelection();
    if (!s || !s.rangeCount || s.isCollapsed || T.closed || S.screen !== "talk") return null;
    const own = x => x && (x.nodeType === 1 ? x : x.parentElement).closest(".txt");
    const r = s.getRangeAt(0), a = own(r.startContainer);
    if (!a || !list().contains(a)) return null;
    // двойное касание иногда захватывает начало следующего блока: берём только то, что внутри сообщения
    const cut = r.cloneRange();
    if (own(r.endContainer) !== a) cut.setEndAfter(a.lastChild);
    const text = cut.toString().trim(), m = T.msgs.get(+a.closest(".tmsg").dataset.id);
    return text.length > 1 && m && (T.states[m.id] || {}).s !== "hidden" ? { m, text } : null;
  }

  function watchSelection() {
    clearTimeout(watchSelection.t);
    const x = selected();
    if (x) { T.part = x; $("talkPartText").textContent = x.text; $("talkPart").hidden = false; }
    // касание кнопки само снимает выделение: спрятать её чуть позже, чтобы нажатие успело сработать
    else watchSelection.t = setTimeout(() => { $("talkPart").hidden = true; T.part = null; }, 350);
  }

  function replyPart() {
    const x = T.part;
    if (!x) return;
    if (x.text.length > 300) { toast("Выделите покороче: до 300 знаков."); return; }
    clearTimeout(watchSelection.t);
    $("talkPart").hidden = true; T.part = null;
    getSelection().removeAllRanges(); track("part");
    setReply(x.m, x.text);
  }

  // --- отправка ---------------------------------------------------------------------

  function setReply(m, part, card) {
    T.card = m && card ? card : null;
    T.replyTo = m || null; T.reply = m ? m.id : null; T.quote = m && part ? part : null;
    $("talkReply").hidden = !m;
    if (m) { $("talkReplyNick").textContent = m.mine ? "вы" : m.nick; $("talkReplyText").textContent = part ? `«${part}»` : m.text; $("talkInput").focus(); }
  }

  function send(force) {
    const input = $("talkInput"), text = input.value.trim();
    if (!text || T.sending) return;
    const m = T.reply ? T.msgs.get(T.reply) || T.replyTo : null;
    const o = { key: newKey(), text, to: m ? { id: m.id, nick: m.mine ? "вы" : m.nick, text: m.text.slice(0, 140) } : null, quote: T.quote, card: T.card };
    T.out.push(o);
    input.value = ""; input.dispatchEvent(new Event("input")); setReply(null);
    push(o, force);
  }

  function hold(h, boxId, inputId, again) {
    haptic("warning");
    const box = $(boxId), input = $(inputId), where = h.kind === "address";
    box.replaceChildren(...[
      el("b", null, where ? "Непонятно, что по этому адресу" : h.kind === "privacy" ? "Это не отправить: по тексту вас или другого могут узнать" : "Стоп. Это оскорбление, до сути могут не дочитать"),
      h.why ? el("p", null, h.why) : null,
      where ? el("p", null, "Если это школа, дорога, пустырь или другое место, о котором идёт спор, допишите, что там. Если там кто-то живёт, уберите адрес." + (h.fix ? " Например, так:" : "")) : null,
      h.kind === "privacy" ? el("p", null, h.fix ? "Сообщения в чате не удаляются, поэтому личное лучше обобщить. Например, так:" : "Сообщения в чате не удаляются. Уберите личное и отправьте снова.") : null,
      h.fix ? el("p", { class: "fix" }, h.fix) : null,
      el("div", { class: "acts" },
        h.fix ? el("button", { class: "primary", type: "button", onclick: () => {
          track("hold_fix"); input.value = h.fix; input.dispatchEvent(new Event("input")); again(true);
        } }, "Отправить так") : null,
        el("button", { class: "secondary", type: "button", onclick: () => { track("hold_self"); box.hidden = true; input.focus(); } }, "Поправлю сам"),
        where && h.place ? el("button", { class: "secondary", type: "button", onclick: async e => {
          e.target.disabled = true; track("hold_ask");
          try {
            await api("/chat/place", { method: "POST", body: { text: h.place } });
            e.target.replaceWith(el("span", { class: "only" }, "Спросили организатора. Разрешит, отправите это же сообщение. Текст остался в поле."));
          } catch (x) { e.target.disabled = false; toast(x.message); }
        } }, "Спросить организатора") : null,
        h.kind !== "insult" ? null : el("button", { class: "secondary", type: "button", onclick: () => { track("hold_force"); again(true); } }, "Оставить как есть")),
      el("button", { class: "link small", type: "button", onclick: e => { track("hold_wrong"); e.target.replaceWith(el("span", { class: "only" }, "Отметили. Сам текст команда не видит.")); } }, "Бот ошибся, здесь этого нет")].filter(Boolean));
    box.hidden = false;
  }

  async function restore(id, one, btn) {
    btn.disabled = true;
    try { await api("/chat/restore", { method: "POST", body: { id, el: one } }); } catch (e) { btn.disabled = false; toast(e.message); }
  }

  async function detach(id, one) {
    try { await api("/chat/detach", { method: "POST", body: { id, el: one || null } }); toast("Мысль снята с карты, сообщение осталось в чате"); }
    catch (e) { toast(e.message); }
  }

  // --- карта над чатом --------------------------------------------------------------

  const chip = id => $("talkStrip").querySelector(`[data-chip="${id}"]`);
  function chipCounts() {
    const c = {};
    $("talkStrip").querySelectorAll("[data-chip]").forEach(x => { c[x.dataset.chip] = +x.dataset.n; });
    return c;
  }

  function drawStrip() {
    const s = $("talkStrip"), x = s.scrollLeft;
    const item = (id, n, text, cls) => el("button", { type: "button", class: cls, "data-chip": id, "data-n": n,
      onclick: () => openMap(id) }, el("b", null, n), el("span", null, text));
    const m = T.map;
    s.replaceChildren(...m.positions.filter(p => !p.undecided).map(p => item(p.id, p.people, p.text, "")));
    m.positions.filter(p => p.undecided && p.people).forEach(p => s.append(item(p.id, p.people, plural(p.people, "пока не определился", "пока не определились", "пока не определились"), "q lost")));
    if (m.proposals.length) s.append(item("pr", m.proposals.length, plural(m.proposals.length, "предложение", "предложения", "предложений"), "q pr"));
    if (m.questions.length) s.append(item("q", m.questions.length, plural(m.questions.length, "открытый вопрос", "открытых вопроса", "открытых вопросов"), "q"));
    if (!s.children.length) s.append(el("span", { class: "none" }, "Здесь появятся мнения из чата"));
    s.scrollLeft = x;
  }

  function openMap(focus) {
    show("talkmap"); drawMap(); track("map");
    const n = focus && $("talkmapBody").querySelector(`[data-el="${focus}"]`);
    for (let d = n; d && (d = d.closest("details")); d = d.parentElement) d.open = true;
    if (n) { n.scrollIntoView({ block: "center" }); n.classList.add("hot"); setTimeout(() => n.classList.remove("hot"), 1800); }
  }

  function drawMap() {
    const m = T.map, body = $("talkmapBody");
    const src = (x, label) => x.msgs.length ? el("button", { class: "src", type: "button", onclick: () => goTo(x.msgs[x.msgs.length - 1]) },
      label ? `${label}: ${x.msgs.length}` : `${x.msgs.length} ${plural(x.msgs.length, "сообщение", "сообщения", "сообщений")} в чате`) : null;
    const name = id => (T.els.get(id) || { text: "другая позиция" }).text;
    const move = (xs, word) => xs.map(x => el("span", null, `${word} «${name(x.id)}»: `, el("b", null, x.n)));
    const WHAT = { false: "Основание оспаривают", offpoint: "Связь с выводом оспаривают", doubt: "Возражают" };
    const won = x => x.convinced ? el("span", { class: "conv" }, `переубедил: ${x.convinced}`) : null;
    const cut = t => t.length > 60 ? t.slice(0, 58).trim() + "…" : t;
    /** Кто-то отказался от довода: сколько людей и где они теперь. Кто именно, не пишем. */
    const gave = x => (x.gave || []).map(g => el("span", { class: "gave" },
      `${g.won ? plural(g.n, "Переубеждён", "Переубеждены", "Переубеждены") : plural(g.n, "Передумал", "Передумали", "Передумали")}: ${g.n}, ` +
      (g.to ? `теперь «${cut(name(g.to))}»` : "позиция прежняя")));
    const count = x => x.people || "–";
    const objs = a => a.objections.map(o => el("div", { class: "about obj" + (o.people ? "" : " empty"), "data-el": o.id },
      el("span", { class: "what" }, `${WHAT[o.side] || WHAT.doubt}: ${count(o)}`), el("p", null, o.text), ...gave(o), won(o), src(o), exs(o), objs(o)));
    const exs = a => a.examples.length ? el("details", { class: "exs" }, el("summary", null, `Примеры: ${a.examples.length}`),
      a.examples.map(o => el("div", { class: "about", "data-el": o.id }, el("p", null, o.text), src(o), objs(o)))) : null;
    const WHY = [["problem", "Какую проблему решает"], ["for", "За"], ["against", "Против"], ["if", "При условии"]];
    const moves = p => p.came.length || p.left.length ? el("div", { class: "moves" }, move(p.came, "Пришли из"), move(p.left, "Ушли в"),
      p.reasons.length ? el("details", null, el("summary", null, "Почему передумали"), p.reasons.map(r => el("p", null, r.text))) : null) : null;
    const args = (p, side, title) => p[side].length ? el("div", { class: "side " + side }, el("h3", null, title),
      p[side].map(a => el("div", { class: "arg" + (a.people ? "" : " empty"), "data-el": a.id }, el("b", null, count(a)), el("div", null, el("p", null, a.text), ...gave(a), won(a), src(a), exs(a), objs(a))))) : null;
    const top = Math.max(1, m.people);
    const ps = [...m.positions].sort((a, b) => a.undecided - b.undecided || b.people - a.people || a.id - b.id);
    body.replaceChildren(el("p", { class: "question" }, S.info.question),
      ...(m.moved ? [el("p", { class: "moved" }, plural(m.moved, "Передумал ", "Передумали ", "Передумали "), el("b", null, m.moved), ` из ${m.people}`)] : []),
      ...ps.map(p => el("article", { class: "pcard" + (p.undecided ? " lost" : ""), "data-el": p.id },
        el("div", { class: "t" }, p.text),
        el("div", { class: "stat" }, el("span", null, el("b", null, p.people), ` из ${m.people} в чате`)),
        el("div", { class: "bar" }, el("i", { style: `width:${p.people / top * 100}%;background:var(--btn)` })),
        moves(p), args(p, "for", p.undecided ? "Чего не хватает, чтобы решить" : "За"), args(p, "against", "Против"), args(p, "if", "При условии"), exs(p),
        src(p, "Сообщения, где названа эта позиция"))));
    if (m.proposals.length) body.append(el("article", { class: "pcard", "data-el": "pr" }, el("div", { class: "t" }, "Предложения"),
      el("p", { class: "hint" }, "Что люди предлагают сделать. Чтобы поддержать или возразить, ответьте на сообщение в чате."),
      m.proposals.map(p => el("div", { class: "prop", "data-el": p.id }, el("p", { class: "ptext" }, p.text),
        el("div", { class: "stat" }, el("span", null, el("b", null, p.people), " " + plural(p.people, "поддерживает", "поддерживают", "поддерживают"))),
        src(p), WHY.map(([k, title]) => args(p, k, title)), exs(p)))));
    if (m.questions.length) body.append(el("article", { class: "pcard", "data-el": "q" }, el("div", { class: "t" }, "Открытые вопросы"),
      m.questions.map(q => el("div", { class: "arg", "data-el": q.id }, el("b", null, "?"), el("div", null, el("p", null, q.text), src(q),
        q.about.map(a => el("div", { class: "about", "data-el": a.id }, el("p", null, a.text), src(a), objs(a))))))));
    if (!ps.length && !m.questions.length && !m.proposals.length) body.append(el("p", { class: "empty" }, "Карта пока пустая. Она растёт сама, когда люди пишут в чат."));
    else body.append(el("p", { class: "hint" }, "ИИ раскладывает сообщения и может ошибиться. Если вас поняли не так, нажмите «Поняли не так» под своим сообщением."));
  }

  // --- мысль летит из сообщения на карту ----------------------------------------------

  function pulse(id, plus) {
    const c = chip(id);
    if (!c) return;
    c.classList.add("got"); setTimeout(() => c.classList.remove("got"), 1500);
    if (!plus) return;
    const p = el("i", { class: "plus" }, "+" + plus);
    c.append(p);
    if (!calm()) p.animate([{ opacity: 0, transform: "scale(.4)" }, { opacity: 1, transform: "none", offset: .2 }, { opacity: 1, offset: .75 }, { opacity: 0 }], { duration: 1700 });
    setTimeout(() => p.remove(), 1700);
  }

  async function fly(items, before) {
    const now = chipCounts(), grew = id => Math.max(0, (now[id] || 0) - (before[id] || 0));
    const area = pane().getBoundingClientRect(), told = new Set();
    let shown = 0;
    // сообщения успевают встать на место после прокрутки
    await new Promise(f => requestAnimationFrame(() => requestAnimationFrame(f)));
    // из одного сообщения летит одна мысль: довод говорит больше, чем сам ответ
    const best = new Map();
    for (const [mid, eid] of items) if (T.els.has(eid) && (!best.has(mid) || T.els.get(eid).side)) best.set(mid, eid);
    for (const [mid, eid] of items) {
      const e = T.els.get(eid), n = node(mid);
      if (!e) continue;
      const plus = told.has(e.chip) ? 0 : grew(e.chip);
      told.add(e.chip);
      const r = n && n.querySelector(".bub").getBoundingClientRect();
      if (best.get(mid) !== eid || calm() || shown >= 4 || !r || r.bottom < area.top + 20 || r.top > area.bottom - 20) { pulse(e.chip, plus); continue; }
      setTimeout(() => one(r, e, plus), 420 * shown++);
    }
  }

  function one(r, e, plus) {
    const c = chip(e.chip);
    if (!c || S.screen !== "talk") return;
    const s = $("talkStrip");
    s.scrollLeft = c.offsetLeft - (s.clientWidth - c.offsetWidth) / 2;
    const t = c.getBoundingClientRect();
    const g = el("div", { class: "thought", "aria-hidden": "true" }, e.text);
    document.body.append(g);
    const w = g.offsetWidth, h = g.offsetHeight;
    const x0 = Math.min(Math.max(8, r.left + (r.width - w) / 2), innerWidth - w - 8), y0 = Math.max(60, r.top + (Math.min(r.height, 120) - h) / 2);
    const x1 = t.left + t.width / 2 - w / 2, y1 = t.top + t.height / 2 - h / 2;
    const at = (x, y, k) => `translate(${x}px, ${y}px) scale(${k})`;
    g.animate([
      { opacity: 0, transform: at(x0, y0 + 8, .92) },
      { opacity: 1, transform: at(x0, y0 - 12, 1.03), offset: .16, easing: "linear" },
      { opacity: 1, transform: at(x0, y0 - 14, 1.03), offset: .56, easing: "cubic-bezier(.5,0,.3,1)" },
      { opacity: .9, transform: at(x1, y1, .3), offset: .97 },
      { opacity: 0, transform: at(x1, y1, .25) }], { duration: 2000, fill: "both" })
      .finished.then(() => pulse(e.chip, plus)).catch(() => {}).finally(() => g.remove());
  }

  function wire() {
    $("firstSend").onclick = () => (T.own || !S.info.ai ? answer(false) : toAi());
    autosize($("firstInput")); wireMic("firstMic", "firstInput");
    $("talkSend").onclick = () => send(false);
    $("talkInput").addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(false); }
    });
    $("talkReplyX").onclick = () => setReply(null);
    document.addEventListener("selectionchange", watchSelection);
    $("talkPart").addEventListener("pointerdown", e => { e.preventDefault(); clearTimeout(watchSelection.t); });
    $("talkPart").onclick = replyPart;
    $("talkOlder").onclick = () => older().catch(e => toast(e.message));
    $("talkDown").onclick = toEnd;
    $("talkAll").onclick = () => openMap();
    $("firstLost").onclick = () => { $("firstInput").value = "Я пока не определился"; $("firstSend").onclick(); };
    $("talkWaits").onclick = openWaits; $("mapWaits").onclick = openWaits;
    pane().addEventListener("scroll", () => { if (atEnd()) $("talkDown").hidden = true; }, { passive: true });
    autosize($("talkInput")); wireMic("talkMic", "talkInput");
  }

  return { open, leave, wire, skipAi };
})();
