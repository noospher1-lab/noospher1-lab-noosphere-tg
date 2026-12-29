/* Общий чат: все пишут под никами и видят друг друга, над чатом живая карта.
 * Мысль, которая встала на карту, на глазах вылетает из сообщения к своему ответу.
 * Чужой текст выводится только через textContent. */
"use strict";

const Talk = (() => {
  const T = { v: 0, msgs: new Map(), states: {}, map: null, els: new Map(), older: false, reply: null, closed: false, panels: new Map(), cards: [], card: null, agreeing: null, loop: 0, sending: false, out: [], stuck: false,
    seg: "pos", path: [], spots: [], mine: "waits", names: new Map(), far: new Map(), open: new Set(), top: 0, end: true };
  const list = () => $("talkMsgs"), pane = () => $("talkScroll");
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const people = n => `${n} ${plural(n, "человек", "человека", "человек")}`;
  const whom = n => `${n} ${plural(n, "человека", "человек", "человек")}`;            // переубедил кого
  const num = (n, a, b, c) => `${n} ${plural(n, a, b, c)}`;
  const ids = () => [...T.msgs.keys()];
  // Смайлики Ноосферы: те же слова, что в app/react.py
  const REACT = { yes: "согласен", no: "не согласен", got: "понял вас", half: "отчасти согласен", star: "сильный довод", target: "в точку", bulb: "дошло", think: "надо подумать", doubt: "сомневаюсь", search: "чем докажете", puzzled: "не понял", heart: "от души", laugh: "смешно", wow: "удивлён", sad: "грустно" };
  const TONE = { joke: "шучу", irony: "с иронией", wink: "с намёком", smile: "по-доброму", calm: "спокойно", cool: "уверен", doubt: "сомневаюсь", think: "думаю вслух", bang: "это важно", bolt: "резко", angry: "злюсь", sad: "грустно", cry: "больно", oops: "неловко", delight: "в восторге", wow: "удивлён", heart: "от души", meh: "всё равно" };
  const LIVE = "/static/emoji/";       // в снимке обсуждения пусто: он наружу не ходит
  /** Смайлик. live — живой: пока он грузится или если движение отключено, стоит неподвижный. */
  function em(k, live) {
    const i = el("i", { class: "em em-" + k, "aria-hidden": "true" });
    if (live && !calm() && LIVE) { const g = new Image(); g.alt = ""; g.onload = () => { i.classList.add("live"); i.append(g); }; g.src = LIVE + k + ".webp"; }
    return i;
  }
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
    $("talkQuestion").textContent = S.info.question; $("mineNick").textContent = S.me.nick;
    reset(r);
    if (!r.closed && !store.get("noo-tap")) { store.set("noo-tap", "1"); toast("Нажмите на сообщение, чтобы ответить на него", 6000); }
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
  function leave() {
    T.loop++;
    if (S.screen === "talk") T.fromEnd = atEnd() ? 0 : pane().scrollHeight - pane().scrollTop;
  }

  /** Переключились на другую вкладку: у спрятанного чата прокрутка пропадает, запоминаем её сами. */
  function away() { document.querySelectorAll(".thought").forEach(x => x.remove()); T.end = atEnd(); T.top = pane().scrollTop; }
  function returned() { if (T.end) { $("talkDown").hidden = true; pane().scrollTop = pane().scrollHeight; } else pane().scrollTop = T.top; T.end = false; }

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
    for (const [id, st] of Object.entries(states)) if (st.s === "hidden") T.far.delete(+id);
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
    for (const [id, st] of Object.entries(T.states)) states[id] = { s: st.s, els: st.els, ...(st.mood ? { mood: st.mood } : {}) };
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

  function keepArg(a, chip, up) {
    for (const p of a.prior || []) p.objections.forEach(o => { keepArg(o, chip, a.id); T.els.get(o.id).onto = p.text; });
    T.els.set(a.id, { text: a.text, chip, side: a.side, n: a, up, type: "arg" });
    a.objections.concat(a.examples).forEach(o => keepArg(o, chip, a.id));
  }

  // «Да, хочу сам принимать решения…» в списках зовём просто «Да», если такая позиция одна
  const HEAD = /^(скорее да|скорее нет|да|нет|так|ні|за|против|проти|частично|частково|yes|no)(?:\s*[,.:;—–]\s*(.*)|\s*)$/is;
  const cut = (t, n) => t.length > n ? t.slice(0, n - 2).trim() + "…" : t;
  function nameAll(ps) {
    const heads = new Map(ps.map(p => [p.id, p.undecided ? null : HEAD.exec(p.text)])), n = {};
    for (const h of heads.values()) if (h) n[h[1].toLowerCase()] = (n[h[1].toLowerCase()] || 0) + 1;
    T.names = new Map(ps.map(p => {
      const h = heads.get(p.id);
      return [p.id, p.undecided ? { head: "Пока не определились", rest: "" } : h && n[h[1].toLowerCase()] === 1 ? { head: h[1], rest: h[2] || "" } : { head: p.text, rest: "" }];
    }));
  }
  const short = id => cut((T.names.get(id) || T.els.get(id) && { head: T.els.get(id).text } || { head: "другая позиция" }).head, 40);

  function takeMap(r) {
    T.stuck = !!r.stuck; T.full = !!r.full; T.map = r.map; T.v = r.v; T.closed = r.closed; T.cards = r.cards || [];
    T.els = new Map();
    for (const p of r.map.positions) {
      T.els.set(p.id, { text: p.text, chip: p.id, lost: p.undecided, n: p, type: "pos" });
      for (const a of [...p.for, ...p.against, ...p.if, ...p.examples]) keepArg(a, p.id, p.id);
    }
    for (const p of r.map.proposals) {
      T.els.set(p.id, { text: p.text, chip: "pr", n: p, type: "prop" });
      for (const a of [...p.problem, ...p.for, ...p.against, ...p.if, ...p.examples, ...(p.prior || []).flatMap(x => x.objections)]) keepArg(a, "pr", p.id);
    }
    for (const q of r.map.questions) {
      T.els.set(q.id, { text: q.text, chip: "q", n: q, type: "q" });
      for (const a of [...q.about, ...(q.prior || []).flatMap(x => x.objections)]) keepArg(a, "q", q.id);
    }
    nameAll(r.map.positions);
    $("talkComposer").hidden = r.closed; $("talkClosed").hidden = !r.closed;
    drawMap();
    $("mineN").hidden = !T.cards.length; $("mineN").textContent = T.cards.length;
    if (S.screen === "mine") { drawSeg(); drawWaits(); if (T.mine === "history") loadHistory(); }
    if (!$("qfull").hidden) drawQuestion();
  }

  function reset(r) {
    T.msgs = new Map(r.msgs.map(m => [m.id, m])); T.states = r.states; T.older = r.older;
    takeMap(r);
    list().replaceChildren(...r.msgs.map(view)); group(); drawOut();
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
    const before = counts();
    takeMap(r);
    for (const id of T.msgs.keys()) {
      const a = was[id], b = r.states[id];
      if (!a || !b || a.s !== b.s || a.els.join() !== b.els.join() || askKey(a) !== askKey(b) || offKey(a) !== offKey(b) || moodKey(a) !== moodKey(b)) refresh(id);
      else if (b.els.length || b.s === "pending" && wasStuck !== T.stuck) foot(id);      // формулировка на карте могла смениться
    }
    if (hadCard && hadCard !== (inline() || {}).at && T.msgs.has(hadCard)) foot(hadCard);
    for (const m of fresh) { T.msgs.set(m.id, m); list().append(view(m)); }
    group(); drawOut();
    empty();
    if (stick || fresh.some(m => m.mine)) toEnd(); else if (fresh.length) $("talkDown").hidden = false;
    if (S.screen !== "talkmap") fly(flying, before);
  }

  async function older() {
    const first = ids()[0];
    if (!first || !T.older) return false;
    const r = await api(`/chat?before=${first}`);
    const h = pane().scrollHeight;
    T.msgs = new Map([...r.msgs.map(m => [m.id, m]), ...T.msgs]);
    Object.assign(T.states, r.states); T.older = r.older;
    list().prepend(...r.msgs.map(view)); group();
    $("talkOlder").hidden = !T.older;
    pane().scrollTop += pane().scrollHeight - h;
    return true;
  }

  // --- сообщения --------------------------------------------------------------------

  const node = id => list().querySelector(`[data-id="${id}"]`);
  const atEnd = () => S.screen !== "talk" && T.end || pane().scrollHeight - pane().scrollTop - pane().clientHeight < 80;
  // --- отправка: видно, ушло сообщение или нет. Само повторно ничего не уходит ----------

  function drawOut() {
    const here = new Set([...T.msgs.values()].map(m => m.key).filter(Boolean));
    T.out = T.out.filter(o => !here.has(o.key));       // дошло: теперь оно в чате
    keepOut();
    $("talkOut").replaceChildren(...T.out.map(o => el("div", { class: "tmsg me out" },
      el("div", { class: "bub" }, o.to ? el("div", { class: "quote" }, el("b", null, o.to.nick), el("span", null, o.quote || o.to.text)) : null, el("div", { class: "txt" }, o.text), o.mood ? el("span", { class: "tone" }, em(o.mood), TONE[o.mood]) : null),
      o.st === "sending" ? el("div", { class: "sendst" }, "Отправляется…") : o.st === "sent" ? el("div", { class: "sendst" }, "Отправлено") :
        el("div", { class: "sendst bad" }, el("span", null, "Не отправлено" + (o.why ? ". " + o.why : "")),
          el("button", { type: "button", onclick: () => push(o, false) }, "Отправить ещё раз"),
          el("button", { type: "button", onclick: () => { T.out = T.out.filter(x => x !== o); drawOut(); } }, "Убрать")))));
    empty();
  }

  function keepOut() { Out.save("chat", T.out.filter(o => o.st !== "sent").map(o => ({ key: o.key, text: o.text, to: o.to, quote: o.quote, card: o.card, why: o.why, mood: o.mood }))); }

  async function push(o, force) {
    if (T.sending) return;
    T.sending = true; $("talkSend").disabled = true; $("talkHold").hidden = true;
    o.st = "sending"; o.why = ""; drawOut(); toEnd();
    try {
      const r = await api("/chat", { method: "POST", wait: 45000, body: { text: o.text, key: o.key, parent_id: o.to ? o.to.id : null, quote: o.quote || null, card: o.card || null, mood: o.mood || "", force: !!force } });
      if (r.held) {       // вернуть текст в поле, чтобы человек поправил
        T.out = T.out.filter(x => x !== o); drawOut();
        const input = $("talkInput"), typed = input.value.trim();
        input.value = typed ? o.text + "\n" + typed : o.text; input.dispatchEvent(new Event("input"));
        if (o.to) setReply(o.to, o.quote, o.card);
        if (o.mood) setMood(o.mood);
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

  /** Подряд от одного человека: ник один раз, сообщения ближе друг к другу. */
  function group() {
    let last = null;
    for (const n of list().children) {
      const m = T.msgs.get(+n.dataset.id), own = m && (m.mine ? "me" : m.nick);
      n.classList.toggle("cont", !!own && own === last); last = own;
    }
  }
  function empty() { $("talkEmpty").hidden = T.msgs.size + T.out.length > 0; }

  function view(m) {
    const hidden = (T.states[m.id] || {}).s === "hidden";
    const box = el("div", { class: "tmsg" + (m.mine ? " me" : "") + (hidden ? " gone" : ""), "data-id": m.id },
      el("div", { class: "bub", ...(hidden ? {} : { tabindex: "0", "aria-haspopup": "menu", onclick: e => tapped(e, m), onkeydown: e => { if (e.key === "Enter" && e.target === e.currentTarget) openMenu(m); } }) },
        m.mine ? null : el("b", { class: "from", style: `--h:${hue(m.nick)}` }, m.nick),
        m.reply ? el("button", { class: "quote" + (m.reply.part ? " part" : ""), type: "button", onclick: () => goTo(m.reply.id, m.reply.part && m.reply.text) },
          el("b", null, m.reply.nick), el("span", null, m.reply.text)) : null,
        m.via_ai || m.first ? el("span", { class: "via" }, [m.first && "первый ответ, ещё без чужих мнений", m.via_ai && "собран с ИИ"].filter(Boolean).join(" · ")) : null,
        el("div", { class: "txt" }, hidden ? "Сообщение скрыто." : m.text),
        m.mine && !hidden ? el("span", { class: "tick", "aria-label": "Отправлено" }, "✓") : null),
      el("div", { class: "tfoot" }));
    fillFoot(box.lastChild, m, T.states[m.id]);
    if (!hidden) swipe(box, m);
    return box;
  }

  /** Каждая мысль подписана словом: человеку сразу видно, чем её посчитал ИИ. */
  const KIND = { for: "За", against: "Против", if: "Условие", example: "Пример", problem: "Проблема", about: "К вопросу", false: "Возражение", offpoint: "Возражение", doubt: "Возражение" };
  /** Довод без позиции рядом непонятно за что: тогда называем её. */
  function kindName(e, on) {
    const own = typeof e.chip === "number" ? T.els.get(e.chip) : null;
    if (own && own.lost && e.side === "for") return "Чего не хватает: ";
    if (own && e.side === "for") return on.includes(e.chip) ? "Почему: " : `За «${short(e.chip)}»: `;
    if (own && e.side === "against") return `Против «${short(e.chip)}»: `;
    return kindWord(e);
  }
  const kindWord = e => (e.side ? (e.chip === "pr" && { for: "За предложение", against: "Против предложения" }[e.side] || KIND[e.side]) : e.chip === "q" ? "Вопрос" : e.chip === "pr" ? "Предложение" : "Позиция") + ": ";
  const offKey = st => ((st && st.off) || []).map(o => o.id).join() + "/" + ((st && st.gave) || []).map(o => o.id).join() + "/" + ((st && st.swap) || []).map(o => o.id).join();
  const moodKey = st => st ? [st.mood, st.my, JSON.stringify(st.re || 0)].join() : "";
  const askKey = st => st && st.ask ? st.ask.id + st.ask.stage : "";

  function fillFoot(f, m, st) {
    f.replaceChildren();
    if (!st || st.s === "hidden") return;
    if (st.mood) f.append(el("span", { class: "tone", title: "Интонацию выбрал автор" }, em(st.mood), TONE[st.mood]));
    if (st.re) f.append(el("div", { class: "reacts" }, Object.entries(st.re).sort((a, b) => b[1] - a[1]).map(([k, n]) =>
      el("button", { type: "button", class: "react" + (st.my === k ? " my" : ""), disabled: m.mine || T.closed, "aria-pressed": String(st.my === k), "aria-label": `${REACT[k]}: ${n}`, onclick: () => react(m, k) }, em(k), el("span", null, REACT[k]), el("b", null, n)))));
    const left = (st.gave || []).map(o => o.id), on = st.els.filter(id => T.els.has(id) && !left.includes(id));
    for (const id of on) {
      const e = T.els.get(id);
      f.append(el("button", { class: "onmap", type: "button", onclick: () => openMap(id) },
        el("i", { class: "k " + (e.side || (e.chip === "q" || e.chip === "pr" ? e.chip : "p")) }), el("span", null, el("b", null, kindName(e, on)), e.type === "pos" ? short(id) : e.text)));
    }
    if (st.off && !T.closed) f.append(el("div", { class: "off" }, el("span", null, "Вы сняли с карты. Само сообщение осталось в чате."),
      ...st.off.map(o => el("div", null, el("s", null, o.text), el("button", { type: "button", onclick: e => restore(m.id, o.id, e.target) }, "Вернуть")))));
    if (st.gave) f.append(el("div", { class: "off" }, el("span", null, "Вы больше так не считаете. На карте это видно без вашего ника."),
      ...st.gave.map(o => el("div", null, el("s", null, o.text), T.closed ? null : el("button", { type: "button", onclick: e => keepArgument(o.id, e.target) }, "Вернуть")))));
    for (const x of st.swap || []) f.append(el("div", { class: "off" }, el("span", null, x.how === "reword" ? "Вы сказали точнее, на карте теперь новые слова." : "Вы исправили ИИ, на карте теперь ваши слова."),
      el("div", null, el("s", null, x.was), T.closed ? null : el("button", { type: "button", onclick: e => undoChange(x.id, e.target) }, "Вернуть"))));
    if (st.ask && !T.closed) f.append(askPanel(st.ask));
    const c = inline();
    if (c && c.at === m.id && !st.ask && !T.closed) f.append(cardBox(c));
    if (st.s === "pending") f.append(T.stuck ? el("span", { class: "only" }, m.mine ? "Ещё не разобрано: ИИ сейчас не отвечает. Разберём позже сами, писать заново не нужно." : "Ещё не разобрано") : el("span", { class: "reading" }, "ИИ читает"));
  }

  // --- нажали на сообщение: что с ним можно сделать ------------------------------------

  function tapped(e, m) {
    const s = getSelection();
    if (e.target.closest(".quote") || s && !s.isCollapsed) return;
    openMenu(m);
  }

  function openMenu(m) {
    const st = T.states[m.id], n = node(m.id);
    if (!st || !n || st.s === "hidden") return;
    const on = st.els.filter(id => T.els.has(id) && !(st.gave || []).some(o => o.id === id));
    const item = (text, f, cls) => el("button", { type: "button", role: "menuitem", class: cls || null, onclick: () => { closeMenu(); f(); } }, text);
    const fix = m.mine && st.s === "linked" && !T.closed;
    const box = $("ctxBox");
    const quick = (k, name) => el("button", { type: "button", role: "menuitemcheckbox", "aria-checked": String(st.my === k), onclick: () => { closeMenu(); react(m, k); } }, em(k, true), el("span", null, name));
    box.replaceChildren(...[
      T.closed || m.mine ? null : el("div", { class: "quick" }, quick("yes", "Согласен"), quick("no", "Не согласен"), quick("got", "Понял"),
        st.my && !["yes", "no", "got"].includes(st.my) ? quick(st.my, cap(REACT[st.my])) : el("button", { type: "button", role: "menuitem", onclick: () => { closeMenu(); openReact(m); } }, el("i", { class: "em plus3" }, el("u", null, "•••")), el("span", null, "Ещё"))),
      T.closed ? null : item("Ответить", () => setReply(m)),
      item("Скопировать", async () => { try { await navigator.clipboard.writeText(m.text); toast("Скопировано"); } catch (e) { toast("Не получилось скопировать. Зажмите текст и выделите его."); } }),
      m.mine && !T.closed ? item(st.mood ? "Интонация: " + TONE[st.mood] : "Добавить интонацию", () => openTone(m)) : null,
      fix && on.length ? item("Изменить", () => openChange(m, on)) : null,
      item(m.mine ? "Убрать адрес или контакт" : "Пожаловаться", () => openReport(m), m.mine ? null : "danger"),
      el("span", { class: "num" }, `Сообщение №${m.id}`)].filter(Boolean));
    $("ctx").hidden = false; T.menuAt = pane().scrollTop;
    if (tg && S.screen === "talk") tg.BackButton.show();
    n.classList.add("held");
    const b = n.querySelector(".bub").getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight;
    box.style.left = Math.max(8, Math.min(innerWidth - w - 8, m.mine ? b.right - w : b.left)) + "px";
    box.style.top = (b.bottom + 6 + h < innerHeight - 8 ? Math.max(8, b.bottom + 6) : Math.max(8, Math.min(b.top - h - 6, innerHeight - h - 8))) + "px";
    box.querySelector("button").focus({ preventScroll: true });
  }

  function closeMenu() {
    if ($("ctx").hidden) return false;
    $("ctx").hidden = true; list().querySelectorAll(".held").forEach(n => n.classList.remove("held"));
    if (tg && S.screen === "talk") tg.BackButton.hide();
    return true;
  }

  // --- смайлики: интонация к своей мысли, ответ на чужую ----------------------------------

  const cap = s => s[0].toUpperCase() + s.slice(1);
  const grid = (names, now, pick) => el("div", { class: "emgrid" }, Object.entries(names).map(([k, name]) =>
    el("button", { type: "button", "aria-pressed": String(k === now), onclick: e => pick(k === now ? "" : k, e.currentTarget) }, em(k, true), el("span", null, name))));

  function openReact(m) {
    T.ch = { m, on: [], steps: [] };
    show("change");
    step(() => sheet("Ответить смайликом", grid(REACT, (T.states[m.id] || {}).my, k => { show("talk"); react(m, k || (T.states[m.id] || {}).my); }),
      el("p", { class: "hint" }, "Кто что поставил, никому не видно. Число видят те, кто сам ответил на это сообщение или отметил его.")));
  }

  /** Поставить, а если такой уже стоит — убрать. */
  async function react(m, kind, more) {
    const st = T.states[m.id] || {}, off = !more && st.my === kind;
    try {
      const r = await api("/chat/react", { method: "POST", body: Object.assign({ id: m.id, kind: off ? "" : kind }, more) });
      if (r.pick) { pickThoughts(m, r.pick); return; }
      haptic("success");
      if (S.screen === "change") show("talk");
      if (!off && kind === "yes" && st.s === "pending") toast("Отмечено. ИИ разберёт сообщение, и ваш голос встанет на карту", 3500);
    } catch (e) { toast(e.message, 5000); }
  }

  /** «Согласен», а мыслей в сообщении несколько или согласие спорит с позицией человека: решает он сам. */
  function pickThoughts(m, xs) {
    T.ch = { m, on: [], steps: [] };
    show("change");
    const easy = xs.filter(x => x.sure), one = xs.length === 1;
    const what = x => x.type === "position" ? (x.now ? `Это другая позиция. Сейчас ваша: «${T.names.has(x.now_id) ? short(x.now_id) : cut(x.now, 40)}»` : "Позиция") : x.type === "question" ? "Вопрос, который волнует и вас" : x.type === "proposal" ? "Предложение" :
      x.side === "for" || x.side === "against" ? `Довод ${x.side === "for" ? "за" : "против"} «${short((T.els.get(x.el) || {}).up)}»` : kindWord({ side: x.side }).replace(/: $/, "");
    const next = x => x.type === "position" && !x.now ? react(m, "yes", { el: x.el, sure: true }) : x.sure ? react(m, "yes", { el: x.el }) : step(() => changes(m, x));
    if (one && !xs[0].sure && (xs[0].type !== "position" || xs[0].now)) { step(() => changes(m, xs[0])); return; }
    step(() => sheet("С чем вы согласны?",
      easy.length > 1 ? choice(easy.length === xs.length ? "Со всем" : `Со всеми доводами: ${easy.length}`, easy.length === xs.length ? null : "Ваша позиция останется прежней", () => react(m, "yes", { el: "all" })) : null,
      xs.map(x => choice(x.text, what(x), () => next(x))),
      el("button", { class: "link small", type: "button", onclick: () => react(m, "yes", { el: 0 }) }, "Просто отметить, без карты")));
  }

  function changes(m, x) {
    const go = more => react(m, "yes", Object.assign({ el: x.el, sure: true }, more));
    if (x.type === "position") {
      sheet("Вы передумали?", el("p", { class: "chq" }, el("span", { class: "meta" }, "Сейчас"), x.now, el("span", { class: "meta" }, "Будет"), x.text),
        choice("Да, теперь я здесь", "Вернуть можно: уберите смайлик", () => go()),
        choice("Нет, позиция прежняя", "Останется только смайлик", () => react(m, "yes", { el: 0 })));
      return;
    }
    sheet(x.lost ? "Согласны. Вы определились?" : "Согласны. Что это меняет?", el("p", { class: "chq" }, x.text),
      x.moves.map(p => choice(`Теперь я здесь: «${T.names.has(p.id) ? short(p.id) : cut(p.text, 40)}»`, null, () => go({ to: p.id }))),
      x.mine ? choice("Свой довод снимаю", `«${x.mine.text}». Позиция прежняя`, () => go({ drop: true })) : null,
      choice(x.mine ? "Замечание верное, но мой довод в силе" : "Согласен только с этим", "Позиция прежняя", () => go()));
  }

  function openTone(m) {
    T.ch = { m, on: [], steps: [] };
    show("change");
    const now = m ? (T.states[m.id] || {}).mood : T.mood;
    step(() => sheet("С какой интонацией?", grid(TONE, now, async (k, b) => {
      if (!m) { setMood(k || null); show("talk"); $("talkInput").focus(); return; }
      b.disabled = true;
      try { await api("/chat/tone", { method: "POST", body: { id: m.id, mood: k } }); haptic("success"); show("talk"); if (["joke", "irony"].some(x => x === k || x === now)) toast("ИИ перечитает сообщение с этой интонацией", 4000); }
      catch (e) { b.disabled = false; toast(e.message, 5000); }
    }), el("p", { class: "hint" }, "Интонацию видят все, и ИИ тоже: «шучу» он не примет за довод. Нажмите ещё раз, чтобы убрать.")));
  }

  function setMood(k) {
    T.mood = k;
    $("talkTone").hidden = !k; $("talkMood").classList.toggle("on", !!k);
    if (k) $("talkToneName").replaceChildren(em(k, true), "Интонация: " + TONE[k]);
  }

  // --- «Изменить»: почему мысль больше не такая, говорит сам человек -----------------------

  function openChange(m, on) {
    T.ch = { m, on, key: newKey(), steps: [] };
    show("change"); track("change");
    step(on.length > 1 ? pickThought : () => reasons(on[0]));
  }

  function step(f) { T.ch.steps.push(f); f(); }
  function changeUp() {
    if (!T.ch || T.ch.steps.length < 2) return false;
    T.ch.steps.pop(); T.ch.steps[T.ch.steps.length - 1](); return true;
  }

  function sheet(title, ...kids) {
    $("chTitle").textContent = title;
    $("chBody").replaceChildren(...kids.flat().filter(Boolean),
      ...(T.ch.steps.length > 1 ? [el("button", { class: "link small", type: "button", onclick: changeUp }, "Назад")] : []));
    $("change").scrollTop = 0;
  }
  const choice = (name, about, f) => el("button", { class: "arow", type: "button", onclick: f }, el("p", null, el("b", null, name)), about ? el("span", { class: "meta" }, about) : null);
  const quoted = id => el("p", { class: "chq" }, T.els.get(id).text);

  function pickThought() {
    sheet("Что изменить?", T.ch.on.map(id => choice(T.els.get(id).text, null, () => step(() => reasons(id)))));
  }

  function reasons(id) {
    const e = T.els.get(id);
    if (!e) { toast("Этой мысли на карте уже нет."); show("talk"); return; }
    if (e.type === "pos") {
      sheet("Изменить позицию", quoted(id),
        choice("ИИ понял неправильно", "Я такого не говорил", () => step(() => pickPosition(id, "wrong"))),
        choice("Я передумал", "Раньше так считал, теперь иначе", () => step(() => pickPosition(id, "moved"))));
      return;
    }
    sheet("Изменить", quoted(id),
      choice("ИИ понял неправильно", "Я такого не говорил. Напишу, как правильно", () => step(() => words(id, "wrong"))),
      e.type === "q" ? null : choice(e.type === "prop" ? "Больше этого не предлагаю" : "Больше так не считаю", e.type === "prop" ? "Предложение останется на карте с пометкой" : "Говорил, но этот довод больше не защищаю", () => step(() => dropIt(id))),
      choice("Скажу точнее", "Мысль та же, слова были неудачные", () => step(() => words(id, "reword"))));
  }

  async function sendChange(body, btns, said) {
    btns.forEach(b => { b.disabled = true; });
    try {
      const r = await api("/chat/change", { method: "POST", wait: 45000, body: Object.assign({ msg: T.ch.m.id }, body) });
      if (r.held) return r.held;
      haptic("success"); show("talk"); toast(said, 4500); return null;
    } catch (e) { toast(e.message, 5000); return null; }
    finally { btns.forEach(b => { b.disabled = false; }); }
  }

  function pickPosition(id, how) {
    const ps = T.map.positions.filter(p => p.id !== id);
    sheet(how === "moved" ? "Что вы думаете теперь?" : "Как правильно?", how === "moved" ? el("p", { class: "hint" }, "Потом бот спросит почему. Ответ можно пропустить.") : null,
      ps.map(p => choice(p.undecided ? "Пока не определился" : p.text, null, e => sendChange({ el: id, how, to: p.id }, [e.currentTarget], how === "moved" ? "Позиция изменена" : "Исправлено"))),
      how === "wrong" ? choice("Просто убрать с карты", "Сообщение останется в чате", () => { show("talk"); detach(T.ch.m.id, id); }) : null,
      el("p", { class: "hint" }, "Вашего варианта нет? Напишите его в чат обычным сообщением."));
  }

  function dropIt(id) {
    const e = T.els.get(id), xs = [...(e.n.objections || []), ...(e.n.against || [])].filter(o => o.people);
    const go = by => ev => sendChange({ el: id, how: "drop", by }, [ev.currentTarget], "Готово. Вернуть можно под сообщением");
    sheet(xs.length ? "Что вас убедило?" : "Снять довод?", quoted(id),
      xs.map(o => choice(o.text, null, go(o.id))),
      choice(xs.length ? "Другое" : "Да, больше так не считаю", "На карте будет число, без вашего ника", go(null)));
  }

  function words(id, how) {
    const e = T.els.get(id), wrong = how === "wrong", ch = T.ch;
    const t = el("textarea", { rows: 3, maxlength: 160, id: "chText", "aria-label": wrong ? "Как правильно" : "Новые слова" });
    t.value = ch.text && ch.textFor === id + how ? ch.text : e.text;
    const left = el("span", { class: "meta" }), holdBox = el("div", { class: "holdbox", id: "chHold", hidden: true });
    const upd = () => { ch.text = t.value; ch.textFor = id + how; left.textContent = `Осталось знаков: ${160 - t.value.length}`; };
    t.addEventListener("input", upd); upd();
    let to = "same";
    const own = typeof e.chip === "number" && e.up === e.chip ? e.chip : null;
    const now = e.type === "prop" ? "Предложение" : e.type === "q" ? "Вопрос" : own && e.side === "for" ? `За «${short(own)}»` : own && e.side === "against" ? `Против «${short(own)}»` : kindWord(e).replace(/: $/, "");
    const spots = [["same", now], ...T.map.positions.filter(p => !p.undecided && !(p.id === own && e.side === "for")).slice(0, 5).map(p => [{ position: p.id }, `За «${short(p.id)}»`]),
      ...(e.type === "q" ? [] : [["question", "Вопрос"]]), ...(e.type === "prop" ? [] : [["proposal", "Предложение"]])];
    const chips = spots.map(([v, name]) => { const b = el("button", { type: "button", "aria-pressed": String(v === to) }, name); b.onclick = () => { to = v; chips.forEach(c => c.setAttribute("aria-pressed", String(c === b))); }; return b; });
    const ok = el("button", { class: "primary", type: "button" }, wrong ? "Исправить" : "Отправить в чат");
    const go = async force => {
      if (!t.value.trim()) { t.focus(); return; }
      holdBox.hidden = true; ok.textContent = "Проверяю…";
      const held = await sendChange({ el: id, how, text: t.value.trim(), to, key: ch.key, force: !!force }, [ok], wrong ? "На карте теперь ваши слова" : "Отправлено. На карте новые слова");
      ok.textContent = wrong ? "Исправить" : "Отправить в чат";
      if (held) { hold(held, "chHold", "chText", go); holdBox.scrollIntoView({ block: "nearest" }); }
    };
    ok.onclick = () => go(false);
    const answered = [...(e.n.objections || []), ...(e.n.against || []), ...(e.n.about || [])].length;
    sheet(wrong ? "Как правильно?" : "Скажите точнее", wrong ? null : el("p", { class: "hint" }, "Старое сообщение останется в чате, новое встанет рядом с ним."),
      t, left, wrong ? el("div", null, el("h2", null, "Куда это на карте"), el("div", { class: "chips" }, chips)) : null, holdBox, ok,
      wrong ? el("button", { class: "secondary", type: "button", onclick: () => { show("talk"); detach(ch.m.id, id); } }, "Просто убрать с карты") : null,
      answered ? el("p", { class: "hint" }, "На прежние слова уже ответили. Мы спросим этих людей, подходит ли их ответ к новым.") : null);
    autosize(t);
  }

  async function undoChange(id, btn) {
    btn.disabled = true;
    try { await api("/chat/change", { method: "POST", body: { how: "undo", id } }); toast("Вернули как было"); } catch (e) { btn.disabled = false; toast(e.message); }
  }

  /** Потянул сообщение влево — ответить, как в Телеграме. */
  function swipe(box, m) {
    let x0 = null, y0 = 0, dx = 0;
    const end = () => {
      if (x0 === null) return;
      x0 = null; box.style.transform = "";
      if (dx < -54) { haptic("success"); setReply(m); }
    };
    box.addEventListener("touchstart", e => { x0 = T.closed || e.touches.length !== 1 ? null : e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; }, { passive: true });
    box.addEventListener("touchmove", e => {
      if (x0 === null) return;
      const x = e.touches[0].clientX - x0, y = e.touches[0].clientY - y0;
      if (dx === 0 && Math.abs(y) > 10 && Math.abs(y) > Math.abs(x)) { x0 = null; return; }
      if (x < -12 || dx) { dx = Math.min(0, x); box.style.transform = `translateX(${Math.max(-72, dx)}px)`; }
    }, { passive: true });
    box.addEventListener("touchend", end); box.addEventListener("touchcancel", () => { dx = 0; end(); });
  }

  // --- «Пожаловаться»: причины списком, как в Телеграме ----------------------------------------
  // Сама жалоба ничего не убирает. Адрес и контакты бот перепроверяет и скрывает сразу, остальное решает организатор.

  function openReport(m) {
    T.ch = { m, on: [], steps: [] };
    show("change");
    step(m.mine ? personal : pickReason);
  }

  const about = () => el("p", { class: "chq" }, cut(T.ch.m.text, 160));

  function pickReason() {
    const say = (reason, name) => choice(name, null, e => sendReport({ reason }, [e.currentTarget]));
    sheet("Пожаловаться", about(),
      choice("Адрес, телефон или контакт", "Бот проверит сразу и скроет", () => step(personal)),
      say("insult", "Оскорбление"), say("threat", "Угроза или призыв к насилию"), say("spam", "Спам или реклама"),
      choice("Другое", "Напишу, что не так", () => step(otherReason)),
      el("p", { class: "hint" }, "Кто пожаловался, никому не показываем."));
  }

  function personal() {
    const ok = el("button", { class: "primary", type: "button" }, "Проверить и скрыть");
    ok.onclick = () => { ok.textContent = "Проверяю…"; sendReport({ reason: "private" }, [ok]).finally(() => { ok.textContent = "Проверить и скрыть"; }); };
    sheet(T.ch.m.mine ? "Убрать адрес или контакт" : "Адрес, телефон или контакт", about(),
      el("p", null, "Бот перечитает сообщение. Если в нём адрес, телефон, чей-то аккаунт или имя частного человека, он скроет его от всех."), ok);
  }

  function otherReason() {
    const t = el("textarea", { rows: 3, maxlength: 300, id: "chText", "aria-label": "Что не так", placeholder: "Что не так с этим сообщением?" });
    const ok = el("button", { class: "primary", type: "button" }, "Отправить");
    ok.onclick = () => t.value.trim() ? sendReport({ reason: "other", note: t.value.trim() }, [ok]) : t.focus();
    sheet("Что не так?", about(), t, ok);
    autosize(t);
  }

  async function sendReport(body, btns) {
    btns.forEach(b => { b.disabled = true; });
    const ch = T.ch;
    try {
      const { verdict } = await api("/chat/flag", { method: "POST", wait: 60000, body: Object.assign({ id: ch.m.id }, body) });
      const said = { private: "Да, личное. Сообщение скрыто от всех.", none: "Проверили: адреса и контактов не нашли.", wait: "Проверка сейчас не отвечает. Организатору написали.", sent: "Спасибо. Организатор получит жалобу и решит, скрывать ли сообщение." }[verdict];
      if (T.ch === ch && S.screen === "change") show("talk");
      toast(said, 5000);
    } catch (e) { toast(e.message, 5000); }
    finally { btns.forEach(b => { b.disabled = false; }); }
  }

  async function keepArgument(id, btn) {
    btn.disabled = true;
    try { await api("/chat/keep", { method: "POST", body: { el: id } }); toast("Довод снова ваш"); } catch (e) { btn.disabled = false; toast(e.message); }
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
    if (!T.panels.has(key)) T.panels.set(key, a.stage === "ask" ? askMoved(a) : a.stage === "where" ? askWhere(a) : a.stage === "read" ? askRead(a) : askWhy(a, key));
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
      el("p", null, `Было: «${T.names.has(a.from_id) ? short(a.from_id) : a.from}». Теперь: «${T.names.has(a.to_id) ? short(a.to_id) : a.to}»?`),
      el("div", { class: "acts" },
        el("button", { class: "primary", type: "button", onclick: () => go(true) }, "Да, передумал(а)"),
        el("button", { class: "secondary", type: "button", onclick: () => go(false) }, "Нет, позиция прежняя")),
      el("p", { class: "only" }, "Этот вопрос видите только вы. Пока вы не ответили, позиция прежняя."));
    return box;
  }

  /** Бот не решает за человека, где он стоит: спрашивает. */
  function askWhere(a) {
    const box = el("div", { class: "ask" }), name = id => T.names.has(id) ? short(id) : a.to;
    const go = to => answerAsk("/chat/guess", { id: a.id, to }, box);
    const b = (cls, text, fn) => el("button", { class: cls, type: "button", onclick: fn }, text);
    const all = () => [...(T.map ? T.map.positions : [])].filter(p => !p.undecided && p.id !== a.to_id).sort((x, y) => y.people - x.people).map(p => b("secondary", p.text, () => go(p.id)));
    const rest = () => [b("secondary", "Пока не определился", () => go("undecided")), b("secondary", "Пропустить", () => go(null))];
    const acts = el("div", { class: "acts" });
    if (a.to_id) {
      box.append(el("b", null, "Это ваша позиция?"), el("p", null, `«${a.own ? a.to : name(a.to_id)}»`));
      if (a.own) box.append(el("p", { class: "only" }, "Похоже на ваши слова, но мы не уверены, что это одно и то же."));
      acts.append(b("primary", "Да, это моя позиция", () => go(a.to_id)));
      if (a.own) acts.append(b("secondary", `Нет, моя: «${a.own}»`, () => go("own")));
      acts.append(b("secondary", a.own ? "Ни та, ни другая" : "Нет, другая", () => { box.querySelectorAll(":scope > p:not(:last-child)").forEach(p => p.remove()); box.firstChild.textContent = "Какая у вас позиция?"; acts.replaceChildren(...all(), ...rest()); }), b("secondary", "Пропустить", () => go(null)));
    } else {
      box.append(el("b", null, "Какая у вас позиция?"), el("p", null, "Вашу мысль мы записали, а что вы сами отвечаете на вопрос, из неё не понять."));
      acts.append(...all(), ...rest());
    }
    box.append(acts, el("p", { class: "only" }, "Этот вопрос видите только вы. Пока вы не ответили, ни в чьих сторонниках вас нет."));
    return box;
  }

  function askRead(a) {
    const box = el("div", { class: "ask" });
    const go = async yes => { if (await answerAsk("/chat/guess", { id: a.id, yes }, box) && !yes) toast("На карту не поставили. Можно написать это другими словами.", 5000); };
    const kind = KIND[a.side] || (a.type === "question" ? "Вопрос" : a.type === "proposal" ? "Предложение" : "Мысль");
    box.append(el("b", null, "Мы верно вас поняли?"), el("p", null, `${kind}: «${a.to}»`), ...(a.up ? [el("p", { class: "only" }, `К мысли: «${cut(a.up, 80)}»`)] : []),
      el("div", { class: "acts" }, el("button", { class: "primary", type: "button", onclick: () => go(true) }, "Да, верно"),
        el("button", { class: "secondary", type: "button", onclick: () => go(false) }, "Нет, не так")),
      el("p", { class: "only" }, "Этот вопрос видите только вы. Пока вы не ответили, этой мысли на карте нет."));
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
    // возвращается к прежнему мнению: напомнить, что его тогда увело
    const back = a.before ? ["Нашёл ответ на этот довод", "Этот довод меня больше не убеждает"].map(x => el("button", { class: "pill", type: "button", onclick: () => { t.value = x; t.dispatchEvent(new Event("input")); } }, x)) : [];
    const here = T.names.has(a.to_id) ? short(a.to_id) : a.to;
    box.append(...[el("b", null, a.before ? `Вы вернулись к «${here}». Что изменилось?` : `Вы теперь здесь: «${here}». Что изменило ваше мнение?`),
      a.before ? el("div", { class: "chq" }, el("span", { class: "meta" }, a.before.hour ? `${day(a.before.hour)} вас переубедил довод` : "Раньше вас переубедил довод"), el("p", null, a.before.text)) : null, ...back,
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
        el("div", { class: "acts" }, ...c.moves.map(p => btn("secondary", `Да, теперь я здесь: «${short(p.id)}»`, () => cardAct({ id: c.id, act: "agree", to: p.id }, box))),
          c.mine ? btn("secondary", `Позиция прежняя, но свой довод «${c.mine.text}» снимаю`, () => cardAct({ id: c.id, act: "agree", drop: true }, box)) : null,
          btn("primary", c.mine ? "Замечание верное, но мой довод в силе" : "Нет, согласен только с этим", () => cardAct({ id: c.id, act: "agree" }, box)),
          btn("link small", "Назад", () => { T.agreeing = null; redraw(c); })));
      return box;
    }
    if (c.kind === "fix") {
      box.append(el("b", null, "Исправить вашу мысль на карте?"),
        el("div", { class: "chq" }, el("span", { class: "meta" }, "Сейчас"), el("s", null, c.was), el("span", { class: "meta" }, "Будет"), el("p", null, c.now)),
        el("div", { class: "acts two" },
          btn("primary", "Да, исправить", async () => { if (await cardAct({ id: c.id, act: "fix" }, box)) toast("На карте теперь новые слова"); }),
          btn("secondary", "Нет, оставить", () => cardAct({ id: c.id, act: "skip" }, box))),
        el("p", { class: "only" }, "Это видите только вы. Пока вы не решили, на карте прежние слова."));
      return box;
    }
    if (c.kind === "still") {
      box.append(...[el("b", null, `${c.msg.nick} уточнил свои слова. Ваш ответ ещё подходит?`),
        el("div", { class: "chq" }, el("span", { class: "meta" }, "Было"), el("s", null, c.was), el("span", { class: "meta" }, "Стало"), el("p", null, c.now)),
        el("div", { class: "yours" }, el("b", null, "Вы ответили"), el("span", null, c.text)),
        el("div", { class: "acts two" },
          c.fits ? btn("primary", "Да, подходит", () => cardAct({ id: c.id, act: "fits" }, box)) : null,
          btn(c.fits ? "secondary" : "primary", "Отвечу иначе", () => { show("talk"); setReply(T.msgs.get(c.msg.id) || c.msg, null, c.id); }),
          btn("secondary", "Уже не подходит", async () => { if (await cardAct({ id: c.id, act: "unfit" }, box)) toast("Ваш ответ снят с карты. Сообщение осталось в чате."); }),
          btn("secondary", "Пропустить", () => cardAct({ id: c.id, act: "skip" }, box))),
        el("p", { class: "only" }, "Это видите только вы. Пока вы не решили, ответ лежит на карте отдельно, в «Ответах на прежние слова».")]);
      return box;
    }
    if (c.kind === "whynot" || c.kind === "which") {
      const which = c.kind === "which", half = (T.states[c.msg.id] || {}).my === "half";
      box.append(...[el("b", null, which ? "Вы согласились. С чем именно?" : half ? "Вы согласны отчасти. С чем нет?" : "Вы не согласны. Почему?"),
        S.screen === "mine" ? el("button", { class: "quote", type: "button", onclick: () => goTo(c.msg.id) }, el("b", null, c.msg.nick), el("span", null, c.msg.text)) : null,
        el("div", { class: "acts two" },
          which ? btn("primary", "Выбрать", () => react(T.msgs.get(c.msg.id) || c.msg, "yes", {})) : btn("primary", "Ответить", () => { show("talk"); setReply(T.msgs.get(c.msg.id) || c.msg, null, c.id); }),
          btn("secondary", "Пропустить", () => cardAct({ id: c.id, act: "skip" }, box))),
        el("p", { class: "only" }, which ? "В сообщении несколько мыслей. Без вас на карту ничего не добавим." : "Это видите только вы. Ответ уйдёт в общий чат и встанет на карту. Можно не отвечать.")].filter(Boolean));
      return box;
    }
    const title = { against: c.side ? `Довод за «${cut(c.side, 40)}». Что вы скажете?` : c.yours ? "Здесь вы расходитесь. Что вы ответите?" : `${c.msg.nick} думает иначе. Что вы ответите?`, question: "На это пока никто не ответил. Может быть, вы?", why: c.lost ? "Что вам нужно узнать, чтобы решить?" : "Почему вы так думаете?", reply: `${c.msg.nick} ${T.els.get(c.el)?.type === "q" ? "спрашивает вас" : "отвечает вам"}` }[c.kind];
    box.append(...[el("b", null, title),
      c.yours ? el("div", { class: "yours" }, el("b", null, "Вы"), el("span", null, c.yours)) : null,
      c.kind === "why" ? el("p", null, c.lost ? "Вы пока не определились, и это нормально. Ваш вопрос встанет на карту, и другие смогут на него ответить." : `Ваша позиция: «${c.text}». Причину вы пока не назвали.`) : null,
      c.kind === "why" ? null : el("button", { class: "quote", type: "button", onclick: () => goTo(c.msg.id) },
        el("b", null, c.msg.nick), el("span", null, c.kind === "reply" ? c.msg.text : c.text)),
      c.answers.length ? el("details", null, el("summary", null, `На это уже ответили: ${c.answers.length}`), c.answers.map(a => el("p", null, a))) : null,
      el("div", { class: "acts two" },
        btn("primary", "Ответить", () => { show("talk"); setReply(T.msgs.get(c.msg.id) || c.msg, null, c.id); }),
        c.agree ? btn("secondary", "Согласен", () => { T.agreeing = c.id; if (c.moves.length || c.mine) redraw(c); else cardAct({ id: c.id, act: "agree" }, box); }) : null,
        c.status === "new" ? btn("secondary", "Подумаю", async () => { if (await cardAct({ id: c.id, act: "later" }, box)) toast("Отложено. Лежит во вкладке «Моё», срока нет."); }) : null,
        btn("secondary", "Пропустить", () => cardAct({ id: c.id, act: "skip" }, box))),
      c.kind === "reply" ? null : el("p", { class: "only" }, c.kind === "why" ? "Вопрос видите только вы. Ответ уйдёт в общий чат." : "Эту карточку видите только вы. Ответ уйдёт в общий чат.")].filter(Boolean));
    return box;
  }

  function redraw(c) { if (S.screen === "mine") drawWaits(); else if (c.at) foot(c.at); }

  // --- вкладка «Моё» --------------------------------------------------------------------

  const seg = (box, items, now, pick) => box.replaceChildren(...items.map(([id, name, n]) =>
    el("button", { type: "button", role: "tab", "aria-selected": String(id === now), onclick: () => pick(id) }, name, n ? el("b", null, n) : null)));

  function drawSeg() {
    seg($("mineSeg"), [["waits", "Ждут ответа", T.cards.length], ["history", "Моя история", 0]], T.mine, x => { T.mine = x; openMine(); });
    $("waits").hidden = T.mine !== "waits"; $("history").hidden = T.mine !== "history";
  }

  function openMine(which) {
    if (which) T.mine = which;
    show("mine"); drawSeg(); track(T.mine);
    if (T.mine === "waits") { drawWaits(); loadMore(); } else loadHistory();
  }

  function drawWaits() {
    // человек сейчас пишет или выбирает — карточки пересобираются, но место на экране остаётся
    $("waitsBody").replaceChildren(...(T.cards.length ? [...T.cards].reverse().map(cardBox) : [el("div", { class: "blank" }, el("b", null, "Никто не ждёт вашего ответа"),
      el("span", null, "Когда вам ответят или возразят, это появится здесь. Срока на ответ нет."))]));
  }

  /** Сами приносим по одному, но всё остальное человек может взять сам. */
  async function loadMore() {
    const box = $("waitsMore");
    if (T.closed) { box.replaceChildren(); return; }
    try {
      const { more, undecided } = await api("/chat/more");
      if (S.screen !== "mine") return;
      box.replaceChildren(...(more.length ? [el("h2", null, undecided ? "Доводы, чтобы определиться" : "Что говорит другая сторона"),
        el("p", { class: "hint" }, "На эти доводы ещё никто не ответил. Можно взять любой.")] : []),
        ...more.map(x => {
          const row = el("div", { class: "morerow" }, el("div", null, el("p", null, x.text), el("span", { class: "meta" }, `${x.nick} · ${people(x.people)}`)));
          row.append(el("button", { class: "secondary", type: "button", onclick: async () => {
            const r = await cardAct({ act: "take", el: x.el }, row);
            if (r) { row.remove(); show("talk"); setReply(T.msgs.get(r.card.msg.id) || r.card.msg, null, r.card.id); }
          } }, "Ответить"));
          return row;
        }));
    } catch (e) { toast(e.message); }
  }

  const day = hour => hour ? new Date(hour * 3600000).toLocaleDateString("ru-RU", { day: "numeric", month: "long" }) : "";

  async function loadHistory() {
    let h;
    try { h = await api("/chat/mine"); } catch (e) { toast(e.message); return; }
    if (S.screen !== "mine" || T.mine !== "history") return;
    const by = c => c.by_text ? el("button", { class: "hby", type: "button", disabled: !T.els.has(c.by), onclick: () => openMap(c.by) }, el("span", null, "Убедил довод"), c.by_text) : null;
    const name = (id, text) => T.names.has(id) ? short(id) : cut(text, 60);
    const change = c => el("article", { class: "hcard" },
      el("div", { class: "hway" }, ...(c.kind === "drop" ? [el("b", null, "Довод снят, позиция прежняя")] : c.kind === "chose" ? [el("b", null, "Определились: " + name(c.to, c.to_text))] :
        [el("s", null, name(c.from, c.from_text)), el("i", { "aria-label": "стало" }, "→"), el("b", null, name(c.to, c.to_text))]), el("time", null, day(c.hour))),
      c.kind === "drop" ? el("p", null, c.text) : null, by(c), c.reason ? el("p", { class: "hwhy" }, `Ваши слова: «${c.reason}»`) : null);
    const state = a => !a.hits ? "никто не возразил" : num(a.hits, "возражение", "возражения", "возражений") + ", " + (a.answered === a.hits ? "вы ответили" : a.answered ? `ответили на ${a.answered}` : "вы не ответили");
    $("history").replaceChildren(...[
      el("p", { class: "hint" }, "Это видите только вы."),
      el("h2", null, "Где вы передумали"),
      ...(h.changes.length ? h.changes.map(change) : [el("p", { class: "empty" }, "Пока нигде. Если чей-то довод вас убедит, здесь останется, что вы думали раньше и почему передумали.")]),
      el("h2", null, "Ваши доводы"),
      ...(h.args.length ? h.args.map(a => el("button", { class: "arow", type: "button", onclick: () => openMap(a.el) }, el("p", null, a.text),
        el("span", { class: "meta" + (a.hits > a.answered ? " warn" : "") }, state(a)))) : [el("p", { class: "empty" }, "Вы пока не назвали причин.")]),
      h.won ? el("p", { class: "hwon" }, "Ваши доводы переубедили ", el("b", null, whom(h.won))) : null].filter(Boolean));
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
    const o = { key: newKey(), text, to: m ? { id: m.id, nick: m.mine ? "вы" : m.nick, text: m.text.slice(0, 140) } : null, quote: T.quote, card: T.card, mood: T.mood || "" };
    T.out.push(o); setMood(null);
    input.value = ""; input.dispatchEvent(new Event("input")); setReply(null);
    push(o, force);
  }

  function hold(h, boxId, inputId, again) {
    haptic("warning");
    const box = $(boxId), input = $(inputId);
    box.replaceChildren(...[
      el("b", null, h.kind === "privacy" ? "Это не отправить: адреса, контакты и личное в чат не пишем" : h.again ? "Проверили ещё раз: это всё-таки оскорбление" : "Это не отправить: здесь оскорбление человека"),
      h.why ? el("p", null, h.why) : null,
      h.kind === "privacy" ? el("p", null, h.fix ? "Сообщения в чате не удаляются, поэтому личное лучше обобщить. Например, так:" : "Сообщения в чате не удаляются. Уберите личное и отправьте снова.") : null,
      h.fix ? el("p", { class: "fix" }, h.fix) : null,
      el("div", { class: "acts" },
        h.fix ? el("button", { class: "primary", type: "button", onclick: () => {
          track("hold_fix"); input.value = h.fix; input.dispatchEvent(new Event("input")); again(true);
        } }, "Отправить так") : null,
        el("button", { class: "secondary", type: "button", onclick: () => { track("hold_self"); box.hidden = true; input.focus(); } }, "Поправлю сам")),
      h.kind === "insult" ? (h.again ? null : el("button", { class: "link small", type: "button", onclick: e => { track("hold_wrong"); e.target.replaceWith(el("span", { class: "only" }, "Проверяем ещё раз…")); again(true); } }, "Бот ошибся, проверить ещё раз")) :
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

  // --- карта: обзор, а вглубь — по нажатию -----------------------------------------------

  function counts() {
    const c = {};
    if (!T.map) return c;
    for (const p of T.map.positions) c[p.id] = p.people;
    c.pr = T.map.proposals.length; c.q = T.map.questions.length;
    return c;
  }

  /** Открыть карту: целиком или сразу страницу одной мысли. Назад — по её же ветке. */
  function openMap(id) {
    if (typeof id === "number" && T.els.has(id)) {
      const path = [];
      for (let x = id; x; x = T.els.get(x).up) path.unshift(x);
      T.path = path; T.spots = []; T.seg = { pr: "prop", q: "q" }[T.els.get(id).chip] || "pos";
    }
    show("talkmap"); drawMap(); $("talkmap").scrollTop = 0; unseen(false); track("map");
  }

  function into(id) { T.spots[T.path.length] = $("talkmap").scrollTop; T.path.push(id); drawMap(); $("talkmap").scrollTop = 0; }

  /** Кнопка «назад»: на шаг выше по карте, потом в чат. */
  function up() {
    if (S.screen === "talkmap" && T.path.length) { T.path.pop(); drawMap(); $("talkmap").scrollTop = T.spots[T.path.length] || 0; }
    else show("talk");
  }

  const WHAT = { false: "Возражение: это не так", offpoint: "Возражение: не относится к делу" };
  /** Кто-то отказался от довода: сколько людей и где они теперь. Кто именно, не пишем. */
  const gave = x => (x.gave || []).map(g => el("span", { class: "gave" },
    `${g.won ? plural(g.n, "Переубеждён", "Переубеждены", "Переубеждены") : g.to ? plural(g.n, "Передумал", "Передумали", "Передумали") : plural(g.n, "Отказался", "Отказались", "Отказались")}: ${g.n}` +
    (g.to ? `, теперь «${short(g.to)}»` : typeof (T.els.get(x.id) || {}).chip === "number" ? ", позиция прежняя" : "")));
  const moves = p => [...p.came.map(x => `${plural(x.n, "Пришёл", "Пришли", "Пришли")} ${x.n} из «${short(x.id)}»`),
    ...p.left.map(x => `${plural(x.n, "Ушёл", "Ушли", "Ушли")} ${x.n} в «${short(x.id)}»`)];

  /** Возражает против позиции, хотя сам в ней. Только число. */
  const inside = a => !a.inside ? "" : `, ${a.inside === a.people ? "" : `из них ${a.inside} — `}позиция «${short(T.els.get(a.id).chip)}»`;

  /** «Доводы: 4 за, 2 против». */
  const tally = p => {
    const xs = [["за", p.for], ["против", p.against], ["с условием", p.if]].filter(x => x[1].length).map(x => `${x[1].length} ${x[0]}`);
    return xs.length ? "Доводы: " + xs.join(", ") : "Причин пока не назвали";
  };

  function meta(a) {
    const parts = [a.people ? people(a.people) + inside(a) : null, a.objections && a.objections.length ? num(a.objections.length, "возражение", "возражения", "возражений") : null, a.own ? "слова автора" : null,
      a.examples && a.examples.length ? num(a.examples.length, "пример", "примера", "примеров") : null].filter(Boolean);
    return [parts.length ? el("span", { class: "meta" }, parts.join(" · ")) : null, a.convinced ? el("span", { class: "conv" }, `Переубедил ${whom(a.convinced)}`) : null];
  }

  const row = a => el("button", { class: "arow" + (a.people ? "" : " empty"), type: "button", "data-el": a.id, onclick: () => into(a.id) },
    WHAT[a.side] ? el("span", { class: "what" }, WHAT[a.side]) : null, el("p", null, a.text), ...gave(a), ...meta(a));

  function part(xs, title, cls) {
    return xs && xs.length ? el("div", { class: "part " + (cls || "") }, el("h2", null, title, el("b", null, xs.length)), ...more(xs, row, "part-" + title)) : null;
  }

  /** Длинный список: сначала главное, остальное по кнопке. Раскрытое остаётся раскрытым, пока человек на этой странице. */
  function more(xs, draw, key, first = 10) {
    const k = `${T.path[T.path.length - 1] || T.seg}:${key}`;
    if (xs.length <= first + 2 || T.open.has(k)) return xs.map(draw);
    return [...xs.slice(0, first).map(draw), el("button", { class: "link more", type: "button", onclick: () => { T.open.add(k); drawMap(); } }, `Показать ещё ${xs.length - first}`)];
  }

  /** Слова людей из сообщений, которых нет на телефоне: чат загружен не весь. */
  async function fetchFar(ids, id) {
    const need = ids.filter(i => !T.msgs.has(i) && !T.far.has(i));
    if (!need.length) return;
    try { for (const m of (await api(`/chat?ids=${need.join()}`)).msgs) T.far.set(m.id, m); } catch (e) { return; }
    if (S.screen === "talkmap" && T.path[T.path.length - 1] === id && need.some(i => T.far.has(i))) drawMap();
  }

  function drawMap() {
    if (S.screen !== "talkmap") { $("talkmapBody").replaceChildren(); return; }
    while (T.path.length && !T.els.has(T.path[T.path.length - 1])) T.path.pop();        // мысль сняли с карты
    const box = $("talkmap"), at = box.scrollTop, id = T.path[T.path.length - 1];
    $("mapHead").replaceChildren(); $("mapHead").className = id ? "deep" : "segs";
    if (id) page(id); else overview();
    box.scrollTop = at;
  }

  function overview() {
    const m = T.map, body = $("talkmapBody");
    seg($("mapHead"), [["pos", "Позиции", 0], ["q", "Вопросы", m.questions.length], ["prop", "Предложения", m.proposals.length]], T.seg,
      x => { T.seg = x; drawMap(); $("talkmap").scrollTop = 0; });
    const blank = (b, t) => el("div", { class: "blank" }, el("b", null, b), el("span", null, t));
    if (T.seg === "q") {
      body.replaceChildren(...(m.questions.length ? more(m.questions, q => el("button", { class: "arow", type: "button", "data-el": q.id, onclick: () => into(q.id) }, el("p", null, q.text), asked(q),
        qmeta(q)), "all", 30) :
        [blank("Открытых вопросов нет", "Спросите в чате о том, чего не хватает, чтобы решить. Вопрос появится здесь.")]));
      return;
    }
    if (T.seg === "prop") {
      const n = (xs, a, b, c) => xs.length ? num(xs.length, a, b, c) : null;
      body.replaceChildren(...(m.proposals.length ? more(m.proposals, p => el("button", { class: "arow", type: "button", "data-el": p.id, onclick: () => into(p.id) }, el("p", null, p.text), ...gave(p),
        el("span", { class: "meta" }, [num(p.people, "поддерживает", "поддерживают", "поддерживают"), n(p.against, "возражение", "возражения", "возражений"), n(p.if, "условие", "условия", "условий"), n(m.questions.filter(q => q.on === p.id), "вопрос", "вопроса", "вопросов")].filter(Boolean).join(" · "))), "all", 30) :
        [blank("Предложений пока нет", "Напишите в чат, что стоило бы сделать. Предложение появится здесь.")]));
      return;
    }
    const ps = [...m.positions].sort((a, b) => a.undecided - b.undecided || b.people - a.people || a.id - b.id), top = Math.max(1, m.people), quiet = m.people - ps.reduce((n, p) => n + p.people, 0);
    body.replaceChildren(...(ps.length ? [
      ...ps.map(p => {
        const nm = T.names.get(p.id);
        return el("button", { class: "pos" + (p.undecided ? " lost" : "") + (p.people ? "" : " empty"), type: "button", "data-el": p.id, onclick: () => into(p.id) },
          el("div", { class: "ptop" }, el("b", null, nm.head), el("span", { class: "n" }, p.people)),
          nm.rest ? el("span", { class: "rest" }, nm.rest[0].toUpperCase() + nm.rest.slice(1)) : null,
          el("div", { class: "bar" }, el("i", { style: `width:${p.people / top * 100}%;background:var(--btn)` })),
          el("span", { class: "meta" }, [p.undecided ? null : tally(p), ...moves(p)].filter(Boolean).join(" · ")));
      }),
      el("p", { class: "hint foot" }, `В чате ${people(m.people)}. ` + (m.moved ? `${plural(m.moved, "Передумал", "Передумали", "Передумали")}: ${m.moved}. ` : "") + (quiet > 0 ? `Позицию не назвали: ${quiet}. ` : "") + "Мысли раскладывает ИИ и может ошибиться. Если вас поняли не так, нажмите на своё сообщение в чате и выберите «Изменить».")] :
      [blank("Карта пока пустая", "Она растёт сама, когда люди пишут в чат.")]));
  }

  /** Вопрос к чьей-то мысли: к какой именно. */
  const target = q => q.on && T.els.get(q.on);
  const asked = q => target(q) ? el("span", { class: "meta" }, `${{ prop: "К предложению", pos: "К позиции", q: "К вопросу" }[target(q).type] || "К доводу"}: «${cut(target(q).type === "pos" ? short(q.on) : target(q).text, 60)}»`) : null;
  const qrow = q => el("button", { class: "arow", type: "button", "data-el": q.id, onclick: () => into(q.id) }, el("p", null, q.text),
    qmeta(q));
  /** Сколько людей спрашивают: одного не пишем, это и так ясно. */
  const qmeta = q => el("span", { class: "meta" + (q.about.length ? "" : " warn") },
    [q.people > 1 ? num(q.people, "человек спрашивает", "человека спрашивают", "человек спрашивают") : null, q.about.length ? num(q.about.length, "ответ", "ответа", "ответов") : "пока без ответа"].filter(Boolean).join(" · "));

  /** Страница одной мысли: позиции, довода, вопроса или предложения. Устроены одинаково. */
  function page(id) {
    const e = T.els.get(id), x = e.n, parent = T.path[T.path.length - 2], pe = parent && T.els.get(parent);
    const back = !pe ? { pos: "Позиции", q: "Вопросы", prop: "Предложения" }[T.seg] : pe.type === "pos" ? short(parent) : { prop: "Предложение", q: "Вопрос" }[pe.type] || "Довод";
    $("mapHead").append(el("button", { class: "goback", type: "button", onclick: up }, el("i", { "aria-hidden": "true" }), back));
    const own = typeof e.chip === "number" ? `«${short(e.chip)}»` : "";
    const kind = e.type === "pos" ? "Позиция" : e.type === "prop" ? "Предложение" : e.type === "q" ? "Вопрос" :
      { for: own ? `Довод за ${own}` : "Довод за", against: own ? `Довод против ${own}` : "Довод против", if: "Условие", example: "Пример", problem: "Какую проблему решает", about: "Ответ на вопрос" }[e.side] || WHAT[e.side] || "Возражение";
    const objected = pe && pe.type === "arg" && e.type === "arg", asks = T.map.questions.filter(q => q.on === id);
    const out = [el("span", { class: "kind k-" + (e.side || e.type) }, kind + (x.own ? " · слова автора" : "")),
      objected ? el("button", { class: "onto", type: "button", onclick: up }, e.onto || pe.text) :
        e.type === "q" && target(x) && parent !== x.on ? el("button", { class: "onto", type: "button", onclick: () => into(x.on) }, asked(x)) : null,
      el("h1", null, e.lost ? "Пока не определились" : e.text)];
    if (e.type === "pos") out.push(el("p", { class: "count" }, el("b", null, x.people), ` из ${T.map.people} в чате`), ...moves(x).map(t => el("span", { class: "gave" }, t)),
      x.reasons.length ? el("details", { class: "why" }, el("summary", null, "Почему передумали"), x.reasons.map(r => el("p", null, r.text))) : null);
    else if (e.type === "prop") out.push(...gave(x), el("p", { class: "count" }, el("b", null, x.people), " " + plural(x.people, "поддерживает", "поддерживают", "поддерживают")));
    else if (e.type === "arg") out.push(...gave(x), el("p", { class: "count" }, x.people ? [el("b", null, x.people), " " + plural(x.people, "человек так считает", "человека так считают", "человек так считают") + inside(x)] : "Сейчас за этим никто не стоит"),
      x.convinced ? el("span", { class: "conv" }, `Переубедил ${whom(x.convinced)}`) : null);
    out.push(part(x.problem, "Какую проблему решает"), part(x.for, e.lost ? "Чего не хватает, чтобы решить" : e.type === "pos" ? "Почему" : "За", "for"), part(x.against, "Против", "against"),
      part(x.if, "При условии"), part(x.about, "Ответы"), part(x.objections, "Возражения", "against"), asks.length ? el("div", { class: "part asked" }, el("h2", null, "Вопросы", el("b", null, asks.length)), ...more(asks, qrow, "asks")) : null, part(x.examples, "Примеры"),
      ...(x.prior || []).map(p => el("div", { class: "part" }, el("h2", null, "Ответы на прежние слова", el("b", null, p.objections.length)), el("p", { class: "chq" }, el("s", null, p.text)), ...p.objections.map(row))));
    if (e.type === "q" && !x.about.length) out.push(el("p", { class: "empty" }, "На это пока никто не ответил."));
    if (e.type === "pos" && !["for", "against", "if", "examples"].some(k => x[k].length)) out.push(el("p", { class: "empty" }, "Причин пока не назвали."));
    // откуда это взялось: сами сообщения. У позиции их не показываем, они и так разобраны на доводы
    if (e.type !== "pos" && x.msgs.length) {
      const from = [...x.msgs].reverse(), theirs = from.map(i => T.msgs.get(i) || T.far.get(i)).find(m => m && !m.mine) || null;
      out.push(el("div", { class: "part" }, el("h2", null, "В чате", el("b", null, from.length)), ...from.slice(0, 5).map(i => {
        const m = T.msgs.get(i) || T.far.get(i);
        return el("button", { class: "mini", type: "button", onclick: () => goTo(i) }, m ? [el("b", { class: "from", style: `--h:${hue(m.nick)}` }, m.mine ? "Вы" : m.nick), el("span", null, m.text)] : el("span", null, "Загружаю…"));
      })));
      if (theirs && !T.closed) out.push(el("button", { class: "primary", type: "button", onclick: async () => { await goTo(theirs.id); setReply(theirs); } }, e.type === "prop" ? "Поддержать или возразить" : "Ответить"));
    }
    if (e.type === "q" && x.people > 1) out.splice(2, 0, el("p", { class: "count" }, el("b", null, x.people), " " + plural(x.people, "человек спрашивает", "человека спрашивают", "человек спрашивают")));
    $("talkmapBody").replaceChildren(...out.filter(Boolean));
    if (e.type !== "pos") fetchFar([...x.msgs].reverse().slice(0, 5), id);
  }

  /** Нажали на вопрос сверху: раскрыть его целиком. */
  function drawQuestion() {
    $("qfull").replaceChildren(...[S.info.intro ? el("p", { class: "intro" }, S.info.intro) : null,
      el("p", { class: "hint" }, `Вы здесь ${S.me.nick}. В чате ${people(T.map ? T.map.people : 0)}.`)].filter(Boolean));
  }

  // --- мысль летит из сообщения на карту ----------------------------------------------

  const mapTab = () => document.querySelector('#tabs [data-tab="talkmap"]');
  const unseen = on => mapTab().classList.toggle("fresh", on);

  function pulse(plus) {
    const c = mapTab();
    if (S.screen !== "talkmap") unseen(true);
    c.classList.add("got"); setTimeout(() => c.classList.remove("got"), 1200);
    if (!plus) return;
    const p = el("i", { class: "plus" }, "+" + plus);
    c.append(p);
    if (!calm()) p.animate([{ opacity: 0, transform: "scale(.4)" }, { opacity: 1, transform: "none", offset: .2 }, { opacity: 1, offset: .75 }, { opacity: 0 }], { duration: 1700 });
    setTimeout(() => p.remove(), 1700);
  }

  async function fly(items, before) {
    if (!items.length) return;
    const now = counts(), grew = id => Math.max(0, (now[id] || 0) - (before[id] || 0));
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
      const r = S.screen === "talk" && n && n.querySelector(".bub").getBoundingClientRect();
      if (best.get(mid) !== eid || calm() || shown >= 4 || !r || r.bottom < area.top + 20 || r.top > area.bottom - 20) { pulse(plus); continue; }
      setTimeout(() => one(r, e, plus), 420 * shown++);
    }
  }

  function one(r, e, plus) {
    const t = mapTab().getBoundingClientRect();
    if (S.screen !== "talk" || !t.width) { pulse(plus); return; }        // вкладки спрятаны за клавиатурой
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
      { opacity: .9, transform: at(x1, y1, .2), offset: .97 },
      { opacity: 0, transform: at(x1, y1, .15) }], { duration: 2000, fill: "both" })
      .finished.then(() => pulse(plus)).catch(() => {}).finally(() => g.remove());
  }

  function wire() {
    $("firstSend").onclick = () => (T.own || !S.info.ai ? answer(false) : toAi());
    autosize($("firstInput")); wireMic("firstMic", "firstInput");
    $("talkSend").onclick = () => send(false);
    $("talkInput").addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(false); }
    });
    $("talkReplyX").onclick = () => setReply(null);
    $("talkMood").onclick = () => openTone(null); $("talkToneX").onclick = () => setMood(null);
    document.addEventListener("selectionchange", watchSelection);
    $("talkPart").addEventListener("pointerdown", e => { e.preventDefault(); clearTimeout(watchSelection.t); });
    $("talkPart").onclick = replyPart;
    $("talkOlder").onclick = () => older().catch(e => toast(e.message));
    $("talkDown").onclick = toEnd;
    document.querySelectorAll("#tabs button").forEach(b => { b.onclick = () => {
      const x = b.dataset.tab, again = x === S.screen;
      if (x === "talk") { if (again) toEnd(); else show("talk"); }
      else if (x === "talkmap") { if (again) T.path = []; openMap(); }
      else openMine();
    }; });
    $("qbtn").onclick = () => {
      const open = $("qfull").hidden; if (open) drawQuestion();
      $("qfull").hidden = !open; $("qbtn").setAttribute("aria-expanded", String(open));
    };
    $("ctx").onclick = e => { if (e.target === $("ctx")) closeMenu(); };
    // доезжает прокрутка, начатая до нажатия, — это не повод закрыть меню: закрываем, только если лента правда уехала
    pane().addEventListener("scroll", () => { if (!$("ctx").hidden && Math.abs(pane().scrollTop - T.menuAt) > 40) closeMenu(); }, { passive: true });
    $("firstLost").onclick = () => { $("firstInput").value = "Я пока не определился"; $("firstSend").onclick(); };
    pane().addEventListener("scroll", () => { if (atEnd()) $("talkDown").hidden = true; }, { passive: true });
    autosize($("talkInput")); wireMic("talkMic", "talkInput");
  }

  return { open, leave, away, returned, up, closeMenu, changeUp, wire, skipAi };
})();
