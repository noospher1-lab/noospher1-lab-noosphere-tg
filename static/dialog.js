/* Обсуждение с фасилитатором: пропуск, разговор, позиция, чужие карточки, карта раундов.
 * Анонимность: Telegram-данные (initData) уходят на сервер один раз — при получении
 * пропуска, и сервер подписывает пропуск вслепую. Все остальные запросы идут только
 * с пропуском (заголовок X-Pass). Чужой текст выводится через textContent. */
"use strict";

const tg = window.Telegram && Telegram.WebApp;
const $ = id => document.getElementById(id);
const S = { id: null, info: null, pass: null, me: null, screen: null, history: [], cardIdx: 0, stance: null };

// --- утилиты ---------------------------------------------------------------------

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false)
    e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}

function toast(text, ms = 3500) {
  const t = $("toast");
  t.textContent = text; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, ms);
}

function busy(text) { $("busyText").textContent = text || ""; $("busy").hidden = !text; }

function haptic(kind) { try { tg && tg.HapticFeedback.notificationOccurred(kind); } catch (e) {} }

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
}

function autosize(t) {
  // у скрытого поля высота равна нулю: считаем, только когда оно на экране (см. fit)
  const f = () => { t.style.height = "auto"; if (t.scrollHeight) t.style.height = Math.min(t.scrollHeight + 2, innerHeight * 0.4) + "px"; };
  t.addEventListener("input", f); t.dataset.auto = "1"; f();
}

/** Пересчитать высоту полей: экран открылся, выехала или спряталась клавиатура, телефон повернули. */
function fit() {
  document.querySelectorAll(".screen:not([hidden]) textarea[data-auto]").forEach(t => {
    t.style.height = "auto";
    if (t.scrollHeight) t.style.height = Math.min(t.scrollHeight + 2, innerHeight * 0.4) + "px";
  });
}

const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); return true; } catch (e) { return false; } },
};

// --- сеть ------------------------------------------------------------------------

class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

async function api(path, { method = "GET", body, headers = {}, raw, signal } = {}) {
  const h = Object.assign({}, headers);
  if (S.pass) h["X-Pass"] = S.pass;
  let payload;
  if (raw) payload = raw;
  else if (body !== undefined) { payload = JSON.stringify(body); h["Content-Type"] = "application/json"; }
  let r;
  try { r = await fetch(`/api/d/${S.id}${path}`, { method, headers: h, body: payload, signal }); }
  catch (e) { throw new ApiError("Нет связи с сервером. Проверьте интернет и попробуйте ещё раз.", 0); }
  let data = null;
  try { data = await r.json(); } catch (e) {}
  if (!r.ok) throw new ApiError((data && data.detail) || `Ошибка сервера (${r.status})`, r.status);
  return data;
}

// --- слепая подпись (пара к app/blind.py) ------------------------------------------

const TAG = new TextEncoder().encode("noosphere-pass-v1");
const E = 65537n;
const hex = b => Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
const bitlen = n => n.toString(2).length;

function modpow(b, e, m) {
  let r = 1n; b %= m;
  while (e > 0n) { if (e & 1n) r = r * b % m; b = b * b % m; e >>= 1n; }
  return r;
}

function modinv(a, m) {
  let [o, r] = [a % m, m], [os, s] = [1n, 0n];
  while (r !== 0n) { const q = o / r; [o, r] = [r, o - q * r]; [os, s] = [s, os - q * s]; }
  if (o !== 1n) throw new Error("not invertible");
  return ((os % m) + m) % m;
}

async function fdh(token, n) {
  const k = Math.ceil(bitlen(n) / 8);
  const parts = [];
  let len = 0;
  for (let i = 0; len < k - 1; i++) {
    const buf = new Uint8Array(TAG.length + 4 + token.length);
    buf.set(TAG, 0);
    new DataView(buf.buffer).setUint32(TAG.length, i);
    buf.set(token, TAG.length + 4);
    const d = new Uint8Array(await crypto.subtle.digest("SHA-256", buf));
    parts.push(d); len += d.length;
  }
  const all = new Uint8Array(len);
  let off = 0;
  for (const p of parts) { all.set(p, off); off += p.length; }
  return BigInt("0x" + hex(all.slice(0, k - 1)));
}

function randBelow(n) {
  const k = Math.ceil(bitlen(n) / 8) + 8;
  const b = crypto.getRandomValues(new Uint8Array(k));
  return BigInt("0x" + hex(b)) % n;
}

async function obtainPass(code) {
  const n = BigInt("0x" + S.info.key_n);
  const token = crypto.getRandomValues(new Uint8Array(32));
  const m = await fdh(token, n);
  let r, rinv;
  for (;;) {
    r = randBelow(n);
    if (r < 2n) continue;
    try { rinv = modinv(r, n); break; } catch (e) {}
  }
  const blinded = m * modpow(r, E, n) % n;
  const res = await fetch(`/api/d/${S.id}/pass`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Init-Data": tg ? tg.initData : "" },
    body: JSON.stringify({ blinded: blinded.toString(16), code: code || "" }),
  });
  let data = null;
  try { data = await res.json(); } catch (e) {}
  if (!res.ok) throw new ApiError((data && data.detail) || `Ошибка сервера (${res.status})`, res.status);
  const sig = BigInt("0x" + data.blind_sig) * rinv % n;
  if (modpow(sig, E, n) !== m) throw new Error("Подпись пропуска не сошлась. Попробуйте ещё раз.");
  return hex(token) + "." + sig.toString(16);
}

const passKey = () => `noo-pass-${S.id}-${S.info.key_n.slice(0, 16)}`;

// --- голос -----------------------------------------------------------------------

// Как в Телеграме: зажал — говоришь, отпустил — ушло, сдвинул влево — отменил. Сообщения не
// удаляются, а расшифровка ошибается, поэтому три секунды текст ещё можно остановить.

const Rec = { on: false, held: false };
const MAX_SEC = 240, LIVE_SEC = 60, SWIPE = 90, UNDO = 3000;

function pickMime() {
  for (const t of ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg;codecs=opus"])
    if (window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) return t;
  return "";
}

/** send — что сделать с готовым текстом. Без него текст просто встаёт в поле. */
function wireMic(btnId, inputId, send) {
  const btn = $(btnId);
  if (!S.info.voice || !window.MediaRecorder || !navigator.mediaDevices) return;
  btn.hidden = false;
  const down = x => { if (!Rec.on && !Rec.busy) startRec(btn, $(inputId), send, x); };
  btn.addEventListener("pointerdown", e => {
    e.preventDefault();
    try { btn.setPointerCapture(e.pointerId); } catch (err) {}
    down(e.clientX);
  });
  btn.addEventListener("pointermove", e => {
    if (!Rec.on || Rec.btn !== btn) return;
    const dx = Math.min(0, e.clientX - Rec.x);
    btn.style.transform = `translateX(${Math.max(dx, -SWIPE)}px)`;
    if (dx <= -SWIPE) { stopRec(false); haptic("warning"); toast("Запись отменена."); }
  });
  btn.addEventListener("pointerup", () => { if (Rec.btn === btn) stopRec(true); });
  btn.addEventListener("pointercancel", () => { if (Rec.btn === btn) stopRec(false); });
  btn.addEventListener("contextmenu", e => e.preventDefault());
  btn.addEventListener("keydown", e => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); down(0); } });
  btn.addEventListener("keyup", e => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); if (Rec.btn === btn) stopRec(true); } });
}

function recBar(...kids) {
  const bar = $("recBar"), r = Rec.btn.getBoundingClientRect();
  bar.style.bottom = Math.max(70, innerHeight - r.top + 12) + "px";
  bar.replaceChildren(...kids.filter(Boolean)); bar.hidden = false;
}

async function startRec(btn, target, send, x) {
  dropUndo();
  Object.assign(Rec, { on: true, held: true, btn, target, send, x, chunks: [], media: null, stream: null, started: 0 });
  const run = Rec.run = {};
  let stream;
  const asked = Date.now();
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (e) {
    if (Rec.run === run) endRec();
    toast("Нет доступа к микрофону. Разрешите его в настройках или напишите текстом.");
    return;
  }
  if (Rec.run !== run || !Rec.held) {        // пока телефон спрашивал разрешение, палец уже убрали
    stream.getTracks().forEach(t => t.stop());
    if (Rec.run === run) endRec();
    if (Date.now() - asked > 600) toast("Микрофон включён. Теперь зажмите кнопку и говорите.");
    else toast("Зажмите кнопку и говорите, потом отпустите.");
    return;
  }
  const mime = pickMime();
  Rec.stream = stream; Rec.started = Date.now();
  Rec.media = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  const chunks = Rec.chunks;
  Rec.media.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
  Rec.media.start(400);
  btn.classList.add("rec"); haptic("success");
  const time = el("b", { class: "time" }, "0:00"), live = el("p", { class: "live" });
  recBar(el("div", { class: "line" }, time, el("span", null, "← сдвиньте, чтобы отменить")), live);
  Rec.timer = setInterval(() => {
    const s = Math.floor((Date.now() - Rec.started) / 1000);
    time.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    if (s >= MAX_SEC) stopRec(true);
  }, 250);
  if (S.info.voice_live) showLive(run, chunks, Rec.media.mimeType, live);
}

/** Черновик текста во время речи. Окончательный текст всё равно считается по всей записи. */
async function showLive(run, chunks, type, box) {
  const here = () => Rec.run === run && Rec.on;
  while (here() && Date.now() - Rec.started < LIVE_SEC * 1000) {
    await new Promise(f => setTimeout(f, 1000));
    if (!here() || !chunks.length) continue;
    try {
      const r = await api("/voice?partial=1", { method: "POST", raw: new Blob(chunks, { type }), headers: { "Content-Type": type } });
      if (here() && r.text) { box.textContent = r.text; box.scrollTop = box.scrollHeight; }
    } catch (e) {}
  }
}

function endRec() {
  clearInterval(Rec.timer);
  Rec.on = Rec.held = false;
  if (Rec.btn) { Rec.btn.classList.remove("rec"); Rec.btn.style.transform = ""; }
}

function stopRec(keep) {
  if (!Rec.on) return;
  Rec.held = false;
  if (!Rec.media) return;                    // ещё ждём разрешения, startRec закончит сам
  const media = Rec.media, stream = Rec.stream, chunks = Rec.chunks, long = Date.now() - Rec.started;
  endRec();
  $("recBar").hidden = true;
  media.onstop = () => {
    stream.getTracks().forEach(t => t.stop());
    if (!keep) return;
    if (long < 600) { toast("Зажмите кнопку и говорите, потом отпустите."); return; }
    recognize(new Blob(chunks, { type: media.mimeType || "audio/webm" }));
  };
  media.stop();
}

async function recognize(blob) {
  const btn = Rec.btn, stop = new AbortController(), t = setTimeout(() => stop.abort(), 25000 + blob.size / 8);
  Rec.busy = true; btn.classList.add("wait");
  recBar(el("p", { class: "live" }, "Распознаю…"));
  try {
    const r = await api("/voice", { method: "POST", raw: blob, headers: { "Content-Type": blob.type }, signal: stop.signal });
    spoken(r.text);
  } catch (e) {
    // запись не пропадает: можно повторить, не говоря заново
    recBar(el("p", null, stop.signal.aborted ? "Сервер не ответил." : e.message), el("div", { class: "acts" },
      el("button", { class: "primary", type: "button", onclick: () => recognize(blob) }, "Ещё раз"),
      el("button", { class: "secondary", type: "button", onclick: () => { $("recBar").hidden = true; } }, "Закрыть")));
  } finally { clearTimeout(t); Rec.busy = false; btn.classList.remove("wait"); }
}

function spoken(text) {
  const input = Rec.target, send = Rec.send;
  input.value = (input.value.trim() ? input.value.trim() + " " : "") + text;
  input.dispatchEvent(new Event("input"));
  if (!send || !input.offsetParent) { $("recBar").hidden = true; return; }
  const left = el("i", { class: "left" });
  recBar(el("p", { class: "live" }, input.value), left,
    el("button", { class: "secondary", type: "button", onclick: () => { dropUndo(); input.focus(); } }, "Стоп, поправлю"));
  if (left.animate) left.animate([{ width: "100%" }, { width: "0%" }], { duration: UNDO, fill: "both" });
  Rec.undo = setTimeout(() => { dropUndo(); send(); }, UNDO);
}

/** Не отправлять: текст остаётся в поле. */
function dropUndo() { clearTimeout(Rec.undo); Rec.undo = null; $("recBar").hidden = true; }

// --- навигация -------------------------------------------------------------------

const ROOT = new Set(["home", "welcome"]);

function show(name) {
  if (Rec.on) stopRec(false);
  if (Rec.undo) dropUndo();
  if (S.screen === "talk" || S.screen === "talkmap") { if (name !== "talk" && name !== "talkmap") Talk.leave(); }
  document.querySelectorAll(".screen").forEach(s => { s.hidden = s.id !== name; });
  S.screen = name;
  $("top").hidden = !S.me;
  $("mapBtn").hidden = !S.me || name === "map" || S.info.mode === "chat" || !S.me.published.length;
  if (tg) { ROOT.has(name) ? tg.BackButton.hide() : tg.BackButton.show(); }
  const sc = $(name); if (sc && name !== "chat") sc.scrollTop = 0;
  fit();
}

function back() {
  if (S.screen === "summary") show("chat");
  else if (S.screen === "talkmap") show("talk");
  else if (S.screen === "backup") { loadHome(); }
  else loadHome();
}

// --- вход ------------------------------------------------------------------------

function renderWelcome() {
  const i = S.info;
  $("wTitle").textContent = i.title;
  $("wQuestion").textContent = i.question;
  $("wIntro").textContent = i.intro || "";
  $("wIntro").hidden = !i.intro;
  $("codeField").hidden = i.access !== "invite";
  const inTg = !!(tg && tg.initData);
  $("getPass").disabled = !inTg || i.status === "closed";
  if (!inTg) $("getPass").textContent = "Пропуск выдаётся в Telegram";
  if (i.status === "closed") $("getPass").textContent = "Обсуждение завершено";
  show("welcome");
}

async function getPass() {
  busy("Получаю пропуск…");
  try {
    const pass = await obtainPass($("code").value.trim());
    S.pass = pass;
    store.set(passKey(), pass);
    haptic("success");
    $("backupCode").textContent = pass;
    show("backup");
  } catch (e) {
    toast(e.message, 6000);
    if (e.status === 409) $("restoreBox").hidden = false;
  } finally { busy(""); }
}

async function restore() {
  const code = $("restoreCode").value.replace(/\s+/g, "");
  if (!/^[0-9a-f]{64}\.[0-9a-f]+$/.test(code)) { toast("Код не похож на резервный. Скопируйте его целиком."); return; }
  S.pass = code;
  try { await enter(); store.set(passKey(), code); toast("Вы вошли по резервному коду."); }
  catch (e) { S.pass = null; toast(e.message); }
}

// --- главная ---------------------------------------------------------------------

async function loadHome() {
  busy("Загрузка…");
  try { S.me = await api("/me"); }
  finally { busy(""); }
  renderHome();
}

function cardView(c, opts = {}) {
  const box = el("article", { class: "pcard" + (opts.mine ? " mine" : "") },
    opts.tag ? el("span", { class: "tag" }, opts.tag) : null,
    el("div", { class: "t" }, c.title),
    el("ul", null, c.theses.map(t => el("li", null, t))));
  return box;
}

/** После входа: в обсуждении с общим чатом сразу чат, иначе главная. */
async function enter() {
  await loadHome();
  if (S.info.mode === "chat") Talk.open();
}

function renderHome() {
  const m = S.me, chat = S.info.mode === "chat";
  $("talkBlock").hidden = !chat;
  $("posHead").textContent = chat ? "Разобраться наедине с ИИ" : "Ваша позиция";
  S.history = m.turns;
  $("nick").textContent = m.nick;
  $("roundBadge").hidden = false;
  $("roundBadge").hidden = chat && m.status !== "closed";
  $("roundBadge").textContent = m.status === "closed" ? "завершено" : `раунд ${m.round}`;
  const head = $("homeHead"); head.replaceChildren();
  head.append(el("p", { class: "question" }, S.info.question));
  if (m.status === "closed")
    head.append(el("div", { class: "note" }, chat ? "Обсуждение завершено. Чат и карта открыты для чтения." : "Обсуждение завершено. Карты раундов открыты для чтения."));
  else if (m.closing)
    head.append(el("div", { class: "note" }, "Раунд сейчас закрывается. Через минуту появится новая карта."));

  // предложения карточек
  const pb = $("proposals"); pb.replaceChildren();
  $("proposalsBlock").hidden = chat || !m.proposals.length || m.status === "closed";
  for (const c of m.proposals) {
    const card = cardView(c, { tag: "Вашу позицию отнесли сюда" });
    card.append(el("p", { class: "hint" }, "Это ваша позиция? Если нет, она останется отдельной карточкой."),
      el("div", { class: "acts" },
        el("button", { class: "primary", type: "button", onclick: e => answerProposal(c, true, e) }, "Да, это моя"),
        el("button", { class: "secondary", type: "button", onclick: e => answerProposal(c, false, e) }, "Нет, отдельно")));
    pb.append(card);
  }

  // своя позиция
  const mp = $("myPosition"); mp.replaceChildren();
  if (m.statement) {
    mp.append(el("article", { class: "pcard mine" }, el("ol", { class: "theses" }, m.statement.theses.map(t => el("li", null, t)))));
    if (!chat && !m.my_cards.length && !m.proposals.length && m.status !== "closed")
      mp.append(el("p", { class: "hint" }, "Позиция встанет на карту, когда раунд закроется."));
    if (m.status !== "closed")
      mp.append(el("button", { class: "secondary", type: "button", onclick: openChat },
        m.turns.length ? "Продолжить разговор" : "Уточнить позицию"));
  } else if (m.draft) {
    mp.append(el("p", { class: "hint" }, "Позиция сформулирована, но ещё не подтверждена."),
      el("button", { class: "primary", type: "button", onclick: () => openSummary(m.draft) }, "Посмотреть и подтвердить"));
  } else if (m.status !== "closed") {
    mp.append(el("p", { class: "hint" }, chat ? "Если трудно сказать сразу всем: ИИ расспросит вас и поможет собрать мысль. Потом она появится в чате."
        : "Расскажите фасилитатору, что вы думаете и почему, без спешки."),
      el("button", { class: "primary", type: "button", onclick: openChat }, m.turns.length ? "Продолжить разговор" : "Рассказать свою позицию"));
  } else mp.append(el("p", { class: "empty" }, "Вы не сформулировали позицию."));

  // очередь чужих карточек
  const q = m.queue;
  $("queueBlock").hidden = chat || !q.length;
  const qi = $("queueInfo"); qi.replaceChildren();
  if (q.length) {
    const done = q.filter(c => c.state === "replied").length;
    qi.append(el("p", null, `Вы ответили на ${done} из ${q.length} ${plural(q.length, "карточки", "карточек", "карточек")}.`),
      el("div", { class: "bar" }, el("i", { style: `width:${Math.round(done / q.length * 100)}%;background:var(--btn)` })));
    if (done < q.length && m.status !== "closed")
      qi.append(el("button", { class: done ? "secondary" : "primary", type: "button", onclick: () => openCard(firstOpen()) },
        done ? "Продолжить" : "Начать"));
  }

  // опубликованные карты
  const rb = $("rounds"); rb.replaceChildren();
  $("roundsBlock").hidden = chat || !m.published.length;
  for (const r of m.published) rb.append(el("button", { type: "button", onclick: () => openMap(r) }, `Раунд ${r}`));
  show("home");
}

/** Карточки последней опубликованной карты. Не загрузились — показываем без них. */
async function freshCards() {
  try {
    mapData = await api("/map");
    const r = mapData.rounds;
    return r.length ? r[r.length - 1].data.cards : [];
  } catch (e) { return []; }
}

async function answerProposal(c, accept, ev) {
  const rect = ev.currentTarget.closest(".pcard").getBoundingClientRect();
  const theses = accept ? c.theses : S.me.statement.theses;
  busy("Сохраняю…");
  let cards;
  try {
    await api("/link", { method: "POST", body: { card_id: c.id, accept } });
    cards = await freshCards();
  } catch (e) { toast(e.message); return; }
  finally { busy(""); }
  Fly.play(accept
    ? { theses, cards, target: c, fromRect: rect, title: "Вы в этой позиции",
        text: "Вы подтвердили, что она ваша. Число на общей карте обновится, когда раунд закроется." }
    : { theses, cards, fromRect: rect, title: "Ваша позиция отдельно",
        text: "Она стоит своей карточкой. На общей карте появится, когда раунд закроется." });
}

// --- разговор --------------------------------------------------------------------

function renderMessages(turns) {
  const box = $("messages"); box.replaceChildren();
  for (const t of turns) box.append(el("div", { class: "msg " + t.role }, t.text));
  // Кнопка появляется, когда фасилитатор всё уточнил. Пока его вопрос ждёт ответа, её нет.
  const said = turns.filter(t => t.role === "user").length, last = turns[turns.length - 1];
  const waiting = !last || last.role === "user";
  $("formulate").hidden = waiting ? !S.aiDown : !(S.ready || said >= 4 || (S.ready === undefined && said >= 2));
  $("formulate").textContent = S.gate ? "Готово, открыть чат" : "Сформулировать мою позицию";
  $("chatSkip").hidden = !(S.gate && said && (!waiting || S.aiDown));
  requestAnimationFrame(() => { $("chat").scrollTop = $("chat").scrollHeight; });
}

async function openChat() {
  $("chatQuestion").textContent = S.info.question;
  show("chat");
  busy("Открываю разговор…");
  try { const r = await api("/start", { method: "POST" }); S.history = r.turns; renderMessages(S.history); }
  catch (e) { toast(e.message); }
  finally { busy(""); }
}

async function sendChat() {
  const input = $("chatInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = ""; input.dispatchEvent(new Event("input"));
  S.history.push({ role: "user", text }); S.ready = false; S.aiDown = false;
  renderMessages(S.history);
  const typing = el("div", { class: "msg facilitator typing" }, "Фасилитатор пишет");
  $("messages").append(typing);
  $("chat").scrollTop = $("chat").scrollHeight;
  $("chatSend").disabled = true;
  try {
    const r = await api("/say", { method: "POST", body: { text } });
    S.history.push({ role: "facilitator", text: r.reply }); S.ready = !!r.ready;
    renderMessages(S.history);
    $("formulate").classList.toggle("ready", !!r.ready);
  } catch (e) {
    S.aiDown = true; renderMessages(S.history);      // ИИ не ответил: дальше можно и без него
    toast(e.message, 5000);
  } finally { $("chatSend").disabled = false; }
}

// --- формулировка ------------------------------------------------------------------

let currentDraft = null;

function openSummary(draft) {
  currentDraft = draft;
  const ol = $("sumTheses"); ol.replaceChildren(...draft.theses.map(t => el("li", null, t)));
  ol.hidden = false; $("sumEdit").hidden = true; $("fixBox").hidden = true;
  $("sumYes").textContent = "Да, меня поняли верно";
  $("sumHand").hidden = false; $("sumFix").hidden = false;
  show("summary");
}

async function formulate(correction) {
  busy("Формулирую вашу позицию…");
  try {
    const d = await api("/summary", { method: "POST", body: { correction: correction || null } });
    openSummary(d);
  } catch (e) { toast(e.message, 5000); }
  finally { busy(""); }
}

function handEdit() {
  const box = $("sumEdit"); box.replaceChildren();
  currentDraft.theses.forEach(t => {
    const ta = el("textarea", { rows: 2 }); ta.value = t; box.append(ta); autosize(ta);
  });
  box.append(el("button", { class: "link", type: "button", onclick: () => {
    const ta = el("textarea", { rows: 2, placeholder: "Ещё тезис" }); box.insertBefore(ta, box.lastChild); autosize(ta); ta.focus();
  } }, "+ добавить тезис"));
  box.hidden = false; $("sumTheses").hidden = true;
  $("sumHand").hidden = true; $("sumFix").hidden = true; $("fixBox").hidden = true;
  $("sumYes").textContent = "Сохранить мою формулировку";
  box.style.display = "flex"; box.style.flexDirection = "column"; box.style.gap = "8px";
}

async function confirmSummary() {
  const body = { id: currentDraft.id };
  if (!$("sumEdit").hidden) {
    const theses = [...$("sumEdit").querySelectorAll("textarea")].map(t => t.value.trim()).filter(Boolean);
    if (!theses.length) { toast("Нужен хотя бы один тезис."); return; }
    body.theses = theses;
  }
  busy("Сохраняю…");
  let cards;
  try {
    await api("/confirm", { method: "POST", body });
    if (S.info.mode === "chat") { busy(""); haptic("success"); S.gate = false; Talk.open(); return; }
    cards = await freshCards();
  } catch (e) { toast(e.message); return; }
  finally { busy(""); }
  Fly.play({ theses: body.theses || currentDraft.theses, turns: S.history, cards, waiting: true, title: "Позиция сохранена",
    text: S.me.round > 1
      ? "Она встанет на карту, когда раунд закроется. А пока можно ответить на позиции других."
      : "Когда раунд закроется, похожие позиции соберутся в карточки и появится карта. Загляните сюда после закрытия раунда." });
}

// --- чужие карточки ----------------------------------------------------------------

function firstOpen() {
  const i = S.me.queue.findIndex(c => c.state !== "replied");
  return i < 0 ? 0 : i;
}

function openCard(i) {
  const q = S.me.queue;
  if (i >= q.length) { loadHome(); return; }
  S.cardIdx = i; S.stance = null;
  const c = q[i];
  $("cardProgress").textContent = `Карточка ${i + 1} из ${q.length}`;
  const body = $("cardBody"); body.replaceChildren(...cardView(c).childNodes);
  $("paraInput").value = ""; $("replyInput").value = "";
  [$("paraInput"), $("replyInput")].forEach(t => t.dispatchEvent(new Event("input")));
  document.querySelectorAll("#stance button").forEach(b => b.setAttribute("aria-checked", "false"));
  $("paraResult").hidden = true;
  const paraphrased = c.state !== "new";
  $("stepPara").hidden = paraphrased;
  $("stepReply").hidden = !paraphrased;
  show("card");
}

async function sendPara() {
  const c = S.me.queue[S.cardIdx];
  const text = $("paraInput").value.trim();
  if (text.length < 10) { toast("Перескажите хотя бы одной-двумя фразами."); return; }
  busy("Сверяю пересказ с карточкой…");
  try {
    const r = await api("/paraphrase", { method: "POST", body: { card_id: c.id, text } });
    const res = $("paraResult"); res.replaceChildren();
    res.className = "result " + (r.ok ? "ok" : "miss");
    res.append(el("b", null, r.ok ? "Суть передана" : "Кажется, кое-что понято иначе"));
    if (r.note) res.append(el("p", null, r.note));
    if (!r.ok) res.append(el("button", { class: "link", type: "button", onclick: () => {
      $("stepPara").hidden = false; $("stepReply").hidden = true; res.hidden = true; $("paraInput").focus();
    } }, "Пересказать ещё раз"));
    res.hidden = false;
    c.state = "paraphrased";
    $("stepPara").hidden = true; $("stepReply").hidden = false;
    haptic(r.ok ? "success" : "warning");
  } catch (e) { toast(e.message, 5000); }
  finally { busy(""); }
}

async function sendReply() {
  const c = S.me.queue[S.cardIdx];
  if (!S.stance) { toast("Выберите: согласен, частично или не согласен."); return; }
  busy("Отправляю…");
  try {
    await api("/reply", { method: "POST", body: { card_id: c.id, stance: S.stance, text: $("replyInput").value.trim() } });
    c.state = "replied";
    haptic("success");
    const next = S.me.queue.findIndex((x, j) => j > S.cardIdx && x.state !== "replied");
    if (next >= 0) openCard(next);
    else {
      $("doneTitle").textContent = "Вы прошли все карточки";
      $("doneText").textContent = "Ответы появятся на карте, когда раунд закроется. Если ваша позиция изменилась, её можно уточнить на главной.";
      show("done");
    }
  } catch (e) { toast(e.message); }
  finally { busy(""); }
}

// --- карта раундов -------------------------------------------------------------------

let mapData = null;

async function openMap(round) {
  busy("Загружаю карту…");
  try { if (!mapData) mapData = await api("/map"); }
  catch (e) { toast(e.message); return; }
  finally { busy(""); }
  const rounds = mapData.rounds;
  if (!rounds.length) { toast("Карт пока нет."); return; }
  const r = rounds.find(x => x.round === round) || rounds[rounds.length - 1];
  const chips = $("mapRounds"); chips.replaceChildren();
  for (const x of rounds) chips.append(el("button", { type: "button", "aria-pressed": String(x.round === r.round),
    onclick: () => openMap(x.round) }, `Раунд ${x.round}`));
  const d = r.data, body = $("mapBody"); body.replaceChildren();
  body.append(el("p", { class: "question" }, d.question),
    el("div", { class: "stat" },
      el("span", null, el("b", null, d.participants), " ", plural(d.participants, "участник", "участника", "участников")),
      el("span", null, el("b", null, d.positions), " ", plural(d.positions, "позиция", "позиции", "позиций")),
      el("span", null, el("b", null, d.cards.length), " ", plural(d.cards.length, "карточка", "карточки", "карточек")),
      d.responses ? el("span", null, el("b", null, d.responses), " ", plural(d.responses, "ответ", "ответа", "ответов")) : null));
  const mine = new Set((S.me ? S.me.my_cards : []).map(c => c.id));
  const maxS = Math.max(1, ...d.cards.map(c => c.supporters + c.pending));
  for (const c of d.cards) {
    const card = cardView(c, { mine: mine.has(c.id) && r.round === Math.max(...rounds.map(x => x.round)),
      tag: mine.has(c.id) ? "ваша позиция" : null });
    card.append(el("div", { class: "stat" },
      el("span", null, el("b", null, c.supporters), " ", plural(c.supporters, "подтвердил", "подтвердили", "подтвердили")),
      c.pending ? el("span", null, el("b", null, c.pending), " ждут подтверждения") : null),
      el("div", { class: "bar" },
        el("i", { style: `width:${c.supporters / maxS * 100}%;background:var(--btn)` }),
        el("i", { style: `width:${c.pending / maxS * 100}%;background:var(--sep)` })));
    if (c.tally) {
      const t = c.tally;
      card.append(el("div", { class: "stat" }, "Ответы других: ",
        el("span", null, el("b", null, t.agree), " согласны"),
        el("span", null, el("b", null, t.partly), " частично"),
        el("span", null, el("b", null, t.disagree), " не согласны")));
    }
    if (c.replies && c.replies.length)
      card.append(el("div", { class: "replies" }, c.replies.map(g =>
        el("div", null, el("i", { class: "dot s-" + g.stance }), el("span", { class: "n" }, g.n), el("span", null, g.text)))));
    body.append(card);
  }
  if (!d.cards.length) body.append(el("p", { class: "empty" }, "В этом раунде карточек нет."));
  body.append(el("p", { class: "hash" }, "Отпечаток карты (SHA-256): " + r.hash));
  show("map");
}

// --- запуск ----------------------------------------------------------------------

function dialogId() {
  const q = new URLSearchParams(location.search).get("d");
  if (q && /^\d+$/.test(q)) return +q;
  const sp = tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param;
  if (sp && /^d\d+$/.test(sp)) return +sp.slice(1);
  return null;
}

function wire() {
  $("getPass").onclick = getPass;
  $("haveBackup").onclick = () => { $("restoreBox").hidden = !$("restoreBox").hidden; };
  $("restoreBtn").onclick = restore;
  $("copyBackup").onclick = async () => {
    try { await navigator.clipboard.writeText(S.pass); toast("Скопировано. Сохраните в надёжном месте."); }
    catch (e) { toast("Не удалось скопировать. Выделите код и скопируйте вручную."); }
  };
  $("backupDone").onclick = () => (S.me ? loadHome() : enter()).catch(e => toast(e.message));
  $("openTalk").onclick = Talk.open;
  Talk.wire();
  $("showBackup").onclick = () => { $("backupCode").textContent = S.pass; show("backup"); };
  $("mapBtn").onclick = () => openMap(S.me.published[S.me.published.length - 1]);
  $("chatSend").onclick = sendChat;
  $("chatInput").addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendChat(); }
  });
  $("formulate").onclick = () => formulate(null);
  $("chatSkip").onclick = Talk.skipAi;
  $("sumYes").onclick = confirmSummary;
  $("sumFix").onclick = () => { $("fixBox").hidden = false; $("fixInput").focus(); };
  $("fixSend").onclick = () => {
    const t = $("fixInput").value.trim();
    if (!t) { toast("Напишите, что понято неверно."); return; }
    $("fixInput").value = ""; formulate(t);
  };
  $("sumHand").onclick = handEdit;
  $("sumBack").onclick = () => show("chat");
  $("paraSend").onclick = sendPara;
  $("replySend").onclick = sendReply;
  $("cardSkip").onclick = () => {
    const q = S.me.queue;
    const next = q.findIndex((x, j) => j > S.cardIdx && x.state !== "replied");
    next >= 0 ? openCard(next) : loadHome();
  };
  document.querySelectorAll("#stance button").forEach(b => b.addEventListener("click", () => {
    S.stance = b.dataset.v;
    document.querySelectorAll("#stance button").forEach(x => x.setAttribute("aria-checked", String(x === b)));
  }));
  $("doneHome").onclick = loadHome;
  $("flyHome").onclick = loadHome;
  $("flyBox").onclick = Fly.skip;
  ["chatInput", "paraInput", "replyInput", "fixInput"].forEach(id => autosize($(id)));
  wireMic("chatMic", "chatInput", sendChat); wireMic("paraMic", "paraInput");
  wireMic("replyMic", "replyInput"); wireMic("fixMic", "fixInput");
  if (tg) tg.BackButton.onClick(back);
  addEventListener("resize", fit);
  if (tg && tg.onEvent) tg.onEvent("viewportChanged", fit);
}

async function main() {
  if (tg) { tg.ready(); tg.expand(); try { tg.disableVerticalSwipes(); } catch (e) {} }
  S.id = dialogId();
  if (S.id === null) { document.body.replaceChildren(el("p", { class: "screen" }, "Откройте обсуждение по ссылке из бота.")); return; }
  try {
    const r = await fetch(`/api/d/${S.id}/info`);
    if (!r.ok) throw new Error((await r.json()).detail || "Обсуждение не найдено.");
    S.info = await r.json();
  } catch (e) {
    document.body.replaceChildren(el("p", { class: "screen" }, e.message || "Нет связи с сервером."));
    return;
  }
  document.title = S.info.title;
  wire();
  S.pass = store.get(passKey());
  if (S.pass) {
    try { await enter(); return; }
    catch (e) { if (e.status !== 401) { toast(e.message); } S.pass = null; }
  }
  renderWelcome();
}

main();
