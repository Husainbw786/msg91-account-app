/* Billing dashboard: requests from the sales team's emails, up to the recorded payment. Loaded before app.js and uses its helpers. */
"use strict";

const BILL = { filter: "todo", q: "", company: "", options: null };
const BILL_STATUS = { new: ["amber", "New"], link_sent: ["grey", "Link sent"], invoice_sent: ["amber", "Invoice sent, unpaid"], paid: ["green", "Paid"],
                      recorded: ["green", "Recorded"], closed: ["grey", "Closed"] };
const BILL_KINDS = { payment_link: "Payment link", kyc_request: "KYC request", invoice: "Invoice", reminder: "Payment reminder" };
const BILL_FILTERS = {
  todo: ["Needs action", t => billTodo(t)],
  old: ["Old emails", t => t.old && t.status !== "closed"],
  waiting: ["Waiting for payment", t => t.status === "link_sent" || t.status === "invoice_sent"],
  done: ["Recorded", t => t.status === "recorded"],
  all: ["All", () => true],
};
const billGiddhStuck = t => ["unclear", "wrong", "failed"].includes(t.giddh.state) && t.status !== "recorded" && t.status !== "closed";
function billTodo(t) {
  if (t.status === "closed" || t.old) return false;
  return t.status === "new" || t.status === "paid" || t.reminder_due || t.new_reply || t.unclear || billGiddhStuck(t) || (t.giddh.paid && billOpen(t)) || (t.status === "recorded" && !t.invoice_emailed);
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
  if (t.status === "new") return t.problems.length ? (t.problems[0].code === "kyc" ? (t.kyc_asked ? "Wait for the KYC documents" : "Ask for KYC") : "Complete the details") : "Send the payment link";
  if (t.reminder_due) return "Send a reminder";
  return { link_sent: "Wait for the payment", invoice_sent: "Wait for the payment", paid: "Record it in Giddh", recorded: t.invoice_emailed ? "" : "Send the invoice" }[t.status] || "";
}
function billBadges(t) {
  const [c, l] = BILL_STATUS[t.status];
  return `<span class="badge ${c}">${l}</span>${billOpen(t) && t.problems.some(p => p.code === "kyc") ? (t.kyc_docs ? ' <span class="badge amber">KYC documents received</span>' : t.kyc_asked ? ' <span class="badge grey">KYC asked for</span>' : ' <span class="badge red">KYC needed</span>') : ""}${t.old && billOpen(t) ? ' <span class="badge grey">Old email</span>' : ""}${t.problems.some(p => p.code === "duplicate") && !t.old ? ' <span class="badge red">Possible duplicate</span>' : ""}${!billOpen(t) && t.status !== "closed" && t.kyc_missing && t.payment && !t.before ? ' <span class="badge red">KYC missing</span>' : ""}${t.new_reply ? ' <span class="badge amber">New reply</span>' : ""}`;
}

function renderBilling() {
  const h = location.hash;
  if (!(ME.user.is_admin || ME.user.billing)) { $app.innerHTML = '<div class="error">You do not have access to billing. Ask an administrator to turn it on.</div>'; return; }
  const m = h.match(/^#\/billing\/request\/([\w-]+)/);
  const c = h.match(/^#\/billing\/client\/([\w-]+)/);
  if (c) return renderBillClient(c[1]);
  if (h.startsWith("#/billing/clients")) return renderBillClients();
  return m ? renderBillTicket(m[1]) : h.startsWith("#/billing/settings") ? renderBillSettings() : renderBillHome();
}

// ------------------------------------------------------------------ list
async function renderBillHome() {
  if (!document.getElementById("blist")) $app.innerHTML = '<p class="muted">Loading…</p>';
  let d;
  try { d = await api("/api/billing"); } catch (e) { billError($app, e); return; }
  if (!/^#\/billing\/?$/.test(location.hash)) return;
  const boxes = d.mailboxes, bad = boxes.filter(b => b.error);
  $app.innerHTML = `<div class="row"><div><h1>Billing</h1><p class="muted" style="margin:0">Payment link and invoice requests from the sales team.</p></div><div class="spacer"></div>
      <a class="btn secondary" href="#/billing/clients">Clients</a>${ME.user.is_admin ? '<a class="btn secondary" href="#/billing/settings">Settings</a>' : ""}
      <button class="secondary" id="bpaste">Add a request</button>${boxes.length ? `<button id="bsync" ${d.checking ? "disabled" : ""}>${d.checking ? "Checking email…" : "Check email now"}</button>` : ""}</div>
    <div id="bmsg" style="margin-top:12px"></div>
    ${!boxes.length ? `<div class="info">No mailbox is connected yet, so requests are not picked up by themselves. ${ME.user.is_admin ? '<a href="#/billing/settings">Connect a mailbox</a>, or click' : "Click"} "Add a request" and paste an email.</div>` : ""}
    ${bad.map(b => `<div class="error">${esc(b.email)} could not be read: ${esc(b.error)}</div>`).join("")}
    <div id="bform"></div>
    ${d.totals.length ? `<div class="panel"><h2>Payments by company</h2><div style="overflow-x:auto"><table><thead><tr><th>Company</th><th class="num">Waiting for payment</th><th class="num">Received this month</th></tr></thead><tbody>
      ${d.totals.map(x => `<tr><td>${esc(x.company)}</td><td class="num">${x.waiting_count ? `${esc(x.waiting)} <span class="muted small">(${x.waiting_count})</span>` : "–"}</td><td class="num">${x.received_count ? `${esc(x.received)} <span class="muted small">(${x.received_count})</span>` : "–"}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    <div class="panel"><div class="tabs" role="tablist">${Object.entries(BILL_FILTERS).map(([k, [l, f]]) => `<button type="button" role="tab" class="tab btab ${BILL.filter === k ? "active" : ""}" aria-selected="${BILL.filter === k}" data-f="${k}">${l} (${d.tickets.filter(f).length})</button>`).join("")}</div>
      <input type="text" id="bq" placeholder="Search customer, company, email or invoice number" aria-label="Search requests" value="${esc(BILL.q)}"><div class="row" style="margin:8px 0 12px"><label for="bco" class="small" style="margin:0">Company</label><select id="bco" style="width:auto"><option value="">All</option>${[...new Set(d.tickets.map(t => t.billed_by).filter(Boolean))].sort().map(c => `<option ${c === BILL.company ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div><div id="blist"></div></div>
    ${boxes.length ? `<p class="small muted">${boxes.map(b => `${esc(b.email)}: ${b.checked_to ? "checked " + esc(billWhen(b.checked_to)) : "not checked yet"}`).join(" · ")}</p>` : ""}
    ${d.skipped.length ? `<details class="panel"><summary>Emails that did not look like a request (${d.skipped.length})</summary><p class="small muted">If one of these is a request, add it with "Add a request".</p>
      <ul class="small">${d.skipped.map(s => `<li>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.subject || "(no subject)")}</a>` : esc(s.subject)} · ${esc(s.from)} · ${esc(billWhen(s.date))}${s.why ? ` · <span class="neg">${esc(s.why)}</span>` : ""}</li>`).join("")}</ul></details>` : ""}`;
  const list = () => {
    const q = BILL.q.trim().toLowerCase();
    const rows = d.tickets.filter(BILL_FILTERS[BILL.filter][1]).filter(t => !BILL.company || t.billed_by === BILL.company).filter(t => !q || [t.customer, t.company, t.email, t.subject, t.description, t.invoice.number].some(v => (v || "").toLowerCase().includes(q)));
    document.getElementById("blist").innerHTML = rows.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Customer</th><th>Received</th><th class="num">Amount</th><th>Billed by</th><th>Status</th><th>Next step</th></tr></thead><tbody>
      ${rows.map(t => `<tr><td class="wrap"><a href="#/billing/request/${esc(t.id)}">${esc(t.customer || t.company || t.subject || "Unnamed request")}</a><div class="small muted">${esc(t.customer && t.company ? t.company : t.email || "")}</div></td>
        <td class="small">${esc(billWhen(t.received_at))}</td><td class="num">${esc(t.amount_text) || '<span class="muted">Not found</span>'}</td><td class="wrap">${esc(t.billed_by) || '<span class="muted">Choose country</span>'}</td>
        <td>${billBadges(t)}</td><td class="wrap">${billNext(t)}</td></tr>`).join("")}</tbody></table></div>`
      : `<p class="muted">${q || BILL.company ? "No request matches." : BILL.filter === "todo" ? "Nothing needs action." : "No requests here yet."}</p>`;
  };
  list();
  document.querySelectorAll(".btab").forEach(b => b.onclick = () => { BILL.filter = b.dataset.f; document.querySelectorAll(".btab").forEach(x => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); }); list(); });
  document.getElementById("bq").oninput = ev => { BILL.q = ev.target.value; list(); };
  document.getElementById("bco").onchange = ev => { BILL.company = ev.target.value; list(); };
  document.getElementById("bpaste").onclick = billPaste;
  const go = document.getElementById("bsync");
  if (go) go.onclick = async () => { go.disabled = true; try { await jpost("/api/billing/sync", {}); renderBillHome(); } catch (e) { billError(document.getElementById("bmsg"), e); go.disabled = false; } };
  if (d.checking) pollTimer = setTimeout(() => { if (!document.getElementById("bpform") && document.activeElement.id !== "bq") renderBillHome(); }, 3000);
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
      if (r.ids.length > 1) { BILL.filter = "todo"; renderBillHome(); } else location.hash = "#/billing/request/" + r.id;     // several clients in one email: all are in the list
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
  $app.innerHTML = `<div class="row"><div><a href="#/billing">← Billing</a><h1>${esc(t.customer || t.company || "Billing request")}</h1><div class="muted small">${t.client_id ? `<a href="#/billing/client/${esc(t.client_id)}">Client's page</a> · ` : ""}${esc(t.subject || "")} · from ${esc(t.sender || "unknown sender")} · ${esc(billWhen(t.received_at))}</div></div>
      <div class="spacer"></div>${billBadges(t)}</div>
    <div class="tiles" style="margin-top:14px"><div class="tile"><div class="k">Amount</div><div class="v">${esc(t.amount_text) || "Not found"}</div></div>
      <div class="tile"><div class="k">Billed by</div><div class="v">${esc(t.billed_by) || "Choose the country"}</div></div>
      <div class="tile ${t.reminder_due || billTodo(t) ? "warn" : ""}"><div class="k">Next step</div><div class="v">${billNext(t) || "Nothing left to do"}</div></div></div>
    <div id="bmsg"></div>
    ${unclear.map(d => `<div class="error"><strong>The ${BILL_KINDS[d.kind].toLowerCase()} email to ${esc(d.to)} may have been sent.</strong> ${esc(d.error || "")} Look in the Sent folder of ${esc(t.send_from || "the mailbox")}, then tell us:
      <div class="row" style="margin-top:8px"><button class="secondary" data-settle="${esc(d.id)}" data-out="1">It was sent</button><button class="secondary" data-settle="${esc(d.id)}" data-out="">It was not sent</button></div></div>`).join("")}
    ${t.new_reply ? '<div class="info row"><span>A new email arrived in this conversation. Read it below, it may change something.${t.problems.filter(p => p.code === "reply").map(p => p.text.includes("mentions") ? ` <strong>${esc(p.text.slice(p.text.indexOf("It mentions")))}</strong>` : "").join("")}</span><div class="spacer"></div><button class="secondary" id="bseen">Mark as read</button></div>' : ""}
    ${open && t.old ? `<div class="panel"><h2>Old email: was it already billed?</h2><p style="margin-top:0">${t.billed_hint ? "<strong>Our own reply in this conversation mentions an invoice or a payment, so it probably was.</strong> " : ""}Nothing is created in Giddh and nothing is sent when you save it as already billed.</p>
      <form id="bbefore"><div class="grid2"><div><label for="bbn">Invoice number in Giddh</label><input type="text" id="bbn" value="${esc(t.invoice.number)}" required></div><div><label for="bbg">Paid through</label><select id="bbg" required>${sel(O.gateways, "", "Choose")}</select></div>
        <div><label for="bbd">Payment date</label><input type="date" id="bbd" required></div></div><div class="row" style="margin-top:12px"><button type="submit">Already billed</button><button type="button" class="secondary" id="bstill">It still has to be billed</button><span id="bbmsg"></span></div></form></div>` : ""}
    ${open && !t.old && t.maybe_same ? `<div class="error"><strong>Is this the same request again?</strong> This client already has a request for the same amount. <a href="#/billing/request/${esc(t.maybe_same)}">Open the other one</a> and compare. If it is the same, close this one.
      <div class="row" style="margin-top:8px"><button class="secondary" id="bsep">It is a separate order</button></div></div>` : ""}
    ${open && !t.old && t.problems.some(p => p.code === "who_bills") ? `<div class="panel"><h2>Who bills this client?</h2><p style="margin-top:0">${esc(t.own_name)} keeps its books in ${esc(t.books_in)}, but the client pays in ${esc(t.currency)}.</p>
      <div class="row"><button class="secondary" data-who="own">${esc(t.own_name)}, invoice in ${esc(t.currency)}</button>${t.currency === "USD" ? `<button class="secondary" data-who="INTL">${esc(t.usd_name)}, in USD</button>` : ""}</div></div>` : ""}
    ${open && t.billed_as ? `<p class="small muted">Billed by ${esc(t.billed_by)}, chosen by a person. <a href="#" id="bwhoagain">${t.billed_as === "own" && t.currency === "USD" ? `Let ${esc(t.usd_name)} bill instead` : t.billed_as === "INTL" ? `Let ${esc(t.own_name)} bill instead` : ""}</a></p>` : ""}
    ${open && !t.old ? `<div class="panel"><h2>Next</h2>
      ${t.problems.length ? `<p style="margin-top:0">Before a payment link or invoice can go out:</p>${t.problems.map(p => `<div class="check no"><span class="mark">✗</span><div>${esc(p.text)}</div></div>`).join("")}` : '<div class="check ok"><span class="mark">✓</span><div>The details are complete.</div></div>'}
      ${t.kyc_docs ? '<div class="info">An email with attachments came in after you asked for KYC. Open it in Gmail and check the documents. If they are right, click "KYC received".</div>' : ""}
      ${`<div class="row" style="margin-top:12px"><strong>KYC:</strong> ${{ received: `<span class="badge green">Received</span> <span class="small muted">${esc(billWhen(t.kyc.at))}, ${esc(t.kyc.by)}. Counts for every request of this client.</span>`, waived: `<span class="badge amber">Continued without it by ${esc(t.kyc.by)}</span>`, missing: '<span class="badge red">Not received</span>' }[t.kyc.status]}
        ${t.kyc.status === "missing" ? '<button class="secondary" data-kyc="received">KYC received</button><button class="secondary" data-kyc="waived">Continue without KYC</button>' : '<button class="secondary" data-kyc="missing">Change</button>'}</div>`}
      <div class="row" style="margin-top:14px"><button data-draft="payment_link" ${t.problems.length ? "disabled" : ""}>Write payment link email</button>
        ${t.kyc.status === "missing" ? `<button class="secondary" data-draft="kyc_request" ${t.email ? 'data-customer="1"' : ""}>${t.drafts.some(d => d.kind === "kyc_request" && d.state === "sent") ? "Ask for KYC again" : "Write KYC email"}</button>` : ""}
        <button class="secondary" data-draft="invoice" ${t.problems.length ? "disabled" : ""}>Write invoice email</button>
        ${t.status !== "new" ? `<button class="${t.reminder_due ? "" : "secondary"}" data-draft="reminder" ${t.email ? 'data-customer="1"' : ""}>Write reminder</button>` : ""}</div>
      ${t.status === "invoice_sent" ? `<label style="font-weight:400"><input type="checkbox" id="brem" ${t.no_reminders ? "" : "checked"}> Remind about this invoice until it is paid</label>` : ""}
      ${t.invoice_first ? '<p class="small muted">The customer asked for the invoice before paying.</p>' : ""}</div>` : ""}
    ${late && !draft ? `<div class="panel row"><span>${t.invoice_emailed ? "The invoice has been emailed." : "The invoice has not been emailed yet."}</span><div class="spacer"></div><button class="${t.invoice_emailed || !t.invoice.number ? "secondary" : ""}" data-draft="invoice" ${t.invoice.number ? "" : "disabled"}>${t.invoice_emailed ? "Email it again" : "Write invoice email"}</button></div>` : ""}
    ${draft && (open || late) ? `<div class="panel" id="bdraft"><h2>${BILL_KINDS[draft.kind]} email</h2>${draft.state === "failed" ? `<div class="error">This email was not sent. ${esc(draft.error || "")}</div>` : ""}
      <div class="grid2"><div><label for="bdto">To</label><input type="text" id="bdto" value="${esc(draft.to)}"></div><div><label for="bdcc">Cc</label><input type="text" id="bdcc" value="${esc(draft.cc)}"></div></div>
      ${t.email && !draft.to.split(", ").includes(t.email.toLowerCase()) ? `<div class="row small" style="margin-top:8px"><span class="muted">This goes to the person who asked for it.</span><button class="secondary" data-draft="${draft.kind}" data-customer="1">Write to ${esc(t.email)} instead</button></div>` : ""}
      <label for="bdbody">Message</label><textarea id="bdbody" rows="13">${esc(draft.body)}</textarea>
      <div class="row" style="margin-top:12px">${t.send_from ? `<button data-send="send">Send from ${esc(t.send_from)}</button>` : ""}<button class="secondary" id="bcopy">Copy message</button><button class="secondary" data-send="sent-by-hand">I sent it myself</button><span id="bdmsg"></span></div>
      ${t.send_from ? '<p class="small muted">It goes out as a reply in the same email conversation.</p>' : '<p class="small muted">This request did not come from a connected mailbox. Copy the message, send it from your email, then click "I sent it myself".</p>'}</div>` : ""}
    <div class="grid2"><div class="panel"><h2>Details</h2><form id="bdetails">
        <div class="grid2">${field("customer", "Customer")}${field("company", "Company")}${field("email", "Customer's email")}
          <div><label for="bf-country">Country${t.unverified.includes("country") ? ' <span class="badge amber">Please check</span>' : ""}</label><select id="bf-country" data-k="country" ${open ? "" : "disabled"}>${sel(O.countries, t.country, "Choose")}</select></div>
          <div><label for="bf-currency">Currency${t.unverified.includes("currency") ? ' <span class="badge amber">Please check</span>' : ""}</label><select id="bf-currency" data-k="currency" ${open ? "" : "disabled"}>${sel(O.currencies, t.currency, "Choose")}</select></div>
          <div><label for="bf-amount">Amount to be paid${t.unverified.includes("amount") ? ' <span class="badge amber">Please check</span>' : ""}</label><input type="text" inputmode="decimal" id="bf-amount" data-k="amount" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" ${open ? "" : "disabled"}></div>
          ${field("description", "For")}${field("gstin", "GSTIN")}${t.country === "India" ? `<div><label for="bf-state">State</label><select id="bf-state" data-k="state" ${open ? "" : "disabled"}>${sel(O.states, t.state, "Choose")}</select></div>` : ""}</div>
        ${field("address", "Billing address")}${field("link", "Payment link", 'placeholder="https://"')}
        <label style="font-weight:400"><input type="checkbox" id="bf-first" ${t.invoice_first ? "checked" : ""} ${open ? "" : "disabled"}> The customer needs the invoice before paying</label>
        ${open ? `<div class="row" style="margin-top:12px"><button type="submit">${t.unverified.length ? "Confirm and save" : "Save details"}</button><span id="bfmsg"></span></div>` : ""}</form></div>
      <div><div class="panel"><h2>Invoice in Giddh</h2>${t.needs_rate && !G.uid && t.status !== "recorded" && t.status !== "closed" ? `<form id="brate" class="row" style="margin-bottom:12px"><label for="brv" style="margin:0">Exchange rate: 1 ${esc(t.currency)} =</label><input type="text" inputmode="decimal" id="brv" value="${t.rate || ""}" style="width:110px" required><span>${esc(t.books_in)}</span><button type="submit" class="secondary">Save rate</button><span id="brmsg"></span></form>` : ""}${billGiddh(t)}${t.status === "recorded" || G.uid ? `<p style="margin:0">Invoice <strong>${esc(t.invoice.number)}</strong>${t.status === "recorded" ? " and its receipt are recorded." : " is in Giddh."}${t.invoice.url ? ` <a href="${esc(t.invoice.url)}" target="_blank" rel="noopener">Open invoice</a>` : ""}</p>` : t.status === "closed" ? '<p class="muted" style="margin:0">This request is closed.</p>' :
          `${t.giddh_ready ? '<details style="margin-top:12px"><summary>Enter an invoice made by hand</summary>' : ""}<p class="small muted">Create the invoice${t.billed_by ? ` in ${esc(t.billed_by)}` : ""} in Giddh, then enter it here.</p><form id="binv"><label for="bin">Invoice number</label><input type="text" id="bin" value="${esc(t.invoice.number)}" required><label for="biu">Link to the invoice</label><input type="text" id="biu" value="${esc(t.invoice.url)}" placeholder="https://">
          ${t.status === "paid" ? '<label style="font-weight:400"><input type="checkbox" id="bir" required> The invoice and the receipt entry are both in Giddh</label>' : ""}<div class="row" style="margin-top:12px"><button type="submit" class="${t.status === "paid" ? "" : "secondary"}">${t.status === "paid" ? "Mark as recorded" : "Save invoice"}</button><span id="bimsg"></span></div></form>${t.giddh_ready ? "</details>" : ""}`}</div>
        <div class="panel"><h2>Payment</h2>${t.payment ? `<p style="margin:0">${esc((t.payment.amount / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 }))} ${esc(t.currency)} through ${esc(t.payment.gateway)} on ${dmy(t.payment.received_on)}${t.payment.reference ? `, reference ${esc(t.payment.reference)}` : ""}.<br><span class="small muted">Confirmed by ${esc(t.payment.by)}</span></p>` : open ? `<form id="bpay"><div class="grid2">
            <div><label for="bpa">Amount received</label><input type="text" inputmode="decimal" id="bpa" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" required></div><div><label for="bpg">Received through</label><select id="bpg" required>${sel(O.gateways, "", "Choose")}</select></div>
            <div><label for="bpd">Date received</label><input type="date" id="bpd" required></div><div><label for="bpr">Payment reference</label><input type="text" id="bpr"></div></div>
            ${t.kyc_missing ? '<label style="font-weight:400"><input type="checkbox" id="bpk"> <strong>KYC is still missing.</strong> Record the payment without it</label>' : ""}
            <label style="font-weight:400"><input type="checkbox" id="bpc"> Record it even if the amount is different</label>
            ${t.giddh_ready ? '<label style="font-weight:400"><input type="checkbox" id="bpgi" checked> Also record it in Giddh: the invoice, if there is none yet, and the receipt</label>' : ""}<div class="row" style="margin-top:12px"><button type="submit" class="secondary">Confirm payment received</button><span id="bpmsg2"></span></div></form>` : '<p class="muted" style="margin:0">No payment.</p>'}</div></div></div>
    ${log.length ? `<div class="panel"><h2>Emails sent</h2>${log.map(d => `<details><summary>${BILL_KINDS[d.kind]} to ${esc(d.to)} · ${d.state === "sending" ? "sending now" : esc(billWhen(d.sent_at))} · ${esc(d.sent_by || "")}</summary><pre class="bmail">${esc(d.body)}</pre></details>`).join("")}</div>` : ""}
    <div class="panel"><h2>Email conversation</h2>${t.messages.map((m, i) => `<details ${i === t.messages.length - 1 ? "open" : ""}><summary>${m.own ? "We wrote" : esc(m.from || "Pasted request")} · ${esc(billWhen(m.date))}</summary>${m.files ? `<p class="small"><span class="badge grey">${m.files} attachment${m.files === 1 ? "" : "s"}</span> Open the email in Gmail to see ${m.files === 1 ? "it" : "them"}.</p>` : ""}${m.url ? `<p class="small"><a href="${esc(m.url)}" target="_blank" rel="noopener">Open in Gmail</a></p>` : ""}<pre class="bmail">${esc(m.text)}</pre></details>`).join("")}
      <p class="small muted">Details ${t.read_by === "ai" ? "read by AI and checked against this text" : "read from labelled lines, without AI"}.</p></div>
    <details class="panel"><summary>History (${t.history.length})</summary><ul class="small">${t.history.slice().reverse().map(h => `<li>${esc(billWhen(h.at))} · ${esc(h.by)}: ${esc(h.what)}</li>`).join("")}</ul></details>
    <div class="row">${open ? '<button class="secondary" id="bclose">Close without billing</button>' : `<button class="secondary" id="bundo">${{ recorded: "Undo: not recorded yet", paid: "Undo the payment", closed: "Open again" }[t.status]}</button>`}</div>`;
  bindBillTicket(t);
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
  return failed + (t.invoice.number ? "" : `<div class="row"><button class="${t.invoice_first ? "" : "secondary"}" data-giddh="invoice" ${t.problems.length ? "disabled" : ""}>Create invoice in Giddh</button></div><p class="small muted">Only needed when the customer wants the invoice before paying. Otherwise it is made when you confirm the payment.</p>`);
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
  on("[data-giddh]", b => { b.textContent = "Asking Giddh…"; const was = b.dataset.giddh; act("/giddh/" + was, {}, null, b).then(ok => { if (!ok) renderBillTicketButton(b, was); }); });
  on("[data-who]", b => act("/who-bills", { who: b.dataset.who }, null, b));
  if ($("bwhoagain")) $("bwhoagain").onclick = ev => { ev.preventDefault(); act("/who-bills", { who: t.billed_as === "own" ? "INTL" : "own" }); };
  if ($("bsep")) $("bsep").onclick = () => act("/separate");
  if ($("bstill")) $("bstill").onclick = () => act("/still-to-bill");
  if ($("bbefore")) { $("bbd").value = (t.received_at || "").slice(0, 10); $("bbefore").onsubmit = ev => { ev.preventDefault(); act("/already-billed", { number: $("bbn").value, gateway: $("bbg").value, received_on: $("bbd").value }, $("bbmsg"), ev.submitter); }; }
  if ($("brate")) $("brate").onsubmit = ev => { ev.preventDefault(); act("/rate", { rate: +$("brv").value.replace(",", ".") || 0 }, $("brmsg"), ev.submitter); };
  if ($("brem")) $("brem").onchange = ev => act("/reminders", { on: ev.target.checked });
  on("[data-settle]", b => act(`/settle/${b.dataset.settle}`, { went_out: !!b.dataset.out }, null, b));
  on("[data-draft]", async b => { if (await act("/drafts", { kind: b.dataset.draft, to_customer: !!b.dataset.customer }, null, b)) { const d = $("bdraft"); if (d) { d.scrollIntoView({ block: "start" }); $("bdbody").focus({ preventScroll: true }); } } });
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
    const f = { invoice_first: $("bf-first").checked };
    document.querySelectorAll("#bdetails [data-k]").forEach(x => f[x.dataset.k] = x.value);
    act("", f, $("bfmsg"), ev.submitter, "PUT");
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
async function renderBillSettings() {
  let s, d, O;
  try { [s, d, O] = await Promise.all([api("/api/billing/settings"), api("/api/billing"), api("/api/billing/options")]); BILL.options = O; } catch (e) { billError($app, e); return; }
  const said = { connected: '<div class="info">The mailbox is connected.</div>', failed: '<div class="error">The mailbox was not connected. Try again.</div>', giddh: '<div class="info">Giddh is connected. Now link each company below.</div>', "giddh-failed": '<div class="error">Giddh was not connected. Try again.</div>', cancelled: '<div class="info">Connecting was cancelled.</div>' }[location.hash.split("/")[3]] || "";
  const where = { IN: "India", UK: "United Kingdom", UAE: "United Arab Emirates", INTL: "All other countries" }, cur = (v, none) => (none ? `<option value="">${none}</option>` : "") + O.currencies.map(c => `<option ${c === v ? "selected" : ""}>${c}</option>`).join("");
  const linkRow = x => `<tr class="blink"><td><select data-l="entity" aria-label="Company">${Object.keys(where).map(k => `<option value="${k}" ${x.entity === k ? "selected" : ""}>${esc(s.entities[k].name)}</option>`).join("")}</select></td><td><select data-l="currency" aria-label="Currency">${cur(x.currency)}</select></td>
    <td><input type="text" inputmode="decimal" data-l="amount" aria-label="Amount" value="${esc(x.amount)}"></td><td style="width:50%"><input type="text" data-l="url" aria-label="Payment link" placeholder="https://" value="${esc(x.url)}"></td><td><button type="button" class="secondary" data-dropl>Remove</button></td></tr>`;
  $app.innerHTML = `<a href="#/billing">← Billing</a><h1>Billing settings</h1>${said}<div id="bsmsg"></div>
    <div class="panel"><h2>Mailboxes</h2>${d.mailboxes.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Address</th><th>Last checked</th><th></th></tr></thead><tbody>${d.mailboxes.map(b => `<tr><td>${esc(b.email)}</td><td class="wrap">${b.error ? `<span class="neg">${esc(b.error)}</span>` : esc(billWhen(b.checked_to)) || "Not yet"}</td><td><button class="secondary" data-drop="${esc(b.email)}">Stop reading</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">None connected.</p>'}
      ${d.can_connect ? '<div class="row" style="margin-top:12px"><button id="bconn">Connect a mailbox</button><span class="small muted">You sign in on Google\'s page. This app can then read the mail and reply, nothing else.</span></div>' : '<p class="small muted">To connect a mailbox, set the VIASOCKET_* values on the server.</p>'}
      ${d.mailboxes.length ? '<div class="row" style="margin-top:14px"><label for="bold" style="margin:0">Also read older mail, from</label><input type="date" id="bold" style="width:auto"><button class="secondary" id="boldgo">Read older mail</button></div>' : ""}</div>
    <form id="bset"><div class="panel"><h2>Companies</h2><div style="overflow-x:auto"><table><thead><tr><th>Customer's country</th><th>Billed by</th><th>Currency</th></tr></thead><tbody>${Object.keys(where).map(k => `<tr data-ent="${k}"><td>${where[k]}</td><td><input type="text" data-e="name" aria-label="Company for ${where[k]}" value="${esc(s.entities[k].name)}" required></td><td><select data-e="currency" aria-label="Currency for ${where[k]}">${cur(s.entities[k].currency, "Any")}</select></td></tr>`).join("")}</tbody></table></div></div>
      <div class="panel"><h2>Giddh</h2>${billGiddhLogin("ALL", s.giddh_signins.ALL, Object.values(s.giddh_ready).some(Boolean))}<p class="small muted">Link each company to its Giddh company. Find the unique name in Giddh under Settings, in the company profile. Then choose the accounts to use.</p>
        ${Object.keys(where).map(k => { const g = s.entities[k].giddh || {}; return `<details class="bgid" data-gid="${k}" ${g.company ? "" : "open"}><summary>${esc(s.entities[k].name)}: ${g.company ? `linked to ${esc(g.company)}${g.income ? "" : ", income account missing"}` : "not linked"}</summary>
          <label for="bg-${k}">Giddh company unique name</label><div class="row"><input type="text" id="bg-${k}" data-g="company" value="${esc(g.company || "")}" style="flex:1;width:auto"><button type="button" class="secondary" data-load="${k}" ${s.giddh_ready[k] ? "" : "disabled"}>Load accounts</button></div><div data-gsaid></div>
          <div class="grid2" data-gpick>${billGiddhPick(k, g, null)}</div>${s.giddh_signins.ALL || s.giddh_signins[k] ? `<div style="margin-top:12px">${billGiddhLogin(k, s.giddh_signins[k], true)}</div>` : ""}</details>`; }).join("")}</div>
      <div class="panel"><h2>Reminders</h2><label style="font-weight:400"><input type="checkbox" id="bauto" ${s.auto_reminders ? "checked" : ""}> Send reminders by themselves</label><p class="small muted">For invoices sent before the payment: after 5 days, then every 3 days, at most 5 times, Monday to Saturday between 10 am and 6 pm. They go to the customer, with the salesperson in copy. When this is off, a reminder is only suggested and a person sends it.</p></div>
      <div class="panel"><h2>Sales team</h2><label for="bsend">Email addresses, one per line</label><textarea id="bsend" rows="5" placeholder="name@company.com, or @company.com for everyone">${esc(s.senders.join("\n"))}</textarea><p class="small muted">Only emails from these addresses become requests. When this is empty, any email that asks for a payment link or an invoice does.</p>
        <label for="bstart">Read a new mailbox from</label><input type="date" id="bstart" value="${esc(s.start_from)}" style="width:auto"><p class="small muted">Without a date, a new mailbox is read from two days back.</p></div>
      <div class="panel"><h2>Saved payment links</h2><p class="small muted" style="margin-top:0">A link is filled in when the company, currency and amount all match.</p><div style="overflow-x:auto"><table class="blinks"><thead><tr><th>Company</th><th>Currency</th><th>Amount</th><th>Link</th><th></th></tr></thead><tbody id="blinks">${s.links.map(linkRow).join("")}</tbody></table></div><div style="margin-top:10px"><button type="button" class="secondary" id="baddl">Add a link</button></div></div>
      <div class="row"><button type="submit">Save settings</button><span id="bssaved"></span></div></form>`;
  const $ = id => document.getElementById(id), msg = $("bsmsg");
  const drops = () => document.querySelectorAll("[data-dropl]").forEach(b => b.onclick = () => b.closest("tr").remove());
  drops();
  $("baddl").onclick = () => { $("blinks").insertAdjacentHTML("beforeend", linkRow({ entity: "INTL", currency: "USD", amount: "", url: "" })); drops(); };
  document.querySelectorAll("[data-drop]").forEach(b => b.onclick = async () => { if (!confirm(`Stop reading ${b.dataset.drop}? Its requests stay here.`)) return; try { await api("/api/billing/mailboxes/" + encodeURIComponent(b.dataset.drop), { method: "DELETE" }); renderBillSettings(); } catch (e) { billError(msg, e); } });
  if ($("bconn")) $("bconn").onclick = async () => { $("bconn").disabled = true; try { location.href = (await jpost("/api/billing/mailboxes")).url; } catch (e) { billError(msg, e); $("bconn").disabled = false; } };
  if ($("boldgo")) $("boldgo").onclick = async () => { if (!$("bold").value) { $("bold").focus(); return; } try { await jpost("/api/billing/sync", { since: $("bold").value }); location.hash = "#/billing"; } catch (e) { billError(msg, e); } };
  document.querySelectorAll("[data-login]").forEach(b => b.onclick = async () => { b.disabled = true; try { location.href = (await jpost("/api/billing/giddh-login", { which: b.dataset.login })).url; } catch (e) { billError(msg, e); scrollTo(0, 0); b.disabled = false; } });
  document.querySelectorAll("[data-logout]").forEach(b => b.onclick = async () => { if (!confirm("Disconnect Giddh here? Invoices are then made by hand until it is connected again.")) return; try { await api("/api/billing/giddh-login/" + b.dataset.logout, { method: "DELETE" }); renderBillSettings(); } catch (e) { billError(msg, e); } });
  document.querySelectorAll("[data-load]").forEach(b => b.onclick = async () => {       // reads from Giddh; nothing is saved until "Save settings"
    const box = b.closest("[data-gid]"), k = b.dataset.load, out = box.querySelector("[data-gsaid]"), id = box.querySelector('[data-g="company"]').value.trim();
    if (!id) { box.querySelector('[data-g="company"]').focus(); return; }
    b.disabled = true; out.innerHTML = '<p class="small"><span class="spinner"></span>Asking Giddh…</p>';
    try {
      const c = await api(`/api/billing/giddh/${k}?company=${encodeURIComponent(id)}`);
      out.innerHTML = `<p class="small"><strong>${esc(c.name)}</strong> · books in ${esc(c.currency)}${c.invoices_left == null ? "" : ` · ${esc(c.invoices_left)} invoices left in the plan`}</p>`;
      box.querySelector("[data-gpick]").innerHTML = billGiddhPick(k, billGiddhRead(box), c);
    } catch (e) { billError(out, e); }
    b.disabled = false;
  });
  $("bset").onsubmit = async ev => {
    ev.preventDefault();
    const pick = (row, a) => Object.fromEntries([...row.querySelectorAll(`[data-${a}]`)].map(x => [x.dataset[a], x.value]));
    const body = { entities: Object.fromEntries([...document.querySelectorAll("[data-ent]")].map(r => [r.dataset.ent, { ...pick(r, "e"), giddh: billGiddhRead(document.querySelector(`[data-gid="${r.dataset.ent}"]`)) }])), senders: $("bsend").value.split(/[\n,;]/), links: [...document.querySelectorAll(".blink")].map(r => pick(r, "l")), auto_reminders: $("bauto").checked, start_from: $("bstart").value || null };
    $("bssaved").textContent = "";
    try { await api("/api/billing/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); msg.innerHTML = ""; $("bssaved").textContent = "Saved"; }
    catch (e) { billError($("bssaved"), e); }
  };
}

// Signing in to Giddh, for all companies at once or for one that has a login of its own.
function billGiddhLogin(which, c, ready) {
  if (c && !c.ended) return `<div class="row"><span class="badge green">Connected</span><span class="small">${which === "ALL" ? "Giddh" : "With its own Giddh login"}, by ${esc(c.by)} on ${esc(billWhen(c.at))}</span><button type="button" class="secondary" data-logout="${which}">Disconnect</button></div>`;
  if (which !== "ALL" && !c) return '<button type="button" class="secondary" data-login="' + which + '">Use another Giddh login for this company</button>';
  return `${c ? '<div class="error">The Giddh sign-in has ended. Connect again.</div>' : ""}<div class="row"><button type="button" data-login="${which}">Connect Giddh</button><span class="small muted">${ready && !c ? "Connected with a key from the server. " : ""}You sign in on Giddh's own page. One sign-in covers every company that login can open.</span></div>`;
}

// The accounts and the tax of one company: lists once they are loaded from Giddh, what is saved until then.
function billGiddhPick(k, g, c) {
  const list = (rows, v, none) => { const all = rows || []; return `<option value="">${none}</option>` + (v && !all.some(x => x.unique === v) ? [{ unique: v, name: v }] : []).concat(all).map(x => `<option value="${esc(x.unique)}" data-name="${esc(x.name)}" data-rate="${esc(x.rate ?? "")}" ${x.unique === v ? "selected" : ""}>${esc(x.name)}</option>`).join(""); };
  const one = (key, label, rows, v, none) => `<div><label for="bg-${k}-${key}">${label}</label><select id="bg-${k}-${key}" data-g="${key}">${list(rows, v, none)}</select></div>`;
  return one("income", "Income account for the invoices", c && c.income, g.income, "Choose") + one("tax", "Tax included in the amount", c && c.taxes, g.tax, "No tax").replace("<select ", `<select data-was="${esc(g.tax_rate || 0)}" `)
    + BILL.options.gateways.map(w => one("acc:" + w, `${w} money goes to`, c && c.money, (g.accounts || {})[w], "Not used")).join("");
}
function billGiddhRead(box) {
  const at = q => box.querySelector(`[data-g="${q}"]`), opt = q => at(q).selectedOptions[0], tax = opt("tax");
  return { company: at("company").value.trim(), income: at("income").value, income_name: at("income").value ? opt("income").textContent : "", tax: at("tax").value,
    tax_rate: at("tax").value ? +(tax.dataset.rate || at("tax").dataset.was || 0) : 0, accounts: Object.fromEntries(BILL.options.gateways.map(w => [w, at("acc:" + w).value]).filter(x => x[1])) };
}
