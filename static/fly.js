/* Как мысль уходит из разговора на карту.
 * Слова человека подсвечиваются в его сообщении, собираются в карточку, карточка
 * сжимается в точку и встаёт на карту. Показывается только то, что произошло на
 * самом деле: до закрытия раунда мысль стоит пунктиром («ждёт»), а «+1» у чужой
 * позиции появляется, когда человек сам подтвердил, что она его.
 * Касание экрана пропускает показ; при «уменьшить движение» сразу виден итог. */
"use strict";

const Fly = (() => {
  const STEM = 5, MAX_SRC = 3, MAX_AROUND = 8;
  let run = null;

  // --- из каких слов собралась мысль ------------------------------------------------

  const words = s => (s.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []).filter(w => w.length >= 4);
  const stem = w => w.toLowerCase().slice(0, STEM);

  /** Кусок сообщения до ~190 знаков вокруг предложения с самым большим совпадением. */
  function excerpt(text, stems) {
    const t = text.replace(/\s+/g, " ").trim();
    if (t.length <= 190) return t;
    const parts = t.match(/[^.!?…]+[.!?…]*\s*/g) || [t];
    let best = 0, score = -1;
    parts.forEach((p, i) => {
      const s = new Set(words(p).map(stem).filter(x => stems.has(x))).size;
      if (s > score) { score = s; best = i; }
    });
    let out = parts[best], i = best + 1;
    while (i < parts.length && (out + parts[i]).length <= 190) out += parts[i++];
    const cutStart = best > 0, cutEnd = i < parts.length;
    out = out.trim();
    if (out.length > 190) return (cutStart ? "…" : "") + out.slice(0, 190).replace(/\s\S*$/, "") + "…";
    return (cutStart ? "… " : "") + out + (cutEnd ? " …" : "");
  }

  /** Для каждого тезиса — сообщение человека, с которым больше всего общих слов. */
  function sources(theses, turns) {
    const mine = turns.filter(t => t.role === "user" && t.text.trim());
    if (!mine.length) return { msgs: [], from: [] };
    const sets = mine.map(t => new Set(words(t.text).map(stem)));
    const longest = mine.reduce((b, t, i) => t.text.length > mine[b].text.length ? i : b, 0);
    const pick = theses.map(th => {
      const st = [...new Set(words(th).map(stem))];
      let best = -1, score = 0;
      sets.forEach((s, i) => { const n = st.filter(x => s.has(x)).length; if (n > score) { score = n; best = i; } });
      return best < 0 ? longest : best;
    });
    const used = [...new Set(pick)].slice(0, MAX_SRC).sort((a, b) => a - b);
    const stems = new Set(theses.flatMap(words).map(stem));
    return { msgs: used.map(i => ({ text: excerpt(mine[i].text, stems), stems })),
             from: pick.map(i => Math.max(0, used.indexOf(i))) };
  }

  function msgView(m) {
    const box = el("div", { class: "msg user" });
    for (const p of m.text.split(/([\p{L}\p{N}]+)/u))
      box.append(p.length >= 4 && m.stems.has(stem(p)) ? el("span", { class: "hit" }, p) : document.createTextNode(p));
    return box;
  }

  // --- карта ------------------------------------------------------------------------

  // места вокруг центра, в долях сцены; ближние к центру занимаются первыми
  const SPOTS = [[.17, .2], [.83, .78], [.83, .2], [.17, .78], [.5, .13], [.5, .86], [.13, .49], [.87, .49]];

  function node(c, x, y, max) {
    const n = c.supporters + c.pending;
    const d = Math.round(26 + 26 * Math.sqrt(n / max));
    return el("div", { class: "fnode", style: `left:${x * 100}%;top:${y * 100}%` },
      el("i", { style: `width:${d}px;height:${d}px` }, c.supporters), el("span", null, c.title));
  }

  function drawStage(stage, cards, target) {
    stage.replaceChildren(el("div", { class: "forbit" }), el("div", { class: "forbit two" }));
    const around = cards.filter(c => !target || c.id !== target.id).slice(0, MAX_AROUND);
    const max = Math.max(1, ...cards.map(c => c.supporters + c.pending));
    around.forEach((c, i) => stage.append(node(c, SPOTS[i][0], SPOTS[i][1], max)));
    if (target) {
      const t = cards.find(c => c.id === target.id);
      stage.append(el("div", { class: "fnode big", style: "left:50%;top:49%" },
        el("i", null, t ? t.supporters : 0), el("span", null, target.title)));
    }
  }

  // --- ход показа -------------------------------------------------------------------

  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

  function anim(node, frames, opts) {
    const a = node.animate(frames, Object.assign({ fill: "both", easing: "cubic-bezier(.4,0,.2,1)" }, opts));
    run.anims.push(a);
    if (run.skip) a.finish();
    return a.finished.catch(() => {});
  }

  function wait(ms) {
    if (run.skip) return Promise.resolve();
    return new Promise(res => { const t = setTimeout(res, ms); run.wakes.push(() => { clearTimeout(t); res(); }); });
  }

  function skip() {
    if (!run || run.skip) return;
    run.skip = true;
    run.anims.forEach(a => { try { a.finish(); } catch (e) {} });
    run.wakes.forEach(f => f());
  }

  /** o: { theses, turns?, cards, target?, waiting, fromRect?, title, text } */
  async function play(o) {
    if (run) skip();
    const me = run = { skip: calm(), anims: [], wakes: [] };
    const alive = () => run === me && S.screen === "fly";
    const box = $("flyBox"), stage = $("flyStage"), src = $("flySrc"), card = $("flyCard"), foot = $("flyFoot");
    [stage, src, card, foot].forEach(n => n.getAnimations({ subtree: true }).forEach(a => a.cancel()));
    show("fly");
    $("flyTitle").textContent = o.title; $("flyText").textContent = o.text;
    foot.inert = true;
    drawStage(stage, o.cards || [], o.target);
    const own = el("div", { class: "fnode own" + (o.waiting ? " waits" : "") }, el("i", null, o.target ? "" : "вы"),
      o.target ? null : el("span", null, o.waiting ? "ждёт закрытия раунда" : "ваша позиция"));
    own.style.left = "50%"; own.style.top = "49%";
    stage.append(own);
    const lis = o.theses.map(t => el("li", null, t));
    card.replaceChildren(el("ul", null, lis));
    const found = o.turns ? sources(o.theses, o.turns) : { msgs: [], from: [] };
    const msgs = found.msgs.map(msgView);
    src.replaceChildren(...msgs);

    // исходное состояние
    const hide = n => anim(n, [{ opacity: 0 }, { opacity: 0 }], { duration: 1 });
    hide(stage); hide(own); hide(foot);
    const b = box.getBoundingClientRect();
    const at = n => n.getBoundingClientRect();

    if (msgs.length) {
      hide(card);
      // 1. сообщения человека, в них загораются слова, из которых собралась мысль
      await Promise.all(msgs.map((m, i) => anim(m, [{ opacity: 0, transform: "translateY(14px)" }, { opacity: 1, transform: "none" }],
        { duration: 380, delay: i * 90 })));
      if (!alive()) return;
      msgs.forEach(m => m.classList.add("lit"));
      await wait(1000);
      if (!alive()) return;
      // 2. тезисы поднимаются из своих сообщений и складываются в карточку
      haptic("success");
      const from = msgs.map(at);
      msgs.forEach(m => anim(m, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(.96)" }], { duration: 520, delay: 160 }));
      anim(card, [{ opacity: 0, transform: "scale(.94)" }, { opacity: 1, transform: "none" }], { duration: 460, delay: 200 });
      await Promise.all(lis.map((li, i) => {
        const r = at(li), f = from[found.from[i]] || from[0];
        return anim(li, [{ opacity: 0, transform: `translate(${f.left - r.left + 10}px, ${f.top + f.height / 2 - r.top - r.height / 2}px)` },
          { opacity: 1, offset: .35 }, { opacity: 1, transform: "none" }],
          { duration: 720, delay: 120 + i * 130, easing: "cubic-bezier(.2,.8,.2,1)" });
      }));
    } else {
      // карточка уже на экране: поднимается оттуда, где человек её подтвердил
      const c = at(card), f = o.fromRect;
      await anim(card, [f ? { opacity: 1, transform: `translate(${f.left - c.left}px, ${f.top - c.top}px)` } : { opacity: 0, transform: "scale(.94)" },
        { opacity: 1, transform: "none" }], { duration: 520, easing: "cubic-bezier(.2,.8,.2,1)" });
    }
    if (!alive()) return;
    await wait(msgs.length ? 1300 : 700);
    if (!alive()) return;

    // 3. карточка сжимается и по дуге уходит на карту
    const c = at(card), dot = at(o.target ? stage.querySelector(".fnode.big i") : own.firstChild), k = (o.target ? 54 : dot.width) / c.width;
    const dx = dot.left + dot.width / 2 - (c.left + c.width / 2), dy = dot.top + dot.height / 2 - (c.top + c.height / 2);
    anim(stage, [{ opacity: 0, transform: "scale(1.12)" }, { opacity: 1, transform: "none" }], { duration: 900 });
    const squeeze = Math.min(1, c.width / c.height);
    await anim(card, [
      { opacity: 1, transform: "none", borderRadius: "14px" },
      { opacity: 1, transform: `translate(${b.width * .1}px, ${-Math.min(90, b.height * .14)}px) scale(.55)`, borderRadius: "40px", offset: .45 },
      { opacity: .9, transform: `translate(${dx}px, ${dy}px) scale(${k}, ${k * squeeze})`, borderRadius: "50%", offset: .97 },
      { opacity: 0, transform: `translate(${dx}px, ${dy}px) scale(${k}, ${k * squeeze})`, borderRadius: "50%" }],
      { duration: 1050, easing: "cubic-bezier(.5,0,.3,1)" });
    if (!alive()) return;

    // 4. мысль встала на место
    haptic("success");
    const ring = el("div", { class: "fring" }); stage.append(ring);
    anim(ring, [{ opacity: .7, transform: "translate(-50%,-50%) scale(.5)" }, { opacity: 0, transform: "translate(-50%,-50%) scale(3)" }], { duration: 900, easing: "ease-out" });
    if (o.target) {
      const big = stage.querySelector(".fnode.big i");
      anim(big, [{ transform: "none" }, { transform: "scale(1.18)", offset: .4 }, { transform: "none" }], { duration: 520 });
      const plus = el("b", { class: "fplus" }, "+1");
      stage.querySelector(".fnode.big").append(plus);
      await anim(plus, [{ opacity: 0, transform: "translateY(16px) scale(.6)" }, { opacity: 1, transform: "none" }], { duration: 480, easing: "cubic-bezier(.2,1.4,.4,1)" });
    } else {
      await anim(own, [{ opacity: 1, transform: "translate(-50%,-50%) scale(.8)" }, { opacity: 1, transform: "translate(-50%,-50%) scale(1.12)", offset: .5 },
        { opacity: 1, transform: "translate(-50%,-50%)" }], { duration: 460 });
    }
    if (!alive()) return;
    foot.inert = false;
    await anim(foot, [{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "none" }], { duration: 380 });
    me.done = true;
  }

  return { play, skip, sources };
})();
