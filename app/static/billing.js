/* Billing dashboard: requests from the sales team's emails, up to the recorded payment. Loaded before app.js and uses its helpers. */
"use strict";

const BILL = { filter: "todo", q: "", company: "", options: null, view: localStorage.getItem("billView") || "board" };
const BILL_STATUS = { new: ["amber", "New"], link_sent: ["grey", "Link sent"], invoice_sent: ["amber", "Invoice sent, unpaid"], paid: ["green", "Paid"],
                      recorded: ["green", "Recorded"], closed: ["grey", "Closed"] };
const BILL_KINDS = { payment_link: "Payment link", kyc_request: "KYC request", invoice: "Invoice", receipt: "Receipt", reminder: "Payment reminder" };
const BILL_FILTERS = {
  todo: ["Needs action", t => billTodo(t)],
  old: ["Old emails", t => t.old && t.status !== "closed"],
  waiting: ["Waiting for payment", t => t.status === "link_sent" || t.status === "invoice_sent"],
  done: ["Recorded", t => t.status === "recorded"],
  all: ["All", () => true],
};
// The customer wants the invoice before paying, and it has not gone out yet.
const billInvoiceFirst = t => t.invoice_first && ["new", "link_sent"].includes(t.status);
// Paid and in Giddh, but the client does not have the papers yet.
const billToSend = t => !t.invoice_emailed || t.receipt_due;
const billGiddhStuck = t => ["unclear", "wrong", "failed"].includes(t.giddh.state) && t.status !== "recorded" && t.status !== "closed";
function billTodo(t) {
  if (t.status === "closed" || t.old) return false;
  return t.status === "new" || t.status === "paid" || billInvoiceFirst(t) || t.reminder_due || t.new_reply || t.unclear || billGiddhStuck(t) || (t.giddh.paid && billOpen(t)) || (t.status === "recorded" && billToSend(t));
}
const billWhen = iso => iso ? new Date(iso + "Z").toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
const billOpen = t => ["new", "link_sent", "invoice_sent"].includes(t.status);
const billError = (el, e) => { if (e.message !== "signin") el.innerHTML = `<div class="error" role="alert">${esc(e.message)}</div>`; };

// What a person has to do next, in one line.
function billNext(t) {
  if (t.old && billOpen(t)) return "Already billed?";
  if (t.unclear) return "Check the last email";
  if (t.kyc_docs) return "Check the KYC documents";
  if (t.new_reply) return "Read the new reply";
  if (billGiddhStuck(t)) return "Check Giddh";
  if (t.giddh.paid && billOpen(t)) return "Giddh shows it paid: confirm it";
  if (t.status === "new" && t.problems.length && ["duplicate", "who_bills"].includes(t.problems[0].code)) return t.problems[0].code === "duplicate" ? "Same request twice?" : "Choose who bills";
  if (billInvoiceFirst(t) && !t.problems.length) return t.invoice.number ? "Send the invoice" : "Create the invoice";
  if (t.status === "new") return t.problems.length ? (t.problems[0].code === "kyc" ? (t.kyc_asked ? "Wait for the KYC documents" : "Ask for KYC") : "Complete the details") : "Send the payment link";
  if (t.reminder_due) return "Send a reminder";
  return { link_sent: "Wait for the payment", invoice_sent: "Wait for the payment", paid: "Record it in Giddh", recorded: !billToSend(t) ? "" : t.invoice_emailed ? "Send the receipt" : t.receipt_due ? "Send the invoice and receipt" : "Send the invoice" }[t.status] || "";
}
function billBadges(t) {
  const [c, l] = BILL_STATUS[t.status];
  return `<span class="badge ${c}">${l}</span>${billOpen(t) && t.problems.some(p => p.code === "kyc") ? (t.kyc_docs ? ' <span class="badge amber">KYC documents received</span>' : t.kyc_asked ? ' <span class="badge grey">KYC asked for</span>' : ' <span class="badge red">KYC needed</span>') : ""}${t.old && billOpen(t) ? ' <span class="badge grey">Old email</span>' : ""}${t.problems.some(p => p.code === "duplicate") && !t.old ? ' <span class="badge red">Possible duplicate</span>' : ""}${!billOpen(t) && t.status !== "closed" && t.kyc_missing && t.payment && !t.before ? ' <span class="badge red">KYC missing</span>' : ""}${t.new_reply ? ' <span class="badge amber">New reply</span>' : ""}`;
}

// The columns of the board. A card's place follows from what has been done, so it moves by itself.
const BILL_STAGES = [["new", "New", "Check the details"], ["kyc", "KYC", "Asked for documents"], ["ready", "Ready to send", "Payment link or invoice"],
                     ["waiting", "Waiting for payment", "Link or invoice sent"], ["paid", "Paid", "Record and send papers"], ["done", "Done", "Invoice and receipt sent"]];
function billStage(t) {
  if (t.status === "closed") return "";
  if (t.status === "paid" || (t.status === "recorded" && billToSend(t))) return "paid";
  if (t.status === "recorded") return "done";
  if (t.status !== "new" && !billInvoiceFirst(t)) return "waiting";
  if (t.problems.some(p => !["kyc", "reply"].includes(p.code))) return "new";
  if (t.problems.some(p => p.code === "kyc")) return t.kyc_asked || t.kyc_docs ? "kyc" : "new";
  return "ready";
}

function renderBilling() {
  $app.classList.toggle("bwide", !/^#\/billing\/(client|settings)/.test(location.hash));
  const h = location.hash;
  if (!(ME.user.is_admin || ME.user.billing)) { $app.innerHTML = '<div class="error">You do not have access to billing. Ask an administrator to turn it on.</div>'; return; }
  const m = h.match(/^#\/billing\/request\/([\w-]+)(?:\/(kyc|send|pay))?/);
  const c = h.match(/^#\/billing\/client\/([\w-]+)/);
  if (c) return renderBillClient(c[1]);
  if (h.startsWith("#/billing/clients")) return renderBillClients();
  return m ? (m[2] ? billArrive(m[1], m[2]) : renderBillTicket(m[1])) : h.startsWith("#/billing/settings") ? renderBillSettings() : renderBillHome();
}

// ------------------------------------------------------------------ board and list
async function renderBillHome(quiet) {
  if (!quiet && !document.getElementById("blist")) $app.innerHTML = '<p class="muted">Loading…</p>';
  let d;
  try { d = await api("/api/billing"); } catch (e) { if (!quiet) billError($app, e); return; }
  if (!/^#\/billing\/?$/.test(location.hash)) return;
  const $ = id => document.getElementById(id);
  if (quiet && ($("bpform") || $("blist") && $("blist").dataset.drag)) return billAgain(d);              // someone is typing or moving a card
  const boxes = d.mailboxes, bad = boxes.filter(b => b.error), old = d.tickets.filter(BILL_FILTERS.old[1]).length, typing = document.activeElement.id === "bq" && [$("bq").selectionStart, $("bq").selectionEnd];
  const checked = boxes.length && boxes.every(b => b.checked_to) ? boxes.map(b => b.checked_to).sort()[0] : "", scrolled = $("bboard") && $("bboard").scrollLeft;
  $app.innerHTML = `<div class="row bhead"><div><h1>Billing</h1><p class="muted small" style="margin:0" title="${esc(boxes.map(b => `${b.email}: ${b.checked_to ? "checked " + billWhen(b.checked_to) : "not checked yet"}`).join("\n"))}">${boxes.length ? (d.checking ? "Checking email…" : checked ? `Email checked ${esc(billAgo(checked))}, then every 15 minutes` : "Email not checked yet") : "Payment link and invoice requests from the sales team."}</p></div><div class="spacer"></div>
      <a class="btn secondary" href="#/billing/clients">Clients</a>${ME.user.is_admin ? '<a class="btn secondary" href="#/billing/settings">Settings</a>' : ""}
      <button class="secondary" id="bpaste">Add a request</button>${boxes.length ? `<button id="bsync" ${d.checking ? "disabled" : ""}>${d.checking ? "Checking email…" : "Check email now"}</button>` : ""}</div>
    <div id="bmsg" style="margin-top:12px"></div>
    ${!boxes.length ? `<div class="info">No mailbox is connected yet, so requests are not picked up by themselves. ${ME.user.is_admin ? '<a href="#/billing/settings">Connect a mailbox</a>, or click' : "Click"} "Add a request" and paste an email.</div>` : ""}
    ${bad.map(b => `<div class="error">${esc(b.email)} could not be read: ${esc(b.error)}</div>`).join("")}
    <div id="bform"></div>
    ${d.totals.length ? `<div class="btotals">${d.totals.map(x => `<div><strong>${esc(x.company)}</strong><span>${x.received_count ? esc(x.received) : "–"} <span class="muted">received this month</span></span><span>${x.waiting_count ? esc(x.waiting) : "–"} <span class="muted">waiting</span></span></div>`).join("")}</div>` : ""}
    <div class="row bbar"><div class="bview" role="group" aria-label="View">${[["board", "Board"], ["list", "List"]].map(([k, l]) => `<button type="button" data-view="${k}" aria-pressed="${BILL.view === k}">${l}</button>`).join("")}</div>
      <input type="text" id="bq" placeholder="Search customer, company, email or invoice number" aria-label="Search requests" value="${esc(BILL.q)}">
      <select id="bco" aria-label="Company"><option value="">All companies</option>${[...new Set(d.tickets.map(t => t.billed_by).filter(Boolean))].sort().map(c => `<option ${c === BILL.company ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
    ${BILL.view === "list" ? `<div class="panel"><div class="tabs" role="tablist">${Object.entries(BILL_FILTERS).map(([k, [l, f]]) => `<button type="button" role="tab" class="tab btab ${BILL.filter === k ? "active" : ""}" aria-selected="${BILL.filter === k}" data-f="${k}">${l} (${d.tickets.filter(f).length})</button>`).join("")}</div><div id="blist"></div></div>`
      : `${old ? `<div class="info row"><span>${old} old email${old === 1 ? "" : "s"} from before this dashboard: say whether ${old === 1 ? "it was" : "they were"} already billed.</span><div class="spacer"></div><button class="secondary" id="boldlist">Show ${old === 1 ? "it" : "them"}</button></div>` : ""}<div id="blist"></div>`}
    ${d.skipped.length ? `<details class="panel"><summary>Emails that did not look like a request (${d.skipped.length})</summary><p class="small muted">If one of these is a request, add it with "Add a request".</p>
      <ul class="small">${d.skipped.map(s => `<li>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.subject || "(no subject)")}</a>` : esc(s.subject)} · ${esc(s.from)} · ${esc(billWhen(s.date))}${s.why ? ` · <span class="neg">${esc(s.why)}</span>` : ""}</li>`).join("")}</ul></details>` : ""}`;
  const draw = () => {
    const q = BILL.q.trim().toLowerCase();
    const rows = d.tickets.filter(t => !BILL.company || t.billed_by === BILL.company).filter(t => !q || [t.customer, t.company, t.email, t.subject, t.description, t.invoice.number].some(v => (v || "").toLowerCase().includes(q)));
    if (BILL.view === "board") return billBoard(rows.filter(t => !t.old || !billOpen(t)));
    billList(rows.filter(BILL_FILTERS[BILL.filter][1]), q || BILL.company);
  };
  draw();
  if (scrolled) $("bboard").scrollLeft = scrolled;
  if (typing) { $("bq").focus(); $("bq").setSelectionRange(...typing); }
  const view = v => { BILL.view = v; localStorage.setItem("billView", v); renderBillHome(); };
  document.querySelectorAll("[data-view]").forEach(b => b.onclick = () => view(b.dataset.view));
  if ($("boldlist")) $("boldlist").onclick = () => { BILL.filter = "old"; view("list"); };
  document.querySelectorAll(".btab").forEach(b => b.onclick = () => { BILL.filter = b.dataset.f; document.querySelectorAll(".btab").forEach(x => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); }); draw(); });
  $("bq").oninput = ev => { BILL.q = ev.target.value; draw(); };
  $("bco").onchange = ev => { BILL.company = ev.target.value; draw(); };
  $("bpaste").onclick = billPaste;
  const go = $("bsync");
  if (go) go.onclick = async () => { go.disabled = true; try { await jpost("/api/billing/sync", {}); renderBillHome(); } catch (e) { billError($("bmsg"), e); go.disabled = false; } };
  billAgain(d);
}

// The page keeps itself up to date while it is open.
function billAgain(d) { stopPolling(); pollTimer = setTimeout(() => document.hidden ? billAgain(d) : renderBillHome(true), d.checking ? 3000 : 20000); }
function billAgo(iso) {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso + "Z")) / 60000));
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} day${m < 2880 ? "" : "s"} ago`;
}
const billTitle = t => t.customer || t.company || t.subject || "Unnamed request";

function billList(rows, narrowed) {
  document.getElementById("blist").innerHTML = rows.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Customer</th><th>Received</th><th class="num">Amount</th><th>Billed by</th><th>Status</th><th>Next step</th></tr></thead><tbody>
      ${rows.map(t => `<tr><td class="wrap"><a href="#/billing/request/${esc(t.id)}">${esc(billTitle(t))}</a><div class="small muted">${esc(t.customer && t.company ? t.company : t.email || "")}</div></td>
        <td class="small">${esc(billWhen(t.received_at))}</td><td class="num">${esc(t.amount_text) || '<span class="muted">Not found</span>'}</td><td class="wrap">${esc(t.billed_by) || '<span class="muted">Choose country</span>'}</td>
        <td>${billBadges(t)}</td><td class="wrap">${billNext(t)}</td></tr>`).join("")}</tbody></table></div>`
    : `<p class="muted">${narrowed ? "No request matches." : BILL.filter === "todo" ? "Nothing needs action." : "No requests here yet."}</p>`;
}

const BILL_DONE = 15;                                      // finished cards shown on the board; the list has them all
function billCard(t) {
  const next = billNext(t), flags = [t.new_reply && ["amber", "New reply"], t.kyc_docs && ["amber", "Documents received"], t.problems.some(p => p.code === "duplicate") && ["red", "Possible duplicate"], billGiddhStuck(t) && ["red", "Giddh"],
    t.reminder_due && ["amber", "Reminder due"], t.invoice_first && billOpen(t) && ["grey", "Invoice first"]].filter(Boolean);
  return `<a class="bcard ${billTodo(t) ? "todo" : ""}" href="#/billing/request/${esc(t.id)}" draggable="${billStage(t) !== "done"}" data-id="${esc(t.id)}">
    <span class="btop"><strong>${esc(billTitle(t))}</strong>${t.customer && t.company ? `<span class="muted small">${esc(t.company)}</span>` : ""}</span>
    <span class="bamount">${esc(t.amount_text) || "No amount"}</span>
    ${flags.length ? `<span class="bflags">${flags.map(([c, l]) => `<span class="badge ${c}">${l}</span>`).join("")}</span>` : ""}
    ${next && billStage(t) !== "done" ? `<span class="bdo">${esc(next)}</span>` : ""}
    <span class="bfoot muted small"><span>${esc(t.billed_by) || "Choose country"}</span><span title="${esc(billWhen(t.received_at))}">${esc(billAgo(t.received_at))}</span></span></a>`;
}

function billBoard(rows) {
  const box = document.getElementById("blist"), by = Object.fromEntries(BILL_STAGES.map(([k]) => [k, rows.filter(t => billStage(t) === k)]));
  box.innerHTML = `<div class="bboard" id="bboard">${BILL_STAGES.map(([k, l, hint]) => `<section class="bcol" data-col="${k}" aria-label="${l}"><h2>${l} <span class="bcount">${by[k].length}</span></h2><div class="bcards">
      ${by[k].slice(0, k === "done" ? BILL_DONE : undefined).map(billCard).join("") || `<p class="bnone">${hint}</p>`}
      ${k === "done" && by[k].length > BILL_DONE ? `<button type="button" class="secondary" id="bmore">Show all ${by[k].length}</button>` : ""}</div></section>`).join("")}</div>`;
  const more = document.getElementById("bmore");
  if (more) more.onclick = () => { BILL.filter = "done"; BILL.view = "list"; renderBillHome(); };
  let held = null;
  const order = BILL_STAGES.map(x => x[0]), over = c => box.querySelectorAll(".bcol").forEach(x => x.classList.toggle("over", x === c));
  box.querySelectorAll(".bcard[draggable=true]").forEach(c => {
    c.ondragstart = ev => { held = rows.find(t => t.id === c.dataset.id); box.dataset.drag = "1"; ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", c.dataset.id); c.classList.add("held"); };
    c.ondragend = () => { held = null; delete box.dataset.drag; c.classList.remove("held"); over(null); };
  });
  box.querySelectorAll(".bcol").forEach(c => {
    c.ondragover = ev => { if (held) { ev.preventDefault(); over(c); } };
    c.ondrop = ev => { ev.preventDefault(); if (held) billDrop(held, c.dataset.col, order); };
  });
}

// A card is moved by doing its next step, so dropping it opens that step. Emails and payments are never made by a drop alone.
function billDrop(t, to, order) {
  const from = billStage(t), say = text => { document.getElementById("bmsg").innerHTML = `<div class="info" role="status">${text}</div>`; }, name = esc(billTitle(t));
  if (to === from) return;
  if (order.indexOf(to) < order.indexOf(from)) return say(`${name} cannot go back by moving the card. Open it and take the last step back there.`);
  const stop = t.problems.find(p => p.code !== "reply" && (p.code !== "kyc" || t.kyc_asked || t.kyc_docs));
  if (stop && to !== "kyc") return say(`${name} is not ready yet: ${esc(stop.text)} <a href="#/billing/request/${esc(t.id)}">Open it</a>`);
  if (["paid", "done"].includes(to) && billOpen(t) && !t.can_pay) return say(`The ${t.invoice_first ? "invoice" : "payment link"} for ${name} has not been sent yet. <a href="#/billing/request/${esc(t.id)}/send">Send it first</a>, then confirm the payment.`);
  const step = to === "kyc" ? (t.problems.some(p => p.code === "kyc") ? "kyc" : "") : to === "waiting" ? "send" : (to === "paid" || to === "done") && billOpen(t) ? "pay" : "";
  location.hash = `#/billing/request/${t.id}${step ? "/" + step : ""}`;
}

// Opened from the board with a step to do: the email is written, or the payment form is in front.
async function billArrive(id, step) {
  history.replaceState(null, "", `#/billing/request/${id}`);
  await renderBillTicket(id);
  const el = step === "pay" ? document.getElementById("bpg") : document.querySelector(step === "kyc" ? "#bkyc:not(:checked)" : "[data-main]");
  if (!el) return;
  if (step === "pay") { el.scrollIntoView({ block: "center" }); el.focus(); } else el.click();
}

function billPaste() {
  const box = document.getElementById("bform");
  if (box.innerHTML) { box.innerHTML = ""; return; }
  box.innerHTML = `<div class="panel"><h2>Add a request</h2><form id="bpform"><div class="grid2"><div><label for="bps">Sender's email address</label><input type="text" id="bps" placeholder="The salesperson who wrote"></div>
      <div><label for="bpj">Subject</label><input type="text" id="bpj"></div></div>
    <label for="bpt">Text of the email</label><textarea id="bpt" rows="9" required></textarea>
    <div class="row" style="margin-top:12px"><button type="submit">Read and add</button><span id="bpmsg"></span></div></form></div>`;
  document.getElementById("bpt").focus();
  document.getElementById("bpform").onsubmit = async ev => {
    ev.preventDefault();
    const b = ev.target.querySelector("button"), msg = document.getElementById("bpmsg");
    b.disabled = true; msg.innerHTML = '<span class="spinner"></span>Reading…';
    try {
      const r = await jpost("/api/billing/tickets", { sender: document.getElementById("bps").value, subject: document.getElementById("bpj").value, text: document.getElementById("bpt").value });
      if (r.ids.length > 1) { BILL.filter = "todo"; document.getElementById("bform").innerHTML = ""; renderBillHome(); } else location.hash = "#/billing/request/" + r.id;     // several clients in one email: all are in the list
    }
    catch (e) { billError(msg, e); b.disabled = false; }
  };
}

// ------------------------------------------------------------------ clients
const billKyc = k => k.status === "received" ? '<span class="badge green">KYC done</span>' : '<span class="badge red">KYC needed</span>';
const billName = c => c.company || c.customer || c.email || "Unnamed client";
async function renderBillClients() {
  let all;
  try { all = await api("/api/billing/clients"); } catch (e) { billError($app, e); return; }
  if (!location.hash.startsWith("#/billing/clients")) return;
  $app.innerHTML = `<a href="#/billing">← Billing</a><h1>Clients</h1><p class="muted">Everyone who has been billed or asked for a payment link. KYC is needed once for each client.</p>
    <div class="panel"><input type="text" id="bcq" placeholder="Search name, company, email or GSTIN" aria-label="Search clients"><div class="row" style="margin:8px 0 12px"><label style="font-weight:400;margin:0"><input type="checkbox" id="bck"> Only clients whose KYC is needed</label></div><div id="bcl"></div></div>`;
  const list = () => {
    const q = document.getElementById("bcq").value.trim().toLowerCase(), only = document.getElementById("bck").checked;
    const rows = all.filter(c => (!only || c.kyc.status !== "received") && (!q || [c.customer, c.company, c.email, c.gstin].some(v => (v || "").toLowerCase().includes(q))));
    document.getElementById("bcl").innerHTML = rows.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Client</th><th>Country</th><th>KYC</th><th class="num">Requests</th><th class="num">Received</th><th>Last request</th></tr></thead><tbody>
      ${rows.map(c => `<tr><td class="wrap"><a href="#/billing/client/${esc(c.id)}">${esc(billName(c))}</a><div class="small muted">${esc([c.company ? c.customer : "", c.email].filter(Boolean).join(" · "))}</div></td><td>${esc(c.country || "")}</td><td>${billKyc(c.kyc)}</td>
        <td class="num">${c.requests}${c.open ? ` <span class="muted small">(${c.open} open)</span>` : ""}</td><td class="num">${c.received.map(esc).join("<br>") || "–"}</td><td class="small">${esc(billWhen(c.last))}</td></tr>`).join("")}</tbody></table></div>`
      : `<p class="muted">${all.length ? "No client matches." : "No clients yet. They are added from the requests."}</p>`;
  };
  document.getElementById("bcq").oninput = list; document.getElementById("bck").onchange = list; list();
}
async function renderBillClient(id, given) {
  let c = given;
  try { c = c || await api(`/api/billing/clients/${id}`); } catch (e) { billError($app, e); return; }
  if (!location.hash.startsWith(`#/billing/client/${id}`)) return;
  const line = (l, v) => v ? `<tr><th>${l}</th><td class="wrap">${esc(v)}</td></tr>` : "", done = c.kyc.status === "received";
  $app.innerHTML = `<div class="row"><div><a href="#/billing/clients">← Clients</a><h1>${esc(billName(c))}</h1></div><div class="spacer"></div>${billKyc(c.kyc)}</div><div id="bmsg"></div>
    <div class="grid2" style="margin-top:12px"><div class="panel"><h2>Details</h2><table>${line("Contact", c.customer)}${line("Company", c.company)}${line("Email", c.email)}${line("Country", c.country)}${line("State", c.state)}${line("Address", c.address)}${line("GSTIN", c.gstin)}</table><p class="small muted">Taken from this client's latest request.</p></div>
      <div class="panel"><h2>KYC</h2><p style="margin-top:0">${done ? `Received ${esc(billWhen(c.kyc.at))}, marked by ${esc(c.kyc.by)}.` : "Not received yet. Open a request to ask for it by email."}</p><button class="secondary" id="bckyc">${done ? "Mark as missing" : "Mark KYC as received"}</button></div></div>
    <div class="panel"><h2>Requests</h2><div style="overflow-x:auto"><table><thead><tr><th>Received</th><th>For</th><th class="num">Amount</th><th>Billed by</th><th>Status</th><th>Invoice</th></tr></thead><tbody>${c.tickets.map(t => `<tr><td><a href="#/billing/request/${esc(t.id)}">${esc(billWhen(t.received_at))}</a></td><td class="wrap">${esc(t.description || t.subject || "")}</td><td class="num">${esc(t.amount_text)}</td><td class="wrap">${esc(t.billed_by)}</td><td>${billBadges(t)}</td><td>${esc(t.invoice.number)}</td></tr>`).join("")}</tbody></table></div></div>`;
  document.getElementById("bckyc").onclick = async ev => { ev.target.disabled = true; try { renderBillClient(id, await jpost(`/api/billing/clients/${id}/kyc`, { status: done ? "missing" : "received" })); } catch (e) { billError(document.getElementById("bmsg"), e); ev.target.disabled = false; } };
}

// ------------------------------------------------------------------ one request
async function renderBillTicket(id, given) {
  let t = given;
  try {
    BILL.options = BILL.options || await api("/api/billing/options");
    t = t || await api(`/api/billing/tickets/${id}`);
  } catch (e) { billError($app, e); return; }
  if (!location.hash.startsWith(`#/billing/request/${id}`)) return;
  const open = billOpen(t), O = BILL.options, sel = (list, v, none) => `<option value="">${none}</option>` + list.map(x => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("");
  const field = (k, l, extra = "") => `<div><label for="bf-${k}">${l}${t.unverified.includes(k) ? ' <span class="badge amber">Please check</span>' : ""}</label><input type="text" id="bf-${k}" data-k="${k}" value="${esc(t[k] || "")}" ${extra} ${open ? "" : "disabled"}></div>`;
  const G = t.giddh, late = t.status === "paid" || t.status === "recorded";      // late: the money is in, only the invoice still goes out
  const draft = t.drafts.find(d => d.state === "draft") || t.drafts.find(d => d.state === "failed"), unclear = t.drafts.filter(d => d.state === "unknown"), log = t.drafts.filter(d => d.state === "sent" || d.state === "sending");
  const problems = t.problems.filter(p => p.code !== "kyc"), ready = open && !t.old && !t.problems.length, asked = t.drafts.some(d => d.kind === "kyc_request" && d.state === "sent"), first = billInvoiceFirst(t), editDetails = open && (t.unverified.length || !t.amount || !t.country || !t.currency || !(t.customer || t.company));
  const composer = draft && (open || late), money = t.payment ? `${(t.payment.amount / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 })} ${t.currency}` : "";
  // The steps, each in a box of its own and always in the same order. A box whose turn has not come only says when it comes.
  const kycDone = t.kyc.status !== "missing", kycOn = asked || t.drafts.some(d => d.kind === "kyc_request" && ["draft", "failed", "sending"].includes(d.state)), out = t.status !== "new";
  const lastSent = kind => t.drafts.filter(d => d.kind === kind && d.state === "sent").pop(), linkSent = lastSent("payment_link");
  const linkWaits = problems.length ? "First settle the points above." : !kycDone && kycOn ? "Can be sent once the KYC documents are here." : "";
  const rate = `${t.needs_rate && !G.uid && t.status !== "recorded" && t.status !== "closed" ? `<form id="brate" class="row" style="margin-bottom:12px"><label for="brv" style="margin:0">Exchange rate: 1 ${esc(t.currency)} =</label><input type="text" inputmode="decimal" id="brv" value="${t.rate || ""}" style="width:110px" required><span>${esc(t.books_in)}</span><button type="submit" class="secondary">Save rate</button><span id="brmsg"></span></form>` : ""}`, byHand = `${t.giddh_ready ? '<details style="margin-top:12px"><summary>Enter an invoice made by hand</summary>' : ""}<p class="small muted">Create the invoice${t.billed_by ? ` in ${esc(t.billed_by)}` : ""} in Giddh, then enter it here.</p><form id="binv"><label for="bin">Invoice number</label><input type="text" id="bin" value="${esc(t.invoice.number)}" required><label for="biu">Link to the invoice</label><input type="text" id="biu" value="${esc(t.invoice.url)}" placeholder="https://">
          ${t.status === "paid" ? '<label style="font-weight:400"><input type="checkbox" id="bir" required> The invoice and the receipt entry are both in Giddh</label>' : ""}<div class="row" style="margin-top:12px"><button type="submit" class="${t.status === "paid" ? "" : "secondary"}">${t.status === "paid" ? "Mark as recorded" : "Save invoice"}</button><span id="bimsg"></span></div></form>${t.giddh_ready ? "</details>" : ""}`;
  const pay = t.old && open ? "" : t.payment ? billBox("Payment", "done", '<span class="badge green">✓ Received</span>', `<p style="margin:0">${esc((t.payment.amount / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 }))} ${esc(t.currency)} through ${esc(t.payment.gateway)} on ${dmy(t.payment.received_on)}${t.payment.reference ? `, reference ${esc(t.payment.reference)}` : ""}.<br><span class="small muted">Confirmed by ${esc(t.payment.by)}</span></p>`)
    : !open ? "" : !t.can_pay ? billLocked("Payment", t.invoice_first ? "after the invoice is sent" : "after the payment link is sent")
    : billBox("Payment", "now", `<button class="${t.reminder_due ? "" : "secondary "}bsmall" data-draft="reminder" ${t.email ? 'data-customer="1"' : ""}>Write reminder</button>`, `${t.status === "invoice_sent" ? `<label style="font-weight:400"><input type="checkbox" id="brem" ${t.no_reminders ? "" : "checked"}> Remind about this invoice until it is paid</label>` : ""}<form id="bpay"><div class="grid2">
            <div><label for="bpa">Amount received</label><input type="text" inputmode="decimal" id="bpa" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" required></div><div><label for="bpg">Received through</label><select id="bpg" required>${sel(O.gateways, "", "Choose")}</select></div>
            <div><label for="bpd">Date received</label><input type="date" id="bpd" required></div><div><label for="bpr">Payment reference</label><input type="text" id="bpr"></div></div>
            ${t.kyc_missing ? '<label style="font-weight:400"><input type="checkbox" id="bpk"> <strong>KYC is still missing.</strong> Record the payment without it</label>' : ""}
            <label style="font-weight:400"><input type="checkbox" id="bpc"> Record it even if the amount is different</label>
            ${t.giddh_ready ? '<label style="font-weight:400"><input type="checkbox" id="bpgi" checked> Also record it in Giddh: the invoice, if there is none yet, and the receipt</label>' : ""}<div class="row" style="margin-top:12px"><button type="submit">Confirm payment received</button><span id="bpmsg2"></span></div></form>`);
  const links = `${t.invoice.url ? ` <a href="${esc(t.invoice.url)}" target="_blank" rel="noopener">Open invoice</a>` : ""}${t.receipt && t.receipt.url ? ` · <a href="${esc(t.receipt.url)}" target="_blank" rel="noopener">Open receipt</a>` : ""}`;
  const papersReady = composer && ["invoice", "receipt"].includes(draft.kind) ? '<p class="muted">The email is ready on the right. Check it and send it.</p>' : "";
  const papers = t.status === "closed" || t.old && open ? "" : open && !t.invoice.number && !t.invoice_first && !billGiddhStuck(t) && !(t.can_pay && t.needs_rate) ? billLocked("Invoice and receipt", "after the payment")
    : open && t.invoice_first && !t.invoice.number && t.problems.length ? billLocked("Invoice", problems.length ? "after the points above are settled" : "after KYC")
    : billBox(t.invoice_first && open ? "Invoice" : "Invoice and receipt", t.status === "recorded" && !billToSend(t) ? "done" : "now", t.status === "recorded" && !billToSend(t) ? '<span class="badge green">✓ Sent to the client</span>' : "", `${billGiddh(t)}${rate}
      ${G.uid || t.status === "recorded" ? `<p style="margin:0">Invoice <strong>${esc(t.invoice.number)}</strong>${t.status === "recorded" ? " and its receipt are recorded." : " is in Giddh."}${links}</p>` : ""}${papersReady}
      <div class="row">${papersReady ? "" : open ? (t.invoice.number ? (t.problems.length ? "" : `<button class="${first ? "" : "secondary"}" ${first ? "data-main" : ""} data-draft="invoice">${t.status === "invoice_sent" ? "Send the invoice again" : "Write invoice email"}</button>`) : t.invoice_first && t.giddh_ready ? '<button data-main data-giddh="invoice">Create invoice in Giddh</button>' : "")
        : t.status !== "recorded" || !t.invoice.number ? "" : !t.invoice_emailed || !t.receipt ? `<button class="${t.invoice_emailed ? "secondary" : ""}" data-main data-draft="invoice">${t.invoice_emailed ? "Email the invoice again" : `Write the email with the invoice${t.receipt_due ? " and receipt" : ""}`}</button>`
        : t.receipt_due ? '<button data-main data-draft="receipt">Write receipt email</button>' : '<button class="secondary" data-draft="invoice">Email the invoice and receipt again</button>'}</div>
      ${G.uid || t.status === "recorded" || open && !t.invoice_first ? "" : byHand}`);
  $app.innerHTML = `<a href="#/billing" class="small">← Billing</a>
    <div class="row bhead"><h1>${esc(t.customer || t.company || "Billing request")}</h1>${billBadges(t)}<div class="spacer"></div>${open ? '<button class="secondary bsmall" id="bclose">Close without billing</button>' : `<button class="secondary bsmall" id="bundo">${{ recorded: "Undo: not recorded yet", paid: "Undo the payment", closed: "Open again" }[t.status]}</button>`}</div>
    <div class="bfacts"><span><strong>${esc(t.amount_text) || "No amount"}</strong></span><span>${t.billed_by ? `Billed by <strong>${esc(t.billed_by)}</strong>` : "Choose the country"}</span>${t.company && t.customer ? `<span>${esc(t.company)}</span>` : ""}<span class="muted">from ${esc(t.sender || "unknown sender")}, ${esc(billWhen(t.received_at))}</span>${t.client_id ? `<a href="#/billing/client/${esc(t.client_id)}">Client's page</a>` : ""}${t.status === "closed" ? "" : `<span class="bnow">Next: <strong>${esc(billNext(t) || "nothing, all done")}</strong></span>`}</div>
    ${t.status === "closed" ? "" : billSteps(t)}
    <div id="bmsg"></div>
    <div class="bsplit"><div class="bmain">
    ${unclear.map(d => `<div class="error"><strong>The ${BILL_KINDS[d.kind].toLowerCase()} email to ${esc(d.to)} may have been sent.</strong> ${esc(d.error || "")} Look in the Sent folder of ${esc(t.send_from || "the mailbox")}, then tell us:
      <div class="row" style="margin-top:8px"><button class="secondary" data-settle="${esc(d.id)}" data-out="1">It was sent</button><button class="secondary" data-settle="${esc(d.id)}" data-out="">It was not sent</button></div></div>`).join("")}
    ${t.new_reply ? `<div class="info row"><span>A new email arrived in this conversation. Read it, it may change something.${t.problems.filter(p => p.code === "reply").map(p => p.text.includes("mentions") ? ` <strong>${esc(p.text.slice(p.text.indexOf("It mentions")))}</strong>` : "").join("")}</span><div class="spacer"></div><button class="secondary" id="bseen">Mark as read</button></div>` : ""}
    ${open && t.old ? `<div class="panel"><h2>Old email: was it already billed?</h2><p style="margin-top:0">${t.billed_hint ? "<strong>Our own reply in this conversation mentions an invoice or a payment, so it probably was.</strong> " : ""}Nothing is created in Giddh and nothing is sent when you save it as already billed.</p>
      <form id="bbefore"><div class="grid2"><div><label for="bbn">Invoice number in Giddh</label><input type="text" id="bbn" value="${esc(t.invoice.number)}" required></div><div><label for="bbg">Paid through</label><select id="bbg" required>${sel(O.gateways, "", "Choose")}</select></div>
        <div><label for="bbd">Payment date</label><input type="date" id="bbd" required></div></div><div class="row" style="margin-top:12px"><button type="submit">Already billed</button><button type="button" class="secondary" id="bstill">It still has to be billed</button><span id="bbmsg"></span></div></form></div>` : ""}
    ${open && !t.old && t.maybe_same ? `<div class="error"><strong>Is this the same request again?</strong> This client already has a request for the same amount. <a href="#/billing/request/${esc(t.maybe_same)}">Open the other one</a> and compare. 
      <div class="row" style="margin-top:8px"><button class="secondary" id="bsep">It is a separate order</button><button class="secondary" id="bsameclose">Same request, close this one</button></div></div>` : ""}
    ${open && !t.old && t.problems.some(p => p.code === "who_bills") ? `<div class="panel"><h2>Who bills this client?</h2><p style="margin-top:0">${esc(t.own_name)} keeps its books in ${esc(t.books_in)}, but the client pays in ${esc(t.currency)}.</p>
      <div class="row"><button class="secondary" data-who="own">${esc(t.own_name)}, invoice in ${esc(t.currency)}</button>${t.currency === "USD" ? `<button class="secondary" data-who="INTL">${esc(t.usd_name)}, in USD</button>` : ""}</div></div>` : ""}
    ${open && !t.old ? problems.filter(p => !["duplicate", "who_bills", "reply"].includes(p.code)).map(p => `<div class="check no"><span class="mark">✗</span><div>${esc(p.text)}</div></div>`).join("") : ""}
    ${open && t.billed_as ? `<p class="small muted">Billed by ${esc(t.billed_by)}, chosen by a person. <a href="#" id="bwhoagain">${t.billed_as === "own" && t.currency === "USD" ? `Let ${esc(t.usd_name)} bill instead` : t.billed_as === "INTL" ? `Let ${esc(t.own_name)} bill instead` : ""}</a></p>` : ""}
    ${open && !t.old ? billBox("KYC", kycDone ? "done" : "now", billKycSwitch(t, asked), kycDone ? "" : `<p class="muted">${t.kyc_docs ? "An email with attachments came in after you asked. Open it in Gmail and check the documents." : asked ? "The client was asked for the KYC documents. The payment link can go out once they are here." : kycOn ? "The KYC email is ready on the right. Check it and send it." : "Turn this on to ask the client for the KYC documents. KYC is needed once for each client."}</p>
      <div class="row"><button class="${t.kyc_docs ? "" : "secondary"}" data-kyc="received">Documents received</button>${asked ? `<button class="secondary" data-draft="kyc_request" ${t.email ? 'data-customer="1"' : ""}>Ask again</button>` : ""}</div>`) : ""}
    ${open && !t.old ? billBox("Payment link", out ? "done" : "now", out ? `<span class="badge green">✓ ${linkSent ? "Sent" : "Sent with the invoice"}</span>` : "", out ? `<p class="muted">${linkSent ? `Sent ${esc(billWhen(linkSent.sent_at))} to ${esc(linkSent.to)}.` : ""} ${t.link ? `<a href="${esc(t.link)}" target="_blank" rel="noopener">${esc(t.link)}</a>` : ""}</p>${t.status === "link_sent" && !first ? '<div class="row"><button class="secondary" data-draft="payment_link">Send the link again</button></div>' : ""}`
      : `<label for="bqlink" class="sr">Payment link</label><input type="text" id="bqlink" placeholder="Paste the ${t.country === "India" ? "Razorpay" : "Stripe or PayPal"} link${t.amount_text ? ` for ${esc(t.amount_text)}` : ""}: https://" value="${esc(t.link || "")}">
        <p class="small muted">${t.invoice_first ? "This customer needs the invoice before paying, so the link goes out in the invoice email." : "Links saved in Settings are filled in by themselves."}</p>
        <div class="row">${t.invoice_first ? '<button class="secondary" id="bqsave">Save link</button>' : `<button data-main data-draft="payment_link" ${linkWaits ? "disabled" : ""}>Write payment link email</button>${linkWaits ? `<span class="muted">${linkWaits}</span>` : ""}`}</div>`) : ""}
    ${t.invoice_first ? papers + pay : pay + papers}
    <details class="panel bfold" ${editDetails ? "open" : ""}><summary><strong>Details</strong> <span class="muted">${esc([t.company || t.customer, t.country, t.description].filter(Boolean).join(" · "))}</span></summary><form id="bdetails">
        <div class="grid2">${field("customer", "Customer")}${field("company", "Company")}${field("email", "Customer's email")}
          <div><label for="bf-country">Country${t.unverified.includes("country") ? ' <span class="badge amber">Please check</span>' : ""}</label><select id="bf-country" data-k="country" ${open ? "" : "disabled"}>${sel(O.countries, t.country, "Choose")}</select></div>
          <div><label for="bf-currency">Currency${t.unverified.includes("currency") ? ' <span class="badge amber">Please check</span>' : ""}</label><select id="bf-currency" data-k="currency" ${open ? "" : "disabled"}>${sel(O.currencies, t.currency, "Choose")}</select></div>
          <div><label for="bf-amount">Amount to be paid${t.unverified.includes("amount") ? ' <span class="badge amber">Please check</span>' : ""}</label><input type="text" inputmode="decimal" id="bf-amount" data-k="amount" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" ${open ? "" : "disabled"}></div>
          ${field("description", "For")}${field("gstin", "GSTIN")}${t.country === "India" ? `<div><label for="bf-state">State</label><select id="bf-state" data-k="state" ${open ? "" : "disabled"}>${sel(O.states, t.state, "Choose")}</select></div>` : ""}</div>
        ${field("address", "Billing address")}${field("link", "Payment link", 'placeholder="https://"')}
        <label style="font-weight:400"><input type="checkbox" id="bf-first" ${t.invoice_first ? "checked" : ""} ${open ? "" : "disabled"}> The customer needs the invoice before paying</label>
        ${open ? `<div class="row" style="margin-top:12px"><button type="submit">${t.unverified.length ? "Confirm and save" : "Save details"}</button><span id="bfmsg"></span></div>` : ""}</form></details>
    <details class="panel bfold"><summary>History (${t.history.length})</summary><ul class="small">${t.history.slice().reverse().map(h => `<li>${esc(billWhen(h.at))} · ${esc(h.by)}: ${esc(h.what)}</li>`).join("")}</ul></details>
    </div><aside class="bside ${composer ? "writing" : ""}" aria-label="Emails">${composer ? `<div class="panel" id="bdraft"><div class="row"><h2>${draft.kind === "invoice" && t.receipt && t.receipt.url ? "Invoice and receipt" : BILL_KINDS[draft.kind]} email</h2><div class="spacer"></div><button class="blinkbtn" data-discard="${esc(draft.id)}">Discard</button></div>${draft.state === "failed" ? `<div class="error">This email was not sent. ${esc(draft.error || "")}</div>` : ""}
      <div class="bto"><label for="bdto">To</label><input type="text" id="bdto" value="${esc(draft.to)}"><label for="bdcc">Cc</label><input type="text" id="bdcc" value="${esc(draft.cc)}"></div>
      ${t.email && !draft.to.split(", ").includes(t.email.toLowerCase()) ? `<div class="row small" style="margin-top:8px"><span class="muted">This goes to the person who asked for it.</span><button class="secondary" data-draft="${draft.kind}" data-customer="1">Write to ${esc(t.email)} instead</button></div>` : ""}
      <label for="bdbody" class="sr">Message</label><textarea id="bdbody" rows="15">${esc(draft.body)}</textarea>
      ${billFiles(t, draft)}
      <div class="row" style="margin-top:12px">${t.send_from ? `<button data-send="send">Send from ${esc(t.send_from)}</button>` : ""}<button class="secondary" id="bcopy">Copy message</button><button class="secondary" data-send="sent-by-hand">I sent it myself</button><span id="bdmsg"></span></div>
      ${t.send_from ? '<p class="small muted">It goes out as a reply in the same email conversation.</p>' : '<p class="small muted">This request did not come from a connected mailbox. Copy the message, send it from your email, then click "I sent it myself".</p>'}</div>` : ""}
    <div class="panel"><h2>Email conversation</h2>${t.messages.map((m, i) => `<details ${i === t.messages.length - 1 ? "open" : ""}><summary>${m.own ? "We wrote" : esc(m.from || "Pasted request")} · ${esc(billWhen(m.date))}</summary>${m.files ? `<p class="small"><span class="badge grey">${m.files} attachment${m.files === 1 ? "" : "s"}</span> Open the email in Gmail to see ${m.files === 1 ? "it" : "them"}.</p>` : ""}${m.url ? `<p class="small"><a href="${esc(m.url)}" target="_blank" rel="noopener">Open in Gmail</a></p>` : ""}<pre class="bmail">${esc(m.text)}</pre></details>`).reverse().join("")}
      <p class="small muted">Details ${t.read_by === "ai" ? "read by AI and checked against this text" : "read from labelled lines, without AI"}.</p></div>
    ${log.length ? `<div class="panel"><h2>Emails sent from here</h2>${log.map(d => `<details><summary>${BILL_KINDS[d.kind]} to ${esc(d.to)} · ${d.state === "sending" ? "sending now" : esc(billWhen(d.sent_at))} · ${esc(d.sent_by || "")}</summary><pre class="bmail">${esc(d.body)}</pre></details>`).join("")}</div>` : ""}</aside></div>`;
  bindBillTicket(t);
}

const billBox = (title, state, right, body) => `<section class="panel bbox ${state}" aria-label="${title}"><div class="row"><h2>${title}</h2><div class="spacer"></div>${right}</div>${body}</section>`;
// A step whose turn has not come: named, so that people see what follows, but closed.
const billLocked = (name, when) => `<div class="panel block"><strong>${name}</strong> <span class="muted">${when}</span></div>`;
// Where the request is, from the first check to the receipt.
function billSteps(t) {
  const kyc = t.kyc.status !== "missing", out = t.status !== "new", inv = !!t.invoice.number, paid = !!t.payment || t.status === "recorded", rec = t.status === "recorded", all = rec && !billToSend(t);
  const list = t.invoice_first ? [["KYC", kyc], ["Invoice sent", t.status === "invoice_sent" || paid && inv], ["Payment", paid], ["Recorded in Giddh", rec], ["Receipt sent", all]] : [["KYC", kyc], ["Payment link sent", out], ["Payment", paid], ["Recorded in Giddh", rec], ["Invoice and receipt sent", all]];
  const at = list.findIndex(x => !x[1]);
  return `<ol class="bsteps" aria-label="Progress">${list.map(([l, ok], i) => `<li class="${ok ? "done" : i === at ? "now" : ""}" ${i === at ? 'aria-current="step"' : ""}><span aria-hidden="true">${ok ? "✓" : i + 1}</span>${l}</li>`).join("")}</ol>`;
}
// One switch: on writes the KYC email. Once the documents are here it only says so.
function billKycSwitch(t, asked) {
  if (t.kyc.status === "received") return `<span class="badge green" title="${esc(billWhen(t.kyc.at))}, ${esc(t.kyc.by)}. Counts for every request of this client.">✓ KYC received</span><button class="blinkbtn" data-kyc="missing">Change</button>`;
  const on = t.kyc.status === "missing" && (asked || t.drafts.some(d => d.kind === "kyc_request" && ["draft", "failed", "sending"].includes(d.state)));
  return `${t.kyc.status === "waived" ? '<span class="badge amber">Continuing without KYC</span>' : ""}<label class="bswitch"><input type="checkbox" role="switch" id="bkyc" ${on ? "checked" : ""}><span class="btrack" aria-hidden="true"></span>Ask for KYC</label>`;
}
// The files that go with the email.
function billFiles(t, d) {
  const files = [d.kind === "invoice" && t.invoice.url && ["Invoice " + t.invoice.number, t.invoice.url], ["invoice", "receipt"].includes(d.kind) && t.receipt && t.receipt.url && ["Receipt " + t.receipt.number, t.receipt.url]].filter(x => x && x[1].includes("/billing/invoice/"));
  return files.length ? `<div class="bfiles"><span class="muted small">Attached</span>${files.map(([l, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(l)}.pdf</a>`).join("")}</div>` : "";
}

// What this app did in Giddh for the request, and what can be done next.
function billGiddh(t) {
  const G = t.giddh, box = (cls, text) => `<div class="${cls}">${text}</div>`, check = '<div class="row" style="margin-top:8px"><button class="secondary" data-giddh="recheck">Check in Giddh</button></div>';
  if (t.status === "closed" || t.status === "recorded") return "";
  if (G.state === "working") return box("info", "Giddh is being updated. Reload the page in a moment.");
  if (G.state === "unclear") return box("error", `<strong>Giddh gave no clear answer.</strong> ${esc(G.error || "")} Nothing is repeated until you check.${check}`);
  if (G.state === "wrong") return box("error", `${esc(G.error || "")}${check}`);
  const failed = G.state === "failed" ? box("error", `Not recorded in Giddh. ${esc(G.error || "")}`) : "";
  if (!t.giddh_ready) return failed;
  if (t.status === "paid") return failed + `<div class="row" style="margin-bottom:8px"><button data-giddh="record">${G.uid ? "Record the receipt in Giddh" : "Record the invoice and receipt in Giddh"}</button></div>`;
  return failed;
}

function bindBillTicket(t) {
  const $ = id => document.getElementById(id), base = `/api/billing/tickets/${t.id}`;
  const act = async (path, body, msg, btn, method = "POST") => {       // every answer is the whole request again
    if (btn) btn.disabled = true;
    try { await renderBillTicket(t.id, await api(base + path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) })); return true; }
    catch (e) { billError(msg || $("bmsg"), e); if (btn) btn.disabled = false; return false; }
  };
  const on = (sel, fn) => document.querySelectorAll(sel).forEach(b => b.onclick = () => fn(b));
  on("[data-kyc]", b => act("/kyc", { status: b.dataset.kyc }, null, b));
  if ($("bkyc")) $("bkyc").onchange = async ev => {
    const box = ev.target, draft = t.drafts.find(d => d.kind === "kyc_request" && ["draft", "failed"].includes(d.state));
    box.disabled = true;
    let ok = true;
    if (box.checked) ok = (t.kyc.status !== "waived" || await act("/kyc", { status: "missing" })) && await act("/drafts", { kind: "kyc_request", to_customer: !!t.email });
    else if (draft) ok = await act(`/drafts/${draft.id}`, null, null, null, "DELETE");
    else ok = confirm("The client was already asked for KYC. Continue without waiting for it?") && await act("/kyc", { status: "waived" });
    if (!ok && document.body.contains(box)) { box.checked = !box.checked; box.disabled = false; }
    if (ok && $("bdbody")) $("bdbody").focus({ preventScroll: true });
  };
  if ($("bqsave")) $("bqsave").onclick = ev => act("", details({ link: $("bqlink").value.trim() }), null, ev.target, "PUT");
  on("[data-discard]", b => act(`/drafts/${b.dataset.discard}`, null, null, b, "DELETE"));
  if ($("bsameclose")) $("bsameclose").onclick = () => act("/close", { reason: "The same request came twice" });
  on("[data-giddh]", b => { b.textContent = "Asking Giddh…"; const was = b.dataset.giddh; act("/giddh/" + was, {}, null, b).then(ok => { if (!ok) renderBillTicketButton(b, was); }); });
  on("[data-who]", b => act("/who-bills", { who: b.dataset.who }, null, b));
  if ($("bwhoagain")) $("bwhoagain").onclick = ev => { ev.preventDefault(); act("/who-bills", { who: t.billed_as === "own" ? "INTL" : "own" }); };
  if ($("bsep")) $("bsep").onclick = () => act("/separate");
  if ($("bstill")) $("bstill").onclick = () => act("/still-to-bill");
  if ($("bbefore")) { $("bbd").value = (t.received_at || "").slice(0, 10); $("bbefore").onsubmit = ev => { ev.preventDefault(); act("/already-billed", { number: $("bbn").value, gateway: $("bbg").value, received_on: $("bbd").value }, $("bbmsg"), ev.submitter); }; }
  if ($("brate")) $("brate").onsubmit = ev => { ev.preventDefault(); act("/rate", { rate: +$("brv").value.replace(",", ".") || 0 }, $("brmsg"), ev.submitter); };
  if ($("brem")) $("brem").onchange = ev => act("/reminders", { on: ev.target.checked });
  on("[data-settle]", b => act(`/settle/${b.dataset.settle}`, { went_out: !!b.dataset.out }, null, b));
  const details = more => { const f = { invoice_first: $("bf-first").checked }; document.querySelectorAll("#bdetails [data-k]").forEach(x => f[x.dataset.k] = x.value); return { ...f, ...more }; };
  on("[data-draft]", async b => {
    const typed = b.dataset.draft === "payment_link" && $("bqlink") ? $("bqlink").value.trim() : null;
    if (typed === "") { $("bqlink").focus(); return billError($("bmsg"), { message: "Add the payment link first. It must start with https://" }); }
    if (typed !== null && t.kyc.status === "missing" && !confirm("KYC has not been asked for. Send the payment link without KYC?")) return;
    if (typed !== null && typed !== t.link && !await act("", details({ link: typed }), null, b, "PUT")) return;
    if (typed !== null && t.kyc.status === "missing" && !await act("/kyc", { status: "waived" }, null, b)) return;
    if (await act("/drafts", { kind: b.dataset.draft, to_customer: !!b.dataset.customer }, null, b)) { const d = $("bdraft"); if (d) { if (innerWidth < 1100) d.scrollIntoView({ block: "start" }); $("bdbody").focus({ preventScroll: true }); } }
  });
  const d = t.drafts.find(x => x.state === "draft") || t.drafts.find(x => x.state === "failed");
  on("[data-send]", async b => {
    const all = document.querySelectorAll("[data-send]");
    all.forEach(x => x.disabled = true);
    if (b.dataset.send === "send") $("bdmsg").innerHTML = '<span class="spinner"></span>Sending…';
    if (!await act(`/drafts/${d.id}/${b.dataset.send}`, { to: $("bdto").value, cc: $("bdcc").value, body: $("bdbody").value }, $("bdmsg"))) all.forEach(x => x.disabled = false);
  });
  if ($("bcopy")) $("bcopy").onclick = async () => { try { await navigator.clipboard.writeText($("bdbody").value); $("bdmsg").textContent = "Copied"; } catch (e) { $("bdbody").select(); $("bdmsg").textContent = "Press Ctrl+C to copy"; } };
  if ($("bseen")) $("bseen").onclick = () => act("/seen");
  if ($("bundo")) $("bundo").onclick = () => { if (confirm(t.giddh.uid ? "Take the last step back here? The entries in Giddh stay as they are." : "Take the last step back?")) act("/undo"); };
  if ($("bclose")) $("bclose").onclick = () => { const reason = prompt("Why is this request not billed?"); if (reason && reason.trim()) act("/close", { reason }); };
  $("bdetails").onsubmit = ev => {
    ev.preventDefault();
    act("", details(), $("bfmsg"), ev.submitter, "PUT");
  };
  if ($("binv")) $("binv").onsubmit = ev => { ev.preventDefault(); act("/invoice", { number: $("bin").value, url: $("biu").value, recorded: !!$("bir") && $("bir").checked }, $("bimsg"), ev.submitter); };
  if ($("bpay")) {
    const n = new Date();
    $("bpd").value = `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
    $("bpay").onsubmit = ev => { ev.preventDefault(); act("/payment", { amount: $("bpa").value, gateway: $("bpg").value, reference: $("bpr").value, received_on: $("bpd").value, confirm: $("bpc").checked, no_kyc: !!$("bpk") && $("bpk").checked, giddh: !!$("bpgi") && $("bpgi").checked }, $("bpmsg2"), ev.submitter); };
  }
}

const renderBillTicketButton = (b, was) => { b.textContent = { invoice: "Create invoice in Giddh", record: "Record in Giddh", recheck: "Check in Giddh" }[was]; };

// ------------------------------------------------------------------ settings (administrators)
const BILL_WHERE = { IN: "India", UK: "United Kingdom", UAE: "United Arab Emirates", INTL: "All other countries" };
const billCurrencies = (v, none) => (none ? `<option value="">${none}</option>` : "") + BILL.options.currencies.map(c => `<option ${c === v ? "selected" : ""}>${c}</option>`).join("");
// viaSocket's connect page may end anywhere, so the app asks viaSocket whether a mailbox was connected.
const billConnecting = () => Date.now() - (+localStorage.getItem("billConnect") || 0) < 20 * 60000;
async function billFindMailbox() {
  const waited = billConnecting() && !location.hash.split("/")[3], box = document.getElementById("bboxmsg");
  localStorage.removeItem("billConnect");
  if (waited) box.innerHTML = '<p class="muted" style="margin:12px 0 0">Checking the mailbox connection…</p>';
  let r = {};
  for (let i = 0; i < (waited ? 4 : 1); i++) {
    if (i) await new Promise(ok => setTimeout(ok, 3000));
    if (!document.body.contains(box)) return;
    try { r = await jpost("/api/billing/mailboxes/find"); } catch (e) { r = { found: [], error: e.message }; }
    if (r.error || r.found.length) break;
  }
  if (!document.body.contains(box) || r.error === "signin") return;
  if (r.found.length) { if (location.hash === "#/billing/settings/connected") renderBillSettings(); else location.hash = "#/billing/settings/connected"; }
  else if (r.error) box.innerHTML = `<div class="error" role="alert" style="margin-top:12px">${esc(r.error)}</div>`;
  else if (r.half) box.innerHTML = '<div class="error" role="alert" style="margin-top:12px">A mailbox sign-in was started but its last step was not finished. Click Connect a mailbox again and go through every step.</div>';
  else if (waited && !document.querySelector("[data-drop]")) box.innerHTML = '<div class="error" role="alert" style="margin-top:12px">viaSocket has no finished mailbox connection. Click Connect a mailbox again and allow every permission on Google\'s page.</div>';
  else box.innerHTML = "";
}

let billUnsaved = false;                                   // something typed in the settings is not saved yet
window.addEventListener("beforeunload", ev => { if (billUnsaved && document.getElementById("bset")) ev.preventDefault(); });

let billWait = null;                                       // the timer that watches for a Giddh sign-in made in another window

async function renderBillSettings() {
  clearInterval(billWait);
  let s, d;
  try { [s, d, BILL.options] = await Promise.all([api("/api/billing/settings"), api("/api/billing"), api("/api/billing/options")]); } catch (e) { billError($app, e); return; }
  const note = { connected: '<div class="info">The mailbox is connected.</div>', failed: '<div class="error">The mailbox was not connected. Try again.</div>', giddh: '<div class="info">The Giddh account is connected.</div>', "giddh-failed": '<div class="error">Giddh was not connected. Try again.</div>', cancelled: '<div class="info">Connecting was cancelled.</div>' }[location.hash.split("/")[3]] || "";
  const linkRow = x => `<tr class="blink"><td><select data-l="entity" aria-label="Company">${Object.keys(BILL_WHERE).map(k => `<option value="${k}" ${x.entity === k ? "selected" : ""}>${esc(s.companies[k].name)}</option>`).join("")}</select></td><td><select data-l="currency" aria-label="Currency">${billCurrencies(x.currency)}</select></td>
    <td><input type="text" inputmode="decimal" data-l="amount" aria-label="Amount" value="${esc(x.amount)}"></td><td style="width:50%"><input type="text" data-l="url" aria-label="Payment link" placeholder="https://" value="${esc(x.url)}"></td><td><button type="button" class="secondary" data-dropl>Remove</button></td></tr>`;
  $app.innerHTML = `<a href="#/billing">← Billing</a><h1>Billing settings</h1>${note}<div id="bsmsg"></div>
    <h2 style="margin-top:20px">Companies</h2><p class="muted" style="margin-top:0">The client's country decides which company bills. Each company has its own Giddh, and is saved on its own.</p>
    ${Object.keys(BILL_WHERE).map(k => `<section class="panel bco" id="bco-${k}" data-co="${k}" aria-label="${esc(BILL_WHERE[k])}"></section>`).join("")}
    <h2 style="margin-top:28px">Email and payment links</h2>
    <div class="panel"><h2>Mailboxes</h2>${d.mailboxes.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Address</th><th>Last checked</th><th></th></tr></thead><tbody>${d.mailboxes.map(b => `<tr><td>${esc(b.email)}</td><td class="wrap">${b.error ? `<span class="neg">${esc(b.error)}</span>` : esc(billWhen(b.checked_to)) || "Not yet"}</td><td><button class="secondary" data-drop="${esc(b.email)}">Stop reading</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">None connected.</p>'}
      ${d.can_connect ? '<div class="row" style="margin-top:12px"><button id="bconn">Connect a mailbox</button><span class="small muted">You sign in on Google\'s page. This app can then read the mail and reply, nothing else.</span></div><div id="bboxmsg"></div>' : '<p class="small muted">To connect a mailbox, set the VIASOCKET_* values on the server.</p>'}
      ${d.mailboxes.length ? '<div class="row" style="margin-top:14px"><label for="bold" style="margin:0">Also read older mail, from</label><input type="date" id="bold" style="width:auto"><button class="secondary" id="boldgo">Read older mail</button></div>' : ""}</div>
    <form id="bset"><div class="panel"><h2>Sales team</h2><label for="bsend">Email addresses, one per line</label><textarea id="bsend" rows="5" placeholder="name@company.com, or @company.com for everyone">${esc(s.senders.join("\n"))}</textarea><p class="small muted">Only emails from these addresses become requests. When this is empty, any email that asks for a payment link or an invoice does.</p>
        <label for="bstart">Read a new mailbox from</label><input type="date" id="bstart" value="${esc(s.start_from)}" style="width:auto"><p class="small muted">Without a date, a new mailbox is read from two days back.</p><div class="row"><button type="submit">Save sales team</button><span data-bsaid></span></div></div>
      <div class="panel"><h2>Saved payment links</h2><p class="small muted" style="margin-top:0">A link is filled in when the company, currency and amount all match.</p><div style="overflow-x:auto"><table class="blinks"><thead><tr><th>Company</th><th>Currency</th><th>Amount</th><th>Link</th><th></th></tr></thead><tbody id="blinks">${s.links.map(linkRow).join("")}</tbody></table></div><div class="row" style="margin-top:10px"><button type="button" class="secondary" id="baddl">Add a link</button><button type="submit">Save links</button><span data-bsaid></span></div></div>
      <div class="panel"><h2>Reminders</h2><label style="font-weight:400"><input type="checkbox" id="bauto" ${s.auto_reminders ? "checked" : ""}> Send reminders by themselves</label><p class="small muted">For invoices sent before the payment: after 5 days, then every 3 days, at most 5 times, Monday to Saturday between 10 am and 6 pm. They go to the customer, with the salesperson in copy. When this is off, a reminder is only suggested and a person sends it.</p><div class="row"><button type="submit">Save reminders</button><span data-bsaid></span></div></div></form>`;
  Object.keys(BILL_WHERE).forEach(k => billCompany(k, s.companies));
  if (d.can_connect) billFindMailbox();
  const $ = id => document.getElementById(id), msg = $("bsmsg");
  const drops = () => document.querySelectorAll("[data-dropl]").forEach(b => b.onclick = () => { b.closest("tr").remove(); changed(); });
  // Every Save button of this form saves all of it; until then each one says so, and closing or reloading the page asks first.
  const said = [...document.querySelectorAll("[data-bsaid]")], tell = text => said.forEach(x => { x.textContent = text; });
  const changed = () => { billUnsaved = true; tell("Not saved yet"); };
  billUnsaved = false;
  $("bset").addEventListener("input", changed);
  drops();
  $("baddl").onclick = () => { $("blinks").insertAdjacentHTML("beforeend", linkRow({ entity: "INTL", currency: "USD", amount: "", url: "" })); drops(); changed(); };
  document.querySelectorAll("[data-drop]").forEach(b => b.onclick = async () => { if (!confirm(`Stop reading ${b.dataset.drop}? Its requests stay here.`)) return; try { await api("/api/billing/mailboxes/" + encodeURIComponent(b.dataset.drop), { method: "DELETE" }); renderBillSettings(); } catch (e) { billError($("bboxmsg") || msg, e); } });
  if ($("bconn")) $("bconn").onclick = async () => { $("bconn").disabled = true; try { const { url } = await jpost("/api/billing/mailboxes"); localStorage.setItem("billConnect", Date.now()); location.href = url; } catch (e) { billError($("bboxmsg"), e); $("bconn").disabled = false; } };
  if ($("boldgo")) $("boldgo").onclick = async () => { if (!$("bold").value) { $("bold").focus(); return; } try { await jpost("/api/billing/sync", { since: $("bold").value }); location.hash = "#/billing"; } catch (e) { billError($("bboxmsg") || msg, e); } };
  $("bset").onsubmit = async ev => {
    ev.preventDefault();
    const body = { senders: $("bsend").value.split(/[\n,;]/), links: [...document.querySelectorAll(".blink")].map(r => Object.fromEntries([...r.querySelectorAll("[data-l]")].map(x => [x.dataset.l, x.value]))), auto_reminders: $("bauto").checked, start_from: $("bstart").value || null };
    const here = ev.submitter && ev.submitter.parentElement.querySelector("[data-bsaid]") || said[0];
    tell("");
    try { await api("/api/billing/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); billUnsaved = false; here.textContent = "Saved"; }
    catch (e) { billError(here, e); }
  };
}

// One company: its Giddh account, its company there, and the accounts to use. Saved on its own; nothing typed elsewhere is lost.
function billCompany(k, all, keep) {
  const box = document.getElementById("bco-" + k), c = all[k], g = (keep && keep.giddh) || c.giddh || {}, found = keep && keep.found, own = c.own_login, shared = all.shared && !all.shared.ended ? all.shared : null;
  const name = keep ? keep.name : c.name, currency = keep ? keep.currency : c.currency, ready = !c.missing.length;
  const step = (n, ok, title, inner) => `<div class="bstep"><span class="bnum ${ok ? "ok" : ""}" aria-hidden="true">${ok ? "✓" : n}</span><div class="bbody"><h3>${title}</h3>${inner}</div></div>`;
  box.innerHTML = `<div class="row"><h2 style="margin:0">${esc(BILL_WHERE[k])}</h2><div class="spacer"></div>${ready ? '<span class="badge green">Ready</span>' : `<span class="badge amber">${c.missing.length} step${c.missing.length === 1 ? "" : "s"} left</span>`}</div>
    ${ready ? "" : `<p class="small muted" style="margin:4px 0 0">Still to do: ${c.missing.map(esc).join(" · ")}</p>`}
    <div class="grid2" style="margin-top:6px"><div><label for="bn-${k}">Company name, as clients see it</label><input type="text" id="bn-${k}" data-c="name" value="${esc(name)}"></div><div><label for="bc-${k}">Bills in</label><select id="bc-${k}" data-c="currency">${billCurrencies(currency, "Any currency")}</select></div></div>
    ${step(1, c.connected, "Giddh account", `${own && !own.ended ? `<div class="row"><span class="badge green">Connected</span><span class="small">Its own account, by ${esc(own.by)} on ${esc(billWhen(own.at))}</span><button type="button" class="secondary" data-logout="${k}">Disconnect</button></div>`
      : `${own ? '<div class="error">The sign-in of this account has ended. Connect it again.</div>' : ""}${shared ? `<div class="row"><span class="badge green">Connected</span><span class="small">Uses the shared account, connected by ${esc(shared.by)} on ${esc(billWhen(shared.at))}</span></div>` : c.connected ? '<p class="small">Connected with a key from the server.</p>' : ""}
        <div class="row" style="margin-top:8px"><button type="button" class="${c.connected ? "secondary" : ""}" data-connect>${c.connected ? "This company has another Giddh account" : "Connect its Giddh account"}</button>${shared ? '<button type="button" class="secondary" data-logout="ALL">Disconnect the shared account</button>' : ""}</div>`}<div data-login></div>`)}
    ${step(2, !!g.company, "Company in Giddh", `<label for="bg-${k}" class="sr">Unique name</label><div class="row"><input type="text" id="bg-${k}" data-g="company" value="${esc(g.company || "")}" placeholder="Unique name, or the email address of the Giddh login" style="flex:1;width:auto;min-width:200px" ${c.connected ? "" : "disabled"}><button type="button" class="secondary" data-load ${c.connected ? "" : "disabled"}>Find</button></div>
      <div data-gsaid>${found ? `<p class="small"><strong>${esc(found.name)}</strong> · books in ${esc(found.currency)}${found.invoices_left == null ? "" : ` · ${esc(found.invoices_left)} invoices left in the plan`}</p>` : '<p class="small muted">With an email address you get a list to choose from. The unique name is in Giddh under Settings, Company profile.</p>'}</div>`)}
    ${step(3, !!g.income && Object.keys(g.accounts || {}).length > 0 && (k !== "IN" || !!g.tax), "Accounts to use", `<div class="grid2" data-gpick>${billGiddhPick(k, g, found)}</div>${found ? billGiddhHints(k, found) : g.company ? '<p class="small muted">Click "Find" to choose from this company\'s accounts.</p>' : ""}`)}
    <div class="row" style="margin-top:14px"><button type="button" data-save>Save ${esc(name)}</button><span data-saved></span></div>`;
  const at = q => box.querySelector(q), now = extra => ({ name: at('[data-c="name"]').value, currency: at('[data-c="currency"]').value, giddh: billGiddhRead(box), found, ...extra });
  at("[data-save]").onclick = async ev => {
    ev.target.disabled = true;
    try { const { found: f, ...body } = now(); const fresh = await api("/api/billing/companies/" + k, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); billCompany(k, fresh, { ...now(), currency: fresh[k].currency, name: fresh[k].name, giddh: fresh[k].giddh }); document.querySelector(`#bco-${k} [data-saved]`).textContent = "Saved"; }
    catch (e) { billError(at("[data-saved]"), e); ev.target.disabled = false; }
  };
  const load = async (id, btn) => {
    const out = at("[data-gsaid]");
    btn.disabled = true; out.innerHTML = '<p class="small"><span class="spinner"></span>Asking Giddh…</p>';
    try {
      if (id.includes("@")) {
        const list = await api(`/api/billing/giddh/${k}/companies?login=${encodeURIComponent(id)}`);
        out.innerHTML = list.length ? `<p class="small">Companies of this login:</p>${list.map(x => `<button type="button" class="secondary bpick" data-pick="${esc(x.unique)}"><strong>${esc(x.name)}</strong> <span class="small muted">${esc(x.unique)}</span></button>`).join("")}` : '<p class="small">This login has no companies.</p>';
        out.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => { at('[data-g="company"]').value = b.dataset.pick; load(b.dataset.pick, b); });
      } else { const f = await api(`/api/billing/giddh/${k}?company=${encodeURIComponent(id)}`); billCompany(k, all, now({ found: f })); return; }
    } catch (e) { billError(out, e); }
    btn.disabled = false;
  };
  at("[data-load]").onclick = ev => { const id = at('[data-g="company"]').value.trim(); if (id) load(id, ev.target); else at('[data-g="company"]').focus(); };
  at('[data-g="company"]').onkeydown = ev => { if (ev.key === "Enter") { ev.preventDefault(); at("[data-load]").click(); } };
  box.querySelectorAll("[data-make]").forEach(b => b.onclick = async () => {
    if (!confirm(`Create the account "${b.dataset.make}" under Bank Accounts in ${found.name}, in Giddh?`)) return;
    b.disabled = true;
    try { const f = await jpost(`/api/billing/giddh/${k}/account`, { company: at('[data-g="company"]').value.trim(), gateway: b.dataset.make }), g2 = billGiddhRead(box), made = f.money.find(m => m.name === b.dataset.make); if (made) g2.accounts[b.dataset.make] = made.unique; billCompany(k, all, now({ found: f, giddh: g2 })); }
    catch (e) { billError(at("[data-gsaid]"), e); b.disabled = false; }
  });
  box.querySelectorAll("[data-logout]").forEach(b => b.onclick = async () => { if (!confirm(b.dataset.logout === "ALL" ? "Disconnect the shared Giddh account? Every company that uses it is then without Giddh." : "Disconnect this Giddh account?")) return; try { await api("/api/billing/giddh-login/" + b.dataset.logout, { method: "DELETE" }); renderBillSettings(); } catch (e) { billError(document.getElementById("bsmsg"), e); } });
  if (at("[data-connect]")) at("[data-connect]").onclick = () => billConnect(k, all, now);
}

// Giddh's page skips the question when the browser is already signed in to Giddh, so another account needs another window.
function billConnect(k, all, now) {
  const box = document.querySelector(`#bco-${k} [data-login]`), name = document.getElementById("bn-" + k).value || all[k].name, none = !all.shared && !Object.keys(BILL_WHERE).some(x => all[x].own_login);
  if (box.innerHTML) { box.innerHTML = ""; clearInterval(billWait); return; }
  box.innerHTML = `<div class="bconnect"><p style="margin-top:0"><strong>Sign in to Giddh with ${esc(name)}'s account.</strong> Use a private window: in this one, Giddh may still be signed in to another account.</p>
    ${none ? '<label style="font-weight:400"><input type="checkbox" data-all> This login also opens my other companies</label>' : ""}
    <div class="row" style="margin:8px 0"><button type="button" data-copy>Copy the sign-in link</button><span data-copied class="small"></span></div>
    <ol class="small"><li>Open a private window (Ctrl+Shift+N in Chrome). For each company, close all private windows first.</li><li>Paste the link and sign in with this company's Giddh account.</li><li>When it says "Connected", come back here. This page notices by itself.</li></ol>
    <p class="small muted">You can also send the link to the person who has this Giddh account. It works once, for 30 minutes, and gives them no access to this dashboard.</p>
    <p class="small"><a href="#" data-here>I am signed out of Giddh: open it in this window</a></p></div>`;
  const at = q => box.querySelector(q), which = () => at("[data-all]") && at("[data-all]").checked ? "ALL" : k, before = JSON.stringify([all.shared, all[k].own_login]);
  at("[data-copy]").onclick = async ev => {
    ev.target.disabled = true;
    try {
      const url = (await jpost("/api/billing/giddh-login", { which: which(), link: true })).url;
      try { await navigator.clipboard.writeText(url); at("[data-copied]").textContent = "Copied. Waiting for the sign-in…"; }
      catch (e) { at("[data-copied]").innerHTML = `<input type="text" readonly aria-label="Sign-in link" value="${esc(url)}" onclick="this.select()">`; }
      clearInterval(billWait);
      billWait = setInterval(async () => {
        if (!document.body.contains(box)) { clearInterval(billWait); return; }
        try { const fresh = await api("/api/billing/companies"); if (JSON.stringify([fresh.shared, fresh[k].own_login]) !== before) { clearInterval(billWait); billCompany(k, fresh, now()); document.querySelector(`#bco-${k} [data-saved]`).textContent = "Giddh account connected"; if (fresh.shared) Object.keys(BILL_WHERE).filter(x => x !== k && !fresh[x].giddh.company).forEach(x => billCompany(x, fresh)); } } catch (e) { /* the next try */ }
      }, 3000);
    } catch (e) { billError(at("[data-copied]"), e); }
    ev.target.disabled = false;
  };
  at("[data-here]").onclick = async ev => { ev.preventDefault(); try { location.href = (await jpost("/api/billing/giddh-login", { which: which() })).url; } catch (e) { billError(at("[data-copied]"), e); } };
}

// What is missing in the Giddh company itself, with a way to get it.
function billGiddhHints(k, c) {
  const has = w => c.money.some(m => m.name.toLowerCase().replace(/[^a-z]/g, "").includes(w.toLowerCase().replace(/[^a-z]/g, ""))), want = (k === "IN" ? ["Razorpay"] : ["Stripe"]).concat("PayPal").filter(w => !has(w));
  return `${k === "IN" && !c.taxes.length ? '<div class="info small">This company has no GST yet. Add an 18% GST in Giddh under Settings, Taxes, then click "Find" again.</div>' : ""}
    ${want.length ? `<div class="row small" style="margin-top:8px"><span class="muted">Not in Giddh yet:</span>${want.map(w => `<button type="button" class="secondary" data-make="${w}">Create "${w}" in Giddh</button>`).join("")}</div>` : ""}`;
}

// The accounts and the tax of one company: lists once they are loaded from Giddh, what is saved until then.
function billGiddhPick(k, g, c) {
  const list = (rows, v, none) => { const all = rows || []; return `<option value="">${none}</option>` + (v && !all.some(x => x.unique === v) ? [{ unique: v, name: v }] : []).concat(all).map(x => `<option value="${esc(x.unique)}" data-name="${esc(x.name)}" data-rate="${esc(x.rate ?? "")}" ${x.unique === v ? "selected" : ""}>${esc(x.name)}</option>`).join(""); };
  const one = (key, label, rows, v, none) => `<div><label for="bg-${k}-${key}">${label}</label><select id="bg-${k}-${key}" data-g="${key}" ${c || v ? "" : "disabled"}>${list(rows, v, none)}</select></div>`;
  return one("income", "Income account for the invoices", c && c.income, g.income, "Choose") + one("tax", "Tax included in the amount", c && c.taxes, g.tax, "No tax").replace("<select ", `<select data-was="${esc(g.tax_rate || 0)}" `)
    + BILL.options.gateways.map(w => one("acc:" + w, w === "Other" ? "Other payments arrive in" : `${w} payments arrive in`, c && c.money, (g.accounts || {})[w], "Not used")).join("");
}
function billGiddhRead(box) {
  const at = q => box.querySelector(`[data-g="${q}"]`), opt = q => at(q).selectedOptions[0], tax = opt("tax");
  return { company: at("company").value.trim(), income: at("income").value, income_name: at("income").value ? opt("income").textContent : "", tax: at("tax").value,
    tax_rate: at("tax").value ? +(tax.dataset.rate || at("tax").dataset.was || 0) : 0, accounts: Object.fromEntries(BILL.options.gateways.map(w => [w, at("acc:" + w).value]).filter(x => x[1])) };
}
