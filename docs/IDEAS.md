# Ideas for later

Features we agreed to build later. Testing the app comes first; nothing here is started.

## 1. TDS caught up on a later invoice

**Situation.** The customer cut too little TDS (or none) on an earlier invoice, and makes up for it on a later one.
Example:
- Invoice A: 2% TDS should be ₹20,000; the customer cut nothing, so it paid ₹20,000 more.
- Invoice B: 2% TDS should be ₹15,000; the customer cut ₹35,000 (₹15,000 + the ₹20,000 missed on A), so it paid
  ₹20,000 less.
- Over both invoices the TDS (₹35,000) and the money paid are right: nothing is really short or excess.

**What the app does today.**
- Results page and Excel: A shows "Excess paid ₹20,000" and B "Short paid ₹20,000", as two separate problems.
- Why the balances differ: the extra ₹20,000 on B does not fit 2% or 10%, so it shows as "Invoice booked at a
  different amount" instead of TDS.
- TDS by year is right (it compares the customer's total TDS with 26AS).

**What it should do.**
- See that the extra TDS on B equals the TDS missing on A (same customer, earlier invoice).
- Mark both invoices "Paid", with a note: "₹20,000 TDS missed on A was cut on B".
- Still flag it when the catch-up does not add up (e.g. ₹35,000 cut where only ₹10,000 was missing).
- First add the case to the test bench (`tests/scenario_truth.py`), then fix.

## 2. Opening advance used against short-paid invoices

**Situation.** The customer started the year with an advance (a credit balance in Walkover's books: Walkover holds
the customer's money). During the year it pays some invoices short and covers the gap from that advance.
Example: an advance of ₹2,00,000 in the customer's books; two invoices paid short by ₹1,50,000 and ₹40,000; in
the customer's books these are settled by the advance, and only the latest invoice is still due.

**What the app does today.** The two invoices show "Short paid", and the advance sits apart as the opening
balance, so "still to be received" looks larger than what is really left to collect.

**What it should do.**
- Apply an opening advance (credit balance) to short-paid invoices, oldest first, and mark them "Adjusted
  against advance".
- Show one line with the advance used and what is left of it.
- "Still to be received" then shows only what is truly left to collect.

## 3. Switch AI reading on — built (branch feature/ai-reading-when-needed), running on staging

> **Status 2026-12-11:** built and running on staging (https://ledger-recon-staging.embarko.app, commit `4c7e1d0`)
> as `EXTRACTION=auto`, the default. Not on production yet. The notes below are the original plan. Bug F1 (below,
> under Fixes) is a gap in it: a Walkover ledger read with no invoices does not count as "in doubt".

**Situation.** The app is built to read files with AI (`EXTRACTION=ai` is the default), but locally and on staging
it runs with `EXTRACTION=rules`. The rules read the layouts we know; a layout we have never seen may be misread
(the file's own totals and closing balance still catch it, so it shows "Not proven" rather than a wrong answer).

**Why it is off today.** A setup choice, not a product decision: the AI credentials (`VIASOCKET_*`) live in the
local `.env` and were not copied to Embarko; locally, rules give the same result on every run, cost nothing and
send no customer ledgers to an AI provider.

**Plan: rules first, AI only when needed** (agreed; not "both on every file", which makes every upload wait for
the AI, doubles the cost, sends every ledger to the AI provider, and still needs the proof to judge between them).
1. Saved layout for this file? Use it and check the proof (about a second, no AI).
2. New layout: the rules read it and the proof is checked. Proven, no health warnings and few rows the rules could
   not label → save the layout and stop.
3. Only if not proven, a warning, or many unlabelled rows → AI reads the file. Keep the AI's reading only if it
   proves; show "Read with AI" on step 1 and save that layout too.
4. Neither proves → say so; a person checks step 1, as today.
- Each customer then needs AI at most once (the first time a new layout fails); after that its files take about a
  second, cost nothing and send nothing out.
- The proof checks amounts, not meaning: rules can put every amount right and still call a TDS entry a payment.
  That is why warnings and unlabelled rows are triggers too, not only the totals.
- Saved layouts take almost no space: they are a header fingerprint plus which column is what, not the file.
  All layouts so far are 1.9 KB; 45 would be about 50–100 KB. They are kept in the app's database ("profiles").
- Timing today: rules about a second per file (a few seconds for a complex PDF); AI usually 10 seconds to a
  minute per file.

**Before switching it on.**
- The AI only decides the layout (which sheet, header row, which column is what) and each row's type; amounts and
  dates are always copied from the cells, and the reconciliation maths uses no AI.
- First run the real files locally with AI on and compare with the rules reading (the AI path has only been tested
  with a simulated AI so far).
- Decide whether customer ledgers may be sent to the AI provider.
- Then add the three `VIASOCKET_*` values in Embarko's settings and remove `EXTRACTION=rules`.

## 4. Do not keep customer data after the reconciliation

**Situation.** Every reconciliation (uploaded files, what was read, results) is kept in the app's database
(`STORAGE=sqlite`; DB Dash tables are the other option). The user only needs the result on screen and the Excel
download; keeping customers' books afterwards is a privacy risk.

**What it should do.**
- Keep files and results only for a short time (e.g. 24 hours), then delete them automatically; add a
  "Delete now" button on each reconciliation.
- Still keep user logins and saved file layouts (which column is which: no amounts or customer data).
- The DB Dash tables are then not needed; the small built-in database is enough.
- Trade-off: no re-download or history after the time limit.

---

# Fixes

Bugs found while testing, to fix later. Each one says how to reproduce it, why it happens and the suggested fix.
As with the ideas: add the case to the test bench first, then fix.

## F1. A short Walkover export shows no invoices in "Still to be received"

Found on staging, 2026-12-11. **Fixed 2026-12-16** (not deployed yet): sale + IGST lines are invoices
(`recon/classify.py`), a day's unnumbered lines are one invoice in the list (`recon/paycheck.py`, `recon/simple.py`),
new tier T4b pairs an unnumbered invoice with the counterparty's booking by amount (gross, or less an exact TDS) and
date (`recon/match.py`), a red warning asks for the full export and auto mode counts it as "in doubt"
(`recon/health.py`, `recon/autoread.py`). Tests: `tests/test_short_export.py` (every scenario in a synthetic short
export, plus the real Snitch pair when `private-samples/` is present). With the short exports of Snitch and Credo the
reasons and amounts now equal those of the full exports. Limits: two invoices raised the same day show as one row,
and an invoice booked at a disputed amount stays open on both sides (only the invoice number can tie it together).

**What the user sees.** For Credo, section 3 "Still to be received" and "All invoices (1)" show only one row:
"Opening balance, 17,213.00, Excess paid −380.00". None of Walkover's 12 invoices are listed. For Snitch the same
screen lists every invoice with Paid / Short paid / Not paid, which is the format we want. The rest of the result
still looks fine: Walkover closing 7,66,977.47, "Unexplained difference 0.00", no red warning.

**How to reproduce.**
- Walkover's ledger: `CREDO BRANDS MARKETING LIMITED---manish@mufti.in (3).xlsx` (the short export, uploaded on
  10-Dec; not in `private-samples/`, which has the full "(2)" export).
- Counterparty's ledger: `#Sub Ledger Detail# - 2026-05-15T102225.575 (1).xlsx` (in `private-samples/`).
- Reconcile them on the staging code (commit `4c7e1d0`), with `EXTRACTION=rules` or `auto`.

**The two Walkover exports.**

| File | Columns |
|---|---|
| "(2)", full export | Date, Particulars, **Vch Type**, Entry No., **Voucher Number**, Voucher Amount, Debit, Credit, Balance |
| "(3)", short export | Date, Particulars, Debit, Credit, Balance |

The Snitch export has the full columns, which is why Snitch shows correctly.

**Why it happens.**
1. **Sales are read as journals.** In the short export, each sale is two lines: "Messaging Wallet (wallet1)" with
   the amount before GST, then "IGST (GST18) (igst)" with the GST. With no "Vch Type: sales", the only signal left
   is the IGST line, which the rules read as the entry's account. A rule in `recon/classify.py` (`ACCOUNT_MAP`) says
   an IGST account means a journal (meant for tax adjustment entries), so all 30 sale lines become "journal".
2. **The invoice list only lists invoices.** "Still to be received" and "All invoices" (`recon/simple.py`, built
   from `paycheck.ledger_rows`) take only entries typed as invoices. With none, only the opening balance row is left.
3. **Nothing flags it.**
   - The running balance still proves the reading, so the ledger shows "Proven".
   - The bridge closes (journals and payments still pair by amount and date), so "Unexplained" is 0.
   - Auto mode's "invoices without a number" doubt (`recon/autoread.py`) and the red warning for it
     (`recon/health.py`) count only invoices: "0 of 0" never triggers them.
   - So auto mode decides no AI is needed, and the user gets no warning.

**What each reading gives** (staging code, same two files):

| How the file is read | Full export "(2)" | Short export "(3)" |
|---|---|---|
| Rules only | 13 rows (12 invoices + opening) | 1 row |
| Auto (staging default) | 13 rows, no AI needed | 1 row, AI never asked |
| AI on every file | 13 rows | 30 rows, all without invoice numbers |

So this is not "AI gives a wrong answer". The rules mislabel this layout, and auto mode does not ask AI when it
should. Even AI cannot give numbered invoices here, because the short export has no invoice numbers.

**Suggested fix.**
1. **Classification** (`recon/classify.py`): on Walkover's side, a debit line for a sale ("Messaging Wallet",
   sales income) is an invoice, and its IGST / CGST / SGST line is the GST part of that same invoice, not a journal.
   Keep the IGST→journal rule only for real tax journals (for example "IGST input reversal").
2. **Group the lines of one sale**: without a voucher number, the sale line and its GST line on the same date make
   one invoice (as T6 already does for same-day add-ons), so the list shows about 12 invoices, not 30 lines.
3. **Auto-mode doubt** (`recon/autoread.py`): a Walkover ledger with debit entries but no invoices, or with most
   debits typed as journals, is "in doubt", so AI is asked to read it.
4. **Red warning** (`recon/health.py`): say when Walkover's ledger has no invoices, or no invoice numbers, so the
   invoice list cannot be trusted: "Export Walkover's ledger with Vch Type and Voucher Number".
5. **Step 1 screen**: when the Walkover file has no voucher-number column, say so before reconciling.
6. **Test first**: add a synthetic short Walkover export (Date, Particulars, Debit, Credit, Balance; sale + IGST
   lines) to `tests/scenario_formats.py`, and check in the format matrix that "All invoices" lists every invoice.

**Until it is fixed.** Export Walkover's ledger with Vch Type and Voucher Number (the "(2)" layout). Without
invoice numbers the app cannot pair or list invoices by number, however the file is read.
