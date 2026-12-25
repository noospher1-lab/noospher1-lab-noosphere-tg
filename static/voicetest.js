"use strict";
const $ = id => document.getElementById(id);
const mb = x => (x / 1e6).toFixed(0), sec = ms => (ms / 1000).toFixed(1).replace(".", ",");
const log = [];
let w, media = null, chunks = [], held = false, busy = false, spoke = 0, current = "", about = "";

function start() {
  w = new Worker("/voicetest/worker.js", { type: "module" });
  w.onmessage = ({ data: m }) => on[m.type](m);
  w.onerror = () => fail("Не загрузилась программа распознавания. Проверьте интернет и обновите страницу.");
  w.postMessage({ type: "probe" });
}
function fail(t) { busy = false; $("load").disabled = false; $("bar").hidden = true; $("rec").disabled = false; $("state").textContent = t; }

const on = {
  probe({ gpu }) {
    const mem = navigator.deviceMemory;
    about = [gpu ? `видеочип: есть${gpu.name ? " (" + gpu.name + ")" : ""}${gpu.f16 ? ", f16" : ""}` : "видеочип: недоступен",
      mem ? `память: ${mem === 8 ? "8 ГБ или больше" : mem + " ГБ"}` : "", `ядер: ${navigator.hardwareConcurrency || "?"}`,
      `потоки: ${window.crossOriginIsolated ? "да" : "нет"}`].filter(Boolean).join(", ");
    $("dev").textContent = about[0].toUpperCase() + about.slice(1) + ".";
    if (!gpu) { $("device").value = "wasm"; $("device").options[0].disabled = true; $("model").value = "whisper-base"; }
    $("load").disabled = false;
  },
  progress(m) { $("bar").hidden = false; $("bar").value = m.loaded / m.total; $("state").textContent = `Загружаю: ${mb(m.loaded)} из ${mb(m.total)} МБ`; },
  warming() { $("bar").hidden = true; $("state").textContent = "Запускаю модель…"; },
  loaded(m) {
    busy = false; $("load").disabled = false; $("bar").hidden = true;
    current = `${$("model").value}, ${$("device").value}`;
    if (m.ms) log.push(`${current}: загрузка ${sec(m.ms)} с`);
    $("state").textContent = m.ms ? `Готово за ${sec(m.ms)} с.` : "Модель уже загружена.";
    $("talk").hidden = false; $("copy").hidden = false; $("talk").scrollIntoView({ block: "nearest" });
  },
  text(m) {
    busy = false; $("rec").disabled = false; $("rec").textContent = "Зажмите и говорите";
    const ru = $("lang").value === "ru", s = ru ? score($("say").textContent, m.text) : null, off = !navigator.onLine;
    const box = document.createElement("div"); box.className = "box res";
    const p = (t, c) => { const e = document.createElement("p"); e.textContent = t; if (c) e.className = c; box.append(e); };
    p(m.text || "(ничего не услышал)");
    p(`Говорили ${sec(spoke)} с, распознал за ${sec(m.ms)} с`, m.ms < 3000 ? "good" : "bad");
    if (s) p(`Слов из образца верно: ${s[0]} из ${s[1]}`, "hint");
    if (off) p("Телефон был без интернета: звук точно никуда не ушёл.", "good");
    p(current, "hint");
    $("out").prepend(box);
    log.push(`${current}: речь ${sec(spoke)} с, распознал за ${sec(m.ms)} с${s ? `, слов ${s[0]}/${s[1]}` : ""}${off ? ", без интернета" : ""}. «${m.text}»`);
  },
  error(m) {
    log.push(`${$("model").value}, ${$("device").value}: ошибка (${m.at}): ${m.text}`); $("copy").hidden = false;
    $("rec").textContent = "Зажмите и говорите";
    fail((m.at === "load" ? "Модель не запустилась. Попробуйте модель поменьше или процессор. " : "Не распознал. ") + m.text);
  },
};

/** Сколько слов образца нашлось в распознанном, в том же порядке. «300» и «триста» — одно и то же. */
function score(a, b) {
  const ws = s => (s.toLowerCase().replace(/ё/g, "е").replace(/\b300\b/g, "триста").match(/[\p{L}\p{N}]+/gu) || []);
  const x = ws(a), y = ws(b), d = Array(y.length + 1).fill(0);
  for (const i of x) for (let j = 1, diag = 0; j <= y.length; j++) { const up = d[j]; d[j] = i === y[j - 1] ? diag + 1 : Math.max(up, d[j - 1]); diag = up; }
  return [d[y.length], x.length];
}

$("load").onclick = () => {
  if (busy) return;
  busy = true; $("load").disabled = true; $("state").textContent = "Начинаю загрузку…"; $("talk").hidden = true;
  w.postMessage({ type: "load", model: $("model").value, device: $("device").value });
};
$("lang").onchange = () => { const ru = $("lang").value === "ru"; $("say").hidden = !ru; $("readHint").textContent = ru ? "Прочитайте вслух:" : "Скажите любую фразу на этом языке."; };

async function down() {
  if (busy || media || held) return;
  held = true;
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (e) { held = false; $("state").textContent = "Нет доступа к микрофону."; return; }
  if (!held) { stream.getTracks().forEach(t => t.stop()); return; }
  chunks = []; const r = media = new MediaRecorder(stream), t = Date.now();
  r.ondataavailable = e => chunks.push(e.data);
  r.onstop = async () => {
    stream.getTracks().forEach(x => x.stop()); media = null;
    $("rec").classList.remove("on");
    if (Date.now() - t < 600) { $("rec").textContent = "Зажмите и говорите"; return; }
    busy = true; $("rec").disabled = true; $("rec").textContent = "Распознаю…";
    try {
      const c = new AudioContext({ sampleRate: 16000 }), b = await c.decodeAudioData(await new Blob(chunks, { type: r.mimeType }).arrayBuffer());
      c.close(); chunks = []; spoke = b.duration * 1000;
      const a = b.getChannelData(0).slice();
      w.postMessage({ type: "run", audio: a, lang: $("lang").value }, [a.buffer]);
    } catch (e) { on.error({ at: "запись", text: String(e.message || e) }); }
  };
  r.start(); $("rec").classList.add("on"); $("rec").textContent = "Говорите…";
}
function up() { held = false; if (media && media.state === "recording") media.stop(); }
$("rec").addEventListener("pointerdown", e => { e.preventDefault(); try { $("rec").setPointerCapture(e.pointerId); } catch (x) {} down(); });
["pointerup", "pointercancel"].forEach(n => $("rec").addEventListener(n, up));
$("rec").addEventListener("contextmenu", e => e.preventDefault());

$("copy").onclick = async () => {
  const t = [navigator.userAgent, about, ...log].join("\n");
  try { await navigator.clipboard.writeText(t); $("copy").textContent = "Скопировано"; }
  catch (e) { const a = document.createElement("textarea"); a.value = t; a.rows = 8; a.style.width = "100%"; $("copy").after(a); a.select(); }
};
start();
