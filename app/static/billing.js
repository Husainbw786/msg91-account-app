/* Billing dashboard: requests from the sales team's emails, up to the recorded payment. Loaded before app.js and uses its helpers.
   Three levels: the companies (#/billing), one company's requests (#/billing/co/IN), one request (#/billing/request/<id>). */
"use strict";

const BILL = { filter: "todo", tab: "board", co: "", q: "", options: null };
const BILL_KINDS = {
  payment_link: "Payment link",
  kyc_request: "KYC request",
  invoice: "Invoice",
  receipt: "Receipt",
  reminder: "Payment reminder",
};
const BILL_PLACE = {
  IN: ["India", "Clients in India"],
  UK: ["UK", "Clients in the UK"],
  UAE: ["UAE", "Clients in the UAE"],
  INTL: ["", "Clients in all other countries"],
};
const billPlace = (c) => BILL_PLACE[c.id][0] || c.name; // the company for all other countries goes by its own name
const BILL_TAX = {
  India: "GSTIN",
  "United Kingdom": "VAT number",
  "United Arab Emirates": "Tax number (TRN)",
};
const BILL_FILTERS = {
  todo: ["Needs action", (t) => billTodo(t)],
  waiting: ["Waiting for payment", (t) => billStage(t) === "waiting"],
  done: ["Done", (t) => billStage(t) === "done"],
  old: ["Old emails", (t) => t.old && t.status !== "closed"],
  all: ["All", () => true],
};
// The customer wants the invoice before paying, and it has not gone out yet.
const billInvoiceFirst = (t) => t.invoice_first && ["new", "link_sent"].includes(t.status);
// Paid and in Giddh, but the client does not have the papers yet.
const billToSend = (t) => !t.invoice_emailed || t.receipt_due;
const billGiddhStuck = (t) =>
  ["unclear", "wrong", "failed"].includes(t.giddh.state) && t.status !== "recorded" && t.status !== "closed";
function billTodo(t) {
  if (t.status === "closed" || t.old) return false;
  return (
    t.status === "new" ||
    t.status === "paid" ||
    billInvoiceFirst(t) ||
    t.reminder_due ||
    t.new_reply ||
    t.unclear ||
    billGiddhStuck(t) ||
    (t.giddh.paid && billOpen(t)) ||
    (t.status === "recorded" && billToSend(t))
  );
}
const billWhen = (iso) =>
  iso
    ? new Date(iso + "Z").toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "";
const billOpen = (t) => ["new", "link_sent", "invoice_sent"].includes(t.status);
// What the browser says when the connection is gone differs from browser to browser.
const billLost = (e) => /failed to fetch|networkerror|load failed|network request failed/i.test(e.message);
const billWords = (e) =>
  billLost(e) ? "The server cannot be reached. Check your internet connection and try again." : e.message;
const billError = (el, e) => {
  if (e.message !== "signin") el.innerHTML = `<div class="error" role="alert">${esc(billWords(e))}</div>`;
};
// An action failed. When its page (hash) was left in the meantime, the next Billing page says so; other sections are not touched.
function billFail(el, e, hash, name) {
  if (e.message === "signin") return;
  if (location.hash.startsWith(hash) && el?.isConnected) return billError(el, e);
  (BILL.missed = BILL.missed || []).push(
    `<div class="error" role="alert"><a href="${esc(hash)}">${esc(name)}</a>: the last change was not saved. ${esc(billWords(e))}</div>`,
  );
  if (BILL.shown === location.hash) billShowMissed();
}
// Called when a page with a message line is ready.
function billShowMissed() {
  BILL.shown = location.hash;
  const box = document.querySelector("#bmsg, #bsmsg");
  if (!box || !BILL.missed) return;
  box.insertAdjacentHTML("beforeend", BILL.missed.join(""));
  BILL.missed = null;
}

// What a person has to do next, in one line.
function billNext(t) {
  const first = t.problems.length ? t.problems[0].code : "";
  if (t.old && billOpen(t)) return "Already billed?";
  if (t.unclear) return "Check the last email";
  if (t.status === "new" && first === "duplicate") return "Same request twice?";
  if (t.kyc_docs) return "Check the KYC documents";
  if (t.offered) return "Check the link in the reply";
  if (t.new_reply) return "Read the new reply";
  if (billGiddhStuck(t)) return "Check Giddh";
  if (t.giddh.paid && billOpen(t)) return "Giddh shows it paid: confirm it";
  if (t.status === "new" && ["who_bills", "sum"].includes(first))
    return { who_bills: "Choose who bills", sum: "Check the amount" }[first];
  if (billInvoiceFirst(t) && !first) return t.invoice.number ? "Send the invoice" : "Create the invoice";
  if (t.status === "new")
    return first
      ? first === "kyc"
        ? t.kyc_asked
          ? "Wait for the KYC documents"
          : "Ask for KYC"
        : "Complete the details"
      : "Send the payment link";
  if (t.reminder_due) return "Send a reminder";
  return (
    {
      link_sent: "Wait for the payment",
      invoice_sent: "Wait for the payment",
      paid: "Record it in Giddh",
      recorded: !billToSend(t)
        ? ""
        : t.invoice_emailed
          ? "Send the receipt"
          : t.receipt_due
            ? "Send the invoice and receipt"
            : "Send the invoice",
    }[t.status] || ""
  );
}

// Where a request stands. The same words on the board, in the lists and on the request itself; it follows from what has been done.
const BILL_STAGES = [
  ["new", "New", "Nothing new"],
  ["kyc", "KYC", "No documents to wait for"],
  ["ready", "Ready to send", "Nothing to send"],
  ["waiting", "Waiting for payment", "No open payments"],
  ["paid", "Paid", "No papers to send"],
];
const BILL_STAGE = {
  new: ["amber", "New"],
  kyc: ["amber", "KYC"],
  ready: ["amber", "Ready to send"],
  waiting: ["grey", "Waiting for payment"],
  paid: ["green", "Paid"],
  done: ["green", "Done"],
  "": ["grey", "Closed"],
};
function billStage(t) {
  if (t.status === "closed") return "";
  if (t.status === "paid" || (t.status === "recorded" && billToSend(t))) return "paid";
  if (t.status === "recorded") return "done";
  if (t.status !== "new" && !billInvoiceFirst(t)) return "waiting";
  if (t.problems.some((p) => !["kyc", "reply"].includes(p.code))) return "new";
  if (t.problems.some((p) => p.code === "kyc")) return t.kyc_asked || t.kyc_docs ? "kyc" : "new";
  return "ready";
}
function billBadge(t) {
  const [c, l] = t.old && billOpen(t) ? ["grey", "Old email"] : BILL_STAGE[billStage(t)];
  return `<span class="badge ${c}">${l}</span>`;
}

// Text typed on a request or in the settings that is not saved yet. Leaving the page asks first.
const billTyped = new Set();
let billHeld = null; // the history entry of the page being typed on
document.addEventListener("input", (ev) => {
  if (!/^#\/billing\/(request|settings)/.test(location.hash)) return;
  billHeld = { url: location.href, state: history.state };
  // these switches save themselves; the settings keep their own flag (billUnsaved)
  if (location.hash.startsWith("#/billing/request/") && !ev.target.matches("#bkyc, #brem, #bfirst"))
    billTyped.add(ev.target);
});
const billNow = (el) => (el.type === "checkbox" ? el.checked : el.value.trim());
const billSaved = (el) =>
  el.type === "checkbox"
    ? el.defaultChecked
    : el.tagName === "SELECT"
      ? ([...el.options].find((o) => o.defaultSelected) || el.options[0] || { value: "" }).value
      : el.defaultValue.trim();
const billChanged = (el) => billNow(el) !== billSaved(el);
const billEdits = () => [...billTyped].filter((el) => el.isConnected && billChanged(el));
const billCoTyped = new Set(); // the companies in the settings with something not saved yet
const billPending = () =>
  ((billUnsaved || billCoTyped.size > 0) && !!document.getElementById("bset")) || billEdits().length > 0;
function billLeave() {
  if (!confirm("Leave without saving? What you typed here will be lost.")) return false;
  billTyped.clear();
  billCoTyped.clear();
  billUnsaved = false;
  return true;
}
document.addEventListener(
  "click",
  (ev) => {
    const a = ev.target.closest?.('a[href^="#/"]');
    if (!a || a.target || a.href === location.href || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
    if (billPending() && !billLeave()) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
    }
  },
  true,
);

// Store the origin on the detail entry so Back/Forward also work through
// client -> request -> client. Direct links keep their normal fallback.
window.addEventListener("hashchange", (event) => {
  const from = new URL(event.oldURL).hash;
  if (billPending() && !billLeave()) {
    // Back/Forward cannot be stopped, so put the address back. The page itself was not redrawn yet.
    event.stopImmediatePropagation();
    history.pushState(billHeld?.url === event.oldURL ? billHeld.state : null, "", event.oldURL);
    return;
  }
  if (!location.hash.startsWith("#/billing")) return;
  if (!/^#\/billing\/(request|client)\//.test(location.hash) || history.state?.billOrigin !== undefined) return;
  const origin = /^#\/billing(\/(all|clients|co\/(IN|UK|UAE|INTL)|(client|request)\/[\w-]+))?$/.test(from)
    ? from
    : null;
  history.replaceState({ ...history.state, billOrigin: origin }, "");
});

function billReturnLink(link) {
  const from = history.state?.billOrigin;
  if (!from) return;
  const [, , page, company] = from.split("/");
  const label =
    page === "co"
      ? BILL_PLACE[company][0] || "International"
      : { all: "All requests", clients: "Clients", client: "Client", request: "Request" }[page] || "Billing";
  link.href = from;
  link.textContent = "← " + label;
  link.onclick = (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    history.back();
  };
}

// On a phone the menu is one scrolling row: bring the Billing link into it.
function billShowNav() {
  const side = document.getElementById("side"),
    link = side.querySelector("a.active");
  if (!link) return;
  const hidden = link.getBoundingClientRect().right - side.getBoundingClientRect().right;
  if (hidden > 0) side.scrollLeft += hidden + 16;
}

// A tab that stays open over a deploy would show old pages with new data. It reloads itself when somebody opens a page or
// comes back to the tab; while something is being typed it only says so.
const BILL_V =
  new URL((document.querySelector('script[src*="billing.js"]') || {}).src || location.href).searchParams.get("v") || "";
const billTyping = () =>
  billPending() || billDrafted() || /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "");
async function billFresh() {
  if (!BILL_V || !location.hash.startsWith("#/billing")) return;
  let v = "";
  try {
    v = (await (await fetch("/api/version", { cache: "no-store" })).json()).v;
  } catch (e) {
    return;
  }
  if (!v || v === BILL_V || sessionStorage.getItem("billReloaded") === v) return;
  if (!billTyping()) {
    sessionStorage.setItem("billReloaded", v);
    location.reload();
    return;
  }
  if (document.getElementById("bnewer")) return;
  $app.insertAdjacentHTML(
    "beforebegin",
    '<div id="bnewer" role="status">There is a new version of this page. <button type="button" class="blinkbtn">Reload</button> when you have finished typing.</div>',
  );
  document.querySelector("#bnewer button").onclick = () => {
    sessionStorage.setItem("billReloaded", v);
    location.reload();
  };
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) billFresh();
});
window.addEventListener("hashchange", () => {
  if (!location.hash.startsWith("#/billing")) $app.classList.remove("bpage", "bwide");
});

function renderBilling() {
  const h = location.hash;
  if (/^#\/billing\/(request|client)\//.test(h) && history.state?.billOrigin === undefined)
    history.replaceState({ ...history.state, billOrigin: null }, "");
  $app.classList.add("bpage");
  billFresh();
  $app.classList.toggle("bwide", /^#\/billing\/co\//.test(h));
  if (!(ME.user.is_admin || ME.user.billing)) {
    $app.innerHTML = '<div class="error">You do not have access to billing. Ask an administrator to turn it on.</div>';
    return;
  }
  if (BILL.draftBy !== ME.user.username) BILL.draft = BILL.missed = null; // never show one person's draft to the next
  BILL.draftBy = ME.user.username;
  billShowNav();
  const m = h.match(/^#\/billing\/request\/([\w-]+)(?:\/(kyc|send|pay))?/);
  const c = h.match(/^#\/billing\/client\/([\w-]+)/);
  if (c) return renderBillClient(c[1]);
  if (h.startsWith("#/billing/clients")) return renderBillClients();
  return m
    ? m[2]
      ? billArrive(m[1], m[2])
      : renderBillTicket(m[1])
    : h.startsWith("#/billing/settings")
      ? renderBillSettings()
      : renderBillHome();
}

// ------------------------------------------------------------------ the companies, one company, all requests
async function renderBillHome(quiet) {
  const here = location.hash,
    co = (here.match(/^#\/billing\/co\/(IN|UK|UAE|INTL)$/) || [])[1] || "",
    all = here === "#/billing/all",
    $ = (id) => document.getElementById(id);
  if (!quiet && !$("blist")) $app.innerHTML = '<p class="muted">Loading…</p>';
  if (!quiet) {
    BILL.q = history.state?.billQuery ?? BILL.carry ?? "";
    BILL.carry = null;
    BILL.tab = history.state?.billTab || "board";
    if (all && history.state?.billFilter) BILL.filter = history.state.billFilter;
  }
  let d;
  try {
    d = await api("/api/billing");
  } catch (e) {
    if (!quiet) {
      if (location.hash === here) billError($app, e);
    } else if (e.message !== "signin" && location.hash === here) {
      if ($("bstale") && !$("bstale").firstChild)
        $("bstale").innerHTML =
          '<div class="error" role="status">Could not refresh, so this page may be out of date. Trying again…</div>';
      billAgain({});
    }
    return;
  }
  if (location.hash !== here) return;
  if ($("bstale")) $("bstale").replaceChildren();
  if (quiet && ($("bpform") || ($("blist") && $("blist").dataset.drag))) {
    // someone is typing or moving a card: only say how the email check goes
    const said = $app.querySelector(".bdash-head .bsub");
    if (said && document.activeElement.id !== "bsync") {
      said.innerHTML = billChecked(d);
      billBindSync();
    }
    return billAgain(d);
  }
  const typing = document.activeElement.id === "bq" && [$("bq").selectionStart, $("bq").selectionEnd],
    scrolled = $("bboard") && $("bboard").scrollLeft,
    spot = quiet && !typing && billSpot(document.activeElement),
    notes = quiet && $("bmsg") ? [...$("bmsg").childNodes] : [],
    unfolded = quiet && !!$app.querySelector(".bskipped[open]");
  const mine = co ? d.tickets.filter((t) => t.entity === co) : d.tickets,
    c = d.companies.find((x) => x.id === co);
  const tabs = co
    ? [
        ["board", "In progress", (t) => !["", "done"].includes(billStage(t)) && !(t.old && billOpen(t))],
        ["done", ...BILL_FILTERS.done],
        ["old", ...BILL_FILTERS.old],
        ["all", ...BILL_FILTERS.all],
      ]
    : all
      ? Object.entries(BILL_FILTERS).map(([k, v]) => [k, ...v])
      : [];
  const key = co ? "tab" : "filter",
    shown = tabs.filter(([k, , f]) => k !== "old" || mine.some(f));
  if (shown.length && !shown.some((x) => x[0] === BILL[key])) BILL[key] = shown[0][0];
  const find = `<input type="text" id="bq" placeholder="${co ? "Search these requests" : "Search all requests"}" title="Name, company, email or invoice number" aria-label="Search requests" value="${esc(BILL.q)}">`;
  const keepOpen = BILL.draft?.isConnected && BILL.co === here;
  BILL.co = here;
  const add = '<button class="secondary" id="bpaste">Add a request</button>';
  $app.innerHTML = `${
    co || all
      ? `${billSwitch(d, co)}
    <div class="row bhead"><div><h1>${co ? esc(billPlace(c)) : "All requests"}</h1><p class="muted bsub">${co ? `${billPlace(c) === c.name ? "" : esc(c.name) + " · "}${BILL_PLACE[co][1]}${c.currency ? ` · bills in ${esc(c.currency)}` : ""}` : "Every company together"}</p></div><div class="spacer"></div>${add}</div>`
      : `<div class="bdash-head">
        <div class="row bhead"><div><h1>Billing</h1><p class="muted bsub">${billChecked(d)}</p></div>${add}</div>
        <nav class="bdash-tools" aria-label="Billing shortcuts">${find}
          <a href="#/billing/all" id="ball">All requests</a><a href="#/billing/clients">Clients</a>
          ${ME.user.is_admin ? '<a href="#/billing/settings">Settings</a>' : ""}
        </nav>
      </div>`
  }
    <div id="bstale"></div><div id="bmsg"></div>
    ${!d.mailboxes.length && !co ? `<div class="info">No mailbox is connected yet, so requests are not picked up by themselves. ${ME.user.is_admin ? '<a href="#/billing/settings">Connect a mailbox</a>, or click' : "Click"} "Add a request" and paste an email.</div>` : ""}
    ${d.mailboxes
      .filter((b) => b.error)
      .map((b) => `<div class="error">${esc(b.email)} could not be read: ${esc(b.error)}</div>`)
      .join("")}
    <div id="bform"></div>
    ${co || all ? `<div class="row bbar">${shown.length ? `<div class="bview" role="tablist">${shown.map(([k, l, f]) => `<button type="button" role="tab" class="btab" aria-selected="${BILL[key] === k}" data-f="${k}">${l} <span>${mine.filter(f).length}</span></button>`).join("")}</div>` : ""}${find}</div>` : ""}
    <div id="blist"></div>`;
  const draw = (remember = true) => {
    if (remember) {
      history.replaceState({ ...history.state, billQuery: BILL.q, billTab: BILL.tab, billFilter: BILL.filter }, "");
    }
    const q = BILL.q.trim().toLowerCase(),
      hit = (t) =>
        !q ||
        [t.customer, t.company, t.email, t.subject, t.description, t.invoice.number].some((v) =>
          (v || "").toLowerCase().includes(q),
        );
    $app.querySelectorAll(".btab").forEach((button) => {
      const filter = shown.find(([k]) => k === button.dataset.f)[2];
      button.querySelector("span").textContent = mine.filter((t) => filter(t) && hit(t)).length;
    });
    if (!co && !all) return q ? billList(mine.filter(hit), q, true) : billCompanies(d);
    const tab = shown.find((x) => x[0] === BILL[key]),
      rows = mine.filter(tab[2]).filter(hit);
    if (tab[0] === "board") billBoard(rows, q);
    else billList(rows, q, all);
  };
  draw(!quiet);
  if (scrolled && $("bboard")) $("bboard").scrollLeft = scrolled;
  if (typing) {
    $("bq").focus();
    $("bq").setSelectionRange(...typing);
  }
  $("bmsg").append(...notes);
  if (unfolded && $app.querySelector(".bskipped")) $app.querySelector(".bskipped").open = true;
  if (spot) $app.querySelectorAll(spot[0])[spot[1]]?.focus({ preventScroll: true });
  document.querySelectorAll(".btab").forEach(
    (b) =>
      (b.onclick = () => {
        BILL[key] = b.dataset.f;
        document.querySelectorAll(".btab").forEach((x) => x.setAttribute("aria-selected", x === b));
        draw();
      }),
  );
  $("bq").oninput = (ev) => {
    BILL.q = ev.target.value;
    draw();
  };
  if ($("ball"))
    $("ball").onclick = (ev) => {
      if (!BILL.q.trim() || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
      BILL.carry = BILL.q;
      BILL.filter = "all"; // the same requests the search found here
    };
  billBindPaste(keepOpen);
  billBindSync();
  billShowMissed();
  billAgain(d);
}

function billBindSync() {
  const go = document.getElementById("bsync"),
    here = location.hash;
  if (!go) return;
  go.onclick = async () => {
    go.disabled = true;
    try {
      await jpost("/api/billing/sync", {});
      if (location.hash === here && document.getElementById("bsync") === go) renderBillHome();
    } catch (e) {
      if (location.hash === here) billError(document.getElementById("bmsg"), e);
      go.disabled = false;
    }
  };
}

// Where the keyboard is, in words that still fit after the page is drawn again: a selector and which match.
function billSpot(el) {
  if (!$app.contains(el)) return null;
  const name = ["id", "data-id", "data-f", "data-summary", "href"].find((a) => el.hasAttribute(a)),
    sel = el.localName + (name ? `[${name}="${CSS.escape(el.getAttribute(name))}"]` : "");
  return [sel, [...$app.querySelectorAll(sel)].indexOf(el)];
}

// When the mail was last read, with a way to read it now.
function billChecked(d) {
  const boxes = d.mailboxes,
    at = boxes.length && boxes.every((b) => b.checked_to) ? boxes.map((b) => b.checked_to).sort()[0] : "";
  if (!boxes.length) return "Payment link and invoice requests from the sales team";
  return `<span title="${esc(boxes.map((b) => `${b.email}: ${b.checked_to ? "checked " + billWhen(b.checked_to) : "not checked yet"}`).join("\n"))}">${d.checking ? "Checking email…" : at ? `Email checked ${esc(billAgo(at))}` : "Email not checked yet"}</span>${d.checking ? "" : ' · <button class="blinkbtn" id="bsync">Check email now</button>'}`;
}

// From one company straight to another.
const billSwitch = (d, co) =>
  `<nav class="bswitcher" aria-label="Companies"><a href="#/billing" aria-label="All companies">← <span class="blong">Companies</span></a>${d.companies
    .map((c) => {
      const n = d.tickets.filter((t) => t.entity === c.id && billTodo(t)).length;
      return `<a class="bpill" href="#/billing/co/${c.id}" ${c.id === co ? 'aria-current="page"' : ""}>${esc(billPlace(c))}${n ? ` <span title="${n} to do">${n}</span>` : ""}</a>`;
    })
    .join("")}</nav>`;

// The first page: one card for each company that bills.
function billCompanies(d) {
  const none = d.tickets.filter((t) => !t.entity && billOpen(t) && !t.old),
    old = d.tickets.filter((t) => t.old && billOpen(t)).length;
  const metrics = [
    ["all", "Total requests"],
    ["todo", "Needs action"],
    ["waiting", "Waiting for payment"],
    ["done", "Completed"],
  ];
  const list = document.getElementById("blist");
  list.innerHTML = `<div class="bdash-summary" role="group" aria-label="Requests by filter">
    ${metrics
      .map(
        ([key, label]) => `<button type="button" data-summary="${key}">
      <span>${label}</span><strong>${d.tickets.filter(BILL_FILTERS[key][1]).length}</strong>
    </button>`,
      )
      .join("")}
    </div>
    <h2 class="bdash-heading">Companies</h2>
    <div class="bcos bdash-companies">${d.companies
      .map((c) => {
        const todo = d.tickets.filter((t) => t.entity === c.id && billTodo(t)).length,
          sums = d.totals.filter((x) => x.entity === c.id);
        const money = (k, n) =>
          sums
            .filter((x) => x[n])
            .map((x) => esc(x[k]))
            .join("<br>") || "–";
        return `<a class="bcocard" href="#/billing/co/${c.id}" data-co="${c.id}"><span><span class="bcotop"><strong>${esc(billPlace(c))}</strong>${c.currency ? `<span class="muted">${esc(c.currency)}</span>` : ""}</span><span class="muted small">${BILL_PLACE[c.id][1]}</span></span>
      <span class="bcobig ${todo ? "" : "none"}"><b>${todo}</b> ${todo === 1 ? "needs" : "need"} action</span>
      <span class="bcoline"><span>Waiting for payment</span><span>${money("waiting", "waiting_count")}</span></span>
      <span><span class="bcoline"><span>Received this month</span><span>${money("received", "received_count")}</span></span>
      ${c.ready ? "" : '<span class="muted small">Giddh is not set up yet</span>'}</span></a>`;
      })
      .join("")}</div>
    ${
      none.length
        ? `<div class="bask"><strong>${none.length === 1 ? "One request has" : `${none.length} requests have`} no country yet, so no company can bill ${none.length === 1 ? "it" : "them"}.</strong><div class="row">${none
            .slice(0, 6)
            .map((t) => `<a href="#/billing/request/${esc(t.id)}">${esc(billTitle(t))}</a>`)
            .join("")}${none.length > 6 ? '<a href="#/billing/all" id="bnone">Show all</a>' : ""}</div></div>`
        : ""
    }
    ${old ? `<p class="muted">${old} old email${old === 1 ? "" : "s"} from before this dashboard: say whether ${old === 1 ? "it was" : "they were"} already billed. <button class="blinkbtn" id="boldlist">Show ${old === 1 ? "it" : "them"}</button></p>` : ""}
    ${
      d.skipped.length
        ? `<details class="bskipped"><summary>Emails that did not look like a request (${d.skipped.length})</summary><p class="small muted">If one of these is a request, add it with "Add a request".</p>
      <ul class="small">${d.skipped.map((s) => `<li>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.subject || "(no subject)")}</a>` : esc(s.subject)} · ${esc(s.from)} · ${esc(billWhen(s.date))}${s.why ? ` · <span class="neg">${esc(s.why)}</span>` : ""}</li>`).join("")}</ul></details>`
        : ""
    }`;
  list.querySelectorAll("[data-summary]").forEach((button) => {
    button.onclick = () => {
      BILL.filter = button.dataset.summary;
      location.hash = "#/billing/all";
    };
  });
  const more = document.getElementById("bnone");
  if (more)
    more.onclick = () => {
      BILL.filter = "todo"; // the tab that has them
    };
  const b = document.getElementById("boldlist");
  if (b)
    b.onclick = () => {
      BILL.filter = "old";
      location.hash = "#/billing/all";
    };
}

// The page keeps itself up to date while it is open.
function billAgain(d) {
  stopPolling();
  pollTimer = setTimeout(() => (document.hidden ? billAgain(d) : renderBillHome(true)), d.checking ? 3000 : 20000);
}
function billAgo(iso) {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso + "Z")) / 60000));
  return m < 1
    ? "just now"
    : m < 60
      ? `${m} min ago`
      : m < 1440
        ? `${Math.floor(m / 60)} h ago`
        : `${Math.floor(m / 1440)} day${m < 2880 ? "" : "s"} ago`;
}
const billTitle = (t) => t.customer || t.company || t.subject || "Unnamed request";

function billList(rows, narrowed, everyone) {
  document.getElementById("blist").innerHTML = rows.length
    ? `<div class="panel btable"><table><thead><tr><th>Client</th><th class="num">Amount</th>${everyone ? "<th>Billed by</th>" : ""}<th>Status</th><th>Next step</th><th>Received</th></tr></thead><tbody>
      ${rows
        .map(
          (
            t,
          ) => `<tr><td class="wrap cname"><a href="#/billing/request/${esc(t.id)}">${esc(billTitle(t))}</a><div class="small muted">${esc(t.customer && t.company ? t.company : t.email || "")}</div></td>
        <td class="num camount">${esc(t.amount_text) || '<span class="muted">Not found</span>'}</td>${everyone ? `<td class="wrap cco">${esc(t.billed_by) || '<span class="muted">Choose country</span>'}</td>` : ""}
        <td class="cstatus">${billBadge(t)}</td><td class="wrap cnext ${billTodo(t) ? "bgo" : ""}">${esc(billNext(t))}</td><td class="muted cwhen">${esc(billAgo(t.received_at))}</td></tr>`,
        )
        .join("")}</tbody></table></div>`
    : `<p class="muted bempty">${narrowed ? "No request matches." : "Nothing here."}</p>`;
}

function billCard(t) {
  return `<a class="bcard ${billTodo(t) ? "todo" : ""}" href="#/billing/request/${esc(t.id)}" draggable="true" data-id="${esc(t.id)}">
    <strong>${esc(billTitle(t))}</strong>${t.customer && t.company ? `<span class="muted small">${esc(t.company)}</span>` : ""}
    <span class="bamount">${esc(t.amount_text) || "No amount"}<span class="muted small" title="${esc(billWhen(t.received_at))}">${esc(billAgo(t.received_at))}</span></span>
    <span class="bdo">${esc(billNext(t))}</span></a>`;
}

function billBoard(rows, narrowed) {
  const box = document.getElementById("blist"),
    by = Object.fromEntries(BILL_STAGES.map(([k]) => [k, rows.filter((t) => billStage(t) === k)]));
  if (!rows.length) {
    box.innerHTML = `<p class="muted bempty">${narrowed ? "No request matches." : "No requests in progress."}</p>`;
    return;
  }
  box.innerHTML = `<div class="bboard" id="bboard">${BILL_STAGES.map(([k, l, none]) => `<section class="bcol" data-col="${k}" aria-label="${l}"><h2>${l} <span class="bcount">${by[k].length || ""}</span></h2><div class="bcards">${by[k].map(billCard).join("") || `<p class="bnone">${none}</p>`}</div></section>`).join("")}</div>`;
  let held = null;
  const order = BILL_STAGES.map((x) => x[0]),
    over = (c) => box.querySelectorAll(".bcol").forEach((x) => x.classList.toggle("over", x === c));
  box.querySelectorAll(".bcard").forEach((c) => {
    c.ondragstart = (ev) => {
      held = rows.find((t) => t.id === c.dataset.id);
      box.dataset.drag = "1";
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", c.dataset.id);
      c.classList.add("held");
    };
    c.ondragend = () => {
      held = null;
      delete box.dataset.drag;
      c.classList.remove("held");
      over(null);
    };
  });
  box.querySelectorAll(".bcol").forEach((c) => {
    c.ondragover = (ev) => {
      if (held) {
        ev.preventDefault();
        over(c);
      }
    };
    c.ondrop = (ev) => {
      ev.preventDefault();
      if (held) billDrop(held, c.dataset.col, order);
    };
  });
}

// A card is moved by doing its next step, so dropping it opens that step. Emails and payments are never made by a drop alone.
function billDrop(t, to, order) {
  const from = billStage(t),
    say = (text) => {
      document.getElementById("bmsg").innerHTML = `<div class="info" role="status">${text}</div>`;
    },
    name = esc(billTitle(t));
  if (to === from) return;
  if (order.indexOf(to) < order.indexOf(from))
    return say(`${name} cannot go back by moving the card. Open it and take the last step back there.`);
  const stop = t.problems.find((p) => p.code !== "reply" && (p.code !== "kyc" || t.kyc_asked || t.kyc_docs));
  if (stop && to !== "kyc")
    return say(`${name} is not ready yet: ${esc(stop.text)} <a href="#/billing/request/${esc(t.id)}">Open it</a>`);
  if (to === "paid" && billOpen(t) && !t.can_pay)
    return say(
      `The ${t.invoice_first ? "invoice" : "payment link"} for ${name} has not been sent yet. <a href="#/billing/request/${esc(t.id)}/send">Send it first</a>, then confirm the payment.`,
    );
  const step =
    to === "kyc"
      ? t.problems.some((p) => p.code === "kyc")
        ? "kyc"
        : ""
      : to === "waiting"
        ? "send"
        : to === "paid" && billOpen(t)
          ? "pay"
          : "";
  location.hash = `#/billing/request/${t.id}${step ? "/" + step : ""}`;
}

// Opened from the board with a step to do: the email is written, or the payment form is in front.
async function billArrive(id, step) {
  history.replaceState(history.state, "", `#/billing/request/${id}`);
  await renderBillTicket(id);
  if (location.hash !== `#/billing/request/${id}`) return;
  const el =
    step === "pay"
      ? document.getElementById("bpg")
      : document.querySelector(step === "kyc" ? "#bkyc:not(:checked)" : "[data-main]");
  if (!el) return;
  if (step === "pay") {
    el.scrollIntoView({ block: "center" });
    el.focus();
  } else if (el.dataset.giddh) {
    // opening the step never makes anything in Giddh
    el.scrollIntoView({ block: "center" });
    el.focus({ preventScroll: true });
    document.getElementById("bmsg").innerHTML =
      '<div class="info" role="status">This client needs the invoice first. Check the details, then click "Create invoice in Giddh".</div>';
  } else el.click();
}

// Is there anything in the kept form worth coming back to?
const billDrafted = () =>
  !!BILL.draft && [...BILL.draft.querySelectorAll("input, textarea")].some((x) => x.value.trim());

function billBindPaste(keepOpen = false) {
  const box = document.getElementById("bform");
  const toggle = document.getElementById("bpaste");
  toggle.setAttribute("aria-controls", "bform");
  const show = (open) => {
    if (!open && !billDrafted()) BILL.draft = null; // an empty form is nothing to resume
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open
      ? "Close"
      : !BILL.draft
        ? "Add a request"
        : BILL.draft.dataset.reading
          ? "Reading request…"
          : "Resume request";
    box.replaceChildren();
    if (open) {
      box.append(BILL.draft);
      box.querySelector("#bpt").scrollTop = BILL.draft.dataset.top || 0;
    }
  };
  show(keepOpen);
  toggle.onclick = () => {
    const open = !box.firstChild;
    if (open && !BILL.draft) BILL.draft = billPaste();
    show(open);
    if (!open) return;
    document.querySelector("#bmsg [data-draftnote]")?.remove(); // the form shows it from here
    // back to the field and the place in the text where the person stopped
    box.querySelector("#" + (BILL.draft.dataset.field || "bpt")).focus({ preventScroll: true });
    box.querySelector("#bpt").scrollTop = BILL.draft.dataset.top || 0;
  };
}

// Keep one unsaved form in memory, never in local storage or the URL.
function billPaste() {
  const box = document.createElement("div");
  box.innerHTML = `<div class="panel"><h2>Add a request</h2><form id="bpform"><div class="grid2"><div><label for="bps">Sender's email address</label><input type="text" id="bps" placeholder="The salesperson who wrote"></div>
      <div><label for="bpj">Subject</label><input type="text" id="bpj"></div></div>
    <label for="bpt">Text of the email</label><textarea id="bpt" rows="9" required></textarea>
    <div class="row" style="margin-top:12px"><button type="submit">Read and add</button><button type="button" class="secondary" id="bpcancel">Cancel</button><span id="bpmsg" role="status"></span></div></form></div>`;
  const form = box.querySelector("form");
  const sender = form.querySelector("#bps"),
    subject = form.querySelector("#bpj"),
    text = form.querySelector("#bpt"),
    cancel = form.querySelector("#bpcancel");
  sender.maxLength = subject.maxLength = 300;
  text.maxLength = 50000;
  text.oninput = () => text.setCustomValidity("");
  text.onscroll = () => {
    if (text.isConnected) box.dataset.top = text.scrollTop;
  };
  form.addEventListener("focusin", (ev) => {
    if (ev.target.matches("input, textarea")) box.dataset.field = ev.target.id;
  });
  form.addEventListener("input", () => form.querySelector("#bpmsg").replaceChildren()); // the last error is being corrected
  // The form was closed while the email was read: say how it ended on the page that is open now.
  const tell = (kind, html) => {
    const note = location.hash.startsWith("#/billing") && document.getElementById("bmsg");
    if (note)
      note.innerHTML = `<div class="${kind}" data-draftnote role="${kind === "error" ? "alert" : "status"}">${html}</div>`;
  };
  cancel.onclick = () => {
    if ([sender, subject, text].some((field) => field.value.trim()) && !confirm("Discard this request draft?")) return;
    BILL.draft = null;
    box.remove();
    billBindPaste();
    document.getElementById("bpaste").focus();
  };
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    if (!text.value.trim()) {
      text.setCustomValidity("Paste the text of the email.");
      text.reportValidity();
      return;
    }
    const msg = form.querySelector("#bpmsg");
    if (cancel.disabled) return;
    for (const field of form.elements) field.disabled = true;
    msg.innerHTML = '<span class="spinner"></span>Reading…';
    box.dataset.reading = "1";
    try {
      const r = await jpost("/api/billing/tickets", {
        sender: sender.value,
        subject: subject.value,
        text: text.value,
      });
      if (BILL.draft !== box) return;
      BILL.draft = null;
      if (!box.isConnected) {
        if (document.getElementById("bpaste")) billBindPaste();
        tell(
          "info",
          r.ids.length > 1
            ? `${r.ids.length} requests were added. <a href="#/billing/all">Show all requests</a>`
            : `The request was added. <a href="#/billing/request/${esc(r.id)}">Open it</a>`,
        );
        if (document.getElementById("blist")) renderBillHome(true);
        return;
      }
      if (r.ids.length > 1) {
        BILL.filter = "todo";
        if (location.hash === "#/billing/all") {
          history.replaceState({ ...history.state, billFilter: "todo", billQuery: "" }, "");
          renderBillHome();
        } else location.hash = "#/billing/all";
      } else location.hash = "#/billing/request/" + r.id; // several clients in one email: all are in the list
    } catch (e) {
      billError(msg, e);
      delete box.dataset.reading;
      for (const field of form.elements) field.disabled = false;
      if (BILL.draft !== box || box.isConnected || e.message === "signin") return;
      if (document.getElementById("bpaste")) {
        billBindPaste();
        tell(
          "error",
          `The request was not added: ${esc(e.message)}. Your text is kept. Click "Resume request" to try again.`,
        );
      } else
        tell(
          "error",
          `The request was not added: ${esc(e.message)}. Your text is kept under "Resume request" on the Billing page.`,
        );
    }
  };
  return box;
}

// ------------------------------------------------------------------ clients
const billKyc = (k) =>
  k.status === "received" ? '<span class="badge green">KYC done</span>' : '<span class="badge red">KYC needed</span>';
const billName = (c) => c.company || c.customer || c.email || "Unnamed client";
async function renderBillClients() {
  let all;
  try {
    all = await api("/api/billing/clients");
  } catch (e) {
    if (location.hash.startsWith("#/billing/clients")) billError($app, e);
    return;
  }
  if (!location.hash.startsWith("#/billing/clients")) return;
  $app.innerHTML = `<a href="#/billing">← Billing</a><h1>Clients</h1><p class="muted">Everyone who has been billed or asked for a payment link. KYC is needed once for each client.</p><div id="bmsg"></div>
    <div class="panel"><input type="text" id="bcq" placeholder="Search name, company, email or tax number" aria-label="Search clients"><div class="row" style="margin:8px 0 12px"><label style="font-weight:400;margin:0"><input type="checkbox" id="bck"> Only clients whose KYC is needed</label></div><div id="bcl"></div></div>`;
  document.getElementById("bcq").value = history.state?.billQuery || "";
  document.getElementById("bck").checked = !!history.state?.billKyc;
  const list = () => {
    const q = document.getElementById("bcq").value.trim().toLowerCase(),
      only = document.getElementById("bck").checked;
    history.replaceState({ ...history.state, billQuery: document.getElementById("bcq").value, billKyc: only }, "");
    const rows = all.filter(
      (c) =>
        (!only || c.kyc.status !== "received") &&
        (!q || [c.customer, c.company, c.email, c.gstin].some((v) => (v || "").toLowerCase().includes(q))),
    );
    document.getElementById("bcl").innerHTML = rows.length
      ? `<div style="overflow-x:auto"><table class="bstack"><thead><tr><th>Client</th><th>Country</th><th>KYC</th><th class="num">Requests</th><th class="num">Received</th><th>Last request</th></tr></thead><tbody>
      ${rows
        .map(
          (
            c,
          ) => `<tr><td class="wrap"><a href="#/billing/client/${esc(c.id)}">${esc(billName(c))}</a><div class="small muted">${esc([c.company ? c.customer : "", c.email].filter(Boolean).join(" · "))}</div></td><td data-l="Country">${esc(c.country || "–")}</td><td data-l="KYC">${billKyc(c.kyc)}</td>
        <td class="num" data-l="Requests"><span>${c.requests}${c.open ? ` <span class="muted small">(${c.open} open)</span>` : ""}</span></td><td class="num" data-l="Received"><span>${c.received.map(esc).join("<br>") || "–"}</span></td><td class="small" data-l="Last request">${esc(billWhen(c.last))}</td></tr>`,
        )
        .join("")}</tbody></table></div>`
      : `<p class="muted">${all.length ? "No client matches." : "No clients yet. They are added from the requests."}</p>`;
  };
  document.getElementById("bcq").oninput = list;
  document.getElementById("bck").onchange = list;
  list();
  billShowMissed();
}
async function renderBillClient(id, given) {
  let c = given;
  try {
    c = c || (await api(`/api/billing/clients/${id}`));
  } catch (e) {
    if (location.hash.startsWith(`#/billing/client/${id}`)) billError($app, e);
    return;
  }
  if (!location.hash.startsWith(`#/billing/client/${id}`)) return;
  const line = (l, v) => (v ? `<tr><th>${l}</th><td class="wrap">${esc(v)}</td></tr>` : ""),
    done = c.kyc.status === "received";
  $app.innerHTML = `<div class="row"><div><a href="#/billing/clients">← Clients</a><h1>${esc(billName(c))}</h1></div><div class="spacer"></div>${billKyc(c.kyc)}</div><div id="bmsg"></div>
    <div class="grid2" style="margin-top:12px"><div class="panel"><h2>Details</h2><table>${line("Contact", c.customer)}${line("Company", c.company)}${line("Email", c.email)}${line("Country", c.country)}${line("State", c.state)}${line("Address", c.address)}${line(BILL_TAX[c.country] || "Tax number", c.gstin)}</table><p class="small muted">Taken from this client's latest request.</p></div>
      <div class="panel"><h2>KYC</h2><p style="margin-top:0">${done ? `Received ${esc(billWhen(c.kyc.at))}, marked by ${esc(c.kyc.by)}.` : "Not received yet. Open a request to ask for it by email."}</p><button class="secondary" id="bckyc">${done ? "Mark as missing" : "Mark KYC as received"}</button></div></div>
    <div class="panel"><h2>Requests</h2><div style="overflow-x:auto"><table class="bstack"><thead><tr><th>Received</th><th>For</th><th class="num">Amount</th><th>Billed by</th><th>Status</th><th>Invoice</th></tr></thead><tbody>${c.tickets.map((t) => `<tr><td><a href="#/billing/request/${esc(t.id)}">${esc(billWhen(t.received_at))}</a></td><td class="wrap" data-l="For">${esc(t.description || t.subject || "–")}</td><td class="num" data-l="Amount">${esc(t.amount_text) || "–"}</td><td class="wrap" data-l="Billed by">${esc(t.billed_by) || "–"}</td><td data-l="Status">${billBadge(t)}</td><td data-l="Invoice">${esc(t.invoice.number) || "–"}</td></tr>`).join("")}</tbody></table></div></div>`;
  billReturnLink($app.querySelector('a[href="#/billing/clients"]'));
  document.getElementById("bckyc").onclick = async (ev) => {
    ev.target.disabled = true;
    try {
      renderBillClient(
        id,
        await jpost(`/api/billing/clients/${id}/kyc`, {
          status: done ? "missing" : "received",
        }),
      );
    } catch (e) {
      billFail(document.getElementById("bmsg"), e, `#/billing/client/${id}`, billName(c));
      ev.target.disabled = false;
    }
  };
  billShowMissed();
}

// ------------------------------------------------------------------ one request
async function renderBillTicket(id, given) {
  let t = given;
  try {
    BILL.options = BILL.options || (await api("/api/billing/options"));
    t = t || (await api(`/api/billing/tickets/${id}`));
  } catch (e) {
    if (location.hash.startsWith(`#/billing/request/${id}`)) billError($app, e);
    return;
  }
  if (!location.hash.startsWith(`#/billing/request/${id}`)) return;
  const open = billOpen(t),
    O = BILL.options,
    sel = (list, v, none) =>
      `<option value="">${none}</option>` +
      list.map((x) => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("");
  const field = (k, l, extra = "") =>
    `<div><label for="bf-${k}">${l}${t.unverified.includes(k) ? ' <span class="badge amber">Please check</span>' : ""}</label><input type="text" id="bf-${k}" data-k="${k}" value="${esc(t[k] || "")}" ${extra} ${open ? "" : "disabled"}></div>`;
  const G = t.giddh,
    late = t.status === "paid" || t.status === "recorded"; // late: the money is in, only the invoice still goes out
  const draft = t.drafts.find((d) => d.state === "draft") || t.drafts.find((d) => d.state === "failed"),
    unclear = t.drafts.filter((d) => d.state === "unknown"),
    log = t.drafts.filter((d) => d.state === "sent" || d.state === "sending");
  const problems = t.problems.filter((p) => p.code !== "kyc"),
    asked = t.drafts.some((d) => d.kind === "kyc_request" && d.state === "sent"),
    first = billInvoiceFirst(t),
    editDetails = open && (t.unverified.length || !t.amount || !t.country || !t.currency || !(t.customer || t.company));
  const composer = draft && (open || late);
  // The steps, each in a box of its own and always in the same order. A box whose turn has not come only says when it comes.
  const kycDone = t.kyc.status !== "missing",
    kycOn = asked || t.drafts.some((d) => d.kind === "kyc_request" && ["draft", "failed", "sending"].includes(d.state)),
    out = t.status !== "new";
  const lastSent = (kind) => t.drafts.filter((d) => d.kind === kind && d.state === "sent").pop(),
    linkSent = lastSent("payment_link");
  const todo0 = editDetails && !problems.some((p) => ["duplicate", "who_bills", "reply", "sum"].includes(p.code));
  const linkWaits = problems.length
    ? problems[0].code === "reply" && problems.length === 1
      ? "Read the new email first."
      : todo0
        ? "First save the details above."
        : "First answer the question above."
    : !kycDone && kycOn
      ? "Can be sent once the KYC documents are here."
      : "";
  const rate = `${t.needs_rate && !G.uid && t.status !== "recorded" && t.status !== "closed" ? `<form id="brate" class="row" style="margin-bottom:12px"><label for="brv" style="margin:0">Exchange rate: 1 ${esc(t.currency)} =</label><input type="text" inputmode="decimal" id="brv" value="${t.rate || ""}" style="width:110px" required><span>${esc(t.books_in)}</span><button type="submit" class="secondary">Save rate</button><span id="brmsg"></span></form>` : ""}`,
    byHand = `${t.giddh_ready ? '<details style="margin-top:12px"><summary>Enter an invoice made by hand</summary>' : ""}<p class="small muted">Create the invoice${t.billed_by ? ` in ${esc(t.billed_by)}` : ""} in Giddh, then enter it here.</p><form id="binv"><label for="bin">Invoice number</label><input type="text" id="bin" value="${esc(t.invoice.number)}" required><label for="biu">Link to the invoice</label><input type="text" id="biu" value="${esc(t.invoice.url)}" placeholder="https://">
          ${t.status === "paid" ? '<label style="font-weight:400"><input type="checkbox" id="bir" required> The invoice and the receipt entry are both in Giddh</label>' : ""}<div class="row" style="margin-top:12px"><button type="submit" class="${t.status === "paid" ? "" : "secondary"}">${t.status === "paid" ? "Mark as recorded" : "Save invoice"}</button><span id="bimsg"></span></div></form>${t.giddh_ready ? "</details>" : ""}`;
  const pay =
    t.old && open
      ? ""
      : t.payment
        ? billBox(
            "Payment",
            "done",
            "",
            `${esc((t.payment.amount / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 }))} ${esc(t.currency)} through ${esc(t.payment.gateway)} on ${dmy(t.payment.received_on)}${t.payment.reference ? `, reference ${esc(t.payment.reference)}` : ""}. Confirmed by ${esc(t.payment.by)}.`,
          )
        : !open || !t.can_pay
          ? ""
          : billBox(
              "Payment",
              "now",
              `<button class="${t.reminder_due ? "" : "secondary "}bsmall" data-draft="reminder" ${t.email ? 'data-customer="1"' : ""}>Write reminder</button>`,
              `<label style="font-weight:400"><input type="checkbox" id="brem" ${t.no_reminders ? "" : "checked"}> Remind about this ${t.status === "invoice_sent" ? "invoice" : "payment"} until it is paid</label><form id="bpay"><div class="grid2">
            <div><label for="bpa">Amount received in ${esc(t.currency)}</label><input type="text" inputmode="decimal" id="bpa" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" required></div><div><label for="bpg">Received through</label><select id="bpg" required>${sel(O.gateways, "", "Choose")}</select></div>
            <div><label for="bpd">Date received</label><input type="date" id="bpd" required></div><div><label for="bpr">Payment reference</label><input type="text" id="bpr"></div></div>
            ${t.kyc_missing ? '<label style="font-weight:400"><input type="checkbox" id="bpk"> <strong>KYC is still missing.</strong> Record the payment without it</label>' : ""}
            <label style="font-weight:400" id="bpcw" hidden><input type="checkbox" id="bpc"> Record it although it is not ${esc(t.amount_text)}</label>
            ${t.giddh_ready ? `<label style="font-weight:400"><input type="checkbox" id="bpgi" checked> Also make the ${t.invoice.number ? "" : "invoice and the "}receipt in Giddh</label>` : ""}<div class="row" style="margin-top:12px"><button type="submit">Confirm payment received</button><span id="bpmsg2"></span></div></form>`,
            );
  const links = `${t.invoice.url ? ` <a href="${esc(t.invoice.url)}" target="_blank" rel="noopener">Open invoice</a>` : ""}${t.receipt && t.receipt.url ? ` · <a href="${esc(t.receipt.url)}" target="_blank" rel="noopener">Open receipt</a>` : ""}`;
  const papersReady =
    composer && ["invoice", "receipt"].includes(draft.kind)
      ? '<p class="muted">The email is ready. Check it and send it.</p>'
      : "";
  const papers =
    t.status === "closed" || (t.old && open)
      ? ""
      : open && !t.invoice.number && !t.invoice_first && !billGiddhStuck(t) && !(t.can_pay && t.needs_rate)
        ? ""
        : open && t.invoice_first && !t.invoice.number && t.problems.length
          ? ""
          : billBox(
              t.invoice_first && open ? "Invoice" : "Invoice and receipt",
              t.status === "recorded" && !billToSend(t) ? "done" : "now",
              "",
              `${billGiddh(t)}${rate}
      ${G.uid || t.status === "recorded" ? `<p style="margin:0">Invoice <strong>${esc(t.invoice.number)}</strong>${t.status === "recorded" ? " and its receipt are recorded." : " is in Giddh."}${links}</p>` : ""}${papersReady}
      <div class="row">${
        papersReady
          ? ""
          : open
            ? t.invoice.number
              ? t.problems.length
                ? ""
                : `<button class="${first ? "" : "secondary"}" ${first ? "data-main" : ""} data-draft="invoice">${t.status === "invoice_sent" ? "Send the invoice again" : "Write invoice email"}</button>`
              : t.invoice_first && t.giddh_ready
                ? '<button data-main data-giddh="invoice">Create invoice in Giddh</button>'
                : ""
            : t.status !== "recorded" || !t.invoice.number
              ? ""
              : !t.invoice_emailed || !t.receipt
                ? `<button class="${t.invoice_emailed ? "secondary" : ""}" data-main data-draft="invoice">${t.invoice_emailed ? "Email the invoice again" : `Write the email with the invoice${t.receipt_due ? " and receipt" : ""}`}</button>`
                : t.receipt_due
                  ? '<button data-main data-draft="receipt">Write receipt email</button>'
                  : '<button class="secondary" data-draft="invoice">Email the invoice and receipt again</button>'
      }</div>
      ${G.uid || t.status === "recorded" || (open && !t.invoice_first) ? "" : byHand}`,
            );
  const back = t.entity
      ? [`#/billing/co/${t.entity}`, BILL_PLACE[t.entity][0] || t.usd_name]
      : ["#/billing", "Billing"],
    tax = BILL_TAX[t.country] || "Tax number",
    dis = open ? "" : "disabled",
    check = (k) => (t.unverified.includes(k) ? ' <span class="badge amber">Please check</span>' : "");
  const todo = problems.filter((p) => !["duplicate", "who_bills", "reply", "sum", "old"].includes(p.code)),
    O2 = t.offered;
  // What a person has to decide before the steps can go on, most urgent first. Only the first one is shown: the answer often settles the rest.
  const all = [
      ...unclear.map((d) =>
        billAsk(
          `The ${BILL_KINDS[d.kind].toLowerCase()} email to ${esc(d.to)} may have been sent.`,
          `${esc(d.error || "")} Look in the Sent folder of ${esc(t.send_from || "the mailbox")}, then tell us:`,
          `<button class="secondary" data-settle="${esc(d.id)}" data-out="1">It was sent</button><button class="secondary" data-settle="${esc(d.id)}" data-out="">It was not sent</button>`,
        ),
      ),
      open &&
        t.old &&
        `<div class="bask"><strong>Old email: was it already billed?</strong><p>${t.billed_hint ? "<strong>Our own reply in this conversation mentions an invoice or a payment, so it probably was.</strong> " : ""}Nothing is created in Giddh and nothing is sent when you save it as already billed.</p>
      <form id="bbefore"><div class="grid2"><div><label for="bbn">Invoice number in Giddh</label><input type="text" id="bbn" value="${esc(t.invoice.number)}" required></div><div><label for="bbg">Paid through</label><select id="bbg" required>${sel(O.gateways, "", "Choose")}</select></div>
        <div><label for="bbd">Payment date</label><input type="date" id="bbd" required></div></div><div class="row"><button type="submit">Already billed</button><button type="button" class="secondary" id="bstill">It still has to be billed</button><span id="bbmsg"></span></div></form></div>`,
      open &&
        !t.old &&
        t.maybe_same &&
        billAsk(
          "Is this the same request again?",
          `This client already has a request for the same amount. <a href="#/billing/request/${esc(t.maybe_same)}">Open the other one</a> and compare.`,
          '<button class="secondary" id="bsep">It is a separate order</button><button class="secondary" id="bsameclose">Same request, close this one</button>',
        ),
      O2 &&
        billAsk(
          "There is already a payment link in this conversation.",
          `${esc(O2.from)} wrote it${O2.text ? ` for <strong>${esc(O2.text)}</strong>` : ""}: <a href="${esc(O2.url)}" target="_blank" rel="noopener">${esc(O2.url)}</a><br>${O2.other ? `This request says ${esc(t.amount_text) || "no amount"}, so its amount becomes ${esc(O2.text)}.` : O2.text ? "The amount is the same as in this request." : `Open it and check that it is for ${esc(t.amount_text) || "the right amount"}.`}`,
          `<button data-offered="1">Use this link${O2.other ? ` and ${esc(O2.text)}` : ""}</button><button class="secondary" data-offered="">Do not use it</button>`,
        ),
      t.new_reply &&
        !O2 &&
        !t.kyc_docs &&
        billAsk(
          "A new email arrived in this conversation.",
          `Read it under Emails, it may change something.${t.problems
            .filter((p) => p.code === "reply" && p.text.includes("mentions"))
            .map((p) => ` <strong>${esc(p.text.slice(p.text.indexOf("It mentions")))}</strong>`)
            .join("")}`,
          '<button class="secondary" id="bseen">Mark as read</button>',
        ),
      open &&
        !t.old &&
        t.sum_check &&
        billAsk(
          "The amounts in the email do not add up.",
          `${esc(t.sum_check.base_text)} plus ${esc(t.sum_check.tax)} tax is <strong>${esc(t.sum_check.expected_text)}</strong>, but the email asks for <strong>${esc(t.amount_text)}</strong>. If you are not sure, ask the salesperson first.`,
          `<button class="secondary" data-sum="expected">${esc(t.sum_check.expected_text)} is right</button><button class="secondary" data-sum="total">${esc(t.amount_text)} is right</button>`,
        ),
      open &&
        !t.old &&
        t.problems.some((p) => p.code === "who_bills") &&
        billAsk(
          "Who bills this client?",
          `${esc(t.own_name)} keeps its books in ${esc(t.books_in)}, but the client pays in ${esc(t.currency)}.`,
          `<button class="secondary" data-who="own">${esc(t.own_name)}, invoice in ${esc(t.currency)}</button>${t.currency === "USD" ? `<button class="secondary" data-who="INTL">${esc(t.usd_name)}, in USD</button>` : ""}`,
        ),
      open &&
        !t.old &&
        todo.length &&
        billAsk("Some details are missing or have to be checked.", todo.map((p) => esc(p.text)).join("<br>"), ""),
    ].filter(Boolean),
    asks =
      (all[0] || "") +
      (all.length > 1
        ? `<p class="muted small bmoreasks">${all.length - 1} more ${all.length === 2 ? "question" : "questions"} after this one.</p>`
        : "");
  const fact = (l, v, none) =>
      v || none ? `<div><dt>${l}</dt><dd>${v ? esc(v) : `<span class="muted">${none}</span>`}</dd></div>` : "",
    asker = billSender(t.sender);
  const details = `<section class="panel bclient" aria-label="Client"><div class="row"><h2>${editDetails ? "Complete the details" : "Client"}</h2><div class="spacer"></div>${editDetails ? "" : `<button class="blinkbtn" id="bedit" aria-expanded="false">${open ? "Edit" : "Show all"}</button>`}</div>
      ${editDetails ? "" : `<dl id="bfactlist">${fact("Company", t.company)}${fact("Contact", t.customer)}${fact("Email", t.email, "Not known")}${fact(tax, t.gstin, "Not given")}${fact("Address", t.address)}${fact("State", t.state)}${fact("For", t.description)}${fact("Asked by", asker[0])}</dl>${t.client_id ? `<p class="small"><a href="#/billing/client/${esc(t.client_id)}">All requests of this client</a></p>` : ""}`}<form id="bdetails" ${editDetails ? "" : "hidden"}>
        <div class="grid2">${field("customer", "Contact person")}${field("company", "Company")}${field("email", "Client's email")}
          <div><label for="bf-country">Country${check("country")}</label><select id="bf-country" data-k="country" ${dis}>${sel(O.countries, t.country, "Choose")}</select></div>
          <div><label for="bf-amount">Amount to be paid${check("amount")}</label><input type="text" inputmode="decimal" id="bf-amount" data-k="amount" value="${t.amount ? (t.amount / 100).toFixed(2) : ""}" ${dis}></div>
          <div><label for="bf-currency">Currency${check("currency")}</label><select id="bf-currency" data-k="currency" ${dis}>${sel(O.currencies, t.currency, "Choose")}</select></div>
          ${field("description", "For")}${field("gstin", tax)}${t.country === "India" ? `<div><label for="bf-state">State</label><select id="bf-state" data-k="state" ${dis}>${sel(O.states, t.state, "Choose")}</select></div>` : ""}</div>
        ${field("address", "Billing address")}${out || t.old ? field("link", "Payment link", 'placeholder="https://"') : ""}
        ${out ? `<label style="font-weight:400"><input type="checkbox" id="bf-first" ${t.invoice_first ? "checked" : ""} ${dis}> The client needs the invoice before paying</label>` : ""}
        <div class="row" style="margin-top:12px">${open ? `<button type="submit">${t.unverified.length ? "Confirm and save" : "Save details"}</button><span id="bfmsg"></span>` : ""}<span class="muted small">${t.read_by === "ai" ? "Read by AI and checked against the email." : "Read from the labelled lines of the email."}</span></div></form></section>`;
  const kyc =
    open && !t.old
      ? billBox(
          "KYC",
          kycDone ? "done" : "now",
          `${kycDone || t.kyc_docs ? "" : '<button class="blinkbtn" data-kyc="received">Documents received</button>'}${billKycSwitch(t, asked)}`,
          kycDone
            ? t.kyc.status === "received"
              ? `Received ${esc(billWhen(t.kyc.at))}, counts for every request of this client`
              : "This request continues without it"
            : `<p class="muted">${t.kyc_docs ? "An email with attachments came in after you asked. Open it in Gmail and check the documents." : asked ? "The client was asked for the documents. The payment link can go out once they are here." : kycOn ? "The KYC email is ready. Check it and send it." : "Needed once for each client. Turn on the switch to ask for the documents by email."}</p>${t.kyc_docs || asked ? `<div class="row">${t.kyc_docs ? '<button data-kyc="received">Documents received</button>' : ""}${asked ? `<button class="blinkbtn" data-draft="kyc_request" ${t.email ? 'data-customer="1"' : ""}>Ask again</button>` : ""}</div>` : ""}`,
        )
      : "";
  const firstSwitch = `<label class="bswitch" title="${t.invoice.number ? "The invoice is already made" : "For a client who pays only against an invoice"}"><input type="checkbox" role="switch" id="bfirst" ${t.invoice_first ? "checked" : ""} ${t.invoice.number ? "disabled" : ""}><span class="btrack" aria-hidden="true"></span>Invoice before payment</label>`;
  const link =
    open && !t.old
      ? billBox(
          "Payment link",
          out ? "done" : "now",
          !out
            ? firstSwitch
            : t.status === "link_sent" && !first
              ? '<button class="blinkbtn" data-draft="payment_link">Send again</button>'
              : "",
          out
            ? `${linkSent ? `Sent ${esc(billWhen(linkSent.sent_at))} to ${esc(linkSent.to)}` : "Sent with the invoice"}${t.link ? `<br><a href="${esc(t.link)}" target="_blank" rel="noopener">${esc(t.link)}</a>` : ""}`
            : `<label for="bqlink">${t.country === "India" ? "Razorpay" : "Stripe or PayPal"} link${t.amount_text ? ` for ${esc(t.amount_text)}` : ""}</label><div class="blinkrow"><input type="text" id="bqlink" placeholder="https://" value="${esc(t.link || "")}">${t.invoice_first ? '<button class="secondary" id="bqsave">Save link</button>' : `<button data-main data-draft="payment_link" ${linkWaits ? "disabled" : ""}>Write the email</button>`}</div>
        <p class="small muted">${t.invoice_first ? "The link goes out together with the invoice, in one email." : linkWaits || "You can check the email before it goes out."}</p>`,
        )
      : "";
  const next =
      composer && !all.length
        ? `Send the ${draft.kind === "invoice" && t.receipt && t.receipt.url ? "invoice and receipt" : { kyc_request: "KYC", payment_link: "payment link", invoice: "invoice", receipt: "receipt", reminder: "reminder" }[draft.kind]} email`
        : billNext(t),
    noKyc = !open && t.status !== "closed" && t.kyc_missing && t.payment && !t.before;
  const steps = (t.invoice_first ? [kyc, link, papers, pay] : [kyc, link, pay, papers]).filter(Boolean),
    now = steps.filter((x) => !x.done),
    over = steps.filter((x) => x.done);
  $app.innerHTML = `<a href="${back[0]}" class="small">← ${esc(back[1])}</a>
    <header class="panel btop"><div class="row btitle"><div><div class="row"><h1>${esc(t.customer || t.company || "Billing request")}</h1>${billBadge(t)}${noKyc ? '<span class="badge red">KYC missing</span>' : ""}</div><p class="muted bsub">${esc([t.customer && t.company ? t.company : "", t.country].filter(Boolean).join(" · ")) || "Country not known yet"}</p></div><div class="spacer"></div>
      <div class="bfacts"><strong>${esc(t.amount_text) || "No amount"}</strong><span class="muted small">${t.billed_by ? `Billed by <strong>${esc(t.billed_by)}</strong>` : "Choose the country first"}${open && t.billed_as && (t.billed_as === "INTL" || t.currency === "USD") ? ` · <a href="#" id="bwhoagain">Let ${esc(t.billed_as === "own" ? t.usd_name : t.own_name)} bill instead</a>` : ""}</span></div></div>
      ${t.status === "closed" || (t.old && open) ? "" : billSteps(t, linkSent && linkSent.sent_at)}</header>
    <div id="bmsg"></div>
    <div class="bsplit ${composer ? "writing" : ""}"><div class="bmain"><p class="bnow">${next ? `Next: <strong>${esc(next)}</strong>` : t.status === "closed" ? "<strong>Closed without billing</strong>" : "<strong>All done</strong>"}</p>${asks}${editDetails ? details : ""}
      ${now.map((x) => x.html).join("")}
      ${!next && t.status === "recorded" ? `<div class="panel bfine"><strong>The client has the invoice and the receipt.</strong> <span class="muted">Nothing is left to do for this request.</span></div>` : ""}
      ${over.length ? `<section class="panel bdone" aria-label="Done so far">${over.map((x) => x.html).join("")}</section>` : ""}
      <details class="bhist"><summary>History</summary>${log.length ? `<h3>Emails sent from here</h3>${log.map((d) => `<details><summary>${BILL_KINDS[d.kind]} to ${esc(d.to)} · ${d.state === "sending" ? "sending now" : esc(billWhen(d.sent_at))} · ${esc(d.sent_by || "")}</summary><pre class="bmail">${esc(d.body)}</pre></details>`).join("")}<h3>Everything that happened</h3>` : ""}<ul class="small">${t.history
        .slice()
        .reverse()
        .map((h) => `<li>${esc(billWhen(h.at))} · ${esc(h.by)}: ${esc(h.what)}</li>`)
        .join("")}</ul></details>
      <p class="bend">${open ? '<button class="blinkbtn" id="bclose">Close without billing</button>' : `<button class="blinkbtn" id="bundo">${{ recorded: "Undo: not recorded yet", paid: "Undo the payment", closed: "Open again" }[t.status]}</button>`}</p>
    </div><aside class="bside ${composer ? "writing" : ""}" aria-label="Emails">${
      composer
        ? `<div class="panel" id="bdraft"><div class="row"><h2>${draft.kind === "invoice" && t.receipt && t.receipt.url ? "Invoice and receipt" : BILL_KINDS[draft.kind]} email</h2><div class="spacer"></div><button class="blinkbtn" data-discard="${esc(draft.id)}">Discard</button></div>${draft.state === "failed" ? `<div class="error">This email was not sent. ${esc(draft.error || "")}</div>` : ""}
      <div class="bto"><label for="bdto">To</label><input type="text" id="bdto" value="${esc(draft.to)}"><label for="bdcc">Cc</label><input type="text" id="bdcc" value="${esc(draft.cc)}"></div>
      ${t.email && !draft.to.split(", ").includes(t.email.toLowerCase()) ? `<p class="small muted">This goes to the person who asked for it. <button class="blinkbtn" data-draft="${draft.kind}" data-customer="1">Write to ${esc(t.email)} instead</button></p>` : ""}
      <label for="bdbody" class="sr">Message</label><textarea id="bdbody" rows="11">${esc(draft.body)}</textarea>
      ${billFiles(t, draft)}
      ${draft.kind === "invoice" && open && !t.link ? '<p class="bnolink" role="note"><strong>This email has no payment link.</strong> Paste it under Payment link and save it, unless the client pays another way.</p>' : ""}
      <div class="row" style="margin-top:12px">${t.send_from ? '<button data-send="send">Send</button>' : ""}<button class="${t.send_from ? "blinkbtn" : "secondary"}" id="bcopy">Copy message</button><button class="${t.send_from ? "blinkbtn" : "secondary"}" data-send="sent-by-hand">I sent it myself</button><span id="bdmsg"></span></div>
      <p class="small muted">${t.send_from ? `Goes out from ${esc(t.send_from)} as a reply in the same conversation.` : 'No connected mailbox received this request. Copy the message, send it from your email, then click "I sent it myself".'}</p></div>`
        : ""
    }
    ${editDetails ? "" : details}<section class="panel bconv" aria-label="Emails of this request"><h2>Emails</h2>${t.messages
      .map((m, i) => {
        const [who, mail] = billSender(m.from);
        return `<details class="bmsgs" ${i === t.messages.length - 1 ? "open" : ""}><summary><span class="bface" aria-hidden="true">${esc((m.own ? "A" : who[0] || "?").toUpperCase())}</span><span class="bwho"><strong title="${esc(mail)}">${m.own ? "Accounts team" : esc(who)}</strong><span class="muted small">${esc(billWhen(m.date))}</span></span></summary><div class="btext">${esc(m.text)}</div>${m.files || m.url ? `<p class="small bopen">${m.url ? `<a href="${esc(m.url)}" target="_blank" rel="noopener">Open in Gmail</a>` : ""}${m.files ? ` <span class="badge grey">${m.files} attachment${m.files === 1 ? "" : "s"}</span>` : ""}</p>` : ""}</details>`;
      })
      .reverse()
      .join("")}</section></aside></div>`;
  billReturnLink($app.querySelector("a"));
  bindBillTicket(t);
  billShowMissed();
  billWatch(t);
}

// A step of a request. done: a line in the list of what is finished; otherwise a card of its own. A step whose turn has
// not come is only in the progress bar.
const billBox = (title, state, right, body) => ({
  done: state === "done",
  html:
    state === "done"
      ? `<div class="bdonerow" data-step="${title}"><span class="btick" aria-hidden="true">✓</span><div class="bdonetext"><strong>${title}</strong>${body ? `<div class="muted small">${body}</div>` : ""}</div>${right}</div>`
      : `<section class="panel bbox" aria-label="${title}" data-step="${title}"><div class="row"><h2>${title}</h2><div class="spacer"></div>${right}</div>${body ? `<div class="bboxin">${body}</div>` : ""}</section>`,
});
// The way of a request, from the first check to the papers, with what is known about each step.
function billSteps(t, sentAt) {
  const kyc = t.kyc.status !== "missing",
    out = t.status !== "new",
    paid = !!t.payment || t.status === "recorded",
    all = t.status === "recorded" && !billToSend(t),
    inv = t.status === "invoice_sent" || paid,
    day = (iso) => dmy(iso.slice(0, 10));
  const list = [
      [
        "KYC",
        kyc,
        t.kyc.status === "waived"
          ? "Skipped"
          : kyc
            ? "Received"
            : t.kyc_docs
              ? "Documents arrived"
              : t.kyc_asked
                ? "Asked, waiting"
                : "Not asked yet",
      ],
      t.invoice_first
        ? ["Invoice", inv, inv ? "Sent" : "Before the payment"]
        : ["Payment link", out, out ? (sentAt ? `Sent ${day(sentAt)}` : "Sent") : "Not sent yet"],
      [
        "Payment",
        paid,
        paid && t.payment
          ? `Received ${dmy(t.payment.received_on)}`
          : out
            ? "Waiting"
            : t.invoice_first
              ? "After the invoice"
              : "After the link",
      ],
      [t.invoice_first ? "Receipt" : "Invoice and receipt", all, all ? "Sent" : paid ? "To send" : "After the payment"],
    ],
    at = list.findIndex((x) => !x[1]);
  return `<ol class="bsteps" aria-label="Progress">${list.map(([l, ok, sub], i) => `<li class="${ok ? "done" : i === at ? "now" : ""}" ${i === at ? 'aria-current="step"' : ""}><span class="bdot" aria-hidden="true">${ok ? "✓" : i + 1}</span><strong>${l}</strong><small>${sub}</small></li>`).join("")}</ol>`;
}
const billSender = (from) => {
  const m = (from || "").match(/^\s*"?([^"<]*?)"?\s*<([^>]+)>/);
  return m ? [m[1] || m[2], m[2]] : [from || "Pasted request", ""];
};
const billAsk = (title, text, buttons) =>
  `<div class="bask"><strong>${title}</strong><p>${text}</p>${buttons ? `<div class="row">${buttons}</div>` : ""}</div>`;
// One switch: on writes the KYC email. Once the documents are here it only says so.
function billKycSwitch(t, asked) {
  if (t.kyc.status === "received") return '<button class="blinkbtn" data-kyc="missing">Change</button>';
  const on =
    t.kyc.status === "missing" &&
    (asked || t.drafts.some((d) => d.kind === "kyc_request" && ["draft", "failed", "sending"].includes(d.state)));
  return `${t.kyc.status === "waived" ? '<span class="badge amber">Continuing without KYC</span>' : ""}<label class="bswitch"><input type="checkbox" role="switch" id="bkyc" ${on ? "checked" : ""}><span class="btrack" aria-hidden="true"></span>Ask for KYC</label>`;
}
// The files that go with the email.
function billFiles(t, d) {
  const files = [
    d.kind === "invoice" && t.invoice.url && ["Invoice " + t.invoice.number, t.invoice.url],
    ["invoice", "receipt"].includes(d.kind) &&
      t.receipt &&
      t.receipt.url && ["Receipt " + t.receipt.number, t.receipt.url],
  ].filter((x) => x && x[1].includes("/billing/invoice/"));
  return files.length
    ? `<div class="bfiles"><span class="muted small">Attached</span>${files.map(([l, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(l)}.pdf</a>`).join("")}</div>`
    : "";
}

// What this app did in Giddh for the request, and what can be done next.
function billGiddh(t) {
  const G = t.giddh,
    box = (cls, text) => `<div class="${cls}">${text}</div>`,
    check =
      '<div class="row" style="margin-top:8px"><button class="secondary" data-giddh="recheck">Check in Giddh</button></div>';
  if (t.status === "closed" || t.status === "recorded") return "";
  if (G.state === "working") return box("info", "Giddh is being updated. Reload the page in a moment.");
  if (G.state === "unclear")
    return box(
      "error",
      `<strong>Giddh gave no clear answer.</strong> ${esc(G.error || "")} Nothing is repeated until you check.${check}`,
    );
  if (G.state === "wrong") return box("error", `${esc(G.error || "")}${check}`);
  const failed = G.state === "failed" ? box("error", `Not recorded in Giddh. ${esc(G.error || "")}`) : "";
  if (!t.giddh_ready) return failed;
  if (t.status === "paid")
    return (
      failed +
      `<div class="row" style="margin-bottom:8px"><button data-giddh="record">${G.uid ? "Record the receipt in Giddh" : "Record the invoice and receipt in Giddh"}</button></div>`
    );
  return failed;
}

// Draws the request again. Text typed in a form that is not part of this answer is put back afterwards.
async function billRedraw(id, r, sent = () => false) {
  const kept = billEdits()
    .filter((el) => el.id && !sent(el))
    .map((el) => [el.id, billSaved(el), el.type === "checkbox" ? el.checked : el.value, el]);
  billTyped.clear();
  await renderBillTicket(id, r);
  for (const [name, was, value, old] of kept) {
    const el = document.getElementById(name);
    if (!el || el === old || el.disabled || el.tagName !== old.tagName || billSaved(el) !== was) continue;
    if (el.type === "checkbox") el.checked = value;
    else el.value = value;
    const fold = el.closest("details"),
      form = el.closest("#bdetails");
    if (fold) fold.open = true;
    if (form && form.hidden) document.getElementById("bedit")?.click();
    billTyped.add(el);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
}

// An open request looks for news every 20 seconds: a reply, or what a colleague did. It never takes text away from somebody who is typing.
let billActing = 0; // actions on their way
function billWatch(t) {
  const here = `#/billing/request/${t.id}`;
  stopPolling();
  pollTimer = setTimeout(async () => {
    if (location.hash !== here) return;
    if (document.hidden || billActing) return billWatch(t);
    let r;
    try {
      r = await api(`/api/billing/tickets/${t.id}`);
    } catch (e) {
      if (e.message !== "signin") billWatch(t);
      return;
    }
    if (location.hash !== here || billActing) return;
    if (r.updated_at === t.updated_at) return billWatch(t);
    const typing = billEdits().length || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if (!typing) {
      const y = scrollY;
      await renderBillTicket(t.id, r);
      scrollTo(0, y);
      return;
    }
    if (!document.getElementById("bnews")) {
      document
        .getElementById("bmsg")
        .insertAdjacentHTML(
          "afterbegin",
          '<div class="info" id="bnews" role="status">Something new happened in this request. <button type="button" class="blinkbtn">Show it</button> What you are typing stays.</div>',
        );
      document.querySelector("#bnews button").onclick = () => billRedraw(t.id);
    }
    billWatch(t);
  }, 20000);
}

function bindBillTicket(t) {
  const $ = (id) => document.getElementById(id),
    base = `/api/billing/tickets/${t.id}`;
  const here = `#/billing/request/${t.id}`;
  // These steps remove or replace the email that is being written.
  const dropsEmail = (path, body, method) =>
    method === "PUT"
      ? [...document.querySelectorAll("#bdetails [data-k], #bf-first, #bqlink")].some(billChanged)
      : (path.startsWith("/drafts") && !/\/(send|sent-by-hand)$/.test(path)) ||
        ["/who-bills", "/invoice"].includes(path) ||
        (path === "/sum" && body.use === "expected") ||
        (path === "/offered" && body.use) ||
        (path === "/invoice-first" &&
          t.drafts.some((x) => x.state === "draft" && ["payment_link", "invoice"].includes(x.kind)));
  const act = async (path, body, msg, btn, method = "POST") => {
    // every answer is the whole request again
    const drops = dropsEmail(path, body, method);
    if (
      drops &&
      billEdits().some((el) => el.closest("#bdraft")) &&
      !confirm("What you changed in the email on this page will be lost. Continue?")
    )
      return false;
    if (btn) btn.disabled = true;
    billActing++;
    try {
      const r = await api(base + path, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
      if (!location.hash.startsWith(here)) return true; // another page is open by now
      // Text in the other forms is not part of this answer, so it stays.
      await billRedraw(
        t.id,
        r,
        (el) =>
          (btn && btn.form && el.form === btn.form) ||
          (method === "PUT" && !!el.closest("#bdetails, #bqlink")) ||
          (path === "/invoice-first" && el.id === "bqlink") ||
          (drops && !!el.closest("#bdraft")),
      );
      return true;
    } catch (e) {
      // Unusual but possible: a person may say that it is right.
      if (e.message.startsWith("Please check: ") && location.hash.startsWith(here)) {
        if (confirm(e.message.slice(14) + " Is that right?"))
          return await act(path, { ...body, sure: true }, msg, btn, method);
        if (btn) btn.disabled = false;
        return false;
      }
      if (billLost(e) && path.endsWith("/send")) {
        whetherSent(path.split("/")[2]);
        return true; // the buttons stay off until it is clear
      }
      billFail(msg?.isConnected ? msg : $("bmsg"), e, here, billTitle(t));
      if (btn) btn.disabled = false;
      return false;
    } finally {
      billActing--;
    }
  };
  // The connection was lost while an email was going out: the server knows what became of it.
  const whetherSent = async (did) => {
    const say = (kind, text) => {
      if ($("bdmsg")) $("bdmsg").innerHTML = `<div class="${kind}" role="status">${text}</div>`;
    };
    say("info", "The connection was lost while sending. Looking whether the email went out…");
    for (;;) {
      await new Promise((ok) => setTimeout(ok, 3000));
      if (!location.hash.startsWith(here)) return;
      let r;
      try {
        r = await api(base);
      } catch (e) {
        if (!billLost(e)) return;
        continue;
      }
      const state = (r.drafts.find((x) => x.id === did) || {}).state;
      if (state === "sending") continue;
      if (state === "draft") {
        say("error", "The email was not sent. Your text is still here, so you can send it again.");
        document.querySelectorAll("[data-send]").forEach((x) => (x.disabled = false));
        return;
      }
      await billRedraw(t.id, r, (el) => !!el.closest("#bdraft"));
      if (state === "sent")
        $("bmsg").innerHTML =
          '<div class="info" role="status">The connection was lost for a moment, but the email was sent.</div>';
      return;
    }
  };
  const on = (sel, fn) => document.querySelectorAll(sel).forEach((b) => (b.onclick = () => fn(b)));
  on("[data-kyc]", (b) => act("/kyc", { status: b.dataset.kyc }, null, b));
  if ($("bkyc"))
    $("bkyc").onchange = async (ev) => {
      const box = ev.target,
        draft = t.drafts.find((d) => d.kind === "kyc_request" && ["draft", "failed"].includes(d.state));
      box.disabled = true;
      let ok = true;
      if (box.checked)
        ok =
          (t.kyc.status !== "waived" || (await act("/kyc", { status: "missing" }))) &&
          (await act("/drafts", {
            kind: "kyc_request",
            to_customer: !!t.email,
          }));
      else if (draft) ok = await act(`/drafts/${draft.id}`, null, null, null, "DELETE");
      else
        ok =
          confirm("The client was already asked for KYC. Continue without waiting for it?") &&
          (await act("/kyc", { status: "waived" }));
      if (!ok && document.body.contains(box)) {
        box.checked = !box.checked;
        box.disabled = false;
      }
      if (ok && $("bdbody")) {
        if (innerWidth <= 1100) $("bdraft").scrollIntoView({ block: "start" });
        $("bdbody").focus({ preventScroll: true });
      }
    };
  const typed = () => ($("bqlink") ? $("bqlink").value.trim() : "");
  // What stands in the link box is saved on the way, so that it cannot be forgotten.
  const keepLink = async (btn) =>
    !typed() || typed() === t.link || act("", details({ link: typed() }), null, btn, "PUT");
  if ($("bqsave"))
    $("bqsave").onclick = async (ev) => {
      const mail = t.drafts.find((d) => d.kind === "invoice" && d.state === "draft"); // the email is written again, now with the link
      if ((await act("", details({ link: typed() }), null, ev.target, "PUT")) && mail && typed() !== t.link)
        act("/drafts", {
          kind: "invoice",
          to_customer: !!t.email && mail.to.split(", ").includes(t.email.toLowerCase()),
        });
    };
  if ($("bfirst"))
    $("bfirst").onchange = async (ev) => {
      const box = ev.target,
        was = box.checked;
      box.disabled = true;
      if (!(await act("/invoice-first", { on: box.checked, link: typed() }))) {
        box.checked = !was;
        box.disabled = false;
      }
    };
  on("[data-discard]", (b) => act(`/drafts/${b.dataset.discard}`, null, null, b, "DELETE"));
  if ($("bsameclose"))
    $("bsameclose").onclick = (ev) => act("/close", { reason: "The same request came twice" }, null, ev.target);
  on("[data-giddh]", async (b) => {
    const was = b.dataset.giddh;
    if (was === "invoice" && !(await keepLink(b))) return;
    b.textContent = "Asking Giddh…";
    act("/giddh/" + was, {}, null, b).then((ok) => {
      if (!ok) renderBillTicketButton(b, was);
    });
  });
  if ($("bedit"))
    $("bedit").onclick = (ev) => {
      const show = $("bdetails").hidden;
      $("bdetails").hidden = !show;
      $("bfactlist").hidden = show;
      ev.target.setAttribute("aria-expanded", show);
      ev.target.textContent = show ? "Close" : billOpen(t) ? "Edit" : "Show all";
    };
  on("[data-sum]", (b) => act("/sum", { use: b.dataset.sum }, null, b));
  on("[data-offered]", (b) => act("/offered", { use: !!b.dataset.offered }, null, b));
  on("[data-who]", (b) => act("/who-bills", { who: b.dataset.who }, null, b));
  if ($("bwhoagain"))
    $("bwhoagain").onclick = (ev) => {
      ev.preventDefault();
      if (ev.target.disabled) return; // a link: act only marks it
      act("/who-bills", { who: t.billed_as === "own" ? "INTL" : "own" }, null, ev.target);
    };
  if ($("bsep")) $("bsep").onclick = (ev) => act("/separate", null, null, ev.target);
  if ($("bstill")) $("bstill").onclick = (ev) => act("/still-to-bill", null, null, ev.target);
  if ($("bbefore")) {
    $("bbd").value = (t.received_at || "").slice(0, 10);
    $("bbefore").onsubmit = (ev) => {
      ev.preventDefault();
      act(
        "/already-billed",
        {
          number: $("bbn").value,
          gateway: $("bbg").value,
          received_on: $("bbd").value,
        },
        $("bbmsg"),
        ev.submitter,
      );
    };
  }
  if ($("brate"))
    $("brate").onsubmit = (ev) => {
      ev.preventDefault();
      act("/rate", { rate: +$("brv").value.replace(",", ".") || 0 }, $("brmsg"), ev.submitter);
    };
  if ($("brem"))
    $("brem").onchange = async (ev) => {
      const box = ev.target;
      if (!(await act("/reminders", { on: box.checked }, null, box))) box.checked = !box.checked;
    };
  on("[data-settle]", (b) => act(`/settle/${b.dataset.settle}`, { went_out: !!b.dataset.out }, null, b));
  const details = (more) => {
    const f = { invoice_first: $("bf-first") ? $("bf-first").checked : !!t.invoice_first };
    document.querySelectorAll("#bdetails [data-k]").forEach((x) => (f[x.dataset.k] = x.value));
    return {
      link: $("bqlink") ? $("bqlink").value.trim() : t.link || "",
      ...f,
      ...more,
    };
  };
  on("[data-draft]", async (b) => {
    const link = b.dataset.draft === "payment_link" && $("bqlink") ? typed() : null;
    if (b.dataset.draft === "invoice" && !(await keepLink(b))) return;
    if (link === "") {
      $("bqlink").focus();
      return billError($("bmsg"), {
        message: "Add the payment link first. It must start with https://",
      });
    }
    if (
      link !== null &&
      t.kyc.status === "missing" &&
      !confirm("KYC has not been asked for. Send the payment link without KYC?")
    )
      return;
    if (link !== null && link !== t.link && !(await act("", details({ link }), null, b, "PUT"))) return;
    if (link !== null && t.kyc.status === "missing" && !(await act("/kyc", { status: "waived" }, null, b))) return;
    if (await act("/drafts", { kind: b.dataset.draft, to_customer: !!b.dataset.customer }, null, b)) {
      const d = $("bdraft");
      if (d) {
        if (innerWidth <= 1100) d.scrollIntoView({ block: "start" });
        $("bdbody").focus({ preventScroll: true });
      }
    }
  });
  const d = t.drafts.find((x) => x.state === "draft") || t.drafts.find((x) => x.state === "failed");
  on("[data-send]", async (b) => {
    const all = document.querySelectorAll("[data-send]");
    if (
      d.kind === "invoice" &&
      billOpen(t) &&
      !(t.link && $("bdbody").value.includes(t.link)) &&
      !confirm("This invoice email has no payment link, so the client cannot pay from it. Send it anyway?")
    )
      return;
    all.forEach((x) => (x.disabled = true));
    if (b.dataset.send === "send") $("bdmsg").innerHTML = '<span class="spinner"></span>Sending…';
    if (
      !(await act(
        `/drafts/${d.id}/${b.dataset.send}`,
        { to: $("bdto").value, cc: $("bdcc").value, body: $("bdbody").value },
        $("bdmsg"),
      ))
    )
      all.forEach((x) => (x.disabled = false));
  });
  if ($("bcopy"))
    $("bcopy").onclick = async () => {
      try {
        await navigator.clipboard.writeText($("bdbody").value);
        $("bdmsg").textContent = "Copied";
      } catch (e) {
        $("bdbody").select();
        $("bdmsg").textContent = "Press Ctrl+C to copy";
      }
    };
  if ($("bseen")) $("bseen").onclick = (ev) => act("/seen", null, null, ev.target);
  if ($("bundo"))
    $("bundo").onclick = (ev) => {
      if (
        confirm(
          t.giddh.uid
            ? "Take the last step back here? The entries in Giddh stay as they are."
            : "Take the last step back?",
        )
      )
        act("/undo", null, null, ev.target);
    };
  if ($("bclose"))
    $("bclose").onclick = (ev) => {
      const reason = prompt("Why is this request not billed?");
      if (reason && reason.trim()) act("/close", { reason }, null, ev.target);
    };
  $("bdetails").onsubmit = (ev) => {
    ev.preventDefault();
    act("", details(), $("bfmsg"), ev.submitter, "PUT");
  };
  if ($("binv"))
    $("binv").onsubmit = (ev) => {
      ev.preventDefault();
      act(
        "/invoice",
        {
          number: $("bin").value,
          url: $("biu").value,
          recorded: !!$("bir") && $("bir").checked,
        },
        $("bimsg"),
        ev.submitter,
      );
    };
  if ($("bpay")) {
    const n = new Date();
    $("bpd").value =
      `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
    const other = () => {
      $("bpcw").hidden = Math.round(parseFloat($("bpa").value.replace(/,/g, "")) * 100) === t.amount || !$("bpa").value;
      if ($("bpcw").hidden) $("bpc").checked = false;
    };
    $("bpa").oninput = other;
    $("bpay").onsubmit = (ev) => {
      ev.preventDefault();
      act(
        "/payment",
        {
          amount: $("bpa").value,
          gateway: $("bpg").value,
          reference: $("bpr").value,
          received_on: $("bpd").value,
          confirm: $("bpc").checked,
          no_kyc: !!$("bpk") && $("bpk").checked,
          giddh: !!$("bpgi") && $("bpgi").checked,
        },
        $("bpmsg2"),
        ev.submitter,
      );
    };
  }
}

const renderBillTicketButton = (b, was) => {
  b.textContent = {
    invoice: "Create invoice in Giddh",
    record: "Record in Giddh",
    recheck: "Check in Giddh",
  }[was];
};

// ------------------------------------------------------------------ settings (administrators)
const BILL_WHERE = {
  IN: "India",
  UK: "United Kingdom",
  UAE: "United Arab Emirates",
  INTL: "All other countries",
};
const billCurrencies = (v, none) =>
  (none ? `<option value="">${none}</option>` : "") +
  BILL.options.currencies.map((c) => `<option ${c === v ? "selected" : ""}>${c}</option>`).join("");
// viaSocket's connect page may end anywhere, so the app asks viaSocket whether a mailbox was connected.
const billConnecting = () => Date.now() - (+localStorage.getItem("billConnect") || 0) < 20 * 60000;
async function billFindMailbox() {
  const waited = billConnecting() && !location.hash.split("/")[3],
    box = document.getElementById("bboxmsg");
  localStorage.removeItem("billConnect");
  if (waited) box.innerHTML = '<p class="muted" style="margin:12px 0 0">Checking the mailbox connection…</p>';
  let r = {};
  for (let i = 0; i < (waited ? 4 : 1); i++) {
    if (i) await new Promise((ok) => setTimeout(ok, 3000));
    if (!document.body.contains(box) || !location.hash.startsWith("#/billing/settings")) return;
    try {
      r = await jpost("/api/billing/mailboxes/find");
    } catch (e) {
      r = { found: [], error: e.message };
    }
    if (r.error || r.found.length) break;
  }
  if (!document.body.contains(box) || !location.hash.startsWith("#/billing/settings") || r.error === "signin") return;
  if (r.found.length) {
    if (location.hash === "#/billing/settings/connected") renderBillSettings(true);
    else location.hash = "#/billing/settings/connected";
  } else if (r.error) box.innerHTML = `<div class="error" role="alert" style="margin-top:12px">${esc(r.error)}</div>`;
  else if (r.half)
    box.innerHTML =
      '<div class="error" role="alert" style="margin-top:12px">A mailbox sign-in was started but its last step was not finished. Click Connect a mailbox again and go through every step.</div>';
  else if (waited && !document.querySelector("[data-drop]"))
    box.innerHTML =
      '<div class="error" role="alert" style="margin-top:12px">viaSocket has no finished mailbox connection. Click Connect a mailbox again and allow every permission on Google\'s page.</div>';
  else box.innerHTML = "";
}

let billUnsaved = false; // something typed in the settings is not saved yet
window.addEventListener("beforeunload", (ev) => {
  if (billDrafted() || billPending()) ev.preventDefault();
});

let billWait = null; // the timer that watches for a Giddh sign-in made in another window

// keep: the same page is only brought up to date, so what was typed and not saved stays.
async function renderBillSettings(keep) {
  if (!location.hash.startsWith("#/billing/settings")) return;
  clearInterval(billWait);
  let s, d;
  try {
    [s, d, BILL.options] = await Promise.all([
      api("/api/billing/settings"),
      api("/api/billing"),
      api("/api/billing/options"),
    ]);
  } catch (e) {
    if (location.hash.startsWith("#/billing/settings"))
      billError((keep && document.getElementById("bsmsg")) || $app, e);
    return;
  }
  if (!location.hash.startsWith("#/billing/settings")) return;
  const oldForm = keep && billUnsaved && document.getElementById("bset"),
    typed = keep ? [...billCoTyped].map((k) => [k, document.getElementById("bco-" + k).billNow()]) : [];
  if (!keep) billCoTyped.clear();
  const note =
    {
      connected: '<div class="info">The mailbox is connected.</div>',
      failed: '<div class="error">The mailbox was not connected. Try again.</div>',
      giddh: '<div class="info">The Giddh account is connected.</div>',
      "giddh-failed": '<div class="error">Giddh was not connected. Try again.</div>',
      cancelled: '<div class="info">Connecting was cancelled.</div>',
    }[location.hash.split("/")[3]] || "";
  const linkRow = (
    x,
  ) => `<tr class="blink"><td data-l="Company"><select data-l="entity" aria-label="Company">${Object.keys(BILL_WHERE)
    .map((k) => `<option value="${k}" ${x.entity === k ? "selected" : ""}>${esc(s.companies[k].name)}</option>`)
    .join(
      "",
    )}</select></td><td data-l="Currency"><select data-l="currency" aria-label="Currency">${billCurrencies(x.currency)}</select></td>
    <td data-l="Amount"><input type="text" inputmode="decimal" data-l="amount" aria-label="Amount" value="${esc(x.amount)}"></td><td data-l="Link" class="burl"><input type="text" data-l="url" aria-label="Payment link" placeholder="https://" value="${esc(x.url)}"></td><td><button type="button" class="secondary" data-dropl>Remove</button></td></tr>`;
  const hashNote = location.hash.split("/")[3] || "";
  if (/^giddh/.test(hashNote)) BILL.stab = "companies";
  else if (hashNote || billConnecting()) BILL.stab = "email";
  const tab = (BILL.stab = BILL.stab || (d.mailboxes.length ? "companies" : "email")),
    at = (k) => `data-pane="${k}" ${tab === k ? "" : "hidden"}`;
  $app.innerHTML = `<a href="#/billing" class="small">← Billing</a><h1>Billing settings</h1>${note}<div id="bsmsg"></div>
    <div class="bview bstabs" role="tablist">${[
      ["companies", "Companies"],
      ["email", "Email"],
      ["links", "Payment links"],
      ["reminders", "Reminders"],
    ]
      .map(([k, l]) => `<button type="button" role="tab" data-stab="${k}" aria-selected="${tab === k}">${l}</button>`)
      .join("")}</div>
    <div ${at("companies")}><p class="muted">The client's country decides which company bills. Open one to set it up.</p>
    ${Object.keys(BILL_WHERE)
      .map(
        (k) => `<section class="panel bco" id="bco-${k}" data-co="${k}" aria-label="${esc(BILL_WHERE[k])}"></section>`,
      )
      .join("")}</div>
    <div class="panel" ${at("email")}><h2>Mailboxes</h2>${d.mailboxes.length ? `<div style="overflow-x:auto"><table class="bstack"><thead><tr><th>Address</th><th>Last checked</th><th></th></tr></thead><tbody>${d.mailboxes.map((b) => `<tr><td class="wrap">${esc(b.email)}</td><td class="wrap" data-l="Last checked">${b.error ? `<span class="neg">${esc(b.error)}</span>` : esc(billWhen(b.checked_to)) || "Not yet"}</td><td><button class="secondary" data-drop="${esc(b.email)}">Stop reading</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">None connected.</p>'}
      ${d.can_connect ? '<div class="row" style="margin-top:12px"><button id="bconn">Connect a mailbox</button><span class="small muted">You sign in on Google\'s page. This app can then read the mail and reply, nothing else.</span></div><div id="bboxmsg"></div>' : '<p class="small muted">To connect a mailbox, set the VIASOCKET_* values on the server.</p>'}
      ${d.mailboxes.length ? '<div class="row" style="margin-top:14px"><label for="bold" style="margin:0">Also read older mail, from</label><input type="date" id="bold" style="width:auto"><button class="secondary" id="boldgo">Read older mail</button></div>' : ""}</div>
    <form id="bset"><div class="panel" ${at("email")}><h2>Sales team</h2><label for="bsend">Email addresses, one per line</label><textarea id="bsend" rows="5" placeholder="name@company.com, or @company.com for everyone">${esc(s.senders.join("\n"))}</textarea><p class="small muted">Only emails from these addresses become requests. When this is empty, any email that asks for a payment link or an invoice does.</p>
        <label for="bstart">Read a new mailbox from</label><input type="date" id="bstart" value="${esc(s.start_from)}" style="width:auto"><p class="small muted">Without a date, a new mailbox is read from two days back.</p><div class="row"><button type="submit">Save sales team</button><span data-bsaid></span></div></div>
      <div class="panel" ${at("links")}><h2>Saved payment links</h2><p class="small muted" style="margin-top:0">A link is filled in when the company, currency and amount all match.</p><div style="overflow-x:auto"><table class="blinks bstack"><thead><tr><th>Company</th><th>Currency</th><th>Amount</th><th>Link</th><th></th></tr></thead><tbody id="blinks">${s.links.map(linkRow).join("")}</tbody></table></div><div class="row" style="margin-top:10px"><button type="button" class="secondary" id="baddl">Add a link</button><button type="submit">Save links</button><span data-bsaid></span></div></div>
      <div class="panel" ${at("reminders")}><h2>Reminders</h2><label style="font-weight:400"><input type="checkbox" id="bauto" ${s.auto_reminders ? "checked" : ""}> Send reminders by themselves</label><p class="small muted">For invoices sent before the payment: after 5 days, then every 3 days, at most 5 times, Monday to Saturday between 10 am and 6 pm. They go to the customer, with the salesperson in copy. When this is off, a reminder is only suggested and a person sends it. A payment link that is not paid is always only suggested.</p><div class="row"><button type="submit">Save reminders</button><span data-bsaid></span></div></div></form>`;
  if (oldForm) {
    document.getElementById("bset").replaceWith(oldForm);
    oldForm.querySelectorAll("[data-pane]").forEach((x) => {
      x.hidden = x.dataset.pane !== tab;
    });
  }
  Object.keys(BILL_WHERE).forEach((k) => billCompany(k, s.companies));
  for (const [k, was] of typed)
    billCompany(k, s.companies, { ...was, found: s.companies[k].connected ? was.found : null });
  if (d.can_connect) billFindMailbox();
  const $ = (id) => document.getElementById(id),
    msg = $("bsmsg");
  document.querySelectorAll("[data-stab]").forEach(
    (b) =>
      (b.onclick = () => {
        BILL.stab = b.dataset.stab;
        document.querySelectorAll("[data-stab]").forEach((x) => x.setAttribute("aria-selected", x === b));
        document.querySelectorAll("[data-pane]").forEach((x) => {
          x.hidden = x.dataset.pane !== BILL.stab;
        });
      }),
  );
  const drops = () =>
    document.querySelectorAll("[data-dropl]").forEach(
      (b) =>
        (b.onclick = () => {
          b.closest("tr").remove();
          changed();
        }),
    );
  // Every Save button of this form saves all of it; until then each one says so, and closing or reloading the page asks first.
  const said = [...document.querySelectorAll("[data-bsaid]")],
    tell = (text) =>
      said.forEach((x) => {
        x.textContent = text;
      });
  const changed = () => {
    billUnsaved = true;
    tell("Not saved yet");
  };
  billUnsaved = !!oldForm;
  $("bset").addEventListener("input", changed);
  drops();
  $("baddl").onclick = () => {
    $("blinks").insertAdjacentHTML("beforeend", linkRow({ entity: "INTL", currency: "USD", amount: "", url: "" }));
    drops();
    changed();
  };
  document.querySelectorAll("[data-drop]").forEach(
    (b) =>
      (b.onclick = async () => {
        if (!confirm(`Stop reading ${b.dataset.drop}? Its requests stay here.`)) return;
        try {
          await api("/api/billing/mailboxes/" + encodeURIComponent(b.dataset.drop), { method: "DELETE" });
          renderBillSettings(true);
        } catch (e) {
          billFail($("bboxmsg") || msg, e, "#/billing/settings", "Billing settings");
        }
      }),
  );
  if ($("bconn"))
    $("bconn").onclick = async () => {
      $("bconn").disabled = true;
      try {
        const { url } = await jpost("/api/billing/mailboxes");
        localStorage.setItem("billConnect", Date.now());
        location.href = url;
      } catch (e) {
        billError($("bboxmsg"), e);
        $("bconn").disabled = false;
      }
    };
  if ($("boldgo"))
    $("boldgo").onclick = async () => {
      if (!$("bold").value) {
        $("bold").focus();
        return;
      }
      try {
        await jpost("/api/billing/sync", { since: $("bold").value });
        if (location.hash.startsWith("#/billing/settings")) location.hash = "#/billing";
      } catch (e) {
        billFail($("bboxmsg") || msg, e, "#/billing/settings", "Billing settings");
      }
    };
  $("bset").onsubmit = async (ev) => {
    ev.preventDefault();
    const body = {
      senders: $("bsend").value.split(/[\n,;]/),
      links: [...document.querySelectorAll(".blink")].map((r) =>
        Object.fromEntries([...r.querySelectorAll("input[data-l], select[data-l]")].map((x) => [x.dataset.l, x.value])),
      ),
      auto_reminders: $("bauto").checked,
      start_from: $("bstart").value || null,
    };
    const here = (ev.submitter && ev.submitter.parentElement.querySelector("[data-bsaid]")) || said[0];
    tell("");
    try {
      await api("/api/billing/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      billUnsaved = false;
      here.textContent = "Saved";
    } catch (e) {
      billFail(here, e, "#/billing/settings", "Billing settings");
    }
  };
  billShowMissed();
}

// One company: its Giddh account, its company there, and the accounts to use. Saved on its own; nothing typed elsewhere is lost.
function billCompany(k, all, keep) {
  const box = document.getElementById("bco-" + k),
    c = all[k],
    g = (keep && keep.giddh) || c.giddh || {},
    found = keep && keep.found,
    own = c.own_login,
    shared = all.shared && !all.shared.ended ? all.shared : null;
  const name = keep ? keep.name : c.name,
    currency = keep ? keep.currency : c.currency,
    ready = !c.missing.length;
  const step = (n, ok, title, inner) =>
    `<div class="bstep"><span class="bnum ${ok ? "ok" : ""}" aria-hidden="true">${ok ? "✓" : n}</span><div class="bbody"><h3>${title}</h3>${inner}</div></div>`;
  const shown = BILL.sco === k;
  box.innerHTML = `<h2><button type="button" class="bcohead" data-open aria-expanded="${shown}"><span class="bcotitle">${esc(BILL_WHERE[k])} <span class="muted">${esc(name)}</span></span>${ready ? '<span class="badge green">Ready</span>' : `<span class="badge amber">${c.missing.length} step${c.missing.length === 1 ? "" : "s"} left</span>`}</button></h2><div data-body ${shown ? "" : "hidden"}>
    ${ready ? "" : `<p class="small muted" style="margin:4px 0 0">Still to do: ${c.missing.map(esc).join(" · ")}</p>`}
    <div class="grid2" style="margin-top:6px"><div><label for="bn-${k}">Company name, as clients see it</label><input type="text" id="bn-${k}" data-c="name" value="${esc(name)}"></div><div><label for="bc-${k}">Bills in</label><select id="bc-${k}" data-c="currency">${billCurrencies(currency, "Any currency")}</select></div></div>
    ${step(
      1,
      c.connected,
      "Giddh account",
      `${
        own && !own.ended
          ? `<div class="row"><span class="badge green">Connected</span><span class="small">Its own account, by ${esc(own.by)} on ${esc(billWhen(own.at))}</span><button type="button" class="secondary" data-logout="${k}">Disconnect</button></div>`
          : `${own ? '<div class="error">The sign-in of this account has ended. Connect it again.</div>' : ""}${shared ? `<div class="row"><span class="badge green">Connected</span><span class="small">Uses the shared account, connected by ${esc(shared.by)} on ${esc(billWhen(shared.at))}</span></div>` : c.connected ? '<p class="small">Connected with a key from the server.</p>' : ""}
        <div class="row" style="margin-top:8px"><button type="button" class="${c.connected ? "secondary" : ""}" data-connect>${c.connected ? "This company has another Giddh account" : "Connect its Giddh account"}</button>${shared ? '<button type="button" class="secondary" data-logout="ALL">Disconnect the shared account</button>' : ""}</div>`
      }<div data-login></div>`,
    )}
    ${step(
      2,
      !!g.company,
      "Company in Giddh",
      `<label for="bg-${k}" class="sr">Unique name</label><div class="row"><input type="text" id="bg-${k}" data-g="company" value="${esc(g.company || "")}" placeholder="Unique name, or the email address of the Giddh login" style="flex:1;width:auto;min-width:200px" ${c.connected ? "" : "disabled"}><button type="button" class="secondary" data-load ${c.connected ? "" : "disabled"}>Find</button></div>
      <div data-gsaid>${found ? `<p class="small"><strong>${esc(found.name)}</strong> · books in ${esc(found.currency)}${found.invoices_left == null ? "" : ` · ${esc(found.invoices_left)} invoices left in the plan`}</p>` : '<p class="small muted">With an email address you get a list to choose from. The unique name is in Giddh under Settings, Company profile.</p>'}</div>`,
    )}
    ${step(3, !!g.income && Object.keys(g.accounts || {}).length > 0 && (k !== "IN" || !!g.tax), "Accounts to use", `<div class="grid2" data-gpick>${billGiddhPick(k, g, found)}</div>${found ? billGiddhHints(k, found) : g.company ? '<p class="small muted">Click "Find" to choose from this company\'s accounts.</p>' : ""}`)}
    <div class="row" style="margin-top:14px"><button type="button" data-save>Save ${esc(name)}</button><span data-saved></span></div></div>`;
  const at = (q) => box.querySelector(q),
    now = (extra) => ({
      name: at('[data-c="name"]').value,
      currency: at('[data-c="currency"]').value,
      giddh: billGiddhRead(box),
      found,
      ...extra,
    }),
    changed = () => {
      billCoTyped.add(k);
      at("[data-saved]").textContent = "Not saved yet";
    };
  box.billNow = now;
  box.oninput = (ev) => {
    if (ev.target.matches("[data-c], [data-g]")) changed();
  };
  if (billCoTyped.has(k)) changed();
  at("[data-open]").onclick = () => {
    // what was typed in another company stays there, only folded
    BILL.sco = BILL.sco === k ? "" : k;
    document.querySelectorAll(".bco").forEach((x) => {
      const on = x.dataset.co === BILL.sco;
      x.querySelector("[data-body]").hidden = !on;
      x.querySelector("[data-open]").setAttribute("aria-expanded", on);
    });
  };
  at("[data-save]").onclick = async (ev) => {
    ev.target.disabled = true;
    try {
      const { found: f, ...body } = now();
      const fresh = await api("/api/billing/companies/" + k, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      billCoTyped.delete(k);
      if (!box.isConnected) return;
      billCompany(k, fresh, {
        ...now(),
        currency: fresh[k].currency,
        name: fresh[k].name,
        giddh: fresh[k].giddh,
      });
      document.querySelector(`#bco-${k} [data-saved]`).textContent = "Saved";
    } catch (e) {
      billFail(at("[data-saved]"), e, "#/billing/settings", `${now().name}, settings`);
      ev.target.disabled = false;
    }
  };
  const load = async (id, btn) => {
    const out = at("[data-gsaid]");
    btn.disabled = true;
    out.innerHTML = '<p class="small"><span class="spinner"></span>Asking Giddh…</p>';
    try {
      if (id.includes("@")) {
        const list = await api(`/api/billing/giddh/${k}/companies?login=${encodeURIComponent(id)}`);
        out.innerHTML = list.length
          ? `<p class="small">Companies of this login:</p>${list.map((x) => `<button type="button" class="secondary bpick" data-pick="${esc(x.unique)}"><strong>${esc(x.name)}</strong> <span class="small muted">${esc(x.unique)}</span></button>`).join("")}`
          : '<p class="small">This login has no companies.</p>';
        out.querySelectorAll("[data-pick]").forEach(
          (b) =>
            (b.onclick = () => {
              at('[data-g="company"]').value = b.dataset.pick;
              changed();
              load(b.dataset.pick, b);
            }),
        );
      } else {
        const f = await api(`/api/billing/giddh/${k}?company=${encodeURIComponent(id)}`);
        billCompany(k, all, now({ found: f }));
        return;
      }
    } catch (e) {
      billError(out, e);
    }
    btn.disabled = false;
  };
  at("[data-load]").onclick = (ev) => {
    const id = at('[data-g="company"]').value.trim();
    if (id) load(id, ev.target);
    else at('[data-g="company"]').focus();
  };
  at('[data-g="company"]').onkeydown = (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      at("[data-load]").click();
    }
  };
  box.querySelectorAll("[data-make]").forEach(
    (b) =>
      (b.onclick = async () => {
        if (!confirm(`Create the account "${b.dataset.make}" under Bank Accounts in ${found.name}, in Giddh?`)) return;
        b.disabled = true;
        try {
          const f = await jpost(`/api/billing/giddh/${k}/account`, {
              company: at('[data-g="company"]').value.trim(),
              gateway: b.dataset.make,
            }),
            g2 = billGiddhRead(box),
            made = f.money.find((m) => m.name === b.dataset.make);
          if (made) {
            g2.accounts[b.dataset.make] = made.unique;
            billCoTyped.add(k);
          }
          billCompany(k, all, now({ found: f, giddh: g2 }));
        } catch (e) {
          billError(at("[data-gsaid]"), e);
          b.disabled = false;
        }
      }),
  );
  box.querySelectorAll("[data-logout]").forEach(
    (b) =>
      (b.onclick = async () => {
        if (
          !confirm(
            b.dataset.logout === "ALL"
              ? "Disconnect the shared Giddh account? Every company that uses it is then without Giddh."
              : "Disconnect this Giddh account?",
          )
        )
          return;
        try {
          await api("/api/billing/giddh-login/" + b.dataset.logout, {
            method: "DELETE",
          });
          renderBillSettings(true);
        } catch (e) {
          billFail(document.getElementById("bsmsg"), e, "#/billing/settings", "Billing settings");
        }
      }),
  );
  if (at("[data-connect]")) at("[data-connect]").onclick = () => billConnect(k, all, now);
}

// Giddh's page skips the question when the browser is already signed in to Giddh, so another account needs another window.
function billConnect(k, all, now) {
  const box = document.querySelector(`#bco-${k} [data-login]`),
    name = document.getElementById("bn-" + k).value || all[k].name,
    none = !all.shared && !Object.keys(BILL_WHERE).some((x) => all[x].own_login);
  if (box.innerHTML) {
    box.innerHTML = "";
    clearInterval(billWait);
    return;
  }
  box.innerHTML = `<div class="bconnect"><p style="margin-top:0"><strong>Sign in to Giddh with ${esc(name)}'s account.</strong> Use a private window: in this one, Giddh may still be signed in to another account.</p>
    ${none ? '<label style="font-weight:400"><input type="checkbox" data-all> This login also opens my other companies</label>' : ""}
    <div class="row" style="margin:8px 0"><button type="button" data-copy>Copy the sign-in link</button><span data-copied class="small"></span></div>
    <ol class="small"><li>Open a private window (Ctrl+Shift+N in Chrome). For each company, close all private windows first.</li><li>Paste the link and sign in with this company's Giddh account.</li><li>When it says "Connected", come back here. This page notices by itself.</li></ol>
    <p class="small muted">You can also send the link to the person who has this Giddh account. It works once, for 30 minutes, and gives them no access to this dashboard.</p>
    <p class="small"><a href="#" data-here>I am signed out of Giddh: open it in this window</a></p></div>`;
  const at = (q) => box.querySelector(q),
    which = () => (at("[data-all]") && at("[data-all]").checked ? "ALL" : k),
    before = JSON.stringify([all.shared, all[k].own_login]);
  at("[data-copy]").onclick = async (ev) => {
    ev.target.disabled = true;
    try {
      const url = (await jpost("/api/billing/giddh-login", { which: which(), link: true })).url;
      try {
        await navigator.clipboard.writeText(url);
        at("[data-copied]").textContent = "Copied. Waiting for the sign-in…";
      } catch (e) {
        at("[data-copied]").innerHTML =
          `<input type="text" readonly aria-label="Sign-in link" value="${esc(url)}" onclick="this.select()">`;
      }
      clearInterval(billWait);
      billWait = setInterval(async () => {
        if (!document.body.contains(box)) {
          clearInterval(billWait);
          return;
        }
        try {
          const fresh = await api("/api/billing/companies");
          if (JSON.stringify([fresh.shared, fresh[k].own_login]) !== before) {
            clearInterval(billWait);
            billCompany(k, fresh, now());
            document.querySelector(`#bco-${k} [data-saved]`).textContent = "Giddh account connected";
            if (fresh.shared)
              Object.keys(BILL_WHERE)
                .filter((x) => x !== k && !fresh[x].giddh.company)
                .forEach((x) =>
                  billCompany(x, fresh, billCoTyped.has(x) ? document.getElementById("bco-" + x).billNow() : undefined),
                );
          }
        } catch (e) {
          /* the next try */
        }
      }, 3000);
    } catch (e) {
      billError(at("[data-copied]"), e);
    }
    ev.target.disabled = false;
  };
  at("[data-here]").onclick = async (ev) => {
    ev.preventDefault();
    try {
      location.href = (await jpost("/api/billing/giddh-login", { which: which() })).url;
    } catch (e) {
      billError(at("[data-copied]"), e);
    }
  };
}

// What is missing in the Giddh company itself, with a way to get it.
function billGiddhHints(k, c) {
  const has = (w) =>
      c.money.some((m) =>
        m.name
          .toLowerCase()
          .replace(/[^a-z]/g, "")
          .includes(w.toLowerCase().replace(/[^a-z]/g, "")),
      ),
    want = (k === "IN" ? ["Razorpay"] : ["Stripe"]).concat("PayPal").filter((w) => !has(w));
  return `${k === "IN" && !c.taxes.length ? '<div class="info small">This company has no GST yet. Add an 18% GST in Giddh under Settings, Taxes, then click "Find" again.</div>' : ""}
    ${want.length ? `<div class="row small" style="margin-top:8px"><span class="muted">Not in Giddh yet:</span>${want.map((w) => `<button type="button" class="secondary" data-make="${w}">Create "${w}" in Giddh</button>`).join("")}</div>` : ""}`;
}

// The accounts and the tax of one company: lists once they are loaded from Giddh, what is saved until then.
function billGiddhPick(k, g, c) {
  const list = (rows, v, none) => {
    const all = rows || [];
    return (
      `<option value="">${none}</option>` +
      (v && !all.some((x) => x.unique === v) ? [{ unique: v, name: v }] : [])
        .concat(all)
        .map(
          (x) =>
            `<option value="${esc(x.unique)}" data-name="${esc(x.name)}" data-rate="${esc(x.rate ?? "")}" ${x.unique === v ? "selected" : ""}>${esc(x.name)}</option>`,
        )
        .join("")
    );
  };
  const one = (key, label, rows, v, none) =>
    `<div><label for="bg-${k}-${key}">${label}</label><select id="bg-${k}-${key}" data-g="${key}" ${c || v ? "" : "disabled"}>${list(rows, v, none)}</select></div>`;
  return (
    one("income", "Income account for the invoices", c && c.income, g.income, "Choose") +
    one("tax", "Tax included in the amount", c && c.taxes, g.tax, "No tax").replace(
      "<select ",
      `<select data-was="${esc(g.tax_rate || 0)}" `,
    ) +
    BILL.options.gateways
      .map((w) =>
        one(
          "acc:" + w,
          w === "Other" ? "Other payments arrive in" : `${w} payments arrive in`,
          c && c.money,
          (g.accounts || {})[w],
          "Not used",
        ),
      )
      .join("")
  );
}
function billGiddhRead(box) {
  const at = (q) => box.querySelector(`[data-g="${q}"]`),
    opt = (q) => at(q).selectedOptions[0],
    tax = opt("tax");
  return {
    company: at("company").value.trim(),
    income: at("income").value,
    income_name: at("income").value ? opt("income").textContent : "",
    tax: at("tax").value,
    tax_rate: at("tax").value ? +(tax.dataset.rate || at("tax").dataset.was || 0) : 0,
    accounts: Object.fromEntries(BILL.options.gateways.map((w) => [w, at("acc:" + w).value]).filter((x) => x[1])),
  };
}
