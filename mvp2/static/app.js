/* MVP 2 Nomination Assistant - plain JS client of the JSON API (see README "JSON API"). */
"use strict";

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));
function h(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(n.dataset, v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) n.append(k.nodeType ? k : String(k));
  return n;
}
const local = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  del(k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } },
};
const fmt = (n) => Number(n || 0).toLocaleString("en-US");
const money = (n) => "$" + fmt(n);

const S = { sid: null, lastId: 0, state: null, config: null, matches: null, picks: new Set(), drafts: [],
  focus: null, firstUnlockSeen: false, busy: false, offer: null };

/* ---------- theme ---------- */
function effectiveDark() {
  const t = document.documentElement.dataset.theme;
  if (t) return t === "dark";
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
}
function initTheme() {
  const t = local.get("mvp2-theme");
  if (t) document.documentElement.dataset.theme = t;
  $("#theme-toggle").addEventListener("click", () => {
    const next = effectiveDark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    local.set("mvp2-theme", next);
  });
}

/* ---------- api ---------- */
async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  let r;
  try { r = await fetch("/api" + path, opts); } catch (e) { throw new Error("Can't reach the assistant. Check the server is running."); }
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) {
    let msg = data && (data.error || data.detail);
    if (typeof msg !== "string") msg = `Something went wrong (HTTP ${r.status}).`;
    const err = new Error(msg); err.status = r.status; throw err;
  }
  return data;
}
let toastTimer = null;
function toast(msg, ms = 4200) {
  const t = $("#toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), ms);
}
function savedNow(text) {
  const d = new Date();
  $("#saved-status").textContent = text || `Saved ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}
async function guarded(fn) {
  if (S.busy) return;
  S.busy = true;
  try { return await fn(); } catch (e) { toast(e.message); } finally { S.busy = false; }
}

/* ---------- screens ---------- */
const SCREENS = ["welcome", "chat", "matches", "review", "done"];
function show(name) {
  for (const s of SCREENS) $(`#screen-${s}`).hidden = s !== name;
  $("#tray") && ($("#tray").hidden = name !== "matches");
  window.scrollTo({ top: 0 });
}

/* ---------- welcome ---------- */
async function initWelcome() {
  const sid = local.get("mvp2-sid");
  if (sid) $("#resume").hidden = false;
  $("#resume").addEventListener("click", () => guarded(() => resume(sid)));
  $("#start-demo").addEventListener("click", () => guarded(() => start("demo")));
  $("#start-l1").addEventListener("click", () => guarded(() => start("l1")));
  try {
    S.config = await api("GET", "/config");
    if (!S.config.l1_reachable) {
      $("#start-l1").disabled = true;
      $("#l1-note").textContent = "Stevie's test system (L1) isn't reachable from here right now. Use the demo, or come back when L1 is up.";
    }
  } catch (e) { /* config is optional */ }
}
async function start(mode) {
  $("#start-" + mode).setAttribute("aria-busy", "true");
  try {
    const st = await api("POST", "/sessions", { mode });
    S.sid = st.session.id; S.lastId = 0; S.picks = new Set(); S.drafts = []; S.firstUnlockSeen = false;
    local.set("mvp2-sid", S.sid);
    $("#log").innerHTML = "";
    show("chat");
    applyState(st);
  } finally { $("#start-" + mode).removeAttribute("aria-busy"); }
}
async function resume(sid) {
  let st;
  try { st = await api("GET", `/sessions/${sid}`); } catch (e) {
    local.del("mvp2-sid"); $("#resume").hidden = true; throw e;
  }
  S.sid = sid; S.lastId = 0; S.firstUnlockSeen = local.get("mvp2-unlock-" + sid) === "1";
  $("#log").innerHTML = "";
  applyState(st);
  const phase = st.phase;
  if (phase === "review" || phase === "done") { await loadDrafts(); phase === "done" ? openDone() : openReview(); }
  else if (phase === "matches") openMatches();
  else show("chat");
}

/* ---------- chat ---------- */
function applyState(st) {
  S.state = st;
  for (const m of st.messages || []) if (m.id > S.lastId) { renderMsg(m); S.lastId = m.id; }
  renderPanel(st);
  renderComposer(st.input || {});
  savedNow();
}
async function act(path, body = {}) {
  return guarded(async () => {
    $("#typing").hidden = false;
    setComposerDisabled(true);
    try {
      const st = await api("POST", `/sessions/${S.sid}${path}`, Object.assign({ after: S.lastId }, body));
      applyState(st);
    } finally { $("#typing").hidden = true; setComposerDisabled(false); }
  });
}
function setComposerDisabled(on) {
  for (const n of $$("#composer button, #composer input, #composer textarea, #composer select")) n.disabled = on;
}

function renderMsg(m) {
  const li = h("li", { class: `msg ${m.role} ${m.kind}` });
  if (m.kind === "explain") {
    li.append(h("details", { open: true }, h("summary", { text: "What this question is after" }), h("div", { text: m.text })));
  } else if (m.kind === "example") {
    li.append(h("span", { class: "label", text: (m.meta && m.meta.label) || "Example for a made-up nominee" }), m.text);
  } else {
    li.textContent = m.text;
  }
  $("#log").append(li);
  if (m.kind === "unlock" && m.meta && m.meta.first) celebrate(m.text);
  li.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

let shownCount = 0;
function animateCount(node, to) {
  const from = shownCount; shownCount = to;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || from === to) { node.textContent = fmt(to); return; }
  const t0 = performance.now(), dur = 700;
  const step = (t) => {
    const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
    node.textContent = fmt(Math.round(from + (to - from) * e));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function celebrate(text) {
  if (S.firstUnlockSeen) return;
  S.firstUnlockSeen = true;
  local.set("mvp2-unlock-" + S.sid, "1");
  const m = $("#meter");
  m.classList.remove("glow"); void m.offsetWidth; m.classList.add("glow");
  toast(text || "Your first nominations are unlocked.");
}
function renderPanel(st) {
  const m = st.meter || {};
  animateCount($("#meter-num"), m.open || 0);
  $("#meter-label").textContent = (m.open === 1 ? "category you can enter" : "categories you can enter") +
    (m.needs_check ? ` (${fmt(m.needs_check)} ${m.needs_check === 1 ? "needs" : "need"} a quick check)` : "");
  $("#meter-bar").style.width = m.open ? Math.max(3, Math.min(100, (m.open / 525) * 100)) + "%" : "0";
  $("#forms-list").replaceChildren(...(m.forms || []).map((f) =>
    h("li", { class: f.fillable ? "on" : "" }, h("span", { text: f.title }),
      h("span", { text: f.fillable ? fmt(f.eligible + f.needs_check) : "not yet" }))));
  const pv = $("#preview");
  pv.hidden = !m.preview; pv.textContent = m.preview || "";
  $("#topics").replaceChildren(...(st.topics || []).map((t) =>
    h("li", { class: t.state }, h("span", { class: "tick", "aria-hidden": "true", text: t.state === "done" ? "✓" : "" }),
      h("span", { text: t.label }), h("span", { class: "sr-only", text: ` (${t.state})` }))));
  $("#to-matches").disabled = !(m.open > 0);
}

const CHIP_LABEL = { explain: "Explain", example: "Give me an example", help: "Help me answer" };
function lastQuestionText() {
  const qs = $$("#log .msg.bot.question, #log .msg.bot.followup, #log .msg.bot.micro, #log .msg.bot.draft, #log .msg.bot.skip_offer");
  return qs.length ? qs[qs.length - 1].textContent : "Your answer";
}
function renderComposer(spec) {
  const f = $("#composer");
  f.replaceChildren();
  f.onsubmit = (e) => e.preventDefault();
  const box = h("div", { class: "box" });
  f.append(box);
  const kind = spec.kind;
  const label = lastQuestionText();
  let focusEl = null;

  if (kind === "done") {
    box.append(h("div", { class: "row" },
      spec.can_match ? h("button", { class: "btn primary", type: "button", onclick: () => openMatches(), text: "See my matches" })
        : h("span", { class: "muted", text: "Nothing to enter yet." }),
      h("span", { class: "spacer" }),
      h("button", { class: "btn link", type: "button", onclick: () => changeAnswerMenu(), text: "Change an answer" })));
    return;
  }
  if (kind === "multi") {
    const grid = h("fieldset", { class: "options-grid", style: "border:0;padding:0;margin:0" }, h("legend", { class: "sr-only", text: label }));
    for (const o of spec.options) {
      grid.append(h("label", { class: "choice" }, h("input", { type: "checkbox", name: "opt", value: o.value }), o.label));
    }
    box.append(grid, h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit", text: "Continue" })));
    f.onsubmit = (e) => { e.preventDefault(); act("/answer", { qid: spec.qid, value: $$("input[name=opt]:checked", f).map((x) => x.value) }); };
    focusEl = grid.querySelector("input");
  } else if (kind === "entry") {
    renderEntry(box, spec); focusEl = box.querySelector("input");
    f.onsubmit = (e) => { e.preventDefault(); act("/answer", { qid: spec.qid, value: collectEntry(f) }); };
  } else if (kind === "yesno") {
    const row = h("div", { class: "row" });
    for (const o of spec.options) row.append(h("button", { class: "btn", type: "button", onclick: () => act("/answer", { qid: spec.qid, value: o.value }), text: o.label }));
    box.append(row); focusEl = row.querySelector("button");
  } else if (kind === "number" || kind === "money") {
    const inp = h("input", { type: kind === "number" ? "number" : "text", min: kind === "number" ? "0" : null, id: "ans",
      inputmode: kind === "number" ? "numeric" : "decimal", placeholder: kind === "money" ? "e.g. 2.5 million" : "e.g. 120", "aria-label": label });
    box.append(h("div", { class: "row" }, inp, h("button", { class: "btn primary", type: "submit", text: "Send" })));
    f.onsubmit = (e) => { e.preventDefault(); if (inp.value.trim()) act("/answer", { qid: spec.qid, value: inp.value.trim() }); };
    focusEl = inp;
  } else if (kind === "choice") {
    if (spec.options.length > 8) {
      const sel = h("select", { id: "ans", "aria-label": label }, h("option", { value: "", text: "Choose one…" }),
        ...spec.options.map((o) => h("option", { value: o.value, text: o.label })));
      box.append(h("div", { class: "row" }, sel, h("button", { class: "btn primary", type: "submit", text: "Send" })));
      f.onsubmit = (e) => { e.preventDefault(); if (sel.value) act("/answer", { qid: spec.qid, value: sel.value }); };
      focusEl = sel;
    } else {
      const row = h("div", { class: "chips", role: "group", "aria-label": label });
      for (const o of spec.options) row.append(h("button", { class: "btn", type: "button", onclick: () => act("/answer", { qid: spec.qid, value: o.value }), text: o.label }));
      box.append(row); focusEl = row.querySelector("button");
    }
  } else if (kind === "files") {
    renderFiles(box, spec); focusEl = box.querySelector("input");
  } else if (kind === "draft") {
    const ta = h("textarea", { id: "ans", "aria-label": "Draft answer (edit it before keeping)" });
    ta.value = spec.draft || "";
    box.append(ta, h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit", text: "Keep this answer" })));
    f.onsubmit = (e) => { e.preventDefault(); act("/answer", { qid: spec.qid, value: ta.value }); };
    focusEl = ta;
  } else {
    const long = kind === "long";
    const inp = long ? h("textarea", { id: "ans", placeholder: spec.placeholder || "", "aria-label": label })
      : h("input", { type: "text", id: "ans", placeholder: spec.placeholder || "", "aria-label": label });
    if (spec.prefill) inp.value = spec.prefill;
    const counter = h("span", { class: "muted small", "aria-live": "off" });
    const upd = () => { counter.textContent = inp.value.length ? `${fmt(inp.value.length)} characters` : (long ? "Ctrl+Enter to send" : ""); };
    inp.addEventListener("input", upd); upd();
    if (long) inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); f.requestSubmit(); } });
    box.append(inp, h("div", { class: "row" }, counter, h("span", { class: "spacer" }), h("button", { class: "btn primary", type: "submit", text: "Send" })));
    f.onsubmit = (e) => { e.preventDefault(); if (inp.value.trim()) act("/answer", { qid: spec.qid, value: inp.value }); };
    focusEl = inp;
  }
  if (spec.why) box.append(h("div", { class: "why", text: "Why I ask: " + spec.why }));
  if (spec.chips && spec.chips.length) {
    const chips = h("div", { class: "chips", role: "group", "aria-label": "Help with this question" });
    for (const c of spec.chips) {
      const isSkip = c === "skip";
      chips.append(h("button", { class: "chip" + (isSkip && spec.skip_suggested ? " suggested" : ""), type: "button",
        text: isSkip ? spec.skip_label || "Skip" : CHIP_LABEL[c],
        onclick: () => act("/" + (c === "help" ? "help" : c), { qid: spec.qid }) }));
    }
    box.append(chips);
  }
  if (focusEl) setTimeout(() => focusEl.focus({ preventScroll: true }), 30);
}

function renderEntry(box, spec) {
  const e = spec.entry || {}, v = e.values || {};
  const grid = h("div", { class: "entry-grid" });
  const field = (key, label, val, req, full, hint) => h("label", { class: full ? "full" : "" },
    h("span", { class: req ? "req" : "", text: label }),
    h("input", { type: key.endsWith("email") ? "email" : "text", name: key, value: val || "", required: req ? true : null,
      placeholder: hint || "", autocomplete: "off" }));
  for (const fd of e.fields || []) grid.append(field(fd.key, fd.label, v[fd.key], fd.required, ["name", "organization_description"].includes(fd.key), fd.hint));
  for (const fd of e.extra_names || []) grid.append(field(fd.key, fd.label, v[fd.key], false, true));
  const eng = v.is_english !== false;
  grid.append(h("fieldset", { class: "full", style: "border:0;padding:0;margin:4px 0 0" },
    h("legend", { class: "small muted", text: "Are your answers in English?" }),
    h("div", { class: "row" },
      h("label", { class: "choice" }, h("input", { type: "radio", name: "is_english", value: "yes", checked: eng }), "Yes"),
      h("label", { class: "choice" }, h("input", { type: "radio", name: "is_english", value: "no", checked: !eng }), "No"))));
  box.append(grid, h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit", text: "Confirm details" })));
}
function collectEntry(form) {
  const out = {};
  for (const inp of $$("input[type=text], input[type=email]", form)) if (inp.name) out[inp.name] = inp.value.trim();
  const r = $("input[name=is_english]:checked", form);
  out.is_english = !r || r.value === "yes";
  return out;
}

function renderFiles(box, spec) {
  const list = h("ul", { class: "files-list", "aria-label": "Files and links added" });
  const refresh = (files) => list.replaceChildren(...(files || []).map((x) => h("li", {},
    h("span", { text: (x.kind === "url" ? "🔗 " : "📄 ") + x.name }),
    h("button", { class: "btn link small", type: "button", text: "Remove", onclick: () => guarded(async () => {
      const r = await api("DELETE", `/sessions/${S.sid}/files/${x.id}`); refresh(r.files); }) }))));
  refresh((S.state && S.state.files) || []);
  const file = h("input", { type: "file", id: "file-in", "aria-label": "Choose a file" });
  const url = h("input", { type: "url", id: "url-in", placeholder: "https://…", "aria-label": "Link" });
  box.append(
    h("div", { class: "row" }, file, h("button", { class: "btn small", type: "button", text: "Add file", onclick: () => guarded(async () => {
      if (!file.files.length) return toast("Choose a file first.");
      const fd = new FormData(); fd.append("file", file.files[0]);
      const r = await api("POST", `/sessions/${S.sid}/files`, fd); file.value = ""; refresh(r.files); savedNow(); }) })),
    h("div", { class: "row" }, url, h("button", { class: "btn small", type: "button", text: "Add link", onclick: () => guarded(async () => {
      if (!url.value.trim()) return;
      const r = await api("POST", `/sessions/${S.sid}/links`, { url: url.value.trim() }); url.value = ""; refresh(r.files); savedNow(); }) })),
    list,
    h("div", { class: "row end" }, h("button", { class: "btn primary", type: "button", text: "Done", onclick: () => act("/answer", { qid: spec.qid, value: "done" }) })));
}

function changeAnswerMenu() {
  const answers = (S.state && S.state.answers) || {};
  const names = { D1: "Achievements", D2: "Accomplishment list", C1: "History", E1: "Why it matters", F1: "Release date",
    G1: "Features", G3: "Market performance", G4: "Reception", J2: "Evidence note", J1: "Files and links" };
  const box = $("#composer .box");
  const row = h("div", { class: "chips", role: "group", "aria-label": "Which answer?" });
  for (const q of Object.keys(names)) {
    if (!answers[q] && !["F1", "G1", "G3", "G4"].includes(q)) continue;
    row.append(h("button", { class: "chip", type: "button", text: names[q], onclick: () => act("/goto", { qid: q }) }));
  }
  box.append(row);
}

/* ---------- matches ---------- */
async function openMatches(refresh) {
  if (S.busy) { toast("One moment, I'm still saving."); return; }
  show("matches");
  $("#groups").replaceChildren(h("div", { class: "loading" }, h("span", { class: "spinner", "aria-hidden": "true" }), "Finding the categories your answers fit…"));
  $("#nudges").replaceChildren();
  ensureTray();
  return guarded(async () => {
    S.matches = await api("GET", `/sessions/${S.sid}/matches${refresh ? "?refresh=1" : ""}`);
    await loadDrafts();
    for (const d of S.drafts) S.picks.add(d.code);
    renderMatches();
  });
}
function ensureTray() {
  if ($("#tray")) { $("#tray").hidden = false; return; }
  const tray = h("div", { class: "tray", id: "tray" }, h("div", { class: "inner" },
    h("span", { class: "total", id: "tray-total", "aria-live": "polite" }), h("span", { class: "spacer" }),
    h("button", { class: "btn", type: "button", id: "select-strong", text: "Select all strong fits", onclick: selectStrong }),
    h("button", { class: "btn primary", type: "button", id: "fill-forms", text: "Fill my forms", onclick: fillForms })));
  document.body.append(tray);
}
function allItems() { return (S.matches ? S.matches.groups : []).flatMap((g) => g.items); }
function updateTray() {
  const items = allItems().filter((i) => S.picks.has(i.code));
  const total = items.reduce((a, i) => a + (i.fee ? i.fee.amount : 0), 0);
  $("#tray-total").textContent = items.length ? `${items.length} selected · ${money(total)} in entry fees` : "Pick one or more categories";
  $("#fill-forms").disabled = !items.length;
  $("#select-strong").disabled = !allItems().some((i) => i.fit === "strong");
}
function renderMatches() {
  const m = S.matches;
  const sub = $("#matches-sub");
  if (!m.count) {
    sub.textContent = "Your answers don't open a category you can enter yet.";
  } else {
    sub.textContent = `You can nominate in ${fmt(m.count)} ${m.count === 1 ? "category" : "categories"}` +
      (m.strong ? ` · ${fmt(m.strong)} strong ${m.strong === 1 ? "fit" : "fits"}` : "") +
      (m.fallback ? " · fit labels from a simple word match (AI unavailable right now)" : "");
  }
  $("#nudges").replaceChildren(...(m.nudges || []).map((n) => h("div", { class: "nudge" },
    h("span", { text: n.text }), h("button", { class: "btn small", type: "button", text: "Answer them",
      onclick: () => { show("chat"); act("/answer-more", { questions: n.questions }); } }))));
  const drafted = new Set(S.drafts.map((d) => d.code));
  $("#groups").replaceChildren(...m.groups.map((g, gi) => {
    const det = h("details", { class: "group", open: g.strong > 0 || gi < 2 },
      h("summary", {}, h("span", { text: g.group }), h("span", { class: "count", text: `${g.items.length} ${g.items.length === 1 ? "category" : "categories"}` })));
    for (const it of g.items) {
      const id = "pick-" + it.code;
      const cb = h("input", { type: "checkbox", id, checked: S.picks.has(it.code), disabled: drafted.has(it.code),
        onchange: (e) => { e.target.checked ? S.picks.add(it.code) : S.picks.delete(it.code); updateTray(); } });
      det.append(h("div", { class: "cat" }, cb,
        h("label", { for: id }, h("span", { class: "name", text: it.name }), h("span", { class: "code", text: it.code }),
          h("span", { class: "fit " + it.fit, text: it.fit_label }),
          it.eligibility === "needs_check" ? h("span", { class: "badge check", text: "Needs a check" }) : null,
          drafted.has(it.code) ? h("span", { class: "badge check", text: "In review" }) : null),
        h("div", { class: "fee" }, it.fee ? money(it.fee.amount) : "", it.fee ? h("small", { text: it.fee.period }) : null),
        h("div", { class: "reason", text: it.reason + (it.angle_differs ? ` (entry for ${it.nominee_name})` : "") }),
        it.eligibility === "needs_check" ? h("div", { class: "needs", text: "Check first: " + it.needs_check.join(" ") }) : null));
    }
    return det;
  }));
  if (!m.count && !(m.nudges || []).length) {
    $("#groups").append(h("p", { class: "muted", text: "If the nominee has operations in the USA and achievements since January 1, 2025, answer the achievement questions in the chat to open categories." }));
  }
  updateTray();
}
function selectStrong() {
  for (const i of allItems()) if (i.fit === "strong") S.picks.add(i.code);
  renderMatches();
}
async function fillForms() {
  const drafted = new Set(S.drafts.map((d) => d.code));
  const codes = [...S.picks].filter((c) => allItems().some((i) => i.code === c));
  if (!codes.length) return;
  $("#fill-forms").disabled = true;
  $("#groups").prepend(h("div", { class: "loading", id: "filling" }, h("span", { class: "spinner", "aria-hidden": "true" }),
    `Filling ${codes.filter((c) => !drafted.has(c)).length || codes.length} form(s) from your answers…`));
  await guarded(async () => {
    const r = await api("POST", `/sessions/${S.sid}/picks`, { codes });
    S.drafts = r.drafts;
    openReview(true);
  });
  $("#filling") && $("#filling").remove();
  updateTray();
}

/* ---------- review ---------- */
async function loadDrafts() {
  const r = await api("GET", `/sessions/${S.sid}/drafts`);
  S.drafts = r.drafts;
}
const FIELD_STATUS = { filled: "Filled from your answers", needs_input: "Needs your input", optional_empty: "Optional, empty" };
const DRAFT_STATUS = { draft: "Draft", approved: "Approved", verified: "Saved on L1 ✓", save_failed: "Not saved yet",
  saved_unverified: "Saved, check failed" };
function openReview(justFilled) {
  show("review");
  renderReview(justFilled);
}
function renderReview(justFilled) {
  $("#cards").replaceChildren(...S.drafts.map((d) => renderCard(d, justFilled)));
  renderOffer();
  updateFinish();
}
function renderCard(d, justFilled) {
  const card = h("article", { class: "card", id: "card-" + d.id, "aria-labelledby": "title-" + d.id });
  card.append(h("div", { class: "card-head" },
    h("div", {}, h("h2", { id: "title-" + d.id, text: d.name }),
      h("div", { class: "muted small", text: `${d.code} · ${d.form_title} · ${d.fee ? money(d.fee.amount) + " (" + d.fee.period + ")" : ""}` })),
    h("span", { class: "status " + d.status, "data-part": "dstatus", text: DRAFT_STATUS[d.status] || d.status })));
  const locked = d.status !== "draft";
  const body = h("div", {});
  for (const f of d.fields) body.append(renderField(d, f, locked, justFilled));
  card.append(body, h("div", { class: "card-foot", "data-part": "foot" }));
  fillFoot(card, d);
  return card;
}
function counterText(f, len) { return f.limit ? `${fmt(len)} of ${fmt(f.limit)}` : `${fmt(len)} characters`; }
function renderField(d, f, locked, justFilled) {
  const fid = `${d.id}-${f.uid}`;
  const wrap = h("div", { class: "field" + (justFilled && f.text ? " filling" : ""), id: "field-" + fid });
  const len = (f.text || "").length;
  const head = h("button", { class: "field-head", type: "button", "aria-expanded": "false", "aria-controls": "body-" + fid },
    h("span", { class: "title", text: f.title }),
    h("span", { class: "status " + f.status, "data-part": "fstatus", text: FIELD_STATUS[f.status] || f.status }),
    h("span", { class: "count" + (f.limit && len > f.limit ? " over" : ""), "data-part": "count", text: counterText(f, len) }),
    h("span", { class: "ok", "data-part": "ok", "aria-label": f.confirmed ? "confirmed" : "", text: f.confirmed ? "✓" : "" }));
  const ta = h("textarea", { id: "ta-" + fid, "aria-label": f.title, disabled: locked });
  ta.value = f.text || "";
  ta.addEventListener("input", () => {
    const n = ta.value.length, c = $("[data-part=count]", wrap);
    c.textContent = counterText(f, n); c.classList.toggle("over", !!(f.limit && n > f.limit));
  });
  ta.addEventListener("focus", () => setAssist(d, f));
  ta.addEventListener("change", () => saveField(d.id, f.uid, { text: ta.value }));
  const bodyEl = h("div", { class: "field-body", id: "body-" + fid, hidden: true },
    h("div", { class: "label", text: "Stevie's question: " + f.label }),
    f.gaps && f.gaps.length && !f.text ? h("div", { class: "small", style: "color:var(--warn)", text: f.gaps.join(" ") }) : null,
    f.stale ? h("div", { class: "small", style: "color:var(--warn)" }, "Your answer changed since this was written. ",
      h("button", { class: "btn link small", type: "button", text: "Refresh from my answers",
        onclick: () => guarded(async () => { const r = await api("POST", `/sessions/${S.sid}/drafts/${d.id}/fields/${f.uid}/refresh`); replaceDraft(r.draft, true); }) })) : null,
    ta,
    h("ul", { class: "checks", "data-part": "checks" }),
    h("div", { class: "row" },
      h("button", { class: "btn small", type: "button", "data-part": "confirm", disabled: locked,
        onclick: () => saveField(d.id, f.uid, { confirmed: !currentField(d.id, f.uid).confirmed, text: ta.value }) }),
      h("span", { class: "spacer" }),
      sourceQid(f) ? h("button", { class: "btn link small", type: "button", text: "Change my answer in the chat",
        onclick: () => { show("chat"); act("/goto", { qid: sourceQid(f) }); } }) : null));
  head.addEventListener("click", () => {
    const open = bodyEl.hidden;
    bodyEl.hidden = !open; head.setAttribute("aria-expanded", String(open));
    if (open) { setAssist(d, f); if (!f.opened) { f.opened = true; api("POST", `/sessions/${S.sid}/drafts/${d.id}/fields/${f.uid}`, { opened: true }).catch(() => {}); } }
  });
  wrap.append(head, bodyEl);
  fillFieldParts(wrap, f, locked);
  return wrap;
}
function sourceQid(f) { return (f.sources || [])[0] || null; }
function currentField(did, uid) {
  const d = S.drafts.find((x) => x.id === did);
  return d ? d.fields.find((x) => x.uid === uid) : {};
}
function fillFieldParts(wrap, f, locked) {
  const len = (f.text || "").length;
  const st = $("[data-part=fstatus]", wrap); st.className = "status " + f.status; st.textContent = FIELD_STATUS[f.status] || f.status;
  const c = $("[data-part=count]", wrap); c.textContent = counterText(f, len); c.classList.toggle("over", !!(f.limit && len > f.limit));
  $("[data-part=ok]", wrap).textContent = f.confirmed ? "✓" : "";
  $("[data-part=checks]", wrap).replaceChildren(...(f.checks || []).map((k) => h("li", { class: k.level, text: k.msg })));
  const b = $("[data-part=confirm]", wrap);
  b.textContent = f.confirmed ? "Confirmed ✓ (undo)" : (f.text ? "Looks right" : "OK, leave it empty");
  b.disabled = locked;
}
function fillFoot(card, d) {
  const foot = $("[data-part=foot]", card);
  foot.replaceChildren();
  if (d.status === "draft") {
    const bl = d.blockers || [];
    if (bl.length) foot.append(h("ul", { class: "blockers" }, ...bl.slice(0, 6).map((b) => h("li", { text: b }))));
    foot.append(h("div", { class: "row" },
      h("button", { class: "btn primary", type: "button", disabled: bl.length > 0, text: S.state && S.state.session.mode === "l1" ? "Approve and save to Stevie (L1)" : "Approve",
        onclick: () => approve(d.id) }),
      h("span", { class: "spacer" }),
      h("button", { class: "btn link small", type: "button", text: "Remove this category", onclick: () => guarded(async () => {
        const r = await api("DELETE", `/sessions/${S.sid}/drafts/${d.id}`); S.drafts = r.drafts; S.picks.delete(d.code); renderReview(); }) })));
  } else {
    const v = d.verify || {};
    foot.append(h("div", { class: "small", text: v.message || DRAFT_STATUS[d.status] }));
    if (v.nomination_id) foot.append(h("div", { class: "small muted", text: `Stevie draft #${v.nomination_id}` }));
    if (v.diffs && v.diffs.length) foot.append(h("ul", { class: "blockers" }, ...v.diffs.slice(0, 5).map((x) => h("li", { text: x }))));
    const row = h("div", { class: "row" });
    if (["save_failed", "saved_unverified", "approved"].includes(d.status) && S.state && S.state.session.mode === "l1")
      row.append(h("button", { class: "btn small", type: "button", text: "Try saving again", onclick: () => saveAgain(d.id) }));
    if (d.status !== "verified") row.append(h("button", { class: "btn link small", type: "button", text: "Reopen to edit",
      onclick: () => guarded(async () => { const r = await api("POST", `/sessions/${S.sid}/drafts/${d.id}/reopen`); replaceDraft(r.draft, true); }) }));
    foot.append(row);
  }
}
function replaceDraft(d, rerender) {
  const i = S.drafts.findIndex((x) => x.id === d.id);
  if (i >= 0) S.drafts[i] = d; else S.drafts.push(d);
  const card = $("#card-" + d.id);
  if (rerender || !card) { if (card) card.replaceWith(renderCard(d)); else $("#cards").append(renderCard(d)); }
  else {
    const locked = d.status !== "draft";
    for (const f of d.fields) { const w = $(`#field-${d.id}-${f.uid}`); if (w) fillFieldParts(w, f, locked); }
    const st = $("[data-part=dstatus]", card); st.className = "status " + d.status; st.textContent = DRAFT_STATUS[d.status] || d.status;
    fillFoot(card, d);
  }
  updateFinish();
}
async function saveField(did, uid, body) {
  return guarded(async () => {
    savedNow("Saving…");
    const r = await api("POST", `/sessions/${S.sid}/drafts/${did}/fields/${uid}`, body);
    replaceDraft(r.draft);
    if (r.offer) { S.offer = r.offer; renderOffer(); }
    savedNow();
  });
}
function renderOffer() {
  const box = $("#offer");
  const o = S.offer;
  if (!o) { box.replaceChildren(); return; }
  const pairs = o.pairs.map((p) => `“${p.old}” → “${p.new}”`).join(", ");
  const list = h("ul", { class: "blockers", style: "margin:8px 0" });
  const ex = (label, e) => h("li", {}, h("strong", { text: label + ": " }), h("span", { text: e.before }),
    h("br"), h("span", { class: "small", text: "→ " + e.after }));
  for (const t of o.targets) for (const e of t.examples || []) list.append(ex(`${t.code} · ${t.title}`, e));
  for (const f of o.facts) for (const e of f.examples || []) list.append(ex(`Your answer (${f.title})`, e));
  box.replaceChildren(h("div", { class: "offer", role: "region", "aria-label": "Update other forms" },
    h("div", { text: `You changed ${pairs}. These sentences would change too. Update them?` }),
    list,
    h("div", { class: "row", style: "margin-top:8px" },
      h("button", { class: "btn primary small", type: "button", text: "Update these", onclick: () => guarded(async () => {
        const r = await api("POST", `/sessions/${S.sid}/propagate`, { pairs: o.pairs, targets: o.targets,
          update_facts: o.facts.length > 0, facts: o.facts.map((f) => f.qid) });
        S.offer = null; S.drafts = r.drafts; renderReview(); toast(`Updated ${r.changed} other ${r.changed === 1 ? "answer" : "answers"}.`); }) }),
      h("button", { class: "btn small", type: "button", text: "Only here", onclick: () => { S.offer = null; renderOffer(); } }))));
}
async function approve(did) {
  return guarded(async () => {
    savedNow("Saving…");
    const r = await api("POST", `/sessions/${S.sid}/drafts/${did}/approve`);
    replaceDraft(r.draft, true);
    const v = r.draft.verify || {};
    toast(v.message || "Approved.");
    savedNow();
  });
}
async function saveAgain(did) {
  return guarded(async () => {
    const r = await api("POST", `/sessions/${S.sid}/drafts/${did}/save`);
    replaceDraft(r.draft, true);
    toast((r.draft.verify || {}).message || "Done.");
  });
}
function updateFinish() {
  const done = S.drafts.length && S.drafts.every((d) => d.status !== "draft");
  $("#to-done").disabled = !done;
}

/* assistant panel (chat edits) */
function setAssist(d, f) {
  S.focus = { did: d.id, uid: f.uid };
  const locked = d.status !== "draft";
  $("#assist-target").textContent = locked ? `"${f.title}" is approved. Reopen the form to change it.` : `Editing: ${f.title} (${d.code}).`;
  $("#assist-quick").hidden = locked; $("#assist-form").hidden = locked;
  $("#assist-out").replaceChildren();
}
async function askChange(instruction) {
  const fcs = S.focus;
  if (!fcs || !instruction.trim()) return;
  const out = $("#assist-out");
  out.replaceChildren(h("div", { class: "loading" }, h("span", { class: "spinner", "aria-hidden": "true" }), "Rewriting with your facts only…"));
  await guarded(async () => {
    const r = await api("POST", `/sessions/${S.sid}/drafts/${fcs.did}/fields/${fcs.uid}/chat`, { instruction });
    const bad = r.untraceable || [];
    out.replaceChildren(h("div", { class: "proposal", text: r.proposal }),
      h("div", { class: "small muted", text: r.limit ? `${fmt(r.chars)} of ${fmt(r.limit)} characters` : `${fmt(r.chars)} characters` }),
      bad.length ? h("div", { class: "small", role: "alert", style: "color:var(--fix)",
        text: "Not in your answers: " + bad.map((x) => `“${x}”`).join(", ") +
          ". If you use this text, you'll need to fix or remove them before approving." }) : null,
      h("div", { class: "row" },
        h("button", { class: "btn primary small", type: "button", text: "Use this", onclick: async () => {
          const ta = $(`#ta-${fcs.did}-${fcs.uid}`); if (ta) ta.value = r.proposal;
          await saveField(fcs.did, fcs.uid, { text: r.proposal }); out.replaceChildren(h("div", { class: "small muted", text: "Updated. Check it, then confirm." })); } }),
        h("button", { class: "btn small", type: "button", text: "Discard", onclick: () => out.replaceChildren() })));
  });
  if (out.querySelector(".loading")) out.replaceChildren();
}

/* ---------- done ---------- */
function openDone() {
  show("done");
  const list = $("#done-list");
  const verified = S.drafts.filter((d) => d.status === "verified").length;
  $("#done-sub").textContent = S.state && S.state.session.mode === "l1"
    ? `${verified} of ${S.drafts.length} saved on Stevie's test system (L1) and verified by reading them back.`
    : `${S.drafts.length} approved ${S.drafts.length === 1 ? "draft" : "drafts"} kept here (demo mode: nothing is sent to Stevie).`;
  list.replaceChildren(...S.drafts.map((d) => {
    const v = d.verify || {};
    return h("li", {}, h("div", {}, h("strong", { text: d.name }), h("div", { class: "muted small", text: `${d.code} · ${d.form_title}` })),
      h("div", { class: "row" }, h("span", { class: "status " + d.status, text: DRAFT_STATUS[d.status] || d.status }),
        d.nomination_id ? h("span", { class: "small muted", text: `#${d.nomination_id}` }) : null,
        ["save_failed", "saved_unverified"].includes(d.status) ? h("button", { class: "btn small", type: "button", text: "Try again", onclick: async () => { await saveAgain(d.id); openDone(); } }) : null),
      v.message && d.status !== "verified" ? h("div", { class: "small muted", style: "flex-basis:100%", text: v.message }) : null);
  }));
}

/* ---------- wiring ---------- */
function wire() {
  $("#to-matches").addEventListener("click", () => openMatches());
  $("#back-to-chat").addEventListener("click", () => show("chat"));
  $("#review-to-matches").addEventListener("click", () => openMatches());
  $("#to-done").addEventListener("click", () => openDone());
  $("#done-to-review").addEventListener("click", () => openReview());
  for (const b of $$("#assist-quick [data-ask]")) b.addEventListener("click", () => askChange(b.dataset.ask));
  $("#assist-form").addEventListener("submit", (e) => { e.preventDefault(); const i = $("#assist-input"); askChange(i.value); i.value = ""; });
}

initTheme();
wire();
initWelcome();
