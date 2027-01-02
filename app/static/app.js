/* Ledger Reconciliation - single-page frontend (no build step). */
"use strict";

const $app = document.getElementById("app");
const $user = document.getElementById("user");
const $side = document.getElementById("side");
const fmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
let pollTimer = null;
let ME = null;

// ------------------------------------------------------------------ helpers
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function money(v) {
  if (v === null || v === undefined) return "";
  const s = fmt.format(Math.abs(v));
  return v < 0 ? `<span class="neg">(${s})</span>` : s;
}
function dmy(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.split("-");
  return `${d}-${["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][+m - 1]}-${y.slice(2)}`;
}
function badge(conf) {
  const label = { green: "Proven", amber: "Partly proven", red: "Not proven" }[conf] || conf;
  return `<span class="badge ${esc(conf)}">${esc(label)}</span>`;
}
async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: "same-origin", ...opts });
  if (res.status === 401) { renderSignIn(); throw new Error("signin"); }
  const ct = res.headers.get("content-type") || "";
  const body = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((body && body.detail) || res.statusText);
  return body;
}
function stopPolling() { if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; } }

// ------------------------------------------------------------------ routing
window.addEventListener("hashchange", route);
async function jpost(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
}
async function route() {
  stopPolling();
  if (!ME) {
    try {
      const r = await fetch("/api/me", { credentials: "same-origin" });
      if (r.status === 401) return renderSignIn();
      if (!r.ok) { $app.innerHTML = `<div class="error">The server had a problem (${r.status}). Reload the page; if it keeps happening, sign out and in again.</div>`; return; }
      ME = await r.json();
    } catch (e) { $app.innerHTML = `<div class="error">Cannot reach the server.</div>`; return; }
  }
  const u = ME.user;
  $user.innerHTML = `${esc(u.name || u.username)}${ME.dev_mode ? ' <span class="badge amber">dev mode</span>' : ""}
    ${u.is_admin ? '<a href="#/users">Users</a>' : ""}
    ${ME.dev_mode ? "" : '<a href="#/password">Change password</a> <a href="#" id="signout">Sign out</a>'}`;
  const so = document.getElementById("signout");
  if (so) so.onclick = async ev => { ev.preventDefault(); await fetch("/auth/logout", { method: "POST" }); ME = null; renderSignIn(); };
  const h = location.hash;
  renderSidebar(u.must_change && !ME.dev_mode ? null : h.startsWith("#/users") || h.startsWith("#/password") ? ""
    : h.startsWith("#/billing") ? "bill" : h.startsWith("#/tds") ? "tds" : h.startsWith("#/payments") || h.startsWith("#/check/") ? "pay" : "recon");
  if (u.must_change && !ME.dev_mode) return renderPassword(true);
  if (location.hash.startsWith("#/users")) return renderUsers();
  if (location.hash.startsWith("#/password")) return renderPassword(false);
  const m = location.hash.match(/^#\/run\/([\w-]+)/);
  if (m) return renderRun(m[1]);
  const mc = location.hash.match(/^#\/check\/([\w-]+)/);
  if (mc) return renderCheck(mc[1]);
  if (location.hash.startsWith("#/payments")) return renderPayHome();
  const mt = location.hash.match(/^#\/tds\/([\w-]+)/);
  if (mt) return renderTds(mt[1]);
  if (location.hash.startsWith("#/tds")) return renderTdsHome();
  if (location.hash.startsWith("#/billing")) return renderBilling();
  if (!location.hash && u.is_admin && billConnecting()) { location.replace("#/billing/settings"); return; }   // back from connecting a mailbox
  return renderHome();
}

function renderSignIn() {
  stopPolling();
  ME = null;
  $user.innerHTML = "";
  renderSidebar(null);
  $app.innerHTML = `<div class="panel" style="max-width:420px;margin:60px auto">
    <h1>Ledger Reconciliation</h1><p class="muted">Sign in with the login ID and password your administrator gave you.</p>
    <form id="login"><label for="lu">Login ID</label><input type="text" id="lu" autocomplete="username" required>
      <label for="lp">Password</label><input type="password" id="lp" autocomplete="current-password" required>
      <div class="row" style="margin-top:14px"><button type="submit">Sign in</button><span id="lmsg" class="neg small"></span></div></form></div>`;
  document.getElementById("login").onsubmit = async ev => {
    ev.preventDefault();
    const msg = document.getElementById("lmsg");
    msg.textContent = "";
    const r = await fetch("/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: document.getElementById("lu").value, password: document.getElementById("lp").value }) });
    if (!r.ok) { msg.textContent = (await r.json()).detail || "Sign-in failed"; return; }
    ME = null;
    route();
  };
}

function renderPassword(forced) {
  $app.innerHTML = `<div class="panel" style="max-width:460px;margin:30px auto"><h1>${forced ? "Set your password" : "Change password"}</h1>
    ${forced ? '<p class="muted">You signed in with a temporary password. Choose your own to continue.</p>' : ""}
    <form id="pw"><label for="po">Current password</label><input type="password" id="po" autocomplete="current-password" required>
      <label for="pn">New password</label><input type="password" id="pn" autocomplete="new-password" required>
      <div class="small muted">At least 10 characters, with upper- and lower-case letters and a digit.</div>
      <label for="pc">Repeat new password</label><input type="password" id="pc" autocomplete="new-password" required>
      <div class="row" style="margin-top:14px"><button type="submit">Save password</button><span id="pmsg" class="small"></span></div></form></div>`;
  document.getElementById("pw").onsubmit = async ev => {
    ev.preventDefault();
    const msg = document.getElementById("pmsg"), n = document.getElementById("pn").value;
    if (n !== document.getElementById("pc").value) { msg.innerHTML = '<span class="neg">The new passwords do not match.</span>'; return; }
    try {
      await jpost("/api/me/password", { old_password: document.getElementById("po").value, new_password: n });
      ME = null; location.hash = "#/"; route();
    } catch (e) { if (e.message !== "signin") msg.innerHTML = `<span class="neg">${esc(e.message)}</span>`; }
  };
}

async function renderUsers() {
  let users;
  try { users = await api("/api/users"); } catch (e) { if (e.message !== "signin") $app.innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }
  $app.innerHTML = `<a href="#/">← All reconciliations</a><h1>Users</h1>
    <div class="panel"><h2>Add a user</h2><form id="nu" class="grid2">
      <div><label for="nuid">Login ID</label><input type="text" id="nuid" placeholder="e.g. priya or priya@company.com" required></div>
      <div><label for="nun">Name</label><input type="text" id="nun"></div>
      <div class="row"><label style="margin:0"><input type="checkbox" id="nua"> Administrator</label></div>
      <div class="row"><button type="submit">Add user</button></div></form><div id="numsg"></div></div>
    <div class="panel"><table><thead><tr><th>Login ID</th><th>Name</th><th>Role</th><th>Status</th><th>Last sign-in</th><th></th></tr></thead><tbody>
    ${users.map(x => `<tr><td>${esc(x.username)}</td><td>${esc(x.name)}</td><td>${x.is_admin ? "Administrator" : x.billing ? "User, with billing" : "User"}</td>
      <td>${x.active ? (x.must_change ? '<span class="badge amber">Temporary password</span>' : '<span class="badge green">Active</span>') : '<span class="badge grey">Deactivated</span>'}</td>
      <td class="small">${esc((x.last_login || "").slice(0, 16).replace("T", " "))}</td>
      <td><button class="secondary reset" data-id="${x.id}">Reset password</button>
        ${x.is_admin ? "" : `<button class="secondary billing" data-id="${x.id}" data-on="${!!x.billing}">${x.billing ? "Remove billing" : "Allow billing"}</button>`}
        <button class="secondary toggle" data-id="${x.id}" data-active="${x.active}">${x.active ? "Deactivate" : "Activate"}</button></td></tr>`).join("")}
    </tbody></table></div>`;
  const showTemp = (r, what) => {
    document.getElementById("numsg").innerHTML = `<div class="info">${what} <strong>${esc(r.user.username)}</strong>. Temporary password (shown once):
      <code>${esc(r.temporary_password)}</code>. Share it privately; they must change it at first sign-in.</div>`;
  };
  document.getElementById("nu").onsubmit = async ev => {
    ev.preventDefault();
    try {
      const r = await jpost("/api/users", { username: document.getElementById("nuid").value, name: document.getElementById("nun").value,
        is_admin: document.getElementById("nua").checked });
      await renderUsers(); showTemp(r, "Added");
    } catch (e) { if (e.message !== "signin") document.getElementById("numsg").innerHTML = `<div class="error">${esc(e.message)}</div>`; }
  };
  document.querySelectorAll(".reset").forEach(b => b.onclick = async () => {
    if (!confirm("Reset this user's password? They will be signed out.")) return;
    const r = await jpost(`/api/users/${b.dataset.id}/reset`); await renderUsers(); showTemp(r, "New temporary password for");
  });
  document.querySelectorAll(".billing").forEach(b => b.onclick = async () => {
    try {
      await api(`/api/users/${b.dataset.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ billing: b.dataset.on !== "true" }) });
      renderUsers();
    } catch (e) { if (e.message !== "signin") alert(e.message); }
  });
  document.querySelectorAll(".toggle").forEach(b => b.onclick = async () => {
    try {
      await api(`/api/users/${b.dataset.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: b.dataset.active !== "true" }) });
      renderUsers();
    } catch (e) { if (e.message !== "signin") alert(e.message); }
  });
}

// ------------------------------------------------------------------ home
async function renderHome() {
  $app.innerHTML = `<h1>Two-party reconciliation</h1>
  <p class="muted">Upload Walkover's ledger and the counterparty's ledger. The tool reads both, shows how it understood them, then reconciles.</p>
  <div class="panel">
    <h2>New reconciliation</h2>
    <form id="newform">
      <label for="cp">Counterparty</label>
      <input type="text" id="cp" name="counterparty" placeholder="e.g. Acme Technologies Pvt Ltd" required>
      <div class="grid2">
        <div><label for="wf">Walkover's ledger</label><input type="file" id="wf" name="walkover_file" accept=".xlsx,.xls,.xlsm,.csv,.pdf">
          <div class="small muted" style="margin:6px 0 2px">or paste a Google Sheets link</div>
          <input type="text" name="walkover_url" placeholder="https://docs.google.com/spreadsheets/d/…"></div>
        <div><label for="cf">Counterparty's ledger</label><input type="file" id="cf" name="counterparty_file" accept=".xlsx,.xls,.xlsm,.csv,.pdf">
          <div class="small muted" style="margin:6px 0 2px">or paste a Google Sheets link</div>
          <input type="text" name="counterparty_url" placeholder="https://docs.google.com/spreadsheets/d/…"></div>
      </div>
      <p class="small muted">Files: Excel, CSV or PDF. A PDF must be the one exported from the accounting software (Tally, SAP, a portal), not a scan. A Google Sheet must be shared as "Anyone with the link can view". Any column layout works: the tool works out the columns and checks them against the sheet's own totals.</p>
      <div class="row" style="margin-top:14px"><button type="submit" id="go">Extract with AI</button><span id="formmsg" class="muted"></span></div>
    </form>
  </div>
  <div class="panel"><h2>Recent</h2><div id="recent" class="muted">Loading…</div></div>`;
  document.getElementById("newform").addEventListener("submit", async ev => {
    ev.preventDefault();
    const btn = document.getElementById("go"), msg = document.getElementById("formmsg");
    const fd = new FormData(ev.target);
    for (const side of ["walkover", "counterparty"]) {          // empty file inputs would be sent as blank files
      const f = fd.get(`${side}_file`);
      if (f && !f.name) fd.delete(`${side}_file`);
    }
    btn.disabled = true; msg.innerHTML = '<span class="spinner"></span>Uploading…';
    try {
      const r = await api("/api/runs", { method: "POST", body: fd });
      location.hash = `#/run/${r.id}`;
    } catch (e) { if (e.message !== "signin") { msg.innerHTML = `<span class="neg">${esc(e.message)}</span>`; btn.disabled = false; } }
  });
  try {
    const runs = await api("/api/runs");
    const el = document.getElementById("recent");
    if (!runs.length) { el.textContent = "No reconciliations yet."; return; }
    el.classList.remove("muted");
    el.innerHTML = `<table><thead><tr><th>Counterparty</th><th>Files</th><th>Started</th><th>By</th><th>Status</th><th class="num">Unexplained</th></tr></thead><tbody>
      ${runs.map(r => `<tr><td><a href="#/run/${esc(r.id)}">${esc(r.counterparty)}</a></td>
        <td class="small">${esc(r.w_filename)}<br>${esc(r.c_filename)}</td>
        <td>${esc((r.created_at || "").slice(0, 16).replace("T", " "))}</td><td class="small">${esc(r.created_by)}</td>
        <td>${statusBadge(r.status)}</td><td class="num">${r.residual === null || r.residual === undefined ? "" : money(r.residual)}</td></tr>`).join("")}
      </tbody></table>`;
  } catch (e) { /* handled */ }
}
// The left sidebar. active: "recon", "pay", "tds", "bill", "" (none), or null to hide it (signed out, forced password change).
function renderSidebar(active) {
  $side.hidden = active === null;
  const item = (key, href, title, note) => `<a class="feature ${active === key ? "active" : ""}" ${active === key ? 'aria-current="page"' : ""} href="${href}">
    <strong>${title}</strong><span class="small">${note}</span></a>`;
  $side.innerHTML = active === null ? "" :
    item("recon", "#/", "Two-party reconciliation", "Walkover's ledger against the counterparty's")
    + item("pay", "#/payments", "Payment check", "Walkover's ledger only: each invoice against the payment received")
    + item("tds", "#/tds", "TDS Reconciliation", "Form 26AS against the TDS booked in Giddh")
    + (ME && (ME.user.is_admin || ME.user.billing) ? item("bill", "#/billing", "Billing", "Payment link and invoice requests from sales") : "");
}
function statusBadge(s) {
  const map = { parsing: ["grey", "Reading"], parsed: ["amber", "Check columns"], reconciling: ["grey", "Reconciling"],
                done: ["green", "Done"], failed: ["red", "Failed"], uploaded: ["grey", "Uploaded"] };
  const [c, l] = map[s] || ["grey", s];
  return `<span class="badge ${c}">${esc(l)}</span>`;
}

// ------------------------------------------------------------------ run page
const VIEW = { tab: "matches", tier: "", bucket: "", q: "", showCheck: false };

async function renderRun(id) {
  let run;
  try { run = await api(`/api/runs/${id}`); } catch (e) { if (e.message !== "signin") $app.innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }
  const busy = run.status === "parsing" || run.status === "reconciling";
  const head = `<div class="row"><div><a href="#/">← All reconciliations</a><h1>${esc(run.counterparty)}</h1>
      <div class="muted small">Started ${esc((run.created_at || "").slice(0, 16).replace("T", " "))} by ${esc(run.created_by)}</div></div>
      <div class="spacer"></div>${run.status === "parsed" && run.preview && run.preview.W && run.preview.C
        && run.preview.W.confidence === "green" && run.preview.C.confidence === "green"
        ? '<span class="badge green">Ready to reconcile</span>' : statusBadge(run.status)}</div>
    <div class="steps"><span class="step ${run.status === "done" ? "done" : "active"}">1. Check how the ledgers were read</span>
      <span class="step ${run.status === "done" ? "active" : ""}">2. Results</span></div>`;
  if (busy) {
    const what = run.status === "parsing" ? "AI is reading both workbooks; code is copying the amounts and checking them against the files' own totals…" : "Reconciling with maths: matching entries and building the bridge…";
    $app.innerHTML = head + `<div class="panel"><span class="spinner"></span>${what}</div>`;
    pollTimer = setTimeout(() => renderRun(id), 1500);
    return;
  }
  let html = head;
  if (run.error) html += `<div class="error">${esc(run.error)}</div>`;
  if (run.status === "done" && run.result && !VIEW.showCheck) {
    html += resultsView(run);
  } else if (run.preview && run.preview.W && run.preview.C) {
    html += checkView(run);
  }
  $app.innerHTML = html;
  bindRun(run);
}

// ---------- step 1: check columns
function checkView(run) {
  const P = run.preview;
  const ready = P.W.confidence !== "red" && P.C.confidence !== "red";
  const bothProven = P.W.confidence === "green" && P.C.confidence === "green";
  return `
  ${bothProven ? `<div class="info">Both ledgers were read and proven against their own totals and balances. Press Reconcile to match them.</div>`
    : P.W.extraction === "ai" && P.C.extraction === "ai" ? `<div class="info">AI has read both workbooks: it chose the sheet, the table and the columns, and labelled every row (invoice, payment, TDS, ...). Every amount and date was copied from the cells by code, not typed by AI. Check the extraction below; change a column if it is wrong. When you press Reconcile, only maths is used.</div>`
    : `<div class="info">A ledger could not be fully proven against its own totals and balances. Check its columns below; change a column if it is wrong. When you press Reconcile, only maths is used.</div>`}
  ${aiExtractLog(P.ai)}
  <div class="grid2">${sidePanel(run, "W", "Walkover's ledger", run.w_filename)}${sidePanel(run, "C", `${run.counterparty}'s ledger`, run.c_filename)}</div>
  <div class="panel row"><div><strong>Ready to reconcile?</strong>
    <div class="muted small">${ready ? "Both ledgers were proven against their own numbers." : "A ledger could not be proven. You can still reconcile, but check its columns first."}</div></div>
    <div class="spacer"></div>
    ${run.status === "done" ? '<button class="secondary" id="toresults">Back to results</button>' : ""}
    <button id="reconcile">${run.status === "done" ? "Reconcile again" : "Reconcile"}</button></div>`;
}

function aiExtractLog(A) {
  if (!A || !A.calls) return "";
  return `<details class="panel"><summary>AI extraction: ${A.calls} request(s)${A.rejected ? `, ${A.rejected} invoice reference(s) ignored because they were not in the row` : ""}${A.failures ? `, ${A.failures} failed` : ""}</summary>
    <ul class="small">${A.log.map(l => `<li>${esc(l)}</li>`).join("")}</ul></details>`;
}

function sidePanel(run, side, title, filename) {
  const p = run.preview[side];
  if (p.confidence === "green") return provenPanel(p, title, filename);
  const choices = run.role_choices;
  const sheetSel = p.sheets.length > 1 ? `<label>Sheet</label><select class="sheet" data-side="${side}">
      ${p.sheets.map(s => `<option ${s === p.sheet ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>` : "";
  const tables = p.tables.map(t => `
    <h3>Columns ${p.tables.length > 1 ? `(table ${t.index + 1}, header row ${t.header_row})` : `(header row ${t.header_row})`}
      ${t.known_format ? '<span class="chip">known format</span>' : ""}${t.user_mapping ? '<span class="chip">set by you</span>' : ""}</h3>
    <div class="scroll" style="max-height:320px"><table><thead><tr><th>Column</th><th>Sample values</th><th>Read as</th></tr></thead><tbody>
    ${t.columns.map(c => `<tr><td><span class="chip">${esc(c.letter)}</span> ${esc(c.label) || '<span class="muted">(no header)</span>'}</td>
      <td class="small muted">${c.samples.map(esc).join(" · ")}</td>
      <td>${c.helper ? '<span class="muted small">helper column (ignored)</span>' :
        `<select class="role" data-side="${side}" data-table="${t.index}" data-col="${c.col}" data-orig="${esc(c.role)}">
          <option value="">— not used —</option>${choices.map(o => `<option value="${o.value}" ${o.value === c.role ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
        </select>`}</td></tr>`).join("")}
    </tbody></table></div>`).join("");
  return `<div class="panel">
    <div class="row"><h2 style="margin:0">${esc(title)}</h2><div class="spacer"></div>
      ${readBy(p)}${badge(p.confidence)}</div>${readWhy(p)}
    <div class="small muted">Types: ${Object.entries(p.kinds || {}).map(([k, n]) => `${esc(k)} ${n}`).join(" · ")}</div>
    <div class="muted small">${esc(filename)} · ${p.entries} entries · ${dmy(p.first_date)} to ${dmy(p.last_date)}${p.party_account ? ` · party account: ${esc(p.party_account)}` : ""}</div>
    ${sheetSel}
    <h3>Cross-check with the file's own totals</h3>
    ${p.checks.length ? p.checks.map(c => `<div class="check ${c.ok ? "ok" : c.informational ? "note" : "no"}"><span class="mark">${c.ok ? "✓" : c.informational ? "!" : "✗"}</span>
      <div><strong>${esc(c.name)}</strong><div class="small muted">${esc(c.detail)}</div></div></div>`).join("") : '<div class="muted">No balance or total found to check against.</div>'}
    <div class="small" style="margin-top:6px">Opening ${money(p.opening)} · Closing ${money(p.closing)}${p.closing_printed !== null ? ` (printed ${money(p.closing_printed)})` : ""}</div>
    ${(p.ai_log || []).length ? `<div class="info small">${p.ai_log.map(esc).join("<br>")}</div>` : ""}
    ${tables}
    <div class="row" style="margin-top:10px"><button class="secondary applymap" data-side="${side}" disabled>Re-read with these columns</button></div>
    <details style="margin-top:10px"><summary>Notes (${p.notes.length}) and flagged rows (${p.flagged.length})</summary>
      <ul class="small">${p.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>
      ${p.flagged.length ? `<table><tbody>${p.flagged.slice(0, 40).map(e => `<tr><td>row ${e.rows[0]}</td><td>${esc(e.ref)}</td><td class="small">${esc(e.flags.join("; "))}</td></tr>`).join("")}</tbody></table>` : ""}
    </details>
    <details><summary>All extracted rows (${p.entries})</summary><div class="scroll">
      <table><thead><tr><th>Date</th><th>Ref</th><th>Type</th><th>Invoice</th><th class="num">Debit</th><th class="num">Credit</th><th class="num">TDS</th><th>Narration</th></tr></thead><tbody>
      ${(p.all_entries || p.sample_entries).map(e => `<tr><td>${dmy(e.date)}</td><td>${esc(e.ref)}</td><td>${esc(e.kind)}</td><td>${esc(e.key)}</td><td class="num">${e.debit ? money(e.debit) : ""}</td>
        <td class="num">${e.credit ? money(e.credit) : ""}</td><td class="num">${e.tds ? money(e.tds) : ""}</td><td class="small">${esc(e.narration)}</td></tr>`).join("")}</tbody></table></div>
    </details>
  </div>`;
}

// A proven ledger needs no column editing: show only that it is proven and its key figures.
// How a ledger was read: by rules (nothing sent to AI), with AI, or with a layout AI found for an earlier file.
const READ_BY = {
  "rules": ["grey", "Read by rules"],
  "rules+ai-labels": ["green", "Read by rules, rows labelled by AI"],
  "ai": ["green", "Read with AI"],
  "ai-layout": ["grey", "Read with a saved AI layout"],
  "vision": ["green", "Read from page images (AI)"],
};
function readBy(p) {
  const [cls, text] = READ_BY[p.extraction] || READ_BY.rules;
  return `<span class="badge ${cls}">${text}</span>`;
}
function readWhy(p) {
  return p.extraction_why ? `<div class="small muted">AI was asked because ${esc(p.extraction_why)}.</div>` : "";
}

function provenPanel(p, title, filename) {
  return `<div class="panel">
    <div class="row"><h2 style="margin:0">${esc(title)}</h2><div class="spacer"></div>${readBy(p)}${badge(p.confidence)}</div>${readWhy(p)}
    <div class="muted small">${esc(filename)}</div>
    <table style="margin-top:10px"><tbody>
      <tr><td>Period</td><td class="num">${dmy(p.first_date)} to ${dmy(p.last_date)}</td></tr>
      <tr><td>Entries</td><td class="num">${p.entries}</td></tr>
      <tr><td>Opening balance</td><td class="num">${money(p.opening)}</td></tr>
      <tr class="total"><td>Closing balance</td><td class="num">${money(p.closing)}</td></tr>
    </tbody></table>
  </div>`;
}

// ---------- step 2: results
// The page a person reads: the same three parts as the Excel download (recon/simple.py). The engine's full
// breakdown stays below it, folded, for checking how a figure was reached.
function resultsView(run) {
  const R = run.result;
  if (!R.simple) return detailedView(run);                  // a result saved before the simple format existed
  return simpleView(run) + `<details class="panel" style="margin-top:16px"><summary><strong>Detailed breakdown</strong>
    <span class="muted small">(for checking: every pair, every bridge line, TDS by year)</span></summary>
    <div style="margin-top:12px">${detailedView(run, true)}</div></details>`;
}

function plain(v) {                                          // a number with a minus sign, never red: not an error
  if (v === null || v === undefined) return "";
  return (v < 0 ? "−" : "") + fmt.format(Math.abs(v));
}

function simpleView(run) {
  const R = run.result, S = R.simple, cp = esc(run.counterparty), b = S.balances;
  const ok = Math.abs(S.unexplained) < 0.005 && !R.mismatch;
  const count = S.counts || { all: S.invoices.length, pending: S.pending.length };   // invoices; the tables list each entry
  const due = count.pending;
  const head = ok
    ? `<div class="tile ok" style="padding:18px 20px;margin-bottom:16px"><div style="font-size:20px;font-weight:700">✓ Reconciled</div>
       <div style="margin-top:4px">The two books differ by <strong>${plain(b.difference)}</strong>, and every rupee of it is explained in part 2.
       ${due ? `${cp} still has <strong>${due} invoice${due === 1 ? "" : "s"}</strong> to settle: <strong>${plain(S.totals.remaining)}</strong> (part 3).` : `Nothing is left to receive.`}</div></div>`
    : `<div class="tile bad" style="padding:18px 20px;margin-bottom:16px"><div style="font-size:20px;font-weight:700">Not reconciled</div>
       <div style="margin-top:4px">${R.mismatch ? "These two ledgers have almost nothing in common (see the warning above)." : `Unexplained difference: <strong>${plain(S.unexplained)}</strong>. Check how the ledgers were read (step 1).`}</div></div>`;
  const left = S.left_out && S.left_out.length
    ? ` Left out because dated after that day: ${S.left_out.slice(0, 4).map(x => `${esc(x.side)} ${esc(x.ref || x.narration)} ${plain(x.amount)}`).join("; ")}.` : "";
  const adv = !!(S.advance && S.advance.used);          // the column "From advance" only when an advance was used
  const ent = S.invoices.some(i => i.entry_no);         // Walkover's entry number tells rows with one invoice number apart
  const invRow = i => `<tr class="${i.status === "Paid" || i.status === "Adjusted against advance" ? "" : "due"}"><td>${dmy(i.date)}</td><td>${esc(i.invoice)}</td>${ent ? `<td>${esc(i.entry_no)}</td>` : ""}<td class="num">${plain(i.amount)}</td>
    <td class="num">${i.tds_pct}%</td><td class="num">${plain(i.tds)}</td><td class="num">${plain(i.after_tds)}</td><td>${dmy(i.received_on)}</td>
    <td class="num">${plain(i.received)}${i.of_payment && i.received ? `<div class="muted small">part of ${plain(i.of_payment)}</div>` : ""}</td>${adv ? `<td class="num">${plain(i.from_advance)}</td>` : ""}<td class="num"><strong>${plain(i.remaining)}</strong></td><td>${esc(i.status)}</td></tr>`;
  const invHead = `<tr><th>Invoice date</th><th>Invoice no.</th>${ent ? `<th>Entry no.</th>` : ""}<th class="num">Invoice amount</th><th class="num">TDS %</th><th class="num">TDS cut</th>
    <th class="num">Amount after TDS</th><th>Received on</th><th class="num">Received</th>${adv ? `<th class="num">From advance</th>` : ""}<th class="num">Remaining</th><th>Status</th></tr>`;
  const totRow = t => `<tr class="total"><td>Total</td><td></td>${ent ? `<td></td>` : ""}<td class="num">${plain(t.amount)}</td><td></td><td class="num">${plain(t.tds)}</td>
    <td class="num">${plain(t.after_tds)}</td><td></td><td class="num">${plain(t.received)}</td>${adv ? `<td class="num">${plain(t.from_advance)}</td>` : ""}<td class="num">${plain(t.remaining)}</td><td></td></tr>`;
  return `${warningsBox(R)}${swapBox(R)}${head}
  <div class="row" style="margin-bottom:16px"><a class="btn" href="/api/runs/${esc(run.id)}/report.xlsx">Download Excel (2 sheets)</a>
    <a class="small" href="/api/runs/${esc(run.id)}/report-detailed.xlsx">Detailed workbook, for checking</a></div>
  <div class="panel"><h2>1. Balances</h2>
    <p class="muted small">Both books on the same date: ${dmy(S.as_on)}. A positive balance means ${cp} owes Walkover.${left}</p>
    <table><tbody>
      <tr><td>Balance as per Walkover's books</td><td class="num">${plain(b.walkover)}</td></tr>
      <tr><td>Balance as per ${cp}'s books</td><td class="num">${plain(b.customer)}</td></tr>
      <tr class="total"><td>Difference</td><td class="num">${plain(b.difference)}</td></tr>
    </tbody></table></div>
  <div class="panel"><h2>2. Why the two balances differ</h2>
    <table><thead><tr><th>Reason</th><th class="num">Amount</th><th>What to do</th></tr></thead><tbody>
      ${S.reasons.map(x => `<tr><td class="wrap">${x.entries.length ? `<details><summary style="color:inherit">${esc(x.reason)}</summary><div class="small muted">${x.entries.map(esc).join(", ")}</div></details>` : esc(x.reason)}</td>
        <td class="num">${plain(x.amount)}</td><td class="wrap small">${esc(x.action)}</td></tr>`).join("")}
      <tr class="total"><td>Total explained</td><td class="num">${plain(S.explained)}</td><td class="small">Unexplained: ${plain(S.unexplained)}</td></tr>
    </tbody></table></div>
  <div class="panel"><h2>3. Still to be received from ${cp}</h2>
    <p class="muted small">Invoice by invoice, after the TDS ${cp} cut. Only invoices with something left.</p>
    ${due ? `<div class="scroll"><table><thead>${invHead}</thead><tbody>${S.pending.map(invRow).join("")}${totRow(S.totals)}</tbody></table></div>`
          : `<p>Nothing: every invoice is settled.</p>`}
    ${S.advance_note ? `<div class="info" style="margin-top:12px">${esc(S.advance_note)}</div>` : ""}
    <details style="margin-top:10px"><summary>All invoices (${count.all}${S.invoices.length > count.all ? ` invoices, ${S.invoices.length} entries` : ""})</summary>
      <div class="scroll" style="margin-top:8px"><table><thead>${invHead}</thead><tbody>${S.invoices.map(invRow).join("")}${totRow(S.all_totals)}</tbody></table></div></details>
  </div>`;
}

function detailedView(run, full) {
  const R = run.result, B = R.bridge, cp = esc(run.counterparty);
  // two ledgers with nothing in common always "close" (every entry is an open item): never call that reconciled
  const ok = Math.abs(B.residual) < 0.005 && !R.mismatch;
  // Nothing unexplained: one message and the report, no breakdown.
  if (ok && !full) return `${swapBox(R)}
  <div class="tile ok" style="padding:28px;text-align:center">
    <div style="font-size:40px;line-height:1">✓</div>
    <div style="font-size:22px;font-weight:700;margin-top:8px">Reconciled</div>
    <div class="small" style="margin-top:6px">${run.preview && run.preview.W && run.preview.W.confidence === "green" && run.preview.C && run.preview.C.confidence === "green"
      ? "Both ledgers are proven, and every" : "Every"} difference between the two ledgers is accounted for. Unexplained difference: ${money(0)}</div>
    ${openItems(B)}
    <div style="margin-top:18px"><a class="btn" href="/api/runs/${esc(run.id)}/report.xlsx">Download Excel report</a></div>
  </div>${warningsBox(R)}`;
  const tiers = Object.entries(R.tiers).sort();
  const tierOpts = tiers.map(([t]) => `<option ${VIEW.tier === t ? "selected" : ""}>${esc(t)}</option>`).join("");
  const buckets = [...new Set(R.unmatched.map(u => u.bucket))];
  return `${full ? "" : warningsBox(R) + swapBox(R)}
  <div class="row" style="margin-bottom:12px"><button class="secondary" id="tocheck">Check columns again</button><div class="spacer"></div>
    <a class="btn ${full ? "secondary" : ""}" href="/api/runs/${esc(run.id)}/report${full ? "-detailed" : ""}.xlsx">Download ${full ? "detailed workbook" : "Excel report"}</a></div>
  <div class="tiles">
    <div class="tile"><div class="k">Walkover closing (from its ledger)</div><div class="v">${money(B.w_closing)}</div></div>
    <div class="tile"><div class="k">${cp} closing (in Walkover's direction)</div><div class="v">${money(B.c_closing)}</div></div>
    <div class="tile ${ok ? "ok" : "bad"}"><div class="k">Unexplained difference</div><div class="v">${money(B.residual)}</div></div>
  </div>
  <div class="panel"><h2>Bridge</h2>
    <p class="muted small">Every difference sits in a named line. + means the counterparty owes Walkover more. Click a line to see the entries behind it and where to find them.</p>
    <table><thead><tr><th>Line</th><th class="num">Items</th><th class="num">Amount</th></tr></thead><tbody>
      <tr><td><strong>Walkover closing balance</strong></td><td></td><td class="num">${money(B.w_closing)}</td></tr>
      ${B.lines.map(l => `<tr><td class="wrap">${l.details && l.details.length && l.category !== "rounding" ? `<details><summary style="color:inherit">${esc(l.label)} <span class="chip">${esc(l.category)}</span></summary>${entryList(l.details, 25)}</details>` : `${esc(l.label)} <span class="chip">${esc(l.category)}</span>`}</td><td class="num">${l.count}</td><td class="num">${money(l.amount)}</td></tr>`).join("")}
      <tr class="total"><td>Derived ${cp} closing</td><td></td><td class="num">${money(B.derived)}</td></tr>
      <tr><td>${cp} closing per its ledger</td><td></td><td class="num">${money(B.c_closing)}</td></tr>
      <tr class="total"><td>Unexplained</td><td></td><td class="num">${money(B.residual)}</td></tr>
    </tbody></table>
    ${R.notes.length ? `<p class="small muted">${R.notes.map(esc).join(" ")}</p>` : ""}
  </div>
  ${tdsPanel(R.tds, cp)}
  <div class="panel">
    <div class="tabs">
      <div class="tab ${VIEW.tab === "matches" ? "active" : ""}" data-tab="matches">Matched (${R.matches.length})</div>
      <div class="tab ${VIEW.tab === "unmatched" ? "active" : ""}" data-tab="unmatched">Unmatched (${R.unmatched.length})</div>
      <div class="tab ${VIEW.tab === "chains" ? "active" : ""}" data-tab="chains">Chains & self-cancelling (${R.chains.length + R.self_cancel.length})</div>
    </div>
    <div class="row" style="margin-bottom:10px">
      ${VIEW.tab === "matches" ? `<select id="ftier" style="max-width:260px"><option value="">All tiers</option>${tierOpts}</select>` : ""}
      ${VIEW.tab === "unmatched" ? `<select id="fbucket" style="max-width:420px"><option value="">All buckets</option>${buckets.map(b => `<option ${VIEW.bucket === b ? "selected" : ""}>${esc(b)}</option>`).join("")}</select>` : ""}
      ${VIEW.tab !== "chains" ? `<input type="text" id="fq" placeholder="Search ref, key or narration" value="${esc(VIEW.q)}" style="max-width:300px">` : ""}
      <span class="muted small">${tiers.map(([t, n]) => `${esc(t)}: ${n}`).join(" · ")}</span>
    </div>
    <div id="tabbody">${tabBody(R, cp)}</div>
  </div>`;
}

// The two files had been uploaded in each other's places; the reconciliation used them the right way round.
function swapBox(R) {
  const S = R.swapped;
  if (!S) return "";
  return `<div class="info" style="margin:0 0 14px;text-align:left"><strong>The two files were in each other's places.</strong>
    "${esc(S.walkover_file || "")}" is Walkover's ledger and "${esc(S.counterparty_file || "")}" is the counterparty's, so they were
    reconciled that way round${S.reason ? ` (${esc(S.reason)})` : ""}. The result, the Excel report and step 1 now show each file
    in its right place.</div>`;
}

// Warning signs that a balanced reconciliation may still rest on a wrong reading of a file (recon/health.py).
function warningsBox(R) {
  if (!R.warnings || !R.warnings.length) return "";
  return `<div class="error" style="margin-top:14px;text-align:left"><strong>Check before relying on this result</strong>
    <ul style="margin:6px 0 0 18px;padding:0">${R.warnings.map(w => `<li>${esc(w)}</li>`).join("")}</ul></div>`;
}

// Entries one side has not yet accounted: reconciled (explained), but still open, so never hidden.
function openItems(B) {
  const isOpen = l => l.category === "not accounted" || l.category === "timing";
  const nonZero = l => Math.abs(l.amount) >= 0.005;
  const open = B.lines.filter(l => isOpen(l) && nonZero(l));
  // Opening balance, TDS, part-postings, amount differences: explained, but the finance team still needs to see
  // them (an opening balance difference is often a prior-year item to clear). Rounding stays in the report only.
  const other = B.lines.filter(l => !isOpen(l) && nonZero(l) && l.category !== "rounding");
  const list = ls => `<ul style="margin:6px 0 0 18px;padding:0">${ls.map(l => `<li style="margin-bottom:6px">${esc(l.label)}: ${l.count} item${l.count === 1 ? "" : "s"}, ${money(l.amount)}
      ${entryList(l.details, 10)}</li>`).join("")}</ul>`;
  const parts = [];
  if (open.length) parts.push(`<strong>Open reconciling items</strong> (explained, still to be accounted):${list(open)}`);
  if (other.length) parts.push(`<strong>Other differences</strong> (explained: opening balances, TDS and similar):${list(other)}`);
  if (!parts.length) return "";
  return `<div class="info small" style="margin-top:14px;text-align:left">${parts.join(`<div style="height:10px"></div>`)}</div>`;
}

// The entries behind a bridge line, each with where to find it: ledger, sheet and row, date, number, amount.
function entryList(details, max) {
  if (!details || !details.length) return "";
  const shown = details.slice(0, max);
  return `<ul class="where">${shown.map(d => `<li>${esc(d.where)}${d.amount !== null && d.amount !== undefined ? ` · <strong>${money(d.amount)}</strong>` : ""}${d.narration ? `<span class="muted"> · ${esc(d.narration)}</span>` : ""}</li>`).join("")}
    ${details.length > max ? `<li class="muted">and ${details.length - max} more: see the "Bridge details" sheet in the Excel report</li>` : ""}</ul>`;
}

function aiPanel(A) {
  if (!A) return "";
  if (!A.enabled) return `<div class="panel small muted">AI fallback is off on this server (no API key set). Everything above was settled by the rules alone.</div>`;
  if (!A.calls) return `<div class="panel small muted">AI fallback was not needed: the rules settled everything they could.</div>`;
  return `<div class="panel"><h2>AI assistance</h2>
    <p class="small muted">AI was asked only about what the rules left open. Each suggestion was re-checked by the maths: amounts must tie and every line is used once.</p>
    <div class="row small"><span class="badge grey">${A.calls} call(s)</span><span class="badge green">${A.accepted} accepted</span>
      <span class="badge ${A.rejected ? "amber" : "grey"}">${A.rejected} rejected by the maths</span>${A.failures ? `<span class="badge red">${A.failures} failed</span>` : ""}</div>
    ${A.log.length ? `<details style="margin-top:8px"><summary>What AI was asked and what happened</summary><ul class="small">${A.log.map(l => `<li>${esc(l)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}

function tdsPanel(T, cp) {
  if (!T || !T.years.length) return "";
  return `<div class="panel"><h2>TDS by financial year</h2>
    <p class="muted small">Rate found in the data: ${esc(T.rate)}. A deduction is placed in the year of its provision month only where that makes the years agree.</p>
    <table><thead><tr><th>Year</th><th class="num">Deducted by counterparty</th><th class="num">Booked by Walkover</th><th class="num">Difference</th><th>Moved into this year</th></tr></thead><tbody>
    ${T.years.map(y => `<tr><td>${esc(y.fy)}</td><td class="num">${money(y.counterparty)}</td><td class="num">${money(y.walkover)}</td><td class="num">${money(y.diff)}</td><td class="small">${esc(y.moved)}</td></tr>`).join("")}
    </tbody></table>
    ${T.excess.length ? `<h3>Withheld beyond TDS</h3><ul>${T.excess.map(x => `<li>${esc(x.key)}: ${money(x.amount)} <span class="small muted">${esc(x.source)}</span></li>`).join("")}</ul>` : ""}
    ${T.other.length ? `<h3>Other deductions (not TDS)</h3><ul>${T.other.map(x => `<li>${esc(x.key)}: ${money(x.amount)} <span class="small muted">${esc(x.narration)}</span></li>`).join("")}</ul>` : ""}
  </div>`;
}

function tabBody(R, cp) {
  const q = VIEW.q.toLowerCase();
  const hit = s => !q || String(s).toLowerCase().includes(q);
  if (VIEW.tab === "matches") {
    const rows = R.matches.filter(m => (!VIEW.tier || m.tier === VIEW.tier) && hit([m.key, ...m.w_refs, ...m.c_refs, m.note].join(" ")));
    return `<div class="scroll"><table><thead><tr><th>Tier</th><th>Key</th><th>Walkover</th><th class="num">Walkover amount</th><th>Counterparty</th><th class="num">Counterparty amount</th><th class="num">Difference</th><th>Explained as</th></tr></thead><tbody>
      ${rows.map(m => `<tr><td>${esc(m.tier)}</td><td>${esc(m.key)}</td>
        <td class="small">${esc(m.w_refs.join(", "))}<br><span class="muted">${dmy(m.w_date)}</span></td><td class="num">${money(m.w_amount)}</td>
        <td class="small">${esc(m.c_refs.join(", "))}<br><span class="muted">${dmy(m.c_date)}</span></td><td class="num">${money(m.c_amount)}</td>
        <td class="num">${Math.abs(m.diff) < 0.005 ? "" : money(m.diff)}</td>
        <td class="small">${m.parts.map(p => `${esc(p.label)}: ${money(p.amount)}`).join("<br>") || '<span class="muted">exact</span>'}${m.note ? `<br><span class="muted">${esc(m.note)}</span>` : ""}</td></tr>`).join("")}
      </tbody></table></div><div class="small muted" style="margin-top:6px">${rows.length} shown</div>`;
  }
  if (VIEW.tab === "unmatched") {
    const rows = R.unmatched.filter(u => (!VIEW.bucket || u.bucket === VIEW.bucket) && hit([u.ref, u.key, u.narration].join(" ")));
    return `<div class="scroll"><table><thead><tr><th>Ledger</th><th>Date</th><th>Ref</th><th>Type</th><th class="num">Amount</th><th>Bucket</th><th>Narration</th><th>Notes</th></tr></thead><tbody>
      ${rows.map(u => `<tr><td>${u.side === "W" ? "Walkover" : "Counterparty"}</td><td>${dmy(u.date)}</td><td>${esc(u.ref)}</td><td>${esc(u.kind)}</td>
        <td class="num">${money(u.amount)}</td><td class="small">${esc(u.bucket)}</td><td class="small">${esc(u.narration)}</td>
        <td class="small">${esc((u.flags || []).filter(f => f.startsWith("AI") || f.startsWith("type set by AI")).join("; "))}</td></tr>`).join("")}
      </tbody></table></div><div class="small muted" style="margin-top:6px">${rows.length} shown</div>`;
  }
  return `${R.chains.length ? `<h3>Revision chains</h3><table><thead><tr><th>Ledger</th><th>Credit note</th><th>Cancels</th><th>Re-billed as</th><th>Note</th></tr></thead><tbody>
      ${R.chains.map(c => `<tr><td>${c.side === "W" ? "Walkover" : "Counterparty"}</td><td>${esc(c.credit_note)}</td><td>${esc(c.cancels.join(", "))}</td><td>${esc(c.rebill.join(", "))}</td>
        <td class="small">${c.net_nil ? "credit note equals the invoices it cancels" : "credit note and cancelled invoices differ in these books"}</td></tr>`).join("")}</tbody></table>` : ""}
    ${R.self_cancel.length ? `<h3>Self-cancelling sets (net nil inside one ledger)</h3>${R.self_cancel.map(g => `<table style="margin-bottom:10px"><tbody>
      ${g.map(e => `<tr><td>${dmy(e.date)}</td><td>${esc(e.ref)}</td><td>${esc(e.kind)}</td><td class="num">${money(e.debit)}</td><td class="num">${money(e.credit)}</td><td class="small">${esc(e.narration)}</td></tr>`).join("")}
      </tbody></table>`).join("")}` : ""}
    ${!R.chains.length && !R.self_cancel.length ? '<p class="muted">None found.</p>' : ""}`;
}

// ---------- events
function bindRun(run) {
  const id = run.id;
  const rec = document.getElementById("reconcile");
  if (rec) rec.onclick = async () => {
    rec.disabled = true;
    try { await api(`/api/runs/${id}/reconcile`, { method: "POST" }); VIEW.showCheck = false; renderRun(id); }
    catch (e) { if (e.message !== "signin") alert(e.message); rec.disabled = false; }
  };
  const toCheck = document.getElementById("tocheck");
  if (toCheck) toCheck.onclick = () => { VIEW.showCheck = true; renderRun(id); };
  const toRes = document.getElementById("toresults");
  if (toRes) toRes.onclick = () => { VIEW.showCheck = false; renderRun(id); };

  document.querySelectorAll("select.sheet").forEach(sel => sel.onchange = async () => {
    await api(`/api/runs/${id}/mapping`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ side: sel.dataset.side, sheet: sel.value }) });
    renderRun(id);
  });
  document.querySelectorAll("select.role").forEach(sel => sel.onchange = () => {
    sel.classList.toggle("changed", sel.value !== sel.dataset.orig);
    const side = sel.dataset.side;
    const changed = [...document.querySelectorAll(`select.role[data-side="${side}"]`)].some(s => s.value !== s.dataset.orig);
    document.querySelector(`.applymap[data-side="${side}"]`).disabled = !changed;
  });
  document.querySelectorAll(".applymap").forEach(btn => btn.onclick = async () => {
    const side = btn.dataset.side, roles = {};
    const seen = {};
    for (const s of document.querySelectorAll(`select.role[data-side="${side}"]`)) {
      if (!s.value) continue;
      const t = s.dataset.table;
      roles[t] = roles[t] || {};
      if (roles[t][s.value] !== undefined) { alert(`"${s.options[s.selectedIndex].text}" is chosen for two columns.`); return; }
      roles[t][s.value] = +s.dataset.col;
    }
    btn.disabled = true;
    await api(`/api/runs/${id}/mapping`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ side, roles }) });
    renderRun(id);
  });
  document.querySelectorAll(".tab").forEach(t => t.onclick = () => { VIEW.tab = t.dataset.tab; VIEW.q = ""; renderRun(id); });
  const R = run.result, cp = esc(run.counterparty);
  const redraw = () => { document.getElementById("tabbody").innerHTML = tabBody(R, cp); };
  const ft = document.getElementById("ftier"); if (ft) ft.onchange = () => { VIEW.tier = ft.value; redraw(); };
  const fb = document.getElementById("fbucket"); if (fb) fb.onchange = () => { VIEW.bucket = fb.value; redraw(); };
  const fq = document.getElementById("fq"); if (fq) fq.oninput = () => { VIEW.q = fq.value; redraw(); };
}

// ------------------------------------------------------------------ payment check (one Walkover ledger)
async function renderPayHome() {
  $app.innerHTML = `<h1>Payment check</h1>
  <p class="muted">Upload Walkover's ledger with one row per invoice and the payment received against it. Each payment is checked against the invoice amount less 2% TDS, then 10% TDS, and the Remaining column is filled in.</p>
  <div class="panel">
    <h2>New payment check</h2>
    <form id="payform">
      <label for="pname">Name <span class="muted small">(optional, e.g. the customer)</span></label>
      <input type="text" id="pname" name="name" placeholder="e.g. Acme payments FY26-27">
      <label for="pf">Walkover's ledger</label><input type="file" id="pf" name="file" accept=".xlsx,.xls,.xlsm,.csv">
      <div class="small muted" style="margin:6px 0 2px">or paste a Google Sheets link</div>
      <input type="text" name="url" placeholder="https://docs.google.com/spreadsheets/d/…">
      <p class="small muted">Excel, CSV or a Google Sheet shared as "Anyone with the link can view". It needs an invoice amount column and a payment column; TDS, amount after TDS, dates and Remaining are used when present.</p>
      <div class="row" style="margin-top:14px"><button type="submit" id="pgo">Check payments</button><span id="pmsg" class="muted"></span></div>
    </form>
  </div>
  <div class="panel"><h2>Recent</h2><div id="precent" class="muted">Loading…</div></div>`;
  document.getElementById("payform").addEventListener("submit", async ev => {
    ev.preventDefault();
    const btn = document.getElementById("pgo"), msg = document.getElementById("pmsg");
    const fd = new FormData(ev.target);
    const f = fd.get("file"); if (f && !f.name) fd.delete("file");
    btn.disabled = true; msg.innerHTML = '<span class="spinner"></span>Uploading…';
    try {
      const r = await api("/api/checks", { method: "POST", body: fd });
      location.hash = `#/check/${r.id}`;
    } catch (e) { if (e.message !== "signin") { msg.innerHTML = `<span class="neg">${esc(e.message)}</span>`; btn.disabled = false; } }
  });
  try {
    const list = await api("/api/checks");
    const el = document.getElementById("precent");
    if (!list.length) { el.textContent = "No payment checks yet."; return; }
    el.classList.remove("muted");
    el.innerHTML = `<table><thead><tr><th>Name</th><th>File</th><th>Started</th><th>By</th><th>Result</th><th class="num">Remaining</th></tr></thead><tbody>
      ${list.map(c => `<tr><td><a href="#/check/${esc(c.id)}">${esc(c.name)}</a></td><td class="small">${esc(c.filename)}</td>
        <td>${esc((c.created_at || "").slice(0, 16).replace("T", " "))}</td><td class="small">${esc(c.created_by)}</td>
        <td>${checkBadge(c)}</td><td class="num">${c.summary ? money(c.summary.remaining_total / 100) : ""}</td></tr>`).join("")}
      </tbody></table>`;
  } catch (e) { /* handled */ }
}

function checkBadge(c) {
  if (c.status === "checking") return '<span class="badge grey">Checking</span>';
  if (c.status === "failed") return '<span class="badge red">Failed</span>';
  if (c.summary && c.summary.all_clear) return '<span class="badge green">All reconciled</span>';
  return `<span class="badge amber">${c.summary ? c.summary.open : "?"} remaining</span>`;
}

const PAY_STATUS = { matched: "Matched", paid_full: "Paid in full", unpaid: "Not paid", short: "Short paid", excess: "Excess paid", advance: "Adjusted against advance" };

async function renderCheck(id) {
  let c;
  try { c = await api(`/api/checks/${id}`); } catch (e) { if (e.message !== "signin") $app.innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }
  let html = `<div class="row"><div><a href="#/payments">← All payment checks</a><h1>${esc(c.name)}</h1>
      <div class="muted small">${esc(c.filename)} · started ${esc((c.created_at || "").slice(0, 16).replace("T", " "))} by ${esc(c.created_by)}</div></div>
      <div class="spacer"></div>${checkBadge(c)}</div>`;
  if (c.status === "checking") {
    $app.innerHTML = html + `<div class="panel" style="margin-top:16px"><span class="spinner"></span>Reading the columns and checking every payment…</div>`;
    pollTimer = setTimeout(() => renderCheck(id), 1200);
    return;
  }
  if (c.error) html += `<div class="error">${esc(c.error)}</div>`;
  const R = c.result;
  if (!R) { $app.innerHTML = html; return; }
  const S = R.summary, dl = `<a class="btn" href="/api/checks/${esc(c.id)}/output.xlsx">Download Excel</a>`;
  html += `<div style="margin-top:16px"></div>`;
  if (R.confidence === "green" && S.all_clear) {
    html += `<div class="tile ok" style="padding:28px;text-align:center">
      <div style="font-size:40px;line-height:1">✓</div>
      <div style="font-size:22px;font-weight:700;margin-top:8px">All payments reconciled</div>
      <div class="small" style="margin-top:6px">${S.invoices} invoices · ${S.advance ? `${S.advance} paid short and settled from the opening advance (${plain(S.advance_used / 100)}); the others match` : "every payment matches its invoice"} less TDS. Remaining: ${money(0)}</div>
      ${noTdsNote(R)}
      <div style="margin-top:18px">${dl}</div></div>${allInvoices(R)}${ledgerNotes(R)}`;
    $app.innerHTML = html; bindCheck(c); return;
  }
  const open = R.rows.filter(x => x.remaining !== 0);
  html += `<div class="tiles">
      <div class="tile"><div class="k">Invoices</div><div class="v">${S.invoices}</div></div>
      <div class="tile"><div class="k">Matched (2%: ${S.matched_2} · 10%: ${S.matched_10}${S.paid_full ? ` · no TDS: ${S.paid_full}` : ""}${S.advance ? ` · from advance: ${S.advance}` : ""})</div><div class="v">${S.invoices - S.open}</div></div>
      <div class="tile ${S.open ? "bad" : "ok"}"><div class="k">Remaining (${S.open} invoice${S.open === 1 ? "" : "s"})</div><div class="v">${money(S.remaining_total / 100)}</div></div>
    </div>`;
  html += ledgerNotes(R);
  if (R.confidence !== "green") html += checkColumns(c);
  if (S.paid_full) html += `<div class="panel">${noTdsNote(R)}</div>`;
  if (open.length) html += `<div class="panel"><div class="row"><h2 style="margin:0">Invoices with an amount remaining</h2><div class="spacer"></div>${dl}</div>
    <div class="scroll" style="margin-top:12px"><table><thead><tr><th>Row</th><th>Invoice</th><th>Date</th><th class="num">Invoice amount</th><th class="num">Expected (less TDS)</th><th class="num">Payment</th><th>Paid on</th><th class="num">Remaining</th><th>Result</th></tr></thead><tbody>
    ${open.map(x => `<tr><td>${x.row}</td><td>${esc(x.invoice_no)}${x.entry_no ? `<div class="muted small">entry ${esc(x.entry_no)}</div>` : ""}</td><td>${dmy(x.invoice_date)}</td><td class="num">${money(x.invoice / 100)}</td>
      <td class="num">${money(x.expected / 100)} <span class="muted small">(${esc(x.rate)})</span></td><td class="num">${x.payment ? money(x.payment / 100) : ""}</td>
      <td>${dmy(x.received_date)}</td><td class="num"><strong>${money(x.remaining / 100)}</strong></td>
      <td class="small"><span class="badge ${x.status === "unpaid" ? "grey" : "amber"}">${esc(PAY_STATUS[x.status])}</span> ${esc(x.note)}</td></tr>`).join("")}
    </tbody></table></div></div>`;
  else html += `<div class="panel row">${dl}</div>`;
  if (R.confidence !== "red") html += allInvoices(R);
  $app.innerHTML = html;
  bindCheck(c);
}

// Every invoice, the paid ones too, in the same columns as the two-party page. Amounts in the result are paise;
// the TDS is what the payment implies (invoice less the amount expected), since only Walkover's ledger is read.
const PAID_STATUS = { ...PAY_STATUS, matched: "Paid", paid_full: "Paid, no TDS cut" };
function allInvoices(R) {
  if (!R.rows.length) return "";
  const sum = f => R.rows.reduce((t, x) => t + f(x), 0) / 100;
  const n = (R.summary || {}).invoices || R.rows.length, ent = R.rows.some(x => x.entry_no);
  const adv = R.rows.some(x => x.from_advance);         // the column only when an advance was used, as on the two-party page
  const row = x => `<tr class="${x.remaining ? "due" : ""}"><td>${dmy(x.invoice_date)}</td><td>${esc(x.invoice_no)}</td>${ent ? `<td>${esc(x.entry_no)}</td>` : ""}<td class="num">${plain(x.invoice / 100)}</td>
    <td class="num">${esc(x.rate)}</td><td class="num">${plain((x.invoice - x.expected) / 100)}</td><td class="num">${plain(x.expected / 100)}</td><td>${dmy(x.received_date)}</td>
    <td class="num">${plain((x.payment || 0) / 100)}${x.of_payment && x.payment ? `<div class="muted small">part of ${plain(x.of_payment / 100)}</div>` : ""}</td>${adv ? `<td class="num">${plain((x.from_advance || 0) / 100)}</td>` : ""}<td class="num"><strong>${plain(x.remaining / 100)}</strong></td><td>${esc(PAID_STATUS[x.status])}</td></tr>`;
  return `<div class="panel" style="margin-top:16px"><details open><summary><strong>All invoices (${n}${R.rows.length > n ? ` invoices, ${R.rows.length} entries` : ""})</strong></summary>
    <div class="scroll" style="margin-top:8px"><table><thead><tr><th>Invoice date</th><th>Invoice no.</th>${ent ? `<th>Entry no.</th>` : ""}<th class="num">Invoice amount</th><th class="num">TDS %</th><th class="num">TDS cut</th>
      <th class="num">Amount after TDS</th><th>Received on</th><th class="num">Received</th>${adv ? `<th class="num">From advance</th>` : ""}<th class="num">Remaining</th><th>Status</th></tr></thead><tbody>${R.rows.map(row).join("")}
      <tr class="total"><td>Total</td><td></td>${ent ? `<td></td>` : ""}<td class="num">${plain(sum(x => x.invoice))}</td><td></td><td class="num">${plain(sum(x => x.invoice - x.expected))}</td>
        <td class="num">${plain(sum(x => x.expected))}</td><td></td><td class="num">${plain(sum(x => x.payment || 0))}</td>${adv ? `<td class="num">${plain(sum(x => x.from_advance || 0))}</td>` : ""}<td class="num">${plain(sum(x => x.remaining))}</td><td></td></tr></tbody></table></div>
    <p class="muted small" style="margin:8px 0 0">TDS is worked out from the payments: only Walkover's ledger was read, so the customer has not confirmed it. Differences of ₹2 or less count as paid.</p></details></div>`;
}

// A ledger file (receipts on their own rows): say how the receipts were applied, and what was left aside.
function ledgerNotes(R) {
  if (R.mapped_by !== "ledger" || !R.notes.length) return "";
  return `<div class="panel"><h2 style="margin:0 0 6px">How the receipts were applied</h2>
    <ul class="small" style="margin:0 0 0 18px;padding:0">${R.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul></div>`;
}

function noTdsNote(R) {
  const rows = R.rows.filter(x => x.status === "paid_full");
  if (!rows.length) return "";
  return `<div class="info small" style="margin-top:12px;text-align:left"><strong>Customer paid the full amount, no TDS deducted</strong> (counted as matched):
    ${rows.map(x => `row ${x.row}${x.invoice_no ? ` (invoice ${esc(x.invoice_no)}, ${money(x.invoice / 100)})` : ""}`).join(", ")}</div>`;
}

function checkColumns(c) {
  const R = c.result, used = R.cols;
  const opts = sel => `<option value="">— none —</option>` + R.columns.map(col =>
    `<option value="${col.col}" ${sel === col.col ? "selected" : ""}>${esc(col.letter)} · ${esc(col.label || "(no header)")}</option>`).join("");
  return `<div class="panel"><div class="row"><h2 style="margin:0">How the columns were read</h2><div class="spacer"></div>${badge(R.confidence)}</div>
    <p class="small muted">${R.confidence === "red" ? "The columns could not be read with certainty." : "The reading could not be fully proven against the sheet's own numbers."} Check the columns below; change any that are wrong and re-check.${R.mapped_by === "ai" ? " (Columns mapped by AI.)" : ""}</p>
    ${R.checks.map(k => `<div class="check ${k.ok ? "ok" : k.informational ? "note" : "no"}"><span class="mark">${k.ok ? "✓" : k.informational ? "!" : "✗"}</span><div><strong>${esc(k.name)}</strong><div class="small muted">${esc(k.detail)}</div></div></div>`).join("")}
    ${R.sheets.length > 1 ? `<label>Sheet</label><select id="csheet">${R.sheets.map(s => `<option ${s === R.sheet ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>` : ""}
    <label>Header row</label><input type="text" id="chead" value="${R.header_row || 1}" style="max-width:100px">
    <div class="grid2" style="margin-top:6px">${c.role_choices.map(r => `<div><label>${esc(r.label)}</label><select class="crole" data-role="${r.value}">${opts(used[r.value])}</select></div>`).join("")}</div>
    <div class="row" style="margin-top:12px"><button class="secondary" id="crerun">Re-check with these columns</button></div>
    ${R.notes.length || (R.ai && R.ai.log.length) ? `<details style="margin-top:10px"><summary>Notes</summary><ul class="small">${[...R.notes, ...(R.ai ? R.ai.log : [])].map(n => `<li>${esc(n)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}

function bindCheck(c) {
  const post = async body => {
    try { await api(`/api/checks/${c.id}/mapping`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); renderCheck(c.id); }
    catch (e) { if (e.message !== "signin") alert(e.message); }
  };
  const sh = document.getElementById("csheet");
  if (sh) sh.onchange = () => post({ sheet: sh.value });
  const re = document.getElementById("crerun");
  if (re) re.onclick = () => {
    const cols = {};
    for (const s of document.querySelectorAll("select.crole")) if (s.value !== "") cols[s.dataset.role] = +s.value;
    post({ header_row: +document.getElementById("chead").value || 1, cols });
  };
}

route();

// ------------------------------------------------------------------ TDS reconciliation
const TDS_SLOTS = [["gov", "Government Portal TDS Sheet (Form 26AS)"], ["giddh", "Giddh TDS Working Sheet"]];

const rupees = p => plain(p / 100);

function tdsBadge(d) {
  if (d.status === "working") return '<span class="badge grey">Reconciling</span>';
  if (d.status === "failed") return '<span class="badge red">Failed</span>';
  if (d.status === "needs_columns") return '<span class="badge amber">Choose columns</span>';
  const x = d.summary || {};
  if (!x.checks_ok || x.difference !== 0) return '<span class="badge red">Arithmetic check failed</span>';
  if (x.cutoff_ok === false) return '<span class="badge amber">Check the cutoff</span>';
  if (x.sheets_differ) return '<span class="badge amber">TDS sheets differ</span>';
  return x.to_confirm ? `<span class="badge amber">${x.to_confirm} to confirm</span>` : '<span class="badge grey">Ready for review</span>';
}

async function renderTdsHome() {
  const slots = {};                                      // role -> File
  $app.innerHTML = `<h1>TDS Reconciliation</h1>
  <p class="muted">Upload the two sheets and click Reconcile. The booked TDS entries are read from Giddh, and you get the reconciled TDS receivable sheet to download. Excel or CSV.</p>
  <div class="panel">
    <form id="tdsform">
      ${TDS_SLOTS.map(([k, title], i) => `<div class="slot" data-slot="${k}"><div class="slothead"><label for="tf-${k}">${i + 1}. ${title}</label><span class="badge grey" data-state></span></div>
        <input type="file" id="tf-${k}" accept=".xlsx,.xls,.xlsm,.csv">
        <div class="row slotfile" hidden><span class="name"></span><span class="small muted" data-size></span><div class="spacer"></div>
          <button type="button" class="secondary" data-replace aria-label="Replace ${title}">Replace</button><button type="button" class="secondary" data-remove aria-label="Remove ${title}">Remove</button></div></div>`).join("")}
      <div class="row" style="margin-top:16px"><button type="submit" id="tgo" disabled>Reconcile</button><span id="tmsg" class="muted" role="status"></span></div>
    </form>
  </div>
  <div class="panel"><h2>Recent</h2><div id="trecent" class="muted">Loading…</div></div>`;
  const msg = document.getElementById("tmsg"), go = document.getElementById("tgo");
  const draw = () => {
    TDS_SLOTS.forEach(([k]) => {
      const x = slots[k], q = sel => document.querySelector(`[data-slot="${k}"] ${sel}`);
      q("input").hidden = !!x; q(".slotfile").hidden = !x;
      q(".name").textContent = x ? x.name : ""; q("[data-size]").textContent = x ? `${Math.max(1, Math.round(x.size / 1024))} KB` : "";
      q("[data-state]").textContent = x ? "Added" : "Required"; q("[data-state]").className = `badge ${x ? "green" : "grey"}`;
      document.querySelector(`[data-slot="${k}"]`).classList.toggle("filled", !!x);
    });
    go.disabled = !TDS_SLOTS.every(([k]) => slots[k]);
    msg.textContent = "";
  };
  TDS_SLOTS.forEach(([k]) => {
    const pick = document.getElementById(`tf-${k}`), q = sel => document.querySelector(`[data-slot="${k}"] ${sel}`);
    pick.onchange = () => { if (pick.files[0]) { slots[k] = pick.files[0]; draw(); } pick.value = ""; };     // cancelling keeps the file that is there
    pick.ondragover = () => pick.classList.add("over");
    pick.ondragleave = pick.ondrop = () => pick.classList.remove("over");
    q("[data-replace]").onclick = () => pick.click();
    q("[data-remove]").onclick = () => { delete slots[k]; draw(); };
  });
  draw();
  document.getElementById("tdsform").onsubmit = async ev => {
    ev.preventDefault();
    const fd = new FormData();
    fd.append("meta", JSON.stringify({ roles: TDS_SLOTS.map(([k]) => k) }));
    TDS_SLOTS.forEach(([k]) => fd.append("files", slots[k], slots[k].name));
    go.disabled = true; msg.innerHTML = '<span class="spinner"></span>Uploading…';
    try { location.hash = `#/tds/${(await tdsApi("/api/tds", 180, { method: "POST", body: fd })).id}`; }
    catch (e) { if (e.message !== "signin") { msg.innerHTML = `<span class="neg">${esc(e.message)}</span>`; go.disabled = false; } }
  };
  try {
    const list = await api("/api/tds"), el = document.getElementById("trecent");
    if (!el) return;
    if (!list.length) { el.textContent = "No TDS reconciliations yet."; return; }
    el.classList.remove("muted");
    const money = (d, k) => d.summary && d.summary[k] != null ? rupees(d.summary[k]) : "";
    el.innerHTML = `<div style="overflow-x:auto"><table><thead><tr><th>Started</th><th>Files</th><th>By</th><th>Result</th><th class="num">Government</th><th class="num">Booked</th><th class="num">TDS receivable</th></tr></thead><tbody>
      ${list.map(d => `<tr><td><a href="#/tds/${esc(d.id)}">${esc((d.created_at || "").slice(0, 16).replace("T", " "))}</a></td><td class="small">${d.files.map(f => esc(f.name)).join("<br>")}</td>
        <td class="small">${esc(d.created_by)}</td><td>${tdsBadge(d)}</td><td class="num">${money(d, "tax")}</td><td class="num">${money(d, "books")}</td><td class="num">${money(d, "final")}</td></tr>`).join("")}</tbody></table></div>`;
  } catch (e) { /* handled */ }
}

// A request that ends by itself: the page never waits for ever.
async function tdsApi(path, seconds, opts = {}) {
  try { return await api(path, { ...opts, signal: AbortSignal.timeout(seconds * 1000) }); }
  catch (e) { throw e.name === "TimeoutError" ? new Error("The server did not answer in time. Check your connection and try again.") : e instanceof TypeError ? new Error("Could not reach the server. Check your connection and try again.") : e; }
}

const TDS_WAIT = { id: "", from: 0 };
const TDS_ROWS = 1000;                                   // rows drawn; the workbook always has all of them

async function renderTds(id) {
  let d;
  try { d = await tdsApi(`/api/tds/${id}`, 30); } catch (e) { if (e.message !== "signin") $app.innerHTML = `<div class="error">${esc(e.message)} <a href="#/tds">Back to TDS Reconciliation</a></div>`; return; }
  if (location.hash !== `#/tds/${id}`) return;           // the user moved on while it loaded
  const R = d.result, done = R && R.status === "done" && d.status === "done", two = R && R.kind === "receivable", books = R && R.kind === "books";
  let html = `<div class="row"><div><a href="#/tds">← TDS Reconciliation</a><h1>TDS Reconciliation result</h1>
      <div class="muted small">${d.files.map(f => esc(f.name)).join(" · ")} · started ${esc((d.created_at || "").slice(0, 16).replace("T", " "))} by ${esc(d.created_by)}</div></div>
      <div class="spacer"></div>${done ? `<a class="btn" href="/api/tds/${esc(d.id)}/report.xlsx">${two || books ? "Download TDS receivable sheet" : "Download Excel report"}</a>` : tdsBadge(d)}</div><div style="margin-top:16px"></div>`;
  if (d.status === "working") {
    if (TDS_WAIT.id !== id) { TDS_WAIT.id = id; TDS_WAIT.from = Date.now(); }
    const s = Math.round((Date.now() - TDS_WAIT.from) / 1000);
    if (s > 300) { TDS_WAIT.id = ""; $app.innerHTML = html + '<div class="error">This is taking too long. <a href="#/tds">Upload the files again</a>.</div>'; return; }
    $app.innerHTML = html + `<div class="panel"><span class="spinner"></span>Reading the files and the booked entries, and matching them… ${s} s</div>`;
    pollTimer = setTimeout(() => renderTds(id), 1200);
    return;
  }
  TDS_WAIT.id = "";
  if (d.error) html += `<div class="error">${esc(d.error)} ${d.retry ? "" : '<a href="#/tds">Upload the files again</a>'}</div>${d.retry ? `<div class="row"><button id="tagain">Try again</button><span class="muted small">Your files are kept. Nothing has to be uploaded again.</span><span id="tamsg"></span></div>` : ""}`;
  else if (R && R.status === "needs_columns") {
    html += `<div class="info">Could not find ${R.missing.map(esc).join(" and ")}. Say what each sheet is and which column holds what, then read it again.</div>${tdsSheets(d)}`;
  } else if (done) html += two ? tdsReceivable(d) : tdsResult(d, books);
  $app.innerHTML = html;
  bindTds(d);
}

// A result saved when only the two uploads were compared: it says nothing about the books.
function tdsReceivable(d) {
  const P = d.result.report, t = P.totals, c = P.checks, n = (x, one, many) => `${x} ${x === 1 ? one : many}`;
  const tile = (label, v, sub, cls = "") => `<div class="tile ${cls}"><div class="k">${label}</div><div class="v">${rupees(v)}</div><div class="small">${sub}</div></div>`;
  const some = (names, max) => names.slice(0, max).map(esc).join(", ") + (names.length > max ? ` and ${names.length - max} more` : "");
  const notes = [
    P.no_user.length ? `<strong>${n(P.no_user.length, "deductor has", "deductors have")} no username in the Giddh sheet</strong>, so Particulars shows the name only: ${some(P.no_user, 8)}.` : "",
    P.nil.length ? `<strong>${n(P.nil.length, "deductor has", "deductors have")} no TDS</strong> (0.00 in the Government sheet), so there is no row: ${some(P.nil, 8)}.` : "",
    P.undated ? "<strong>Some amounts have no date</strong> in the two sheets, so their Date is left blank." : "",
    ...P.notes.map(x => `<strong>${esc(x.kind)}: ${n(x.count, "deductor", "deductors")}, ${rupees(x.amount)}.</strong> ${esc(x.detail)}`)].filter(Boolean);
  return `
  <div class="error"><strong>This is not a reconciliation with the books.</strong> It compared only the two uploads, which hold the same amounts. The booked entries were not read.
    <div class="row" style="margin-top:8px"><button id="tagain">Reconcile with the books in Giddh</button><span id="tamsg"></span></div></div>
  ${c.ok ? "" : `<div class="error"><strong>The figures do not add up. Do not rely on this result.</strong> ${c.failed.map(f => `${esc(f.check)} (${esc(f.where)}): ${rupees(f.a)} against ${rupees(f.b)}`).join("; ")}</div>`}
  ${P.warnings.map(w => `<div class="error">${esc(w)}</div>`).join("")}
  <div class="tiles">
    ${tile("TDS as per Government Portal", t.gov, n(t.gov_parties, "deductor", "deductors"))}
    ${tile("TDS as per Giddh", t.giddh, n(t.giddh_parties, "deductor", "deductors"))}
    ${tile("Difference", t.difference, t.differ ? `${n(t.differ, "deductor does", "deductors do")} not agree` : "Every deductor agrees", t.differ ? "warn" : "ok")}
  </div>
  <div class="tile final ${t.differ ? "warn" : "ok"}"><div class="k">TDS receivable (closing balance)</div><div class="v">${rupees(t.closing)}</div>
    <div>${n(P.entries.length, "entry", "entries")}, from the Government sheet. The Giddh sheet is compared, never added.</div></div>
  <div class="panel" id="tdscompare"><h2>Government and Giddh compared</h2>
    <div style="overflow-x:auto"><table><thead><tr><th>Result</th><th class="num">Deductors</th><th class="num">Government</th><th class="num">Giddh</th><th>In the receivable sheet</th></tr></thead><tbody>
    ${P.groups.map(g => `<tr class="${g.count ? "" : "muted"}"><td class="wrap">${esc(g.label)}</td><td class="num">${g.count}</td><td class="num">${rupees(g.gov)}</td><td class="num">${rupees(g.giddh)}</td><td class="wrap small">${esc(g.note)}</td></tr>`).join("")}</tbody></table></div>
    <p class="small muted" id="tdsread">Read: ${P.read.map(f => `${esc(f.label)}, ${n(f.rows, "row", "rows")}${f.lines ? ` (${n(f.lines, "transaction", "transactions")})` : ""}`).join("; ")}.${d.seconds != null ? ` Processed in ${n(d.seconds, "second", "seconds")}. ${P.ai ? "AI helped to read a sheet with unfamiliar headings." : "No AI was used."}` : ""}
      ${c.ok ? `The figures add up (${c.passed} of ${c.total} checks).` : ""}</p></div>
  ${P.differences.length ? `<div class="panel" id="tdsmismatch"><h2>Deductors that do not agree (${P.differences.length})</h2>
    <div class="scroll" style="max-height:360px"><table><thead><tr><th>Deductor</th><th>Reason</th><th class="num">Government</th><th class="num">Giddh</th><th class="num">Difference</th></tr></thead><tbody>
    ${P.differences.slice(0, TDS_ROWS).map(x => `<tr><td class="wrap">${esc(x.party)}<div class="small muted">${esc(x.tan)}</div></td><td>${esc(P.labels[x.kind])}</td><td class="num">${rupees(x.gov)}</td><td class="num">${rupees(x.giddh)}</td><td class="num">${rupees(x.diff)}</td></tr>`).join("")}</tbody></table></div>
    ${P.differences.length > TDS_ROWS ? `<p class="small muted">Showing ${TDS_ROWS} of ${P.differences.length}.</p>` : ""}</div>` : ""}
  ${notes.length ? `<div class="panel" id="tdsnotes"><h2>Points to know</h2><ul>${notes.map(x => `<li>${x}</li>`).join("")}</ul></div>` : ""}
  <div class="panel" id="tdsledger"><h2>TDS receivable sheet ${esc(P.head.year)}</h2>
    <p class="small muted">Each row is a deductor's TDS for one quarter, dated the last day of that quarter. The download has the same rows.</p>
    <div class="scroll" style="max-height:460px"><table><thead><tr><th>Date</th><th>Particulars</th><th class="num">Debit</th><th class="num">Credit</th><th class="num">Balance</th></tr></thead><tbody>
    ${P.entries.slice(0, TDS_ROWS).map(e => `<tr><td>${e.date ? dmy(e.date) : ""}</td><td class="wrap">${esc(e.particulars)}</td><td class="num">${e.debit ? rupees(e.debit) : ""}</td><td class="num">${e.credit ? rupees(e.credit) : ""}</td><td class="num">${esc(e.balance)}</td></tr>`).join("")}
    ${P.entries.length > TDS_ROWS ? "" : `<tr class="total"><td>Total</td><td></td><td class="num">${rupees(t.debit)}</td><td class="num">${rupees(t.credit)}</td><td></td></tr>`}</tbody></table></div>
    ${P.entries.length > TDS_ROWS ? `<p class="small muted">Showing ${TDS_ROWS} of ${P.entries.length} rows. The download has all of them.</p>` : ""}</div>`;
}

// The 26AS against the books. books: read from Giddh (recon/tdsbooks.py); otherwise an older record with the ledger as a third upload.
// Every figure is prepared by the server.
function tdsResult(d, books) {
  const P = d.result.report, t = P.totals, c = P.checks;
  const tile = (label, v, sub, cls = "") => `<div class="tile ${cls}"><div class="k">${label}</div><div class="v">${v === null ? "Not uploaded" : rupees(v)}</div><div class="small">${sub}</div></div>`;
  const table = (head, rows, max = 320) => `<div class="scroll" style="max-height:${max}px"><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>`;
  const listed = x => `<tr><td>${esc(x.kind)}</td><td class="wrap">${esc(x.party)}</td><td class="num">${rupees(x.amount)}</td><td class="wrap small">${esc(x.detail)}</td></tr>`;
  const LIST = '<th>What</th><th>Party</th><th class="num">Amount</th><th>Detail</th>';
  return `
  ${c.ok ? "" : `<div class="error"><strong>The figures do not add up. Do not rely on this result.</strong> ${c.failed.map(f => `${esc(f.check)} (${esc(f.where)}): ${rupees(f.a)} against ${rupees(f.b)}`).join("; ")}</div>`}
  ${P.warnings.map(w => `<div class="error">${esc(w)}</div>`).join("")}
  <div class="tiles">
    ${tile("TDS as per Government Portal", t.gov, `${t.gov_parties} deductors`)}
    ${books ? "" : tile("TDS as per Giddh", t.giddh, t.giddh === null ? "No cross-check was done" : t.sheets_differ ? `${t.sheets_differ} deductor${t.sheets_differ === 1 ? " differs" : "s differ"} from Government` : "Agrees with Government", t.sheets_differ ? "warn" : "")}
    ${books ? tile("TDS booked in Giddh", t.ledger, `${P.books.entries} entries in ${esc(P.books.account)}`) + tile("Difference", P.difference, "Government less booked", P.difference ? "warn" : "ok")
      : tile("TDS booked in the ledger", t.ledger, "TDS Receivable balance")}
  </div>
  <div class="tile final ${t.provisional ? "warn" : "ok"}"><div class="k">Final reconciled TDS receivable${t.provisional ? " (provisional)" : ""}</div><div class="v">${rupees(t.final)}</div>
    <div>${books ? "Booked" : "Ledger"} ${rupees(t.ledger)} + to book ${rupees(t.book)} − to reverse ${rupees(t.reverse)}.${t.hold ? ` Includes ${rupees(t.hold)} on hold: booked, but not supported by the 26AS.` : ""} ${t.provisional ? `${t.to_confirm} uncertain item${t.to_confirm === 1 ? " is" : "s are"} flagged below, not assumed.` : "Nothing is left to confirm. An accountant should still approve the entries."}</div></div>
  <div class="panel" id="tdsdiff"><h2>Differences</h2>
    <div style="overflow-x:auto"><table><thead><tr><th>Difference</th><th class="num">Count</th><th class="num">Amount</th><th>Meaning</th></tr></thead><tbody>
    ${P.items.map(x => `<tr class="${x.count ? "" : "muted"}"><td class="wrap">${esc(x.label)}</td><td class="num">${x.count}</td><td class="num">${rupees(x.amount)}</td><td class="wrap small">${esc(x.note)}</td></tr>`).join("")}</tbody></table></div>
    <p class="small muted" id="tdsread">Read: ${P.read.map(f => `${esc(f.label)}, ${f.rows} row${f.rows === 1 ? "" : "s"}${f.lines ? ` (${f.lines} transactions)` : ""}`).join("; ")}.${d.seconds != null ? ` Processed in ${d.seconds} seconds. ${P.ai ? "AI helped to read a sheet with unfamiliar headings." : "No AI was used."}` : ""}
      ${books ? `Books: ${esc(P.books.company)}, ${esc(P.books.account)}, ${dmy(P.books.from)} to ${dmy(P.books.to)}, read from Giddh on ${esc(P.books.read_at)}. Nothing was changed there.` : ""}</p>
    <p class="small muted">${P.period.to ? `The 26AS covers up to ${dmy(P.period.to)}, from ${esc(P.period.from)}.` : "The sheets are not dated, so all entries are compared."}
      ${c.ok ? `The figures add up (${c.passed} of ${c.total} checks). That does not prove that dates, party names or invoices are right.` : ""} Expected TDS is not checked: ${esc(P.expected)}</p></div>
  <div class="panel" id="tdsmismatch"><h2>Party-wise mismatches (${P.mismatches.length})</h2>
    ${P.mismatches.length ? table(`<th>Party</th><th>Reason</th><th class="num">Government</th>${books ? '<th class="num">Booked</th><th class="num">Booked less Government</th>' : '<th class="num">Giddh</th><th class="num">Ledger</th><th class="num">Ledger less Government</th>'}<th>Remark</th>`,
      P.mismatches.slice(0, TDS_ROWS).map(x => `<tr><td class="wrap">${esc(x.party)}<div class="small muted">${esc(x.tan)}</div></td><td><span class="badge ${["timing", "name", "sheets"].includes(x.group) ? "amber" : "red"}">${esc(P.groups[x.group])}</span></td>
        <td class="num">${rupees(x.gov)}</td>${books ? "" : `<td class="num">${t.giddh === null ? "" : rupees(x.giddh)}</td>`}<td class="num">${rupees(x.booked)}</td><td class="num">${rupees(x.diff)}</td><td class="wrap small" style="min-width:240px">${esc(x.note)}</td></tr>`).join(""), 460)
      + (P.mismatches.length > TDS_ROWS ? `<p class="small muted">Showing ${TDS_ROWS} of ${P.mismatches.length}. The Excel report has all of them.</p>` : "") : '<p class="muted">Every party agrees.</p>'}</div>
  ${tdsReviews(d.result)}
  <div class="panel"><h2>Duplicate entries (${P.duplicates.length})</h2>${P.duplicates.length ? table(LIST, P.duplicates.map(listed).join("")) : '<p class="muted">No duplicate entries found.</p>'}</div>
  <div class="panel"><h2>Timing differences: waiting for the next 26AS (${P.waiting.length})</h2>
    ${P.waiting.length ? table('<th>Party</th><th class="num">Amount</th><th>Ledger entries</th>', P.waiting.map(x => `<tr><td class="wrap">${esc(x.party)}<div class="small muted">${esc(x.tan)}</div></td><td class="num">${rupees(x.amount)}</td>
        <td class="wrap small">${x.dates.slice(0, 6).map(e => `Row ${e[0]}, ${dmy(e[1])}: ${rupees(e[2])}`).join("; ")}</td></tr>`).join("")) : '<p class="muted">None.</p>'}</div>
  ${P.other.length ? `<details class="panel"><summary><strong>Other points to check (${P.other.length})</strong></summary>${table(LIST, P.other.map(listed).join(""))}</details>` : ""}
  ${books ? `<details class="panel" id="tdsledger"><summary><strong>TDS receivable sheet ${esc(P.year)}: ${P.books.entries} booked and ${P.suggested} suggested entries</strong></summary>
    <p class="small muted">The download has the same rows. Suggested entries are not in Giddh. Check each one before it is posted.</p>
    ${table('<th>Date</th><th>Particulars</th><th class="num">Debit</th><th class="num">Credit</th><th class="num">Balance</th>', P.sheet.slice(0, TDS_ROWS).map(e => `<tr><td>${dmy(e.date)}</td><td class="wrap">${esc(e.particulars)}</td><td class="num">${e.debit ? rupees(e.debit) : ""}</td><td class="num">${e.credit ? rupees(e.credit) : ""}</td><td class="num">${esc(e.balance)}</td></tr>`).join(""), 460)}
    ${P.sheet.length > TDS_ROWS ? `<p class="small muted">Showing ${TDS_ROWS} of ${P.sheet.length} rows. The download has all of them.</p>` : ""}</details>` : ""}`;
}

// What only an accountant can decide. Nothing here is applied until it is answered and saved.
function tdsReviews(R) {
  const P = R.reviews.parties, T = R.reviews.timing;
  if (!P.length && !T.length) return "";
  const pick = (kind, i, now, a, b) => `<select data-review="${kind}" data-i="${i}" data-was="${now}" aria-label="Decision" style="min-width:190px">
    ${[["", "Not decided"], a, b].map(([v, l]) => `<option value="${v}" ${v === now ? "selected" : ""}>${l}</option>`).join("")}</select>`;
  const by = r => r.decided ? `<div class="small muted">${esc(r.decided)}</div>` : "";
  const shape = { equal: "A later entry has the same amount as the credit.", larger: "The later entries are larger than the credit.", smaller: "The later entries are smaller than the credit." };
  return `<div class="panel" id="tdsreviews"><h2>Uncertain items: flagged, not assumed</h2>
    <p class="small muted">Nothing here is matched. Deciding is optional: your answer updates the result, and you can change it later.</p>
    ${P.length ? `<h3>Are these the same party? (${P.filter(r => !r.decision).length} open)</h3>
      <p class="small muted">The names differ, so they are not merged. "Different party" leaves the credit as not booked.</p>
      <div style="overflow-x:auto"><table><thead><tr><th>Name in ledger</th><th class="num">Booked</th><th>Deductor in 26AS</th><th class="num">26AS</th><th>Why it is suggested</th><th>Your decision</th></tr></thead><tbody>
      ${P.map((r, i) => `<tr><td class="wrap">${esc(r.ledger)}<div class="small muted">row ${r.rows.slice(0, 6).join(", ")}</div></td><td class="num">${rupees(r.booked)}</td>
        <td class="wrap">${esc(r.deductor)}<div class="small muted">${esc(r.tan)}</div></td><td class="num">${rupees(r.tax)}</td><td class="wrap small">${esc(r.why)}.${r.same_amount ? " One entry has the same amount." : ""}</td>
        <td>${pick("party", i, r.decision, ["same", "Same party"], ["different", "Different party"])}${by(r)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    ${T.length ? `<h3>Do the later entries include the earlier credit? (${T.filter(r => !r.decision).length} open)</h3>
      <p class="small muted">These credits are not booked inside the covered period, but there are later entries. This may be timing. "Later period only" proposes booking the credit.</p>
      <div style="overflow-x:auto"><table><thead><tr><th>Deductor</th><th class="num">26AS credit</th><th class="num">Booked later</th><th>Later entries</th><th>Your decision</th></tr></thead><tbody>
      ${T.map((r, i) => `<tr><td class="wrap">${esc(r.deductor)}<div class="small muted">${esc(r.tan)}</div></td><td class="num">${rupees(r.gap)}</td><td class="num">${rupees(r.later)}</td>
        <td class="wrap small">${shape[r.shape]} ${r.later_rows.slice(0, 5).map(x => `Row ${x[0]}, ${dmy(x[1])}: ${rupees(x[2])}`).join("; ")}</td>
        <td>${pick("timing", i, r.decision, ["includes", "Includes this credit"], ["separate", "Later period only"])}${by(r)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="row" style="margin-top:12px"><button id="tdecide" disabled>Save decisions and reconcile again</button><span id="tdmsg" class="small muted"></span></div></div>`;
}

// One block per table found in the files: what it is, and which column holds what.
function tdsSheets(d) {
  const fields = Object.entries(d.fields);
  return `<div id="tdssheets">${d.result.tables.map(t => {
    const byCol = Object.fromEntries(Object.entries(t.cols).map(([k, c]) => [c, k]));
    return `<div class="panel" data-table="${esc(t.id)}"><div class="row"><strong>${esc(t.file)} / ${esc(t.sheet)}</strong>
      <span class="muted small">${esc((t.section || "").slice(0, 60))} ${t.records ? `${t.records} rows${t.lines ? ` and ${t.lines} transaction lines` : ""}` : ""}${t.hidden ? ` · ${t.hidden} hidden rows included` : ""}</span><div class="spacer"></div>
      <select class="trole" aria-label="What this sheet is" style="width:240px">${Object.entries(d.roles).map(([v, l]) => `<option value="${v}" ${v === t.role ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div>
      <div class="scroll" style="max-height:260px;margin-top:8px"><table><thead><tr><th>Column</th><th>Sample values</th><th>Read as</th></tr></thead><tbody>
      ${t.columns.map(c => `<tr><td class="wrap">${esc(c.label) || `<span class="muted">Column ${c.col}</span>`}</td><td class="small muted wrap">${c.samples.map(esc).join(" · ")}</td>
        <td><select class="role tcol" data-col="${c.col}" aria-label="Meaning of ${esc(c.label || "column " + c.col)}"><option value="">— not used —</option>${fields.map(([k, l]) =>
          `<option value="${k}" ${byCol[c.col] === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></td></tr>`).join("")}</tbody></table></div></div>`;
  }).join("")}</div><div class="row" style="margin:12px 0"><button class="secondary" id="tread">Read again with these columns</button><span id="tcmsg"></span></div>`;
}

function bindTds(d) {
  const send = async (body, msg) => {
    try { await jpost(`/api/tds/${d.id}/settings`, body); renderTds(d.id); }
    catch (e) { if (e.message !== "signin") msg.innerHTML = `<span class="neg">${esc(e.message)}</span>`; }
  };
  const again = document.getElementById("tagain");
  if (again) again.onclick = () => { again.disabled = true; send({}, document.getElementById("tamsg")); };
  const decide = document.getElementById("tdecide"), picks = [...document.querySelectorAll("[data-review]")], changed = () => picks.filter(s => s.value !== s.dataset.was);
  picks.forEach(s => s.onchange = () => { const c = changed().length; decide.disabled = !c; document.getElementById("tdmsg").textContent = c ? `${c} change${c === 1 ? "" : "s"} not saved yet` : ""; });
  if (decide) decide.onclick = async () => {
    const V = d.result.reviews, body = { parties: [], timing: {} };
    changed().forEach(s => { const r = (s.dataset.review === "party" ? V.parties : V.timing)[+s.dataset.i];
      if (s.dataset.review === "party") body.parties.push({ ledger: r.ledger, key: r.key, decision: s.value }); else body.timing[r.key] = s.value; });
    decide.disabled = true;
    try { await jpost(`/api/tds/${d.id}/decisions`, body); renderTds(d.id); }
    catch (e) { if (e.message !== "signin") { document.getElementById("tdmsg").innerHTML = `<span class="neg">${esc(e.message)}</span>`; decide.disabled = false; } }
  };
  const read = document.getElementById("tread");
  const touched = new Set();
  document.querySelectorAll("#tdssheets select").forEach(s => s.onchange = () => {
    const t = s.closest("[data-table]");
    touched.add(t.dataset.table);
    if (s.classList.contains("tcol") && s.value) t.querySelectorAll(".tcol").forEach(o => { if (o !== s && o.value === s.value) o.value = ""; });   // one column per meaning
  });
  if (read) read.onclick = () => {
    const setup = {}, msg = document.getElementById("tcmsg");
    document.querySelectorAll("#tdssheets [data-table]").forEach(t => {
      if (!touched.has(t.dataset.table)) return;
      const cols = {};
      t.querySelectorAll(".tcol").forEach(s => { if (s.value) cols[s.value] = +s.dataset.col; });
      setup[t.dataset.table] = { role: t.querySelector(".trole").value, cols };
    });
    if (!Object.keys(setup).length) { msg.innerHTML = '<span class="muted">Nothing was changed.</span>'; return; }
    send({ setup }, msg);
  };
}
