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
  del(k) { try { localStorage.removeItem(k); } catch (e) {} },
};

// --- сеть ------------------------------------------------------------------------

class ApiError extends Error { constructor(msg, status, saved) { super(msg); this.status = status; this.saved = !!saved; } }

/** Метка сообщения: по ней сервер узнаёт повтор и не публикует то же самое дважды. */
const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, "0")).join("");

/** Неотправленное хранится на телефоне и само не уходит: отправляет только человек. */
const Out = {
  name: kind => `noo-out-${kind}-${S.id}-${(S.pass || "").slice(-16)}`,
  load(kind) { try { const x = JSON.parse(store.get(this.name(kind)) || "[]"); return Array.isArray(x) ? x : []; } catch (e) { return []; } },
  save(kind, xs) { if (xs.length) store.set(this.name(kind), JSON.stringify(xs)); else store.del(this.name(kind)); },
};

async function api(path, { method = "GET", body, headers = {}, raw, wait } = {}) {
  const h = Object.assign({}, headers);
  if (S.pass) h["X-Pass"] = S.pass;
  let payload;
  if (raw) payload = raw;
  else if (body !== undefined) { payload = JSON.stringify(body); h["Content-Type"] = "application/json"; }
  let r;
  const stop = wait ? new AbortController() : null, timer = wait && setTimeout(() => stop.abort(), wait);
  try { r = await fetch(`/api/d/${S.id}${path}`, { method, headers: h, body: payload, signal: stop ? stop.signal : undefined }); }
  catch (e) { oops(path, "нет связи"); throw new ApiError("Нет связи с сервером. Проверьте интернет и попробуйте ещё раз.", 0); }
  finally { clearTimeout(timer); }
  let data = null;
  try { data = await r.json(); } catch (e) {}
  if (r.status >= 500) oops(path, `сервер ответил ${r.status}`);
  if (!r.ok) throw new ApiError((data && data.detail) || (r.status >= 500 ? "Сервер сейчас недоступен. Попробуйте позже." : `Ошибка сервера (${r.status})`), r.status, r.headers.get("X-Saved"));
  return data;
}

// --- журнал теста: шаги и сбои, без текстов ------------------------------------------

const Log = { queue: [], seen: {}, busy: false };

function track(kind, extra) {
  if (S.id === null) return;
  Log.queue.push([Object.assign({ kind }, extra), S.pass]);
  Log.queue = Log.queue.slice(-30);
  flushLog();
}

/** Не ушло без связи — уйдёт со следующим событием. */
async function flushLog() {
  if (Log.busy) return;
  Log.busy = true;
  try {
    while (Log.queue.length) {
      const [body, pass] = Log.queue[0];
      await fetch(`/api/d/${S.id}/log`, { method: "POST", keepalive: true, body: JSON.stringify(body),
        headers: Object.assign({ "Content-Type": "application/json" }, pass ? { "X-Pass": pass } : {}) });
      Log.queue.shift();
    }
  } catch (e) {} finally { Log.busy = false; }
}

/** Один и тот же сбой — не чаще раза в минуту. */
function oops(where, what) {
  where = String(where).split("?")[0]; what = String(what).slice(0, 200);
  const key = where + what, now = Date.now();
  if (now - (Log.seen[key] || 0) < 60000) return;
  Log.seen[key] = now;
  track("error", { where, what, app: tg ? `${tg.platform || ""} ${tg.version || ""}`.trim() : "браузер" });
}
addEventListener("error", e => { if (e.message) oops(`${String(e.filename || "").split("/").pop()}:${e.lineno || 0}`, e.message); });
addEventListener("unhandledrejection", e => { if (!(e.reason instanceof ApiError)) oops("страница", (e.reason && e.reason.message) || "неизвестно"); });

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

/** В одном Телеграме бывает несколько аккаунтов, а память у них общая: у каждого своя ячейка для
 * пропуска. Метка аккаунта считается и сравнивается только на телефоне, на сервер не уходит. */
async function findPassKey() {
  const base = `noo-pass-${S.id}-${S.info.key_n.slice(0, 16)}`;
  const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
  if (!user || !user.id) return base;
  const h = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${S.info.key_n}:${user.id}`));
  const key = `${base}-${hex(new Uint8Array(h)).slice(0, 16)}`;
  // пропуск из прошлой версии, без метки: достаётся аккаунту, который открыл первым
  const old = store.get(base);
  if (old && !store.get(key) && store.set(key, old)) store.del(base);
  return key;
}

// --- голос -----------------------------------------------------------------------

const Rec = { media: null, chunks: [], btn: null, target: null, timer: null, started: 0, stream: null };
const MAX_SEC = 240;

function pickMime() {
  for (const t of ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg;codecs=opus"])
    if (window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) return t;
  return "";
}

function wireMic(btnId, textareaId) {
  const btn = $(btnId);
  if (!S.info.voice || !window.MediaRecorder || !navigator.mediaDevices) return;
  btn.hidden = false;
  btn.addEventListener("click", () => {
    if (Rec.media && Rec.btn === btn) stopRec();
    else if (!Rec.media) startRec(btn, $(textareaId));
  });
}

async function startRec(btn, target) {
  try {
    Rec.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    toast("Нет доступа к микрофону. Разрешите его в настройках или напишите текстом.");
    return;
  }
  const mime = pickMime();
  Rec.media = new MediaRecorder(Rec.stream, mime ? { mimeType: mime } : undefined);
  Rec.chunks = []; Rec.btn = btn; Rec.target = target; Rec.started = Date.now();
  Rec.media.ondataavailable = e => { if (e.data.size) Rec.chunks.push(e.data); };
  Rec.media.onstop = onRecStop;
  Rec.media.start();
  btn.classList.add("rec"); btn.setAttribute("aria-label", "Остановить запись");
  const tick = () => {
    const s = Math.floor((Date.now() - Rec.started) / 1000);
    btn.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    if (s >= MAX_SEC) stopRec();
  };
  tick(); Rec.timer = setInterval(tick, 500);
  haptic("success");
}

function stopRec() {
  if (!Rec.media) return;
  clearInterval(Rec.timer);
  try { Rec.media.stop(); } catch (e) {}
  Rec.stream.getTracks().forEach(t => t.stop());
}

async function onRecStop() {
  const btn = Rec.btn, target = Rec.target;
  const blob = new Blob(Rec.chunks, { type: Rec.media.mimeType || "audio/webm" });
  Rec.media = null; Rec.chunks = [];
  btn.classList.remove("rec"); btn.textContent = ""; btn.setAttribute("aria-label", "Сказать голосом");
  if (blob.size < 1200) { toast("Запись слишком короткая."); return; }
  btn.classList.add("wait"); btn.disabled = true;
  busy("Расшифровываю запись…");
  try {
    const r = await api("/voice", { method: "POST", raw: blob, headers: { "Content-Type": blob.type } });
    target.value = (target.value.trim() ? target.value.trim() + " " : "") + r.text;
    target.dispatchEvent(new Event("input"));
    target.focus();
    toast("Проверьте расшифровку и поправьте, если нужно.");
  } catch (e) { toast(e.message); }
  finally { busy(""); btn.classList.remove("wait"); btn.disabled = false; }
}

// --- навигация -------------------------------------------------------------------

const ROOT = new Set(["home", "welcome", "talk", "offline"]);
const TABS = ["talk", "talkmap", "mine"];               // три вкладки чата: под ними живут те же данные, чат не перезагружается
const SHEETS = new Set(["menu", "change"]);                       // выезжают поверх вкладки
const chatMode = () => !!S.info && S.info.mode === "chat";

function show(name) {
  if (Rec.media) stopRec();
  Talk.closeMenu();
  const inChat = x => TABS.includes(x) || SHEETS.has(x), sheet = SHEETS.has(name), was = S.screen;
  if (inChat(was) && !inChat(name)) Talk.leave();
  if (was === "talk" && inChat(name) && name !== "talk") Talk.away();      // и под листом лента должна остаться на месте
  if (TABS.includes(name)) S.tab = name;
  document.querySelectorAll(".screen").forEach(s => { s.hidden = s.id !== name && !(sheet && s.id === S.tab); });
  $("shade").hidden = !sheet;
  for (const x of [...TABS, "top", "qbar", "tabs"]) $(x).inert = sheet;
  S.screen = name;
  const tabs = inChat(name);
  $("qbar").hidden = $("tabs").hidden = !tabs; document.body.classList.toggle("tabbed", tabs);
  document.querySelectorAll("#tabs button").forEach(b => b.setAttribute("aria-current", b.dataset.tab === S.tab ? "page" : "false"));
  $("top").hidden = !S.me || tabs;
  $("mapBtn").hidden = !S.me || name === "map" || S.info.mode === "chat" || !S.me.published.length;
  const root = ROOT.has(name) || chatMode() && S.gate && (name === "chat" || name === "first" && !S.history.length);
  if (tg) { root ? tg.BackButton.hide() : tg.BackButton.show(); }
  const sc = $(name); if (sc && name !== "chat") sc.scrollTop = 0;
  if (name === "talk" && was !== "talk") Talk.returned();
  fit(); keyboard();
}

/** Клавиатура открыта — вкладки прячем: на маленьком экране место нужнее тексту. */
function keyboard() {
  const h = window.visualViewport ? visualViewport.height : innerHeight, w = innerWidth;
  if (keyboard.w !== w) { keyboard.w = w; keyboard.h = h; }
  keyboard.h = Math.max(keyboard.h, h);
  const a = document.activeElement;
  document.body.classList.toggle("typing", !!a && a.tagName === "TEXTAREA" && keyboard.h - h > 120);
}

/** Лист закрывается, если потянуть его вниз: за шапку всегда, за остальное — когда прокручен до начала. */
function pullDown(box) {
  let y0 = null, dy = 0, own = false;
  box.addEventListener("touchstart", e => {
    own = !!e.target.closest(".sheethead");
    y0 = e.touches.length === 1 && (own || box.scrollTop <= 0) ? e.touches[0].clientY : null; dy = 0;
  }, { passive: true });
  box.addEventListener("touchmove", e => {
    if (y0 === null) return;
    dy = e.touches[0].clientY - y0;
    if (dy < 0 && !own) { y0 = null; dy = 0; box.style.transform = ""; return; }
    if (dy > 8) { e.preventDefault(); box.style.transform = `translateY(${dy}px)`; }
  }, { passive: false });
  const end = () => { const far = y0 !== null && dy > 110; y0 = null; box.style.transform = ""; if (far) show(S.tab || "talk"); };
  box.addEventListener("touchend", end); box.addEventListener("touchcancel", () => { dy = 0; end(); });
}

function back() {
  if (S.screen === "summary") show("chat");
  else if (Talk.closeMenu()) return;
  else if (S.screen === "change" && Talk.changeUp()) return;
  else if (SHEETS.has(S.screen)) show(S.tab || "talk");
  else if (TABS.includes(S.screen)) Talk.up();
  else if (chatMode() && S.me) Talk.open();
  else if (S.screen === "backup") { loadHome(); }
  else loadHome();
}

// --- вход ------------------------------------------------------------------------

function renderWelcome() {
  const i = S.info;
  $("wQuestion").textContent = i.question;
  $("wIntro").textContent = i.intro || "";
  $("wIntro").hidden = !i.intro;
  $("codeField").hidden = i.access !== "invite";
  const inTg = !!(tg && tg.initData);
  $("getPass").disabled = !inTg || i.status === "closed";
  if (!inTg) $("getPass").textContent = "Пропуск выдаётся в Telegram";
  if (i.status === "closed") $("getPass").textContent = "Обсуждение завершено";
  // пропуск уже есть, осталось принять правила: их ввели позже или вход был по резервному коду
  const inside = !!S.pass;
  if (inside) { $("getPass").disabled = false; $("getPass").textContent = "Согласен с правилами, дальше"; }
  $("haveBackup").hidden = inside; if (inside) $("codeField").hidden = $("restoreBox").hidden = true;
  show("welcome");
  if (!inside) track("welcome");
}

async function getPass() {
  S.agreed = true;
  if (S.pass) { try { await enter(); } catch (e) { toast(e.message, 5000); } return; }
  busy("Получаю пропуск…");
  try {
    const pass = await obtainPass($("code").value.trim());
    S.pass = pass;
    store.set(S.passKey, pass);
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
  try { await enter(); store.set(S.passKey, code); toast("Вы вошли по резервному коду."); }
  catch (e) { S.pass = null; toast(e.message); }
}

// --- главная ---------------------------------------------------------------------

async function loadHome() {
  if (chatMode() && S.me) { Talk.open(); return; }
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
  busy("Загрузка…");
  try {
    S.me = await api("/me");
    if (S.me.rules === false && S.agreed) { await api("/rules", { method: "POST", body: {} }); S.me.rules = true; }
  } finally { busy(""); }
  if (S.me.rules === false) { renderWelcome(); return; }
  track("open");
  renderHome();
  if (S.info.mode === "chat") Talk.open();
}

function renderHome() {
  const m = S.me, chat = S.info.mode === "chat";
  $("talkBlock").hidden = !chat;
  $("posHead").textContent = chat ? "Разобраться наедине с ИИ" : "Ваша позиция";
  S.history = m.turns;
  const known = new Set(m.turns.map(t => t.key)), left = Out.load("say").filter(t => !known.has(t.key));
  S.history = S.history.concat(left); keepUnsaid();
  $("nick").textContent = m.nick;
  $("roundBadge").hidden = false;
  $("roundBadge").hidden = chat && m.status !== "closed";
  $("roundBadge").textContent = m.status === "closed" ? "завершено" : `раунд ${m.round}`;
  if (chat) return;             // здесь главный экран — сам чат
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
  for (const t of turns) { box.append(el("div", { class: "msg " + t.role }, t.text)); if (t.role === "user") box.append(sayStatus(t, turns)); }
  // Кнопка появляется, когда фасилитатор всё уточнил. Пока его вопрос ждёт ответа, её нет.
  const said = turns.filter(t => t.role === "user").length, last = turns[turns.length - 1];
  const waiting = !last || last.role === "user";
  if (waiting && last && !last.st && !S.saying) S.aiDown = true;        // вернулся, а ответа ИИ всё нет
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
  const t = { role: "user", text, key: newKey() };
  S.history.push(t);
  await sayTurn(t, false);
}

/** Что с сообщением: отправляется, отправлено, не отправлено, ИИ молчит. */
function sayStatus(t, turns) {
  const again = (label, fn) => el("button", { type: "button", onclick: fn }, label);
  if (t.st === "sending") return el("div", { class: "sendst" }, "Отправляется…");
  if (t.st === "failed") return el("div", { class: "sendst bad" }, el("span", null, "Не отправлено"),
    again("Отправить ещё раз", () => sayTurn(t, false)),
    again("Убрать", () => { S.history.splice(S.history.indexOf(t), 1); keepUnsaid(); S.history.length ? renderMessages(S.history) : Talk.open(); }));
  if (t === turns[turns.length - 1]) return el("div", { class: "sendst" }, el("span", null, "Отправлено. ИИ пока не ответил"), again("Спросить ещё раз", () => sayTurn(t, true)));
  return el("div", { class: "sendst" }, "Отправлено");
}

function keepUnsaid() { Out.save("say", S.history.filter(t => t.st === "failed" || t.st === "sending").map(t => ({ role: "user", text: t.text, key: t.key, st: "failed" }))); }

/** Показывать реплику ИИ, пока она пишется. */
async function watchReply(box) {
  let n = 0;
  await new Promise(f => setTimeout(f, 500));
  while (S.saying && box.isConnected) {
    let r;
    try { r = await api(`/say/live?n=${n}`); } catch (e) { return; }
    if (!S.saying || !box.isConnected) return;
    if (r.text) {
      const c = $("chat"), low = c.scrollHeight - c.scrollTop - c.clientHeight < 80;
      n = [...r.text].length; box.classList.remove("typing"); box.textContent = r.text;
      if (low) c.scrollTop = c.scrollHeight;
    }
    await new Promise(f => setTimeout(f, r.on ? 200 : 600));
  }
}

async function sayTurn(t, again) {
  if (S.saying) return;
  S.saying = true; S.ready = false; S.aiDown = false;
  if (!again) { S.history.splice(S.history.indexOf(t), 1); S.history.push(t); t.st = "sending"; keepUnsaid(); }
  renderMessages(S.history);
  if (again) $("messages").lastChild.remove();
  const typing = el("div", { class: "msg facilitator typing" }, "Фасилитатор пишет");
  $("messages").append(typing);
  watchReply(typing);
  $("chat").scrollTop = $("chat").scrollHeight;
  $("chatSend").disabled = true;
  try {
    const r = await api("/say", { method: "POST", wait: 100000, body: again ? { again: true } : { text: t.text, key: t.key } });
    delete t.st;
    S.history.push({ role: "facilitator", text: r.reply }); S.ready = r.ready;
    renderMessages(S.history);
    $("formulate").classList.toggle("ready", !!r.ready);
  } catch (e) {
    if (e.saved) delete t.st; else if (!again) t.st = "failed";
    S.aiDown = true; renderMessages(S.history);      // ИИ не ответил: дальше можно и без него
    toast(e.saved ? "Сообщение дошло, но ИИ пока не ответил" : e.message, 5000);
  } finally { S.saying = false; keepUnsaid(); $("chatSend").disabled = false; }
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
  $("rulesNo").onclick = () => { if (!S.pass) track("no"); toast("Без согласия с правилами участвовать нельзя. Можно просто закрыть окно.", 5000); };
  $("haveBackup").onclick = () => { $("restoreBox").hidden = !$("restoreBox").hidden; };
  $("restoreBtn").onclick = restore;
  $("copyBackup").onclick = async () => {
    try { await navigator.clipboard.writeText(S.pass); toast("Скопировано. Сохраните в надёжном месте."); }
    catch (e) { toast("Не удалось скопировать. Выделите код и скопируйте вручную."); }
  };
  $("backupDone").onclick = () => (S.me ? loadHome() : enter()).catch(e => toast(e.message));
  $("openTalk").onclick = $("offlineAgain").onclick = Talk.open;
  $("menuBtn").onclick = () => show("menu"); $("menuAi").onclick = openChat;
  $("menuBackup").onclick = () => { $("backupCode").textContent = S.pass; show("backup"); };
  $("shade").onclick = () => show(S.tab || "talk");
  document.querySelectorAll(".sheetx").forEach(b => { b.onclick = () => show(S.tab || "talk"); });
  document.querySelectorAll(".sheet").forEach(pullDown);
  addEventListener("keydown", e => { if (e.key === "Escape" && (SHEETS.has(S.screen) || TABS.includes(S.screen) && S.screen !== "talk" || !$("ctx").hidden)) back(); });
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
  wireMic("chatMic", "chatInput"); wireMic("paraMic", "paraInput");
  wireMic("replyMic", "replyInput"); wireMic("fixMic", "fixInput");
  if (tg) tg.BackButton.onClick(back);
  const resized = () => { fit(); keyboard(); };
  addEventListener("resize", resized);
  if (window.visualViewport) visualViewport.addEventListener("resize", keyboard);
  addEventListener("focusin", keyboard); addEventListener("focusout", () => setTimeout(keyboard, 60));
  if (tg && tg.onEvent) tg.onEvent("viewportChanged", resized);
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
  document.title = S.info.question;
  wire();
  S.passKey = await findPassKey();
  S.pass = store.get(S.passKey);
  if (S.pass) {
    try { await enter(); return; }
    catch (e) { if (e.status !== 401) { toast(e.message); } S.pass = null; }
  }
  renderWelcome();
}

main();
