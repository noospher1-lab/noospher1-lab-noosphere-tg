/* Распознавание речи прямо на телефоне. Звук приходит сюда со страницы и дальше никуда не идёт:
 * из сети загружаются только библиотека и модель. */
import { pipeline, env } from "https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2/dist/transformers.min.js";
env.allowLocalModels = false;

let asr = null, key = "";

async function gpu() {
  try {
    const a = navigator.gpu && await navigator.gpu.requestAdapter();
    return a ? { f16: a.features.has("shader-f16"), name: [a.info && a.info.vendor, a.info && a.info.architecture].filter(Boolean).join(" ") } : null;
  } catch (e) { return null; }
}

async function load({ model, device }) {
  if (key === model + device) return 0;
  if (asr) { await asr.dispose(); asr = null; key = ""; }
  const g = device === "webgpu" ? await gpu() : null;
  const q = model.includes("turbo") && g && g.f16 ? "q4f16" : "q4";
  const t = performance.now(), files = {};
  asr = await pipeline("automatic-speech-recognition", "onnx-community/" + model, {
    device, dtype: device === "webgpu" ? { encoder_model: q, decoder_model_merged: q } : "q8",
    progress_callback: p => {
      if (p.status !== "progress" || !p.total) return;
      files[p.file] = [p.loaded, p.total];
      const s = Object.values(files).reduce((a, x) => [a[0] + x[0], a[1] + x[1]], [0, 0]);
      postMessage({ type: "progress", loaded: s[0], total: s[1] });
    },
  });
  postMessage({ type: "warming" });
  await asr(new Float32Array(16000), { language: "ru", task: "transcribe", max_new_tokens: 4 });   // первый запуск всегда медленный
  key = model + device;
  return performance.now() - t;
}

onmessage = async ({ data: m }) => {
  try {
    if (m.type === "probe") postMessage({ type: "probe", gpu: await gpu() });
    if (m.type === "load") postMessage({ type: "loaded", ms: await load(m) });
    if (m.type === "run") {
      const t = performance.now();
      const r = await asr(m.audio, { language: m.lang, task: "transcribe", chunk_length_s: 30, stride_length_s: 5 });
      postMessage({ type: "text", text: r.text.trim(), ms: performance.now() - t });
    }
  } catch (e) { postMessage({ type: "error", at: m.type, text: String(e && e.message || e).slice(0, 300) }); }
};
