"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const LISTS = [["instruments", "Instruments"], ["valves", "Valves"], ["lines", "Lines"], ["equipment", "Equipment"], ["nozzles", "Nozzles"], ["connectors", "Off-page"], ["specials", "Specials"]];
const ONE = { instruments: "instrument", valves: "valve", lines: "line", equipment: "equipment", nozzles: "nozzle", connectors: "off-page connector", specials: "special item" };
const HIDE = { instruments: ["variable"], equipment: [], valves: ["function"] };
let P = null, S = {}, tab = "instruments", sel = null, find = null, draft = null, adding = false, chat = [], sort = {}, filt = { q: "", status: "", conf: "" };

async function api(url, opt = {}) {
  if (opt.json) { opt.body = JSON.stringify(opt.json); opt.headers = { "Content-Type": "application/json" }; opt.method ||= "POST"; }
  const r = await fetch("/api" + url, opt);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(typeof d.detail === "string" ? d.detail : "The request failed"); e.status = r.status; throw e; }
  return d;
}
let tt; function toast(m, bad) { const t = $("#toast"); t.textContent = m; t.className = "on" + (bad ? " bad" : ""); clearTimeout(tt); tt = setTimeout(() => t.className = "", bad ? 5500 : 2300); }
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message, true); } };

/* ---------- viewer ---------- */
const V = { k: 1, x: 0, y: 0 }, view = $("#viewer"), stage = $("#stage"), marks = $("#marks"), crisp = $("#crisp");
const crop = (x, y, w, h, px) => `/api/projects/${P.id}/view.png?x=${x.toFixed(1)}&y=${y.toFixed(1)}&w=${w.toFixed(1)}&h=${h.toFixed(1)}&px=${px}`;
let crispT, anim;
function apply() {
  stage.style.transform = `translate(${V.x}px,${V.y}px) scale(${V.k})`;
  marks.style.setProperty("--u", 1 / V.k);
  clearTimeout(crispT); crispT = setTimeout(sharpen, 160);
}
function sharpen() {
  if (!P) return;
  const w = view.clientWidth, h = view.clientHeight, d = Math.min(devicePixelRatio || 1, 2);
  if (P.width * V.k * d < 3600) { crisp.style.visibility = "hidden"; return; }
  const x0 = Math.max(0, -V.x / V.k), y0 = Math.max(0, -V.y / V.k), x1 = Math.min(P.width, (w - V.x) / V.k), y1 = Math.min(P.height, (h - V.y) / V.k);
  if (x1 <= x0 || y1 <= y0) return;
  const im = new Image(), pid = P.id;
  im.onload = () => {
    if (!P || P.id !== pid) return;
    crisp.src = im.src;
    Object.assign(crisp.style, { left: x0 + "px", top: y0 + "px", width: x1 - x0 + "px", height: y1 - y0 + "px", visibility: "visible" });
  };
  im.src = crop(x0, y0, x1 - x0, y1 - y0, Math.round((x1 - x0) * V.k * d));
}
function fit() { const w = view.clientWidth, h = view.clientHeight; const k = Math.min(w / P.width, h / P.height) * .97; fly(k, (w - P.width * k) / 2, (h - P.height * k) / 2); }
function fly(k, x, y) {
  cancelAnimationFrame(anim);
  const a = { ...V }, t0 = performance.now(), ms = matchMedia("(prefers-reduced-motion:reduce)").matches ? 0 : 260;
  // Interpolate the page point at the centre and the zoom, so the path stays on the sheet.
  const w = view.clientWidth / 2, h = view.clientHeight / 2, c = s => [(w - s.x) / s.k, (h - s.y) / s.k], A = c(a), B = c({ k, x, y });
  (function step(t) {
    const u = ms ? Math.min(1, Math.max(0, (t - t0) / ms)) : 1, e = 1 - (1 - u) ** 3;
    V.k = a.k * (k / a.k) ** e; V.x = w - (A[0] + (B[0] - A[0]) * e) * V.k; V.y = h - (A[1] + (B[1] - A[1]) * e) * V.k;
    apply(); if (u < 1) anim = requestAnimationFrame(step);
  })(performance.now());
}
function goTo(b) {
  if (!b) return;
  const w = view.clientWidth, h = view.clientHeight, s = Math.max(b[2] - b[0], b[3] - b[1], P.width * .012);
  const k = Math.min(Math.min(w, h) / (s * 5.5), 9 * 2400 / P.width);
  fly(k, w / 2 - (b[0] + b[2]) / 2 * k, h / 2 - (b[1] + b[3]) / 2 * k);
}
function zoom(f, cx = view.clientWidth / 2, cy = view.clientHeight / 2) {
  cancelAnimationFrame(anim);
  const lo = Math.min(view.clientWidth / P.width, view.clientHeight / P.height) * .6, k = Math.min(Math.max(V.k * f, lo), 40 * 2400 / P.width / 2);
  V.x = cx - (cx - V.x) * k / V.k; V.y = cy - (cy - V.y) * k / V.k; V.k = k; apply();
}
const at = e => { const r = view.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
view.addEventListener("wheel", e => { if (!P) return; e.preventDefault(); zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY)) * (e.ctrlKey ? .012 : .0055)), ...at(e)); }, { passive: false });
let drag = null;
view.addEventListener("pointerdown", e => {
  if (e.target.closest(".tools") || !P || e.button) return;
  const [x, y] = at(e); cancelAnimationFrame(anim);
  drag = { x, y, vx: V.x, vy: V.y, moved: false, hit: e.target.dataset?.id };
  view.setPointerCapture(e.pointerId);
});
view.addEventListener("pointermove", e => {
  const [x, y] = at(e);
  if (!drag) {
    const id = e.target.dataset?.id, r = id && row(id), tip = $("#tip");
    tip.hidden = !r; if (r) { tip.textContent = name(r) + (r.fields.function ? " · " + r.fields.function : ""); tip.style.left = x + 14 + "px"; tip.style.top = y + 16 + "px"; }
    return;
  }
  if (Math.hypot(x - drag.x, y - drag.y) > 4) drag.moved = true;
  if (!drag.moved) return;
  if (adding) { const a = toPage(drag.x, drag.y), b = toPage(x, y); draft = { box: [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])] }; drawMarks(); }
  else { view.classList.add("pan"); V.x = drag.vx + x - drag.x; V.y = drag.vy + y - drag.y; apply(); }
});
view.addEventListener("pointerup", () => {
  if (!drag) return; const d = drag; drag = null; view.classList.remove("pan");
  if (adding && d.moved) { setAdding(false); sel = null; find = null; inspector(); $("#inspector input")?.focus(); return; }
  if (!d.moved && d.hit) select(d.hit, false);
});
view.addEventListener("pointerleave", () => $("#tip").hidden = true);
const toPage = (x, y) => [(x - V.x) / V.k, (y - V.y) / V.k];
function setAdding(on) { adding = on; view.classList.toggle("add", on); $("#drawHint").hidden = !on; if (on) { draft = null; sel = null; inspector(); drawMarks(); } }

const INLINE = ["control", "shutdown", "blowdown", "relief"];
const inTab = (r, t) => r.list === t || (t === "instruments" && r.list === "valves" && r.fields.tag && INLINE.includes(r.fields.type));
const row = id => P?.rows.find(r => r.id === id);
const name = r => r.fields.tag || r.fields.number || r.fields.mark || r.fields.text || r.fields.item || (r.fields.type ? `${r.fields.size ? r.fields.size + " " : ""}${r.fields.type} valve` : "(unread)");
const tone = r => r.status === "pending" ? r.confidence : "done";
function drawMarks() {
  if (!P) return;
  marks.setAttribute("width", P.width); marks.setAttribute("height", P.height);
  const list = LISTS.some(l => l[0] === tab) ? shown() : P.rows.filter(r => r.status !== "rejected");
  const also = new Set(find ? find.rows : []), out = [], pad = P.width * .0009;
  const rect = (b, cls, id) => `<rect x="${b[0] - pad}" y="${b[1] - pad}" width="${b[2] - b[0] + 2 * pad}" height="${b[3] - b[1] + 2 * pad}" rx="${pad}" class="${cls}"${id ? ` data-id="${id}"` : ""}/>`;
  const area = b => (b[2] - b[0]) * (b[3] - b[1]);
  const all = [...new Set([...list, ...P.rows.filter(r => also.has(r.id) || r.id === sel)])].filter(r => r.bbox && (r.status !== "rejected" || r.id === sel)).sort((a, b) => area(b.bbox) - area(a.bbox));
  for (const r of all) for (const b of r.places?.length ? r.places : [r.bbox])
    out.push(rect(b, `m-${tone(r)}${r.id === sel ? " sel" : also.has(r.id) ? " also" : ""}`, r.id));
  if (find && !find.rows.length && find.bbox) out.push(rect(find.bbox, "find"));
  if (draft) out.push(rect(draft.box, "new"));
  marks.innerHTML = out.join("");
}

/* ---------- tables ---------- */
const cell = (r, k) => {
  if (tab === "instruments" && r.list === "valves") return { location: "Field, in line", connected_to: r.fields.line, setpoint: r.fields.set_pressure, function: r.fields.function }[k] ?? r.fields[k];
  return r.fields[k];
};
function shown() {
  const q = filt.q.toLowerCase(), rank = { low: 0, medium: 1, high: 2 };
  let rs = P.rows.filter(r => inTab(r, tab));
  if (filt.status) rs = rs.filter(r => filt.status === "pending" ? r.status === "pending" : filt.status === "done" ? ["accepted", "edited"].includes(r.status) : r.status === filt.status);
  if (filt.conf) rs = rs.filter(r => r.confidence === filt.conf);
  if (q) rs = rs.filter(r => (Object.values(r.fields).join(" ") + " " + r.note).toLowerCase().includes(q));
  const s = sort[tab];
  if (s) rs = [...rs].sort((a, b) => {
    const v = s.k === "_c" ? rank[a.confidence] - rank[b.confidence] : String(cell(a, s.k) ?? "").localeCompare(String(cell(b, s.k) ?? ""), undefined, { numeric: true });
    return v * s.d;
  });
  return rs;
}
function tabs() {
  const live = P.rows.filter(r => r.status !== "rejected"), open = P.findings.filter(f => !P.dismissed.includes(f.id)), bad = open.some(f => f.severity === "error");
  $("#tabs").innerHTML = LISTS.map(([k, t]) => `<button role="tab" data-tab="${k}" class="${tab === k ? "on" : ""}">${t}<em>${live.filter(r => inTab(r, k)).length}</em></button>`).join("")
    + `<button role="tab" data-tab="checks" class="${tab === "checks" ? "on" : ""}">Checks<em class="${bad ? "bad" : ""}">${open.length}</em></button><button role="tab" data-tab="ask" class="${tab === "ask" ? "on" : ""}">Ask</button>`;
  const n = P.rows.length, d = P.rows.filter(r => r.status !== "pending").length;
  $("#review").hidden = !n; $("#barFill").style.width = n ? 100 * d / n + "%" : 0; $("#barText").textContent = `${d} of ${n} reviewed`;
  $("#export").hidden = !n;
}
function thumb(r) {
  if (!r.bbox) return "";
  const b = r.bbox, h = Math.max((b[2] - b[0]) / 1.45, b[3] - b[1]) * .72, x = (b[0] + b[2]) / 2, y = (b[1] + b[3]) / 2;
  return `<img class="thumb" loading="lazy" alt="" src="${crop(x - h * 1.45, y - h, h * 2.9, h * 2, 156)}">`;
}
function pill(r) {
  if (r.status === "rejected") return `<span class="pill p-rejected">Rejected</span>`;
  if (r.status !== "pending") return `<span class="pill p-done">${r.status === "edited" ? "Corrected" : "Accepted"}</span>`;
  return `<span class="pill p-${r.confidence}" title="${esc(r.why)}">${{ high: "Agree", medium: "Check", low: "Doubtful" }[r.confidence]}</span>`;
}
function body() {
  const el = $("#body");
  if (tab === "checks") return checksView(el);
  if (tab === "ask") return askView(el);
  const cols = P.columns[tab].filter(c => !(HIDE[tab] || []).includes(c[0]));
  const keep = $(".scroll", el)?.scrollTop || 0, same = el.dataset.tab === tab;
  const focused = document.activeElement?.id === "q", pos = focused ? document.activeElement.selectionStart : 0;
  const rs = shown(), sure = rs.filter(r => r.status === "pending" && r.confidence === "high"), s = sort[tab];
  el.dataset.tab = tab;
  el.innerHTML = (P.warnings.length ? `<div class="warn">${P.warnings.map(esc).join("<br>")}</div>` : "") +
    `<div class="filters"><input id="q" type="search" placeholder="Filter rows  /" value="${esc(filt.q)}" aria-label="Filter rows">
    <select id="fs" aria-label="Review state">${[["", "All states"], ["pending", "To review"], ["done", "Accepted"], ["rejected", "Rejected"]].map(o => `<option value="${o[0]}" ${filt.status === o[0] ? "selected" : ""}>${o[1]}</option>`).join("")}</select>
    <select id="fc" aria-label="Confidence">${[["", "Any confidence"], ["low", "Doubtful"], ["medium", "Check"], ["high", "Agree"]].map(o => `<option value="${o[0]}" ${filt.conf === o[0] ? "selected" : ""}>${o[1]}</option>`).join("")}</select>
    ${sure.length > 1 ? `<button class="line" id="bulk" title="Accept the rows shown where independent readings agree">Accept ${sure.length} agreed</button>` : ""}
    <button class="line" id="add">Add row</button></div>` +
    (rs.length ? `<div class="scroll"><table><thead><tr><th></th>${cols.map(c => `<th data-k="${c[0]}">${esc(c[1])}${s?.k === c[0] ? (s.d > 0 ? " ↑" : " ↓") : ""}</th>`).join("")}<th data-k="_c">Status${s?.k === "_c" ? (s.d > 0 ? " ↑" : " ↓") : ""}</th></tr></thead><tbody>` +
      rs.map(r => `<tr data-id="${r.id}" class="${r.id === sel ? "sel " : ""}${r.status === "rejected" ? "rejected" : ""}"><td>${thumb(r)}</td>${cols.map((c, i) => `<td class="${i ? "" : "tag"}" title="${esc(cell(r, c[0]))}">${esc(cell(r, c[0]))}</td>`).join("")}<td class="st">${pill(r)}</td></tr>`).join("") + `</tbody></table></div>`
      : `<div class="empty"><b>${P.rows.some(r => inTab(r, tab)) ? "No rows match the filters" : `No ${LISTS.find(l => l[0] === tab)[1].toLowerCase()} found`}</b>${P.rows.some(r => inTab(r, tab)) ? "Clear the filters to see them all." : "If the drawing shows one, press N and draw a box around it."}</div>`);
  const sc = $(".scroll", el); if (sc && same) sc.scrollTop = keep;
  if (focused) { const q = $("#q"); q.focus(); q.setSelectionRange(pos, pos); }
}
function draw() { tabs(); body(); inspector(); drawMarks(); }
function setTab(t) { if (tab === t) return; tab = t; draft = null; find = null; filt = { q: "", status: "", conf: "" }; if (sel && !(row(sel) && inTab(row(sel), t))) sel = null; draw(); }
function select(id, move = true) {
  const r = row(id); if (!r) return;
  draft = null; find = tab === "checks" ? find : null; sel = id;
  if (LISTS.some(l => l[0] === tab) && !inTab(r, tab)) { tab = r.list; filt = { q: "", status: "", conf: "" }; draw(); }
  else {
    if (LISTS.some(l => l[0] === tab) && !shown().includes(r)) { filt = { q: "", status: "", conf: "" }; body(); }
    document.querySelectorAll("#body tr.sel").forEach(t => t.classList.remove("sel"));
    $(`#body tr[data-id="${id}"]`)?.classList.add("sel"); inspector(); drawMarks();
  }
  $(`#body tr[data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
  if (move) goTo(r.bbox);
}
function step(d, pendingOnly) {
  const rs = shown(); if (!rs.length) return;
  let i = rs.findIndex(r => r.id === sel);
  if (!pendingOnly) return select(rs[Math.min(rs.length - 1, Math.max(0, i < 0 ? 0 : i + d))].id);
  for (let n = 1; n <= rs.length; n++) { const r = rs[(i + n + rs.length) % rs.length]; if (r.status === "pending") return select(r.id); }
  toast("Every row in this view is reviewed");
}

/* ---------- inspector ---------- */
function inspector() {
  const el = $("#inspector"), r = sel && row(sel);
  if (!r && !draft) { el.hidden = true; return; }
  el.hidden = false;
  if (draft) {
    const lst = LISTS.some(l => l[0] === tab) ? tab : "instruments", b = draft.box, h = Math.max((b[2] - b[0]) / 1.33, b[3] - b[1]) * .7, x = (b[0] + b[2]) / 2, y = (b[1] + b[3]) / 2;
    el.innerHTML = `<div class="pic"><img alt="" src="${crop(x - h * 1.33, y - h, h * 2.66, h * 2, 460)}"></div><form class="form" id="newForm"><div class="fields">${P.columns[lst].map(c => field(c, "")).join("")}</div>
      <div class="acts"><button class="ok">Add ${ONE[lst]}</button><button type="button" class="line" id="cancelNew">Cancel</button></div></form>`;
    el.dataset.list = lst; return;
  }
  const b = r.bbox, h = b && Math.max((b[2] - b[0]) / 1.33, b[3] - b[1]) * .8, x = b && (b[0] + b[2]) / 2, y = b && (b[1] + b[3]) / 2, main = r.fields.tag;
  const reads = [["ocr", "Local OCR"], ["crop", "Claude, crop"], ["tile", "Claude, tile"], ["zoom", "Claude, re-read"]].filter(k => k[0] in r.readers && (k[0] !== "zoom" || r.readers.zoom));
  el.innerHTML = `<div class="pic">${b ? `<img alt="Drawing at this row" src="${crop(x - h * 1.33, y - h, h * 2.66, h * 2, 460)}">` : ""}
    <p>${esc(r.why)}${r.located_by === "model" ? ". Position is approximate" : ""}</p>
    ${r.list === "instruments" && P.run?.claude && reads.length && r.located_by !== "reviewer" ? `<dl class="reads">${reads.map(k => `<dt>${k[1]}</dt><dd class="${r.readers[k[0]] && r.readers[k[0]] !== main ? "diff" : ""}">${esc(r.readers[k[0]] || "could not read")}</dd>`).join("")}</dl>` : ""}</div>
    <form class="form" id="edit"><div class="fields">${P.columns[r.list].map(c => field(c, r.fields[c[0]], r.original && r.original[c[0]] !== r.fields[c[0]] ? r.original[c[0]] : undefined)).join("")}${field(["_note", "Reviewer note"], r.note)}</div>
    <div class="acts"><button type="button" class="ok" data-act="accept">Accept<kbd>A</kbd></button><button type="button" class="no" data-act="reject">Reject<kbd>R</kbd></button>
    <button class="line" id="saveBtn" disabled>Save changes</button>${r.status !== "pending" ? `<button type="button" class="ghost" data-act="reopen">Reopen</button>` : ""}<span class="grow"></span>${pill(r)}</div></form>`;
}
const field = (c, v, was) => `<label class="${["details"].includes(c[0]) ? "wide" : ""}${was !== undefined ? " was" : ""}" ${was !== undefined ? `title="Read as: ${esc(was || "(blank)")}"` : ""}>${esc(c[1])}${c[0] === "details" ? `<textarea name="${c[0]}">${esc(v)}</textarea>` : `<input name="${c[0]}" value="${esc(v)}" autocomplete="off" spellcheck="false">`}</label>`;
function changes(f, r) {
  const d = Object.fromEntries(new FormData(f)), note = d._note; delete d._note;
  const out = {}; for (const k in d) if (d[k] !== (r.fields[k] ?? "")) (out.fields ||= {})[k] = d[k];
  if (note !== r.note) out.note = note; return out;
}
function put(r, findings) { const i = P.rows.findIndex(x => x.id === r.id); i < 0 ? P.rows.push(r) : P.rows[i] = r; P.findings = findings; }
const review = guard(async status => {
  const r = row(sel); if (!r) return;
  const f = $("#edit"), ch = f ? changes(f, r) : {};
  const d = await api(`/projects/${P.id}/rows/${r.id}`, { method: "PATCH", json: { ...ch, status } });
  put(d.row, d.findings);
  document.activeElement?.blur?.(); tabs(); body(); 
  if (status === "pending" || !LISTS.some(l => l[0] === tab)) draw(); else { drawMarks(); step(1, true); inspector(); }
});
const save = guard(async f => {
  const r = row(sel), ch = changes(f, r); if (!Object.keys(ch).length) return;
  const d = await api(`/projects/${P.id}/rows/${r.id}`, { method: "PATCH", json: ch }); put(d.row, d.findings); document.activeElement?.blur?.(); draw(); toast("Saved");
});
const undo = guard(async () => { const d = await api(`/projects/${P.id}/undo`, { method: "POST" }); P.rows = d.rows; P.findings = d.findings; sel = row(d.id) ? sel : null; draw(); if (row(d.id)) select(d.id); toast(d.count > 1 ? `Undid ${d.count} rows` : "Undone"); });

/* ---------- checks and questions ---------- */
function checksView(el) {
  el.dataset.tab = "checks";
  const top = $(".scroll", el)?.scrollTop || 0, g = {}; P.findings.forEach(f => (g[f.group] ||= []).push(f));
  const label = { error: ["low", "Likely error"], warning: ["medium", "Check"], info: ["high", "Note"] };
  el.innerHTML = P.findings.length ? `<div class="scroll checks"><p style="color:var(--mute);margin:8px 0 0">These are fixed rules run on the lists. They point at things to look at; the drawing may be right.</p>${Object.entries(g).map(([k, fs]) => `<h3>${esc(k)}</h3>` + fs.map(f => `<div class="find ${find?.id === f.id ? "sel" : ""} ${P.dismissed.includes(f.id) ? "gone" : ""}" data-find="${f.id}" tabindex="0"><span class="pill p-${label[f.severity][0]}">${label[f.severity][1]}</span><div><b>${esc(f.title)}</b><p>${esc(f.detail)}</p></div><button class="ghost" data-dismiss="${f.id}">${P.dismissed.includes(f.id) ? "Restore" : "Dismiss"}</button></div>`).join("")).join("")}</div>`
    : `<div class="empty"><b>No findings</b>The rule checks found nothing to report.</div>`;
  if ($(".scroll", el)) $(".scroll", el).scrollTop = top;
}
function askView(el) {
  el.dataset.tab = "ask";
  const sug = ["Which valves fail closed?", "What does each relief valve discharge to?", "List the instruments in the safety system.", "Which values are still open (TBA or TBC)?"];
  el.innerHTML = `<div class="chat">${chat.length ? "" : `<b>Ask about this drawing</b><p style="color:var(--mute);margin:4px 0">Answers use only the extracted lists and link to the rows behind them. If a list is wrong, the answer will be too.</p><div class="sugg">${sug.map(s => `<button class="line" data-sug="${esc(s)}">${esc(s)}</button>`).join("")}</div>`}
    ${chat.map(c => `<div class="q">${esc(c.q)}</div><div class="a">${c.a === undefined ? "Reading the lists…" : esc(c.a)}${c.cites?.length ? `<div class="cites">${c.cites.filter(row).map(i => `<button data-cite="${i}">${esc(name(row(i)))}</button>`).join("")}</div>` : ""}</div>`).join("")}</div>
    <form class="askbar" id="askForm"><input id="askq" placeholder="Ask a question about this P&ID" autocomplete="off" aria-label="Question"><button class="solid">Ask</button></form>`;
  const c = $(".chat", el); c.scrollTop = c.scrollHeight;
}
const askNow = async q => {
  if (!q.trim() || chat.at(-1)?.a === undefined && chat.length) return;
  const history = chat.map(c => ({ q: c.q, a: c.a })), item = { q }, pid = P.id; chat.push(item); if (tab === "ask") body(); $("#askq")?.focus();
  try { const d = await api(`/projects/${pid}/ask`, { json: { question: q, history } }); item.a = d.answer; item.cites = d.cited_rows; find = { id: "ask", rows: d.cited_rows }; }
  catch (e) { item.a = "No answer: " + e.message; }
  if (P?.id !== pid) return;
  if (tab === "ask") { body(); drawMarks(); $("#askq")?.focus(); } status();
};

/* ---------- running ---------- */
const money = v => "$" + (v < .1 && v > 0 ? v.toFixed(3) : v.toFixed(2));
async function status() { S = await api("/status"); $("#cost").textContent = `${money(S.spent)} of $${S.budget} spent`; }
let poll;
async function watch(id) {
  clearTimeout(poll);
  if (P?.id !== id) return;
  const g = await api(`/projects/${id}/progress`).catch(() => null);
  if (P?.id !== id) return;
  if (!g || g.done) return open(id);
  if (!$("#overlay .meter i")) $("#overlay").innerHTML = `<div class="sheetcard"><h2>Reading ${esc(P.name)}</h2><div class="meter"><i style="width:0"></i></div><p id="ptext" style="margin:0"></p></div>`;
  $("#overlay").hidden = false; $("#overlay .meter i").style.width = 100 * g.value + "%"; $("#ptext").textContent = g.text;
  poll = setTimeout(() => watch(id), 600);
}
function gate() {
  const o = $("#overlay"), e = P.estimate, over = e > S.confirm;
  o.hidden = false;
  o.innerHTML = `<div class="sheetcard"><h2>${esc(P.name)} is ready to read</h2><p>Symbols and text were found on this computer at no cost.</p>
    <dl class="facts"><dt>Instrument symbols found</dt><dd>${P.local.bubbles}</dd><dt>Text items (${esc(P.local.source)})</dt><dd>${P.local.texts}</dd>${S.key ? `<dt>Estimated cost with ${esc(S.model)}</dt><dd>up to $${e.toFixed(2)}</dd><dt>Budget left</dt><dd>${money(Math.max(0, S.budget - S.spent))}</dd>` : ""}</dl>
    ${S.key ? "" : `<p>No API key was found in .env, so only instrument tags read by local OCR are available.</p>`}${P.warnings.map(w => `<p style="color:#a92b1d">${esc(w)}</p>`).join("")}
    <div class="row">${S.key ? `<button class="solid" data-run="claude">${over ? `Spend up to $${(e * 1.5).toFixed(2)} and read` : "Read the drawing"}</button>` : ""}<button class="${S.key ? "line" : "solid"}" data-run="local">Read without Claude</button></div></div>`;
}
const start = guard(async (local, replace) => {
  await api(`/projects/${P.id}/analyse`, { json: { local_only: local, confirmed: P.estimate > S.confirm, replace } });
  $("#overlay").innerHTML = ""; watch(P.id);
});
const open = guard(async id => {
  const fresh = P?.id !== id;
  const d = await api(`/projects/${id}`); P = d; await status();
  $("#homeView").hidden = true; $("#work").hidden = false; location.hash = id;
  $("#sheetName").textContent = P.sheet.title ? `${P.name} · ${P.sheet.title}` : P.name; document.title = P.name + " · P&ID Lists";
  if (fresh) {
    tab = "instruments"; sel = find = draft = null; chat = []; sort = {}; filt = { q: "", status: "", conf: "" }; crisp.style.visibility = "hidden";
    const b = $("#base"); b.src = crop(0, 0, P.width, P.height, 3600); b.style.width = P.width + "px"; b.style.height = P.height + "px"; V.k = .01; V.x = V.y = 0; fit();
  }
  draw();
  if (P.busy) return watch(id);
  if (P.state === "new") { await api(`/projects/${id}/prepare`, { method: "POST" }); return watch(id); }
  if (P.state === "ready") return gate();
  if (P.state === "failed") { $("#overlay").hidden = false; $("#overlay").innerHTML = `<div class="sheetcard"><h2>This drawing could not be read</h2><p>${esc(P.warnings[0])}</p><button class="solid" onclick="home()">Back to all sheets</button></div>`; return; }
  $("#overlay").hidden = true;
});
const home = guard(async () => {
  P = null; clearTimeout(poll); history.replaceState(null, "", "/"); $("#overlay").hidden = true; $("#work").hidden = true; $("#homeView").hidden = false; $("#review").hidden = $("#export").hidden = true; $("#sheetName").textContent = ""; document.title = "P&ID Lists";
  await status(); const ps = await api("/projects");
  $("#sheets").innerHTML = ps.length ? "<h2>Your sheets</h2>" + ps.map(p => `<div class="card" data-open="${p.id}" tabindex="0" role="button"><img alt="" loading="lazy" src="/api/projects/${p.id}/thumb.png"><div class="grow"><b>${esc(p.name)}</b><span>${p.state === "done" ? `${p.reviewed} of ${p.rows} rows reviewed` : p.state === "failed" ? "Could not be read" : "Not read yet"}</span></div><button class="del" data-del="${p.id}">Delete</button></div>`).join("") : "";
});
const uploadFile = guard(async f => {
  if (!f) return; toast("Uploading " + f.name); const fd = new FormData(); fd.append("file", f);
  const d = await api("/projects", { method: "POST", body: fd }); if (d.pages > 1) toast(`${d.pages} pages: each page is its own sheet`); open(d.id);
});
function modal(html) { $("#modal").innerHTML = `<div class="sheetcard" role="dialog" aria-modal="true">${html}</div>`; $("#modal").hidden = false; $("#modal button")?.focus(); }
const closeModal = () => $("#modal").hidden = true;
function help() {
  const k = [["J  ↓", "Next row"], ["K  ↑", "Previous row"], ["A", "Accept, go to next"], ["R", "Reject, go to next"], ["E", "Edit the row"], ["Enter", "Save edits"], ["N", "Add a missing item"], ["U", "Undo"], ["/", "Filter rows"], ["1 – 9", "Switch list"], ["F", "Whole sheet"], ["Z", "Zoom to the row"], ["+  −", "Zoom"], ["M", "Show or hide marks"], ["Esc", "Close, cancel"], ["?", "This list"]];
  modal(`<h2>Keyboard shortcuts</h2><p>Review a list without touching the mouse.</p><div class="keys">${k.map(x => `<kbd>${x[0]}</kbd><span>${x[1]}</span>`).join("")}</div><div class="row" style="margin-top:20px"><button class="solid" data-close>Close</button></div>`);
}
const costs = guard(async () => {
  const c = await api("/costs");
  modal(`<h2>API spend</h2><p>${money(S.spent)} of $${S.budget}, worked out from token counts and list prices. Repeated requests come from the disk cache and cost nothing.</p>${c.length ? `<table><thead><tr><th>When</th><th>What</th><th>Calls</th><th>Tokens in</th><th>Tokens out</th><th>Cost</th></tr></thead><tbody>${c.slice(0, 60).map(r => `<tr style="height:34px;cursor:default"><td>${new Date(r.time * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</td><td>${esc(r.kind)}</td><td>${r.calls}</td><td>${r.input.toLocaleString()}</td><td>${r.output.toLocaleString()}</td><td>${money(r.cost)}</td></tr>`).join("")}</tbody></table>` : "<p>No calls yet.</p>"}
    <div class="row" style="margin-top:18px"><button class="solid" data-close>Close</button>${P?.state === "done" ? `<button class="line" data-again>Read this sheet again</button>` : ""}</div>`);
});

/* ---------- events ---------- */
document.addEventListener("click", guard(async e => {
  const t = e.target, d = t.closest("[data-tab],[data-id],[data-act],[data-find],[data-dismiss],[data-cite],[data-sug],[data-run],[data-open],[data-del],[data-close],[data-again],th[data-k]")?.dataset;
  if (t.id === "modal") return closeModal();
  if (t.closest("#home")) return home();
  if (t.id === "help") return help(); if (t.id === "cost") return costs();
  if (t.id === "export") { if (P.rows.some(r => r.status === "pending")) toast("Exporting. Rows not yet reviewed are marked pending."); location.href = `/api/projects/${P.id}/export.xlsx`; return; }
  if (t.id === "fit") return fit(); if (t.id === "zin") return zoom(1.4); if (t.id === "zout") return zoom(1 / 1.4);
  if (t.id === "toggleMarks") { marks.classList.toggle("off"); return t.classList.toggle("on"); }
  if (t.id === "add") return setAdding(!adding);
  if (t.id === "cancelNew") { draft = null; return draw(); }
  if (t.id === "bulk") {
    const ids = shown().filter(r => r.status === "pending" && r.confidence === "high").map(r => r.id);
    return modal(`<h2>Accept ${ids.length} rows?</h2><p>These are the rows in view where independent readings agree. Agreement is strong evidence, not proof: readers can share a mistake, and service and from/to text is not covered by it. You can undo this in one step.</p><div class="row"><button class="solid" id="bulkYes">Accept ${ids.length} rows</button><button class="line" data-close>Cancel</button></div>`);
  }
  if (t.id === "bulkYes") { const ids = shown().filter(r => r.status === "pending" && r.confidence === "high").map(r => r.id); closeModal(); const x = await api(`/projects/${P.id}/accept`, { json: { ids } }); P.rows = x.rows; P.findings = x.findings; return draw(); }
  if (!d) return;
  if (d.close !== undefined) return closeModal();
  if (d.again !== undefined) { const seen = P.rows.some(r => r.status !== "pending"); return modal(`<h2>Read this sheet again?</h2><p>${seen ? "This replaces every row, including the ones you have reviewed. " : ""}Unchanged requests come from the cache and cost nothing.</p><div class="row"><button class="solid" id="againYes">Read again</button><button class="line" data-close>Cancel</button></div>`); }
  if (d.dismiss) { P.dismissed = await api(`/projects/${P.id}/dismiss`, { json: { id: d.dismiss } }); tabs(); return body(); }
  if (d.del) { e.stopPropagation(); return modal(`<h2>Delete this sheet?</h2><p>The drawing, its lists and all review work are removed from this computer. This cannot be undone.</p><div class="row"><button class="solid" id="delYes" data-pid="${d.del}">Delete</button><button class="line" data-close>Cancel</button></div>`); }
  if (d.open) return open(d.open);
  if (d.tab) return setTab(d.tab);
  if (d.k) { const s = sort[tab]; sort[tab] = s?.k === d.k ? (s.d > 0 ? { k: d.k, d: -1 } : null) : { k: d.k, d: 1 }; return body(); }
  if (d.id && t.closest("#body")) return select(d.id);
  if (d.act) return review({ accept: "accepted", reject: "rejected", reopen: "pending" }[d.act]);
  if (d.find) { find = P.findings.find(f => f.id === d.find); sel = find.rows[0] || null; body(); inspector(); drawMarks(); return goTo(find.rows.length > 1 && find.rows.length < 7 ? hull(find.rows) : find.bbox); }
  if (d.cite) { sel = d.cite; inspector(); drawMarks(); return goTo(row(sel).bbox); }
  if (d.sug) return askNow(d.sug);
  if (d.run) return start(d.run === "local");
}));
document.addEventListener("click", guard(async e => {
  if (e.target.id === "againYes") { closeModal(); start(!S.key, true); }
  if (e.target.id === "delYes") { closeModal(); await api(`/projects/${e.target.dataset.pid}`, { method: "DELETE" }); home(); }
}));
const hull = ids => { const b = ids.map(row).filter(r => r?.bbox).map(r => r.bbox); return [0, 1, 2, 3].map(i => (i < 2 ? Math.min : Math.max)(...b.map(x => x[i]))); };
document.addEventListener("dblclick", e => { if (e.target.closest("#body tr[data-id]")) $("#edit input")?.select(); });
document.addEventListener("input", e => {
  if (e.target.id === "q") { filt.q = e.target.value; body(); drawMarks(); }
  if (e.target.id === "fs") { filt.status = e.target.value; body(); drawMarks(); }
  if (e.target.id === "fc") { filt.conf = e.target.value; body(); drawMarks(); }
  if (e.target.closest("#edit")) $("#saveBtn").disabled = !Object.keys(changes($("#edit"), row(sel))).length;
  if (e.target.id === "file") { uploadFile(e.target.files[0]); e.target.value = ""; }
});
document.addEventListener("submit", guard(async e => {
  e.preventDefault();
  if (e.target.id === "edit") return save(e.target);
  if (e.target.id === "askForm") { const q = $("#askq").value; return askNow(q); }
  if (e.target.id === "newForm") {
    const d = await api(`/projects/${P.id}/rows`, { json: { list: $("#inspector").dataset.list, bbox: draft.box, fields: Object.fromEntries(new FormData(e.target)) } });
    draft = null; put(d.row, d.findings); sel = d.row.id; tab = d.row.list; document.activeElement?.blur?.(); draw(); select(sel, false); toast("Row added");
  }
}));
document.addEventListener("keydown", e => {
  if (e.key === "Escape") { if (!$("#modal").hidden) return closeModal(); if (adding) return setAdding(false); if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return document.activeElement.blur(); if (draft) { draft = null; return draw(); } sel = find = null; if (P) draw(); return; }
  if (!$("#modal").hidden || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "?") return help();
  if (e.key === "Enter" && e.target.matches("[data-open],[data-find]")) return e.target.click();
  if (!P || !$("#overlay").hidden) return;
  const all = [...LISTS.map(l => l[0]), "checks", "ask"], list = LISTS.some(l => l[0] === tab);
  const k = { j: () => step(1), ArrowDown: () => step(1), k: () => step(-1), ArrowUp: () => step(-1), a: () => review("accepted"), r: () => review("rejected"), e: () => $("#edit input")?.select(), n: () => setAdding(!adding), u: undo, "/": () => $("#q")?.focus(), f: fit, z: () => sel && goTo(row(sel).bbox), "+": () => zoom(1.4), "=": () => zoom(1.4), "-": () => zoom(1 / 1.4), m: () => $("#toggleMarks").click() }[e.key.length === 1 ? e.key.toLowerCase() : e.key];
  if (/^[1-9]$/.test(e.key)) { e.preventDefault(); return setTab(all[e.key - 1]); }
  if (k && (list || !["j", "k", "ArrowDown", "ArrowUp"].includes(e.key))) { e.preventDefault(); k(); }
});
const dz = $("#drop");
addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("over"); });
addEventListener("dragleave", () => dz.classList.remove("over"));
addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("over"); uploadFile(e.dataTransfer.files[0]); });
$("#split").addEventListener("pointerdown", e => {
  const sp = $("#split"); sp.setPointerCapture(e.pointerId);
  sp.onpointermove = m => { $("#panel").style.width = Math.max(430, Math.min(innerWidth - 300, innerWidth - m.clientX)) + "px"; apply(); };
  sp.onpointerup = () => sp.onpointermove = null;
});
addEventListener("resize", () => P && apply());
location.hash.length > 5 ? open(location.hash.slice(1)).then(() => P || home()) : home();
