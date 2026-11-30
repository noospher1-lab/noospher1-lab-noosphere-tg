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
  const devUser = qs.get("dev_user");
  const authQ = init ? "init=" + encodeURIComponent(init)
    : (dev ? "dev_chat=" + encodeURIComponent(dev) + (devUser ? "&dev_user=" + encodeURIComponent(devUser) : "") : "");
  // POST-запросы: в Telegram — подпись в заголовке, в разработке — те же параметры в адресе
  const apiPost = (path, body) => fetch(path + (dev && !init ? "?" + authQ : ""), {
    method: "POST", headers: Object.assign({ "Content-Type": "application/json" }, init ? { "X-Init-Data": init } : {}),
    body: JSON.stringify(body) });
  let me = null, regionList = [], regionMin = 5, admin = false, chatSettings = { regions: "off" };
  const MODES = [["off", "Не спрашивать", "Регион не нужен и не сохраняется даже с голосом."],
    ["optional", "По желанию", "Голосовать можно без региона. Разбивка — по тем, кто указал."],
    ["required", "Обязательно", "Без региона голосовать нельзя. Для серьёзных решений."]];
  const modeName = (m) => (MODES.find((x) => x[0] === m) || MODES[0])[1].toLowerCase();

  const REL = { support: "за", refute: "против", qualify: "уточнение", answer: "ответ", question: "вопрос" };

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const btn = (cls, text) => { const b = el("button", cls, text); b.type = "button"; return b; };

  let chat = null;
  const topics = new Map();   // id -> topic (с synth)
  const msgs = new Map();     // id -> сообщение по существу (шум сервер не отдаёт)
  const polls = new Map();    // id -> опрос
  let view = "tree";          // tree | graph
  let openTopic = null;       // null = список тем
  const expanded = new Set(); // раскрытые позиции: "тема:индекс"
  let graphTopic = "all";

  // ---------- общее ----------
  function ago(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "только что";
    if (s < 3600) return Math.floor(s / 60) + " мин назад";
    if (s < 86400) return Math.floor(s / 3600) + " ч назад";
    return new Date(ts * 1000).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
  }
  function short(t, n) { t = (t || "").replace(/\s+/g, " ").trim(); return t.length > n ? t.slice(0, n - 1) + "…" : t; }
  function plural(n, one, few, many) {
    const m10 = n % 10, m100 = n % 100;
    if (m10 === 1 && m100 !== 11) return n + " " + one;
    if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return n + " " + few;
    return n + " " + many;
  }
  function openLink(url) {
    if (tg && tg.openTelegramLink && url.startsWith("https://t.me/")) tg.openTelegramLink(url);
    else window.open(url, "_blank", "noopener");
  }
  function topicMsgs(tid) { return [...msgs.values()].filter((m) => m.topic === tid); }
  function topicPolls(tid) { return [...polls.values()].filter((p) => p.topic === tid); }
  function lastActivity(tid) {
    let t = 0;
    for (const m of topicMsgs(tid)) t = Math.max(t, m.date);
    return t;
  }
  function openQuestions(t) {
    const s = t.synth;
    if (s && s.open_questions) return s.open_questions.filter((q) => msgs.has(q.message_id));
    return [];
  }

  // ---------- уровень 1: темы ----------
  function renderHome(root) {
    const list = [...topics.values()]
      .filter((t) => topicMsgs(t.id).length || topicPolls(t.id).length || t.id !== 0)
      .sort((a, b) => lastActivity(b.id) - lastActivity(a.id));
    const sec = el("div", "sec");
    sec.append(el("h3", null, "Темы"));
    if (!list.length) {
      sec.append(el("p", "muted", "Тем пока нет. Откройте первую в чате: /topic Название"));
    }
    for (const t of list) {
      const s = t.synth || {};
      const card = btn("tcard");
      card.append(el("span", "name", t.title));
      const line = s.summary || (topicMsgs(t.id).length ? "Карта темы появится, когда наберётся несколько доводов." : "Обсуждение ещё не началось.");
      card.append(el("span", "line", line));
      if (s.conclusions && s.conclusions.length) { const c = s.conclusions[0].text; card.append(el("span", "agree", "Сошлись: " + c.charAt(0).toLowerCase() + c.slice(1))); }
      const b = el("span", "badges");
      const npos = (s.positions || []).length, nq = openQuestions(t).length, np = topicPolls(t.id).length, nx = (s.cruxes || []).length;
      if (npos) b.append(el("span", "badge", plural(npos, "вариант", "варианта", "вариантов")));
      if (nx) b.append(el("span", "badge", plural(nx, "точка спора", "точки спора", "точек спора")));
      if (nq) b.append(el("span", "badge q", plural(nq, "без ответа", "без ответа", "без ответа")));
      if (np) b.append(el("span", "badge v", plural(np, "голосование", "голосования", "голосований")));
      const la = lastActivity(t.id);
      if (la) b.append(el("span", "badge", ago(la)));
      card.append(b);
      card.onclick = () => go(t.id);
      sec.append(card);
    }
    root.append(sec);
  }

  // ---------- уровень 2: внутри темы ----------
  function section(title, extra) {
    const s = el("div", "sec"); const h = el("h3"); h.append(el("span", null, title));
    if (extra) h.append(el("span", null, extra));
    s.append(h); return s;
  }

  function renderTopic(root, t) {
    const back = btn("back", "← Все темы"); back.onclick = () => go(null);
    root.append(back);
    const head = el("div", "sec");
    head.append(el("h2", "topic", t.title));
    if (t.link) { const a = btn("topiclink", "Открыть тему в чате"); a.onclick = () => openLink(t.link); head.append(a); }
    root.append(head);
    const s = t.synth || {};
    let shown = 0;

    if (s.summary) { const sec = section("Где сейчас спор"); sec.append(el("p", "summary", s.summary)); root.append(sec); shown++; }

    if (s.positions && s.positions.length) {
      const sec = section("Варианты", "люди");
      // мерить от тех, кто занял позицию, а не от всех, кто писал: факт или
      // вопрос — ещё не позиция, иначе все варианты выглядят пустыми
      const base = Math.max(s.with_position || s.participants || 0, ...s.positions.map((p) => p.people), 1);
      const topicHasPoll = s.positions.some((p) => p.poll && polls.has(p.poll.poll_id));
      const vote = (p) => {
        const poll = p.poll && polls.get(p.poll.poll_id);
        if (!poll || !poll.tracked || !poll.options[p.poll.option]) return null;
        const v = poll.options[p.poll.option].votes;
        return { v, pct: poll.total ? Math.round(100 * v / poll.total) : 0 };
      };
      // порядок по большей из двух долей: в чате и в голосовании,
      // чтобы лидер опроса не оказался внизу из-за того, что о нём мало писали
      const ranked = s.positions.map((p) => ({ p, vt: vote(p), talk: Math.round(100 * p.people / base) }))
        .sort((a, b) => Math.max(b.talk, b.vt ? b.vt.pct : 0) - Math.max(a.talk, a.vt ? a.vt.pct : 0));
      ranked.forEach(({ p, vt, talk }) => {
        const key = t.id + ":" + p.title;
        const box = el("div", "pos");
        const b = btn(); b.setAttribute("aria-expanded", expanded.has(key));
        const h = el("span", "head");
        h.append(el("span", null, p.title), el("span", "pnum", p.people + " из " + base + " " + (expanded.has(key) ? "▴" : "▾")));
        const meter = el("span", "meter"); const fill = el("i"); fill.style.width = talk + "%"; meter.append(fill);
        b.append(h, meter);
        if (vt) {
          b.append(el("span", "pvote", "В голосовании: " + plural(vt.v, "голос", "голоса", "голосов") + " · " + vt.pct + "%"));
          if (Math.abs(vt.pct - talk) >= 25) {
            b.append(el("span", "pdiff", vt.pct > talk
              ? "В голосовании этот вариант поддержали заметно больше, чем высказались в чате"
              : "В чате за этот вариант высказались заметно больше, чем проголосовали"));
          }
        } else if (topicHasPoll) {
          b.append(el("span", "pnovote", "Такого пункта в голосовании нет"));
        }
        b.onclick = () => { expanded.has(key) ? expanded.delete(key) : expanded.add(key); render(); };
        box.append(b);
        if (expanded.has(key)) {
          const body = el("div", "body");
          for (const [k, label, list] of [["for", "За", p.for], ["against", "Против", p.against]]) {
            if (!list || !list.length) continue;
            const g = el("div", "args " + k); g.append(el("h4", null, label));
            for (const a of list) {
              const r = btn("arg"); r.append(el("span", "grow", a.text));
              if (a.fact) r.append(el("span", "fact", "факт"));
              r.onclick = () => evidence(a.text, a.message_ids);
              g.append(r);
            }
            body.append(g);
          }
          const who = btn("arg"); who.append(el("span", "grow", "Кто это высказывал"), el("span", "chev", plural(p.message_ids.length, "сообщение", "сообщения", "сообщений")));
          who.onclick = () => evidence(p.title, p.message_ids);
          body.append(who);
          if ((p.macros && p.macros.length) || (p.regions && p.regions.length) || p.regions_unknown) {
            const g = el("div", "args regions"); g.append(el("h4", null, "По регионам, со слов участников"));
            for (const r of (p.macros || []).concat(p.regions || [])) {
              const row = el("div", "regrow pr");
              const bar = el("span", "rbars"); const f = el("i", "seg s0"); f.style.width = Math.round(100 * r.people / Math.max(p.people, 1)) + "%"; bar.append(f);
              row.append(el("span", "rname", r.region), bar, el("span", "rlead", String(r.people)));
              g.append(row);
            }
            if (p.regions_unknown) g.append(el("p", "muted small", "Не указали регион: " + p.regions_unknown + ". Регионы, где меньше " + regionMin + " человек, не показываем."));
            body.append(g);
          }
          box.append(body);
        }
        sec.append(box);
      });
      root.append(sec); shown++;
    }

    if (s.cruxes && s.cruxes.length) {
      const sec = section("Точки спора");
      for (const c of s.cruxes) {
        const r = btn("item"); const g = el("span", "grow"); g.append(el("span", null, c.text));
        r.append(el("span", "bar x"), g); r.onclick = () => evidence(c.text, c.message_ids);
        sec.append(r);
      }
      root.append(sec); shown++;
    }

    const oq = openQuestions(t);
    if (oq.length) {
      const sec = section("Без ответа");
      for (const q of oq) {
        const m = msgs.get(q.message_id);
        const r = btn("item"); const g = el("span", "grow"); g.append(el("span", null, short(q.text, 180)));
        if (m) g.append(el("span", "sub", m.author + " · " + ago(m.date)));
        r.append(el("span", "bar q"), g); r.onclick = () => evidence(q.text, [q.message_id]);
        sec.append(r);
      }
      root.append(sec); shown++;
    }

    if (s.conclusions && s.conclusions.length) {
      const sec = section("Согласились");
      for (const c of s.conclusions) {
        const r = btn("item"); const g = el("span", "grow"); g.append(el("span", null, c.text));
        r.append(el("span", "bar c"), g); r.onclick = () => evidence(c.text, c.message_ids);
        sec.append(r);
      }
      root.append(sec); shown++;
    }

    const tp = topicPolls(t.id);
    if (tp.length) {
      const sec = section("Голосования");
      for (const p of tp) sec.append(pollCard(p));
      root.append(sec); shown++;
    }

    if (!shown) {
      root.append(el("p", "muted", topicMsgs(t.id).length
        ? "Карта темы собирается. Она появится, когда в теме будет несколько доводов по существу."
        : "В теме пока нет сообщений по существу."));
    }
  }

  const regionOpen = new Set(), regionDetail = new Set();
  function pollCard(p) {
    const box = el("div", "poll");
    box.append(el("span", "q", p.question));
    const isMap = p.source === "map";
    const mine = me && me.votes ? me.votes[p.id] : undefined;
    const canVote = isMap && !p.closed && me && mine === undefined;
    const top = Math.max(...p.options.map((o) => o.votes), 0);
    p.options.forEach((o, i) => {
      if (canVote) {
        const b = btn("vote", o.text);
        b.onclick = () => vote(p, i);
        box.append(b);
        return;
      }
      const pct = p.total ? Math.round(100 * o.votes / p.total) : 0;
      const row = el("div", "opt" + (p.tracked && top && o.votes === top ? " lead" : ""));
      const r2 = el("div", "row2");
      r2.append(el("span", null, o.text + (mine === i ? " · ваш голос" : "")), el("span", null, p.tracked ? pct + "%" : ""));
      const meter = el("span", "meter"); const fill = el("i", isMap && regionOpen.has(p.id) ? "seg s" + (i % 6) : null); fill.style.width = (p.tracked ? pct : 0) + "%"; meter.append(fill);
      row.append(r2, meter); box.append(row);
    });
    if (isMap && p.region_mode !== "off" && p.regions && (p.regions.length || p.regions_hidden)) {
      const open = regionOpen.has(p.id);
      const t = btn("regtoggle", (open ? "▴ " : "▾ ") + "По регионам, со слов участников");
      t.onclick = () => { open ? regionOpen.delete(p.id) : regionOpen.add(p.id); render(); };
      box.append(t);
      if (open) {
        const list = el("div", "reglist");
        const detail = regionDetail.has(p.id);
        for (const r of (detail ? p.regions : (p.macros || p.regions))) {
          const row = el("div", "regrow");
          row.append(el("span", "rname", r.region + " · " + r.total));
          const bars = el("span", "rbars");
          r.options.forEach((c, i) => {
            const pct = r.total ? Math.round(100 * c / r.total) : 0;
            const seg = el("i", "seg s" + (i % 6)); seg.style.width = pct + "%"; seg.title = p.options[i].text + " " + pct + "%";
            bars.append(seg);
          });
          row.append(bars);
          const lead = r.options.indexOf(Math.max(...r.options));
          row.append(el("span", "rlead", p.options[lead].text + " " + Math.round(100 * r.options[lead] / r.total) + "%"));
          list.append(row);
        }
        if (p.macros && p.regions.length) {
          const d = btn("regtoggle", detail ? "Крупными группами" : "Подробнее по областям");
          d.onclick = () => { detail ? regionDetail.delete(p.id) : regionDetail.add(p.id); render(); };
          list.append(d);
        }
        if (p.regions_unknown) list.append(el("p", "muted small", "Не указали регион: " + p.regions_unknown + "."));
        if (detail && p.regions_hidden) list.append(el("p", "muted small", "Регионы, где проголосовало меньше " + regionMin + " человек, не показываем, чтобы никого не вычислить."));
        box.append(list);
      }
    }
    const foot = el("div", "foot");
    foot.append(el("span", null, !p.tracked ? "Опрос создан не через /vote: итоги видны только в чате"
      : plural(p.total, "голос", "голоса", "голосов") + (p.closed ? " · завершено" : "")));
    if (isMap && mine !== undefined && !p.closed) {
      const a = btn(null, "Изменить голос"); a.onclick = () => { delete me.votes[p.id]; render(); }; foot.append(a);
    } else if (!isMap && p.link) { const a = btn(null, "Голосовать в чате"); a.onclick = () => openLink(p.link); foot.append(a); }
    else if (isMap && !me) foot.append(el("span", null, "Голосовать можно из Telegram"));
    box.append(foot);
    if (isMap && p.region_mode === "optional" && me && !me.regions.length) {
      const a = btn("regtoggle", "Указать регион — по желанию"); a.onclick = () => regionSheet(); box.append(a);
    }
    return box;
  }

  async function vote(p, option) {
    let r;
    try { r = await apiPost("/api/vote", { poll_id: p.id, option }); } catch (e) { return; }
    if (r.status === 428) { regionSheet("В этом голосовании регион обязателен. Указать его нужно один раз."); return; }
    if (!r.ok) return;
    me.votes[p.id] = option;
    render();
  }

  // ---------- мой регион ----------
  function regionSelect(id, value, allowEmpty) {
    const s = document.createElement("select"); s.id = id; s.className = "regsel";
    if (allowEmpty) { const o = document.createElement("option"); o.value = ""; o.textContent = "— не указывать —"; s.append(o); }
    for (const [group, items] of regionList) {
      const g = document.createElement("optgroup"); g.label = group;
      for (const it of items) { const o = document.createElement("option"); o.value = it; o.textContent = it; if (it === value) o.selected = true; g.append(o); }
      s.append(g);
    }
    return s;
  }
  function regionSheet(lead) {
    if (!me) return;
    $("sheetTitle").textContent = "Мой регион";
    const body = $("sheetBody"); body.textContent = "";
    if (lead) body.append(el("p", null, lead));
    body.append(el("p", "muted", "Одна или две области: например, откуда вы и где живёте сейчас. Это ваше слово, мы его не проверяем. Другие видят только сводные цифры по регионам, где больше " + regionMin + " человек. Менять можно раз в год."));
    const a = regionSelect("reg1", me.regions[0], false), b = regionSelect("reg2", me.regions[1], true);
    const l1 = el("label", "reglabel", "Основной регион"), l2 = el("label", "reglabel", "Второй, если есть");
    l1.htmlFor = "reg1"; l2.htmlFor = "reg2";
    body.append(l1, a, l2, b);
    const locked = me.regions.length && me.next_change * 1000 > Date.now();
    if (locked) body.append(el("p", "muted", "Следующая смена — " + new Date(me.next_change * 1000).toLocaleDateString("ru-RU") + "."));
    const save = btn("primary", "Сохранить"); const msg = el("p", "muted");
    save.onclick = async () => {
      const regs = [a.value].concat(b.value && b.value !== a.value ? [b.value] : []);
      const r = await apiPost("/api/me/regions", { regions: regs });
      let d = {}; try { d = await r.json(); } catch (e) {}
      if (r.ok) { me.regions = d.regions; if (!locked) me.next_change = Date.now() / 1000 + 365 * 86400; msg.textContent = "Сохранено."; render(); renderMe(); }
      else msg.textContent = d.detail || "Не получилось сохранить.";
    };
    body.append(save, msg);
    $("sheet").hidden = false; syncBack();
  }
  function regionsUsed() {
    if (chatSettings.regions !== "off") return true;
    for (const t of topics.values()) if (t.settings && t.settings.regions !== "off") return true;
    for (const p of polls.values()) if (p.source === "map" && p.region_mode && p.region_mode !== "off") return true;
    return false;
  }
  function renderMe() {
    const g = $("setBtn"); if (g) g.hidden = !admin;
    const b = $("meBtn"); if (!b) return;
    // регион показываем только в чатах, где он где-то нужен
    b.hidden = !me || (!regionsUsed() && !(me.regions && me.regions.length));
    if (me) { b.textContent = me.regions.length ? me.regions.join(", ") : "Мой регион"; b.title = b.textContent; }
  }

  // ---------- настройки карты (только админы) ----------
  function modeChoice(name, current, items, onPick) {
    const g = el("div", "modes"); g.setAttribute("role", "radiogroup");
    for (const [val, label, hint] of items) {
      const b = btn("mode"); b.setAttribute("role", "radio"); b.setAttribute("aria-checked", val === current);
      b.append(el("span", "mlabel", label)); if (hint) b.append(el("span", "mhint", hint));
      b.onclick = () => onPick(val);
      g.append(b);
    }
    return g;
  }
  function settingsSheet() {
    $("sheetTitle").textContent = "Настройки карты";
    const body = $("sheetBody"); body.textContent = "";
    const msg = el("p", "muted small");
    const save = async (topic, regions) => {
      msg.textContent = "Сохраняю…";
      const r = await apiPost("/api/settings", { topic, regions });
      let d = {}; try { d = await r.json(); } catch (e) {}
      if (!r.ok) { msg.textContent = d.detail || "Не получилось сохранить."; return; }
      await refresh(); settingsSheet();
      $("sheetBody").append(el("p", "muted small", "Сохранено. Действует на новые голосования."));
    };
    const t = openTopic !== null ? topics.get(openTopic) : null;
    if (t) {
      body.append(el("h4", "sethead", "Регион в теме «" + short(t.title, 40) + "»"));
      const own = t.settings ? t.settings.own_regions : null;
      body.append(modeChoice("topic", own || "inherit",
        [["inherit", "Как во всём чате", "Сейчас: " + modeName(chatSettings.regions) + "."]].concat(MODES),
        (v) => save(t.id, v === "inherit" ? null : v)));
    }
    body.append(el("h4", "sethead", t ? "По умолчанию для всех тем" : "Регион по умолчанию для всех тем"));
    body.append(modeChoice("chat", chatSettings.regions, MODES, (v) => save(null, v)));
    body.append(el("p", "muted small", "Уже начатые голосования сохраняют свой режим, чтобы правила не менялись посреди голосования. В чате то же самое делает команда /regions."));
    body.append(msg);
    $("sheet").hidden = false; syncBack();
  }

  // ---------- уровень 3: сообщения-основания ----------
  function msgCard(m, withParent) {
    const box = el("div", "msg");
    const meta = el("div", "meta"); meta.append(el("span", null, m.author), el("span", null, ago(m.date) + (m.edited ? " · изменено" : "")));
    box.append(meta);
    const par = withParent && m.parent != null ? msgs.get(m.parent) : null;
    if (par) box.append(el("div", "parent", "в ответ " + par.author + ": " + short(par.text, 140)));
    box.append(el("div", "text", m.text));
    if (m.link) { const b = btn("primary", "Перейти к сообщению и ответить"); b.onclick = () => openLink(m.link); box.append(b); }
    if (m.mine && init) {
      // своё сообщение можно убрать с места на карте — его разберут заново
      const u = btn("secondary", "Моё сообщение не про это");
      u.onclick = async () => {
        u.disabled = true;
        try {
          const r = await fetch("/api/unlink", { method: "POST", headers: { "Content-Type": "application/json", "X-Init-Data": init }, body: JSON.stringify({ message_id: m.id }) });
          u.textContent = r.ok ? "Убрано, сообщение разберут заново" : "Не получилось, попробуйте позже";
        } catch (e) { u.textContent = "Нет связи с сервером"; }
      };
      box.append(u);
    }
    else box.append(el("div", "nolink", "В обычной группе Telegram не даёт ссылок на сообщения. Включите «Темы» в настройках группы."));
    return box;
  }

  function evidence(title, ids) {
    const list = ids.map((i) => msgs.get(i)).filter(Boolean).sort((a, b) => a.date - b.date);
    $("sheetTitle").textContent = title;
    const body = $("sheetBody"); body.textContent = "";
    if (!list.length) body.append(el("p", "muted", "Сообщения недоступны: возможно, их изменили."));
    for (const m of list) body.append(msgCard(m, list.length === 1));
    $("sheet").hidden = false;
    syncBack();
  }
  function closeSheet() { $("sheet").hidden = true; syncBack(); }
  document.querySelectorAll("[data-close]").forEach((x) => x.addEventListener("click", closeSheet));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

  // ---------- навигация ----------
  function syncBack() {
    if (!tg || !tg.BackButton) return;
    if (!$("sheet").hidden || openTopic !== null) tg.BackButton.show(); else tg.BackButton.hide();
  }
  if (tg && tg.BackButton) tg.onEvent("backButtonClicked", () => { if (!$("sheet").hidden) closeSheet(); else go(null); });

  function go(tid) {
    openTopic = tid; $("tree").scrollTop = 0; render(); syncBack();
  }

  function setView(v) {
    view = v;
    $("tabTree").setAttribute("aria-selected", v === "tree");
    $("tabGraph").setAttribute("aria-selected", v === "graph");
    $("tree").hidden = v !== "tree";
    $("graphView").hidden = v !== "graph";
    if (v === "graph") {
      // граф всех тем сразу нечитаем: открываем текущую тему, а с главного — самую активную
      if (openTopic !== null) graphTopic = openTopic;
      else {
        let best = null, n = 0;
        for (const t of topics.values()) { const k = topicMsgs(t.id).length; if (k > n) { n = k; best = t.id; } }
        graphTopic = best === null ? "all" : best;
      }
      fitted = false; renderChips(); build();
    }
  }
  $("tabTree").onclick = () => setView("tree");
  $("meBtn").onclick = () => regionSheet();
  $("setBtn").onclick = () => settingsSheet();
  $("tabGraph").onclick = () => setView("graph");

  function render() {
    if (view === "graph") { renderChips(); build(); return; }
    const root = $("tree"); root.textContent = "";
    const t = openTopic !== null ? topics.get(openTopic) : null;
    if (t) renderTopic(root, t); else renderHome(root);
  }

  // ---------- граф (отдельный вид) ----------
  const svg = d3.select("#svg");
  const g0 = svg.append("g");
  const gLinks = g0.append("g"), gNodes = g0.append("g");
  const zoom = d3.zoom().scaleExtent([0.25, 4]).on("zoom", (e) => g0.attr("transform", e.transform));
  svg.call(zoom).on("dblclick.zoom", null);
  const simNodes = new Map();
  const sim = d3.forceSimulation()
    .force("link", d3.forceLink().id((d) => d.key).distance((l) => l.source.topicNode ? 70 : 34).strength(0.7))
    .force("charge", d3.forceManyBody().strength((d) => d.topicNode ? -420 : -70))
    .force("collide", d3.forceCollide().radius((d) => d.r + 3))
    .force("x", d3.forceX(0).strength(0.04)).force("y", d3.forceY(0).strength(0.06))
    .on("tick", tick);
  let linkSel = gLinks.selectAll("line"), nodeSel = gNodes.selectAll("g.node"), fitted = false;

  function color(m) {
    if (REL[m.relation]) return "var(--c-" + m.relation + ")";
    if (m.kind === "question") return "var(--c-question)";
    return "var(--c-none)";
  }
  function renderChips() {
    const nav = $("chips"); nav.textContent = "";
    const mk = (id, label) => { const b = btn("chip", label); b.setAttribute("aria-pressed", graphTopic === id); b.onclick = () => { graphTopic = id; fitted = false; renderChips(); build(); }; nav.append(b); };
    mk("all", "Все темы");
    for (const t of topics.values()) if (topicMsgs(t.id).length) mk(t.id, t.title);
  }
  function build() {
    if (view !== "graph") return;
    const show = (tid) => graphTopic === "all" || graphTopic === tid;
    const kids = new Map();
    for (const m of msgs.values()) if (m.parent != null && msgs.has(m.parent)) kids.set(m.parent, (kids.get(m.parent) || 0) + 1);
    const nodes = [], links = [];
    for (const t of topics.values()) {
      if (!show(t.id) || !topicMsgs(t.id).length) continue;
      const key = "t" + t.id;
      const o = simNodes.get(key) || { key, x: (Math.random() - 0.5) * 200, y: (Math.random() - 0.5) * 200 };
      Object.assign(o, { topicNode: true, tid: t.id, title: t.title, r: 15 }); simNodes.set(key, o); nodes.push(o);
    }
    for (const m of msgs.values()) {
      if (!show(m.topic)) continue;
      const key = "m" + m.id;
      const pk = m.parent != null && msgs.has(m.parent) ? "m" + m.parent : "t" + m.topic;
      const p = simNodes.get(pk);
      const o = simNodes.get(key) || { key, x: (p ? p.x : 0) + (Math.random() - 0.5) * 30, y: (p ? p.y : 0) + (Math.random() - 0.5) * 30 };
      const open = m.kind === "question" && !kids.get(m.id);
      Object.assign(o, { topicNode: false, m, r: 5.5 + Math.min(7, (kids.get(m.id) || 0) * 1.4), open });
      simNodes.set(key, o); nodes.push(o);
      if (simNodes.has(pk)) links.push({ source: pk, target: key, rel: m.relation });
    }
    linkSel = gLinks.selectAll("line").data(links, (d) => d.source + ">" + d.target).join("line").attr("class", (d) => "link" + (d.rel === "refute" ? " refute" : ""));
    nodeSel = gNodes.selectAll("g.node").data(nodes, (d) => d.key).join((enter) => {
      const g = enter.append("g").attr("class", "node").on("click", (e, d) => d.topicNode ? (setView("tree"), go(d.tid)) : evidence(d.m.author, [d.m.id]));
      g.append("circle").attr("class", "ring"); g.append("circle").attr("class", "body"); g.append("text").attr("text-anchor", "middle");
      return g;
    });
    nodeSel.attr("class", (d) => "node" + (d.topicNode ? " topic" : "") + (d.open ? " open" : "") + (!d.topicNode && (d.m.kind === "clarification" || d.m.pending) ? " minor" : ""));
    nodeSel.select("circle.body").attr("r", (d) => d.r).style("fill", (d) => d.topicNode ? null : color(d.m));
    nodeSel.select("circle.ring").attr("r", (d) => d.r + 4).attr("display", (d) => d.open ? null : "none");
    nodeSel.select("text").text((d) => d.topicNode ? short(d.title, 28) : "").attr("dy", (d) => d.r + 15);
    sim.nodes(nodes); sim.force("link").links(links); sim.alpha(fitted ? 0.3 : 1).restart();
    $("graphEmpty").hidden = nodes.length > 0;
  }
  function tick() {
    linkSel.attr("x1", (d) => d.source.x).attr("y1", (d) => d.source.y).attr("x2", (d) => d.target.x).attr("y2", (d) => d.target.y);
    nodeSel.attr("transform", (d) => "translate(" + d.x + "," + d.y + ")");
    if (!fitted && sim.alpha() < 0.12) { fit(); fitted = true; }
  }
  function fit() {
    const ns = sim.nodes(); if (!ns.length) return;
    const r = $("graph").getBoundingClientRect(); if (!r.width) return;
    const xs = ns.map((n) => n.x), ys = ns.map((n) => n.y);
    const x0 = Math.min(...xs) - 30, x1 = Math.max(...xs) + 30, y0 = Math.min(...ys) - 30, y1 = Math.max(...ys) + 40;
    const k = Math.min(2, 0.92 * Math.min(r.width / (x1 - x0), r.height / (y1 - y0)));
    svg.call(zoom.transform, d3.zoomIdentity.translate(r.width / 2, r.height / 2).scale(k).translate(-(x0 + x1) / 2, -(y0 + y1) / 2));
  }

  // ---------- загрузка и онлайн ----------
  function showError(text) { const e = $("error"); e.textContent = text; e.hidden = false; }
  function applyNode(n) { if (n.kind === "noise") msgs.delete(n.id); else msgs.set(n.id, n); }

  let redraw = null;
  function scheduleRender() {
    if (redraw) return;
    // не перерисовываем под открытой карточкой: человек читает
    redraw = setTimeout(() => { redraw = null; render(); }, 150);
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
    for (const n of data.nodes) applyNode(n);
    for (const p of data.polls || []) polls.set(p.id, p);
    me = data.me; regionList = data.region_list || []; regionMin = data.region_min || 5;
    admin = !!data.admin; chatSettings = data.settings || chatSettings; renderMe();
    if (data.start_topic != null && topics.has(data.start_topic)) openTopic = data.start_topic;
    const want = qs.get("topic");
    if (want != null && topics.has(+want)) openTopic = +want;
    render(); syncBack(); stream();
  }

  // настройки поменялись: перечитать темы и голосования целиком
  async function refresh() {
    let r;
    try { r = await fetch("/api/map?" + (dev ? authQ : ""), { headers: init ? { "X-Init-Data": init } : {} }); } catch (e) { return; }
    if (!r.ok) return;
    const data = await r.json();
    for (const t of data.topics) topics.set(t.id, t);
    for (const p of data.polls || []) polls.set(p.id, p);
    chatSettings = data.settings || chatSettings; admin = !!data.admin;
    if (data.me) me = data.me;
    renderMe(); render();
  }

  function setLive(s, text) { const l = $("live"); l.dataset.state = s; l.querySelector("span").textContent = text; }

  function stream() {
    const es = new EventSource("/api/stream?" + authQ);
    es.onopen = () => setLive("on", "онлайн");
    es.onerror = () => setLive("off", "переподключаюсь");
    es.onmessage = (e) => {
      let ev; try { ev = JSON.parse(e.data); } catch (x) { return; }
      if (ev.type === "node") applyNode(ev.node);
      else if (ev.type === "topic") topics.set(ev.topic.id, Object.assign(topics.get(ev.topic.id) || {}, ev.topic));
      else if (ev.type === "synth") { const t = topics.get(ev.topic); if (t) t.synth = ev.synth; }
      else if (ev.type === "poll") polls.set(ev.poll.id, ev.poll);   // без «ваш голос»: он хранится в me
      else if (ev.type === "settings") { refresh(); return; }
      scheduleRender();
    };
  }

  window.addEventListener("resize", () => { if (view === "graph") fit(); });
  load();
})();
