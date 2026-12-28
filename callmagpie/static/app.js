"use strict";
// The browser keeps the files and the choices, in memory only. Text from a file reaches
// the page through the server's escaped markup or through textContent, never as code.
const $ = (q, from = document) => from.querySelector(q);
const $$ = (q, from = document) => [...from.querySelectorAll(q)];
const main = $("#main"), limit = Number(document.body.dataset.limit) * 1024 * 1024, startHTML = main.innerHTML;
let files = {}, names = {}, settings = {}, calls = [], call = "", filter = "all", shown = 25, at = "start", busy = false;

function reset() {
  files = {}; names = {}; calls = []; call = ""; filter = "all"; shown = 25; at = "start";
  settings = { tz: Intl.DateTimeFormat().resolvedOptions().timeZone };
}

function collect() {
  const fields = $$("[data-field]", main);
  if (fields.length) {
    settings.map = {};
    for (const s of fields) if (s.value) settings.map[s.dataset.field] = s.value;
    settings.states = { ...settings.states };
    for (const s of $$("[data-state]", main)) settings.states[s.dataset.state] = s.value;
  }
  for (const s of $$("[name]", main)) if (s.type !== "checkbox") settings[s.name] = s.value;
  const queues = $$("[data-queue]", main);
  if (queues.length) settings.queueNumbers = queues.filter(q => q.checked).map(q => q.dataset.queue);
}

function mb(size) { return (size / 1048576).toFixed(1); }

function say(html) {
  let box = $("#message");
  if (!box) { box = document.createElement("div"); box.id = "message"; main.prepend(box); }
  box.innerHTML = html;  // markup made and escaped by the server
  box.scrollIntoView({ block: "center" });
}

function sayText(title, text) {
  say('<div class="note bad" role="alert"><b></b><div></div></div>');
  $("#message b").textContent = title; $("#message b + div").textContent = text;
}

async function send(path, more) {
  const names = Object.keys(files), sizes = Object.fromEntries(names.map(n => [n, files[n].size]));
  const total = names.reduce((sum, n) => sum + files[n].size, 0);
  if (total > limit) {
    sayText(`That is ${mb(total)} MB. The limit is ${mb(limit).replace(".0", "")} MB.`, "Nothing was read or kept. Export a shorter date range and try again.");
    return null;
  }
  busy = true; main.setAttribute("aria-busy", "true"); $("#status").textContent = "Reading";
  try {
    const order = ["calls", "queueLog", "cmr", "callsB"].filter(n => files[n]);
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/x-callmagpie" },
      body: new Blob([JSON.stringify({ ...settings, sizes, ...more }), "\n", ...order.map(n => files[n])]) });
    if (r.ok) return r;
    say((await r.json()).html);
  } catch {
    sayText("CallMagpie did not answer.", "Check that it is still running on this computer. If the file changed since you chose it, choose it again.");
  } finally {
    busy = false; main.removeAttribute("aria-busy"); $("#status").textContent = "";
  }
  return null;
}

function steps(n) {
  const all = $$("#steps li");
  all.forEach((li, i) => i === n - 1 ? li.setAttribute("aria-current", "step") : li.removeAttribute("aria-current"));
  const label = all[n - 1].lastChild.textContent;
  $("#stepnow").textContent = `Step ${n} of ${all.length}: ${label}`;
}

async function go(step, more = {}, keep = null) {
  if (busy) return false;
  const r = await send("step", { step, ...more });
  if (!r) return false;
  const page = await r.json();
  settings = { ...settings, ...page.settings };
  if (page.calls) calls = page.calls;
  call = page.call || "";
  main.innerHTML = page.html;  // markup made and escaped by the server
  main.className = page.narrow ? "narrow" : "";
  at = step; steps(page.step);
  if (page.calls) list();
  for (const [key, name] of Object.entries(names)) { const e = $(`[data-name=${key}]`, main); if (e) e.textContent = name; }
  const back = keep && $(keep, main);
  if (back) back.focus(); else { scrollTo(0, 0); $("h1", main)?.focus(); }
  return true;
}

function restart() {
  reset(); main.innerHTML = startHTML; main.className = "narrow"; steps(1); $("h1", main).focus(); scrollTo(0, 0);
}

// ---------- the list of calls ----------
const FILTERS = [["all", "All", () => true], ["gave", "Gave up", c => c.outcome === "abandoned"],
  ["rang", "Rang out", c => c.outcome === "missed" && c.way === "Incoming"],
  ["poor", "Poor sound", c => c.mos !== null && c.mos < 3.5], ["out", "Outgoing", c => c.way === "Outgoing"]];

function make(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function list() {
  $("#chips").replaceChildren(...FILTERS.map(([key, words, test]) => {
    const b = make("button", `${words} ${calls.filter(test).length.toLocaleString("en")}`);
    b.dataset.filter = key; b.setAttribute("aria-pressed", key === filter);
    return b;
  }));
  const wanted = calls.filter(FILTERS.find(f => f[0] === filter)[2]);
  $("#rows").replaceChildren(...wanted.slice(0, shown).map(c => {
    const tr = make("tr"), cell = (label, ...inside) => {
      const td = make("td"); if (label) td.dataset.l = label; if (inside[0] === "-") td.className = "none"; td.append(...inside); tr.append(td);
    };
    const open = make("button", c.when, "link"); open.dataset.call = c.id;
    cell("", open);
    cell("", c.number + " ", make("span", c.name, "muted"), make("span", c.way === "Incoming" ? "" : ` (${c.way.toLowerCase()})`, "muted small"));
    cell("", make("span", c.pill[1], "pill " + c.pill[0]));
    cell("Waited", c.waited); cell("Answered by", c.by); cell("Talked", c.talked);
    if (c.sound) {
      const s = make("span", undefined, c.sound[0]); s.append(make("span", undefined, "dot"), c.sound[1]);
      cell("Sound", s, " ", make("span", c.sound[2], "muted"));
    } else if (c.outcome === "answered") cell("Sound", make("span", "Not measured", "muted")); else cell("Sound", "-");
    return tr;
  }));
  $("#more").hidden = wanted.length <= shown;
}

// ---------- what people do ----------
// Compare: keep each file as it is chosen, and compare once both are there.
async function side(key, file) {
  const before = files, shownName = names[key];
  files = { ...files, [key]: file }; names[key] = file.name;
  if (files.calls && files.callsB) {
    if (!await go("compare", {}, `[data-side=${key}]`)) { files = before; names[key] = shownName || "No file yet"; }
  } else $(`[data-name=${key}]`, main).textContent = file.name;
}

function add(file) { files = { calls: file }; return go("start"); }

async function save(kind) {
  const recent = $("[data-recent]", main)?.getAttribute("aria-pressed") === "true";
  const r = await send("download", { kind, call, mask: !!$("[name=mask]", main)?.checked, recent });
  if (!r) return;
  const a = document.createElement("a"), url = URL.createObjectURL(await r.blob());
  a.href = url; a.download = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition"))[1];
  a.click(); setTimeout(() => URL.revokeObjectURL(url), 60000);
}

main.addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || busy) return;
  if (b.id === "read") {
    const text = $("#paste").value;
    if (text.trim()) add(new Blob([text])); else sayText("There is nothing to read yet.", "Paste some rows first.");
  } else if (b.dataset.recent !== undefined) {
    const on = b.getAttribute("aria-pressed") !== "true";
    b.setAttribute("aria-pressed", on);
    for (const box of $$("[data-period]", main)) box.hidden = box.dataset.period !== (on ? "recent" : "all");
  } else if (b.id === "more") { shown += 100; list(); }
  else if (b.dataset.filter) { filter = b.dataset.filter; shown = 25; list(); $(`[data-filter=${filter}]`).focus(); }
  else if (b.dataset.call !== undefined) go("call", { call: b.dataset.call });
  else if (b.dataset.download) save(b.dataset.download);
  else if (b.dataset.go === "restart") restart();
  else if (b.dataset.go === "compare") { files = {}; names = {}; go("compare"); }
  else if (b.dataset.go) { collect(); go(b.dataset.go); }
});

main.addEventListener("change", async e => {
  const t = e.target, key = t.dataset;
  if (t.id === "file") { if (t.files[0]) await add(t.files[0]); t.value = ""; }
  else if (t.id === "map") {
    try {
      const { states = {}, timeFormat = "", queueNumbers = "", ...map } = JSON.parse(await t.files[0].text());
      if (!Object.keys(map).length || !Object.values(map).every(v => typeof v === "string")) throw 0;
      Object.assign(settings, { map, states, timeFormat, queueNumbers });
      $("#mapname").textContent = "✓ Loaded. Now add your file."; $("#message").replaceChildren();
    } catch { sayText("That is not a column map.", "Choose the file you saved with “Column map”."); }
    t.value = "";
  } else if (key.side) {
    if (t.files[0]) await side(key.side, t.files[0]);
  } else if (key.extra) {
    if (t.files[0]) { const before = files; files = { ...files, [key.extra]: t.files[0] }; collect(); if (!await go(at)) files = before; }
  } else if (key.field !== undefined) { collect(); if (key.field === "state") settings.states = {}; go("match", {}, `[data-field="${key.field}"]`); }
  else if (at === "confirm" || at === "start") {
    if (t.name && t.name !== "columns" && t.name !== "mask" && $("[data-go=result]", main)) { collect(); go("confirm", {}, `[name=${t.name}]`); }
    else if (key.queue) { collect(); go("confirm", {}, `[data-queue="${CSS.escape(key.queue)}"]`); }
  }
});

for (const name of ["dragover", "dragleave", "drop"]) document.addEventListener(name, e => {
  e.preventDefault();  // a file dropped beside the box must not replace the page
  const half = e.target.closest?.("[data-side-box]"), box = half || $("#drop");
  if (!box) return;
  box.classList.toggle("over", name === "dragover");
  if (name === "drop" && e.dataTransfer.files[0] && !busy) {
    if (half) side(half.dataset.sideBox, e.dataTransfer.files[0]); else add(e.dataTransfer.files[0]);
  }
});

reset();
