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

## 3. Switch AI reading on — built (branch feature/ai-reading-when-needed), not deployed yet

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
