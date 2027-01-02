# Ledger Reconciliation: how every step works

This document explains the logic behind every step of the Ledger Reconciliation app
(https://ledger-recon.embarko.app), in the order the work happens. It is written for the finance team and for
any developer who maintains the code. Module names are given in `code` so each rule can be traced to the file
that implements it.

The app has two features:

1. **Two-party reconciliation**: Walkover's ledger against the counterparty's ledger.
2. **Payment check**: Walkover's ledger only; each invoice against the payment received on its row.

---

## 1. Guiding principles

These rules apply everywhere and explain most design choices.

| Principle | What it means in practice |
| --- | --- |
| **AI reads structure, code copies numbers** | AI may say *which* sheet, row or column holds something. It never types an amount or a date. Every number is copied from the cell by code. |
| **The maths decides** | Matching, bridging, TDS and the payment check are pure arithmetic. No AI is called during reconciliation. |
| **Every reading is proven** | A reading of a file is accepted only when the file's own numbers confirm it (running balance, column totals, opening + movements = closing). The result is shown as **Proven / Partly proven / Not proven**. |
| **Nothing is hidden** | Every difference sits in a named line of the bridge. Open items are listed, never netted away silently. |
| **Amounts in paise** | All amounts are whole numbers of paise internally, so no rounding error can creep in. Matching tolerance is ₹1 unless stated. |
| **AI only when needed** | Rules are tried first where they are reliable; AI is called once, with only the rows it needs, when the rules cannot prove a reading. |

---

## 2. Reading a file (both features)

### 2.1 Loading (`recon/grid.py`)

- **Excel (.xlsx, .xlsm, .xls) and CSV**: every cell is read with its value and, for Excel, its formula.
  Merged cells are handled: a vertical merge copies its value down; a horizontal merge is treated as layout
  padding (copying it would create duplicate columns), but its width is remembered for header alignment.
- **Google Sheets**: the link is fetched as an Excel workbook (`app/gsheets.py`). The sheet must be shared as
  "Anyone with the link can view". All tabs are fetched, so any tab can be picked.
- **Every cell is typed**: date, amount, reference, text, status word ("paid", "pending") or empty.
  Amounts accept Indian and Western grouping, brackets or a trailing minus for negatives (SAP writes
  `1,18,000.00-`), ₹/Rs/INR, and Dr/Cr suffixes.
- **CSV**: UTF-8, Windows-1252 and UTF-16 (Excel's "Unicode text") are read; the delimiter is guessed, and when
  Python's guess fails the one that splits the first lines most evenly is used. A column headed "date" that holds
  5-digit numbers (45752) holds Excel date numbers and is read as dates.
- **Headers**: a two-row header (a merged "Transactions" or "Amount" over "Debit | Credit") is read as one. A PDF
  heading that names two columns ("Debit Credit", because headings are printed left-aligned and numbers
  right-aligned) is split over the unlabelled number column beside it. In a short ledger a column with a single
  amount still counts.

### 2.2 Reading dates correctly (`recon/grid.py`)

Dates like `2/5/2026` can mean 2 May or 5 February. For every date column, the reading is decided in this
order; a lower step is used only if the ones above cannot decide:

1. **Proof in the column**: a value that only one order can read (e.g. `1/15/2026` must be month-first).
2. **Date sequence**: only one reading puts the dates in order.
3. **AI's opinion**: when the AI mapped the file, it also states how dates are written.
4. **Default**: Indian day-first.

If the AI disagrees with the evidence, the evidence wins and the notes say so.

### 2.3 PDF ledgers (`recon/pdf.py`, `recon/glyphs.py`, `recon/vision.py`)

PDFs must be exported from accounting software (Tally, SAP, a portal). Scans are refused with a clear message.

1. **Text reading (first)**: words and their positions are read page by page. Words on one baseline form a
   line; the columns are the vertical gaps that run down the whole table (ruling lines are not needed).
   Repeated page headers, page numbers and "continued" lines are removed; wrapped narration is joined back.
2. **Fonts without a character map** (common in Tally prints): such text comes out as symbols. The glyphs are
   recognised by their shapes against readable fonts in the same PDF and two bundled fonts. No AI, no OCR.
   Cells built this way are flagged and must be confirmed by the ledger's own arithmetic.
3. **Page images (only if the text reading cannot be proven)**: each page is drawn as an image and read by a
   vision model, which copies the rows exactly as printed. Every amount it returns must also exist in the
   PDF's own text; otherwise the ledger cannot show as proven. The better-proven reading is kept.

---

## 3. Two-party reconciliation

### 3.1 Step 1: Extraction (rules first; AI reads structure only when needed; code copies data)

`recon/autoread.py`, `recon/extract.py`, `recon/ai.py`, `recon/pipeline.py`

**Which reader (`EXTRACTION=auto`, the default).** For each file:
1. a layout AI once read and the file's own numbers proved is matched by its exact header row and reused: no AI;
2. otherwise the rules read the file (reusing a saved rules layout). Proven by the file's own totals and balances,
   with no doubt below: done, no AI;
3. a doubt about the reading (not proven, no table found, an opening balance row among the entries, 30%+ of
   Walkover's invoices without a number, dates that could be day- or month-first with nothing in the file to
   settle it) → AI reads the whole file (steps A and B below; the page-image reader for a PDF). The AI's reading
   is kept only if it scores better (proof level first, then fewer doubts); a proven AI layout is saved;
   a doubt only about the labels (20%+ of rows no rule could label) → AI labels the rows (step B) and the rules'
   reading stays;
4. if AI does no better, the rules' reading is kept and the layout is remembered, so AI is not asked again for it.
   If AI is unavailable or fails, the rules' reading is kept with a note.

Step 1 of the web app shows for each ledger "Read by rules", "Read with AI", "Read by rules, rows labelled by AI"
or "Read with a saved AI layout", and why AI was asked. Columns set by the user are always followed without AI.
`EXTRACTION=ai` sends every file to AI (steps A and B); `EXTRACTION=rules` never sends anything to AI.
On the three real ledger pairs, auto read every file with rules in about a second each and made no AI call; AI on
every file took 10 to 15 seconds per file and gave the same result.

The AI steps:

**Step A: structure (one AI request per file).** The AI sees each sheet's top and bottom rows and returns a
fixed extraction format: which sheet is the ledger, its table(s) (header row, first and last data row), which
column holds date, reference, narration, debit, credit, TDS and balance, and the party account for GL dumps.

**Step B: row meaning (AI, in batches).** For each extracted row, the AI returns its type (invoice, payment,
TDS, credit note, debit note, journal, opening...) and the invoice number it refers to. An invoice number is
kept **only if it appears in that row's own text**, so nothing can be invented.

**Code then:**
- copies every amount and date from the cells using that format;
- merges multi-line vouchers, skips total/opening/closing rows (labelled or not), keeps only the party account
  in GL dumps (`recon/rows.py`);
- applies guards: an "invoice" on the payment side becomes a payment; a header repeated mid-table starts a new
  table; tables run from their header to the next table or the sheet end;
- **keeps the invoice number column**: if AI left the invoice / voucher number out (or mapped an internal entry
  number instead), the column whose cells are document numbers (`250405-138`, `RCPT-250505-148`) is used. Without
  it nothing can pair by number, and one invoice's lines cannot be joined. AI's own column answer is kept in the
  run's log, so a wrong reading can be traced.

Models (via viaSocket AI): Claude Sonnet 5.5 for structure, GPT-6 Luna for row types (cheaper, high volume).

**Rule-based reader (fallback / development)**: when AI is switched off, `recon/detect.py` finds header rows and
tables, aligns shifted headers using merged-cell spans, and assigns column roles from header name, content and
formulas with the Hungarian algorithm. Helper and VLOOKUP columns are ignored.

### 3.2 Step 2: Proving the reading (`recon/validate.py`, `recon/parser.py`)

Each ledger is checked against its own numbers:

| Check | Meaning |
| --- | --- |
| Running balance | Previous balance ± this row = this row's balance, on every row |
| Column totals | Sum of debits / credits = the printed total row |
| Closing balance | Opening + movements = printed closing balance |
| Register relations | Base + GST = gross, where such columns exist |

The reading that makes these agree is chosen (which sign convention, whether TDS reduces the balance, which
column is the balance). Result:

- **Proven** (green): all checks that the file allows pass.
- **Partly proven** (amber): some pass, or the file has nothing to check against.
- **Not proven** (red): the checks fail.

**What the user sees**: a proven ledger shows only its badge, period, entry count and opening/closing balance.
Only a ledger that is not proven shows the column picker so someone can correct it before reconciling.

**Opening balance**: an "Opening Balance" row is the ledger's opening, also when Tally prints it with the period's
first date ("1-Apr-25 To Opening Balance") before any entry. Tally's "To" / "By" prefixes are ignored on such
rows, and column totals that include the opening still prove the reading.

**Memory** (`recon/profiles.py`): each table's layout is fingerprinted. When the same format is uploaded again,
the saved column roles are reused, and still re-proven. What was learned about a counterparty (direction,
TDS booked net or gross, TDS rate, document prefixes) is remembered too.

### 3.3 Step 3: Classifying entries (`recon/classify.py`)

Each entry's type is decided by votes from voucher type, keywords, account, direction and learned document
prefixes. Invoice numbers are normalised (e.g. `260403-148`, `20260403-148`) so the two sides compare equal.
UTR / bank references are extracted from narrations.

### 3.4 Step 4: Matching (maths only, `recon/match.py`)

First, the **direction** (which side is debit for the other) and the **TDS basis** (does the counterparty book
invoices net or gross of TDS) are decided from the data. Then entries are paired in tiers. Each entry can be
used once; a tier works only on what earlier tiers left.

**How the direction is decided.** Normally the counterparty's ledger mirrors ours: our invoice is a debit in our
books and a credit in theirs. The app checks this from entries that carry one of Walkover's invoice numbers:

- a counterparty **invoice / credit note / debit note** with our number votes that it moves the same way as our
  document (after mirroring);
- a counterparty **payment** that quotes our invoice number ("Agst Ref 250606-125") settles that invoice, so it
  moves the **opposite** way, and votes accordingly;
- TDS entries and journals do not vote. With no votes, the normal mirror is used.

If payments were counted like invoices, a ledger whose payments quote our invoice numbers would be read the wrong
way round, and every payment would look "not accounted" on both sides. That is why payments vote inverted.

**Safeguard: the direction is double-checked.** Whenever anything is left unpaired, the two ledgers are also
reconciled the other way round. The app measures, for each direction, how much is left unpaired or matched with
an unexplained amount difference, and keeps the direction that leaves clearly less (at most half). A wrong
direction leaves nearly every payment and invoice unpaired, so it cannot win even if the votes above were fooled.
When the double-check overrides the vote, the reconciliation notes say so.

| Tier | Pairs when | Typical case |
| --- | --- | --- |
| **T1 Reference** | Same invoice number on both sides, same amount (₹1) | Counterparty quotes our invoice number |
| **T2 Reference + arithmetic** | Same invoice number, amount differs by an explainable amount: TDS deducted (rates 0.1%, 1%, 2%, 5%, 10% on gross or on taxable value at 5/12/18/28% GST), or the voucher partly posted to another Walkover ledger | Invoice booked net of TDS |
| **T3 Bank reference** | Payments with the same UTR and amount | NEFT/RTGS receipts |
| **T4 Amount + date** | Same amount within 7 days, closest dates paired first (Hungarian algorithm) | Payments without references |
| **T5 One-to-many** | One entry equals the sum of several on the other side, within 30 days (bounded subset search, up to 6 items) | One receipt for two invoices |
| **T6 Booked under counterparty's number** | See below | Counterparty uses its own voucher numbers |
| **T7 Revision chains** | A credit note cancels invoices within one ledger (and re-bills), netting to nil | Cancel and re-invoice |
| **Self-cancelling sets** | Entries on one side, same date, net to zero | Entry and reversal |
| **T9 Period totals** | Month or quarter totals agree when one side has no references | Summary-level ledgers |

#### Credit notes and duplicates

A credit or debit note whose reference column holds the number of an invoice in the same ledger adjusts that
invoice: it refers to it but keeps its own number, so it pairs with the other side's note instead of being merged
into the invoice. When the counterparty booked one invoice twice (two bookings with our number, each the whole
invoice), the nearest booking is paired and the other is listed as "Booked twice by counterparty".

#### T6: invoices booked under the counterparty's own number

Some counterparties book our invoice:
- under **their own voucher number** (our 250405-11 becomes their PB/25-26/7),
- **weeks later** (outside T4/T5's windows),
- at a **different amount** (net of the TDS they deduct).

No earlier tier can link these. T6 does not assume any percentage. It **learns the counterparty's booking
pattern from the two ledgers**:

1. Take the invoices still unpaired on both sides. Walkover lines with the same voucher number and date count
   as one invoice.
2. For every Walkover invoice and every counterparty invoice dated from 7 days before to 120 days after it,
   compute *counterparty amount ÷ Walkover amount*.
3. Find the ratio that repeats. It must hold on **at least 3 different invoices** on each side. For example, every pair gives 0.983: the counterparty books our invoices 1.7% lower.
4. Pair the invoices whose amounts fit that ratio within ₹2, nearest dates first, each invoice once. The ratio is
   the one the most pairs fit within ₹2 (not a median, which wrong pairs pull off; ₹2 on ₹23 lakh needs it exact).
   If Walkover's lines carry no number, the unnumbered invoices left over are tried once more as one invoice per
   day, since a small add-on raised the same day is booked by the counterparty in the same amount.
5. Name the difference: if it equals a recognised TDS deduction (as in T2), it is labelled
   "TDS deducted by counterparty on invoice (…)"; otherwise "Counterparty books our invoices x% lower".

If no ratio repeats on 3 invoices, nothing is paired and the entries stay open as "not yet accounted".

### 3.4b Files in each other's places, and files that do not belong together

`recon/pipeline.py` (detect_swap), `recon/health.py` (mismatch), `app/jobs.py`

- **Swapped upload.** Before matching, the app checks whose books each file is. Walkover's own books speak of
  sales, receipts, the messaging wallet and debtors; a customer's books of purchases, bills, payments, expenses,
  vendors and creditors (voucher types, narrations, account names). It also reconciles the two files the other
  way round. The files are treated as swapped when the words say so on both files (and the pairing is not clearly
  worse), or on one file with the pairing agreeing, or, when the words say nothing, when the other way round pairs
  clearly more (half as many again and 3 more entries) and leaves at most half as much open. Never when the words
  say the files are in their right places.
  The web app then exchanges the two uploads in the run, reads both again in their real roles (a file read in the
  wrong role can be typed wrongly) and reconciles them; the result shows a banner naming each file and the reason,
  and step 1 and the Excel report show each file in its right place. The command line does the same.
- **Ledgers that do not belong together** (different companies, a wrong file, or periods that do not overlap):
  when under 20% of the larger ledger's entries pair and under 60% of the smaller one's (each side with at least
  2 entries, one with at least 4), the green "Reconciled" box is not shown. A real but short ledger (only the last
  quarter) pairs mostly, so it is not flagged. For the swap check, SAP document codes count as words: RE/KZ/KG are
  a vendor account (the customer's books), DR/DZ/DG a customer account (Walkover's); on a tiny file two telling
  words are enough when they agree with the other file. A red "Check before relying on this
  result" box says so instead; every entry would otherwise be an open item and the bridge would still close.

### 3.5 Step 5: The bridge (`recon/bridge.py`)

Every difference goes into one named line. By construction:

> Walkover closing balance + all bridge lines = counterparty closing balance (in Walkover's direction)

The remainder is the **Unexplained difference**, which must be 0. A non-zero remainder points to a reading
problem, never to a silent reconciliation error.

| Category | Bridge lines (accounting terms) |
| --- | --- |
| Opening | Opening balance difference; counterparty invoice dated before Walkover's ledger period (sits in Walkover's opening balance) |
| Posting | Invoice partly posted to another Walkover ledger |
| Timing | Walkover invoice / receipt after the counterparty's last entry; counterparty entry after Walkover's last entry |
| Period | One ledger starting more than 15 days after the other (a customer who sent only its last quarter): entries before its first date are "inside its opening balance" (category opening), not missing from it |
| Not accounted | Invoice booked by Walkover, not yet accounted by counterparty · Credit note issued by Walkover, not yet accounted by counterparty · Receipt booked by Walkover, not shown in counterparty's ledger · Entry booked by counterparty, not yet accounted in Walkover's books · Payment made by counterparty, not yet accounted in Walkover's books · Credit/debit note raised by counterparty, not yet accounted in Walkover's books |
| TDS | TDS deducted by counterparty on invoice (rate, base) · TDS deducted by counterparty (invoice booked net) · TDS as per 26AS booked by Walkover · Counterparty deduction / adjustment journal against an invoice |
| Amount / rounding | Amount differs (with reference match); rounding |

### 3.6 Step 6: TDS analysis (`recon/tds.py`)

- The **rate and base** (e.g. 2% on taxable value = gross ÷ 1.18) are inferred from the data, not configured.
- **Per invoice**: expected TDS, actual deduction, excess withholding; other deductions (e.g. GST input
  reversal) listed separately.
- **Per financial year**: deductions by the counterparty vs Walkover's TDS entries (26AS). A deduction is moved
  to the year of its provision month only when that makes the years agree better.

### 3.7 What the user sees: the simple reconciliation (`recon/simple.py`)

The page and the main Excel download are in the accounts team's own format, three parts:

1. **Balances**: both books on the **same date**, the earlier of the two ledgers' last dates (a customer's
   statement usually ends before Walkover's ledger). Entries after that date are listed as left out. Then the
   balance as per Walkover, as per the customer, and the difference.
2. **Why the two balances differ**: the bridge in a few plain reasons, each with what to do, adding up to the
   difference (unexplained must be 0). The TDS lines are one reason, split in two: TDS the customer cut that
   Walkover booked after that date (its 26AS entries come in lump sums after the quarter), and TDS not yet in
   Walkover's books (not in 26AS yet).
3. **Still to be received**: invoice by invoice, only those with something left: invoice amount, TDS %, TDS cut,
   amount after TDS, received on, received, remaining, status. The TDS cut is what the customer actually deducted
   (booked net, or booked gross with its own TDS journal against the invoice); receipts are applied as in the
   payment check (exact receipts first). Every invoice is listed too, the paid ones included.
   **Same invoice number**: vouchers with the same number and date are matched as one invoice (the customer books and
   pays them together) and then listed one row each, with Walkover's entry number. The payment, then any advance,
   fills them in ledger order, so a shortage lands on the last ones: that order is our rule, the ledgers do not say
   which voucher was left unpaid. "Part of payment" is the real receipt. Counts are of invoices, not rows. The
   payment check does the same (paycheck.split_invoice).
   **Opening advance**: if the customer had an advance when the ledgers open, invoices it later paid short are
   settled from it, oldest first ("Adjusted against advance", column "From advance"). The limit is the smaller of the
   advances in the two books, less anything paid back. An invoice with no payment at all stays "Not paid". The
   ledgers do not state this themselves, so a note asks to confirm it with the customer. Balances and reasons
   (parts 1 and 2) are not changed by it.

Numbers are shown plainly (a minus sign, not red): TDS on an invoice is how it was settled, not a mismatch. The
green "Reconciled" box appears only when the reasons explain every rupee and the ledgers belong together.

The engine's full breakdown (every pair and tier, every bridge line with where to find its entries, TDS by year)
stays on the page, folded under "Detailed breakdown", and as the detailed workbook.

**Where to find every difference** (`recon/details.py`): every bridge line carries the entries behind it, each
described so it can be found without searching: the uploaded file's own name, its tab and the row number (for a
PDF, the line of the statement), then the date, the voucher / invoice number, the amount and a short narration.

### 3.8 The Excel downloads (`recon/simple.py`, `recon/report.py`)

- **Reconciliation** (the main download, two sheets): "Reconciliation" with the three parts above, and "All
  invoices". Rebuilt from the saved extractions on every download.
- **Detailed workbook, for checking** (`report-detailed.xlsx`): summary bridge with live formulas and "Where to
  find it", Bridge details, TDS by year, matches with tier and explanation, unmatched entries, parse report, and
  both ledgers' normalised entries.

## 4. Payment check (single ledger)

`recon/paycheck.py`, `app/checks.py`

### 4.1 Reading the columns (rules first, AI only if needed)

1. **Header rules**: the header row is found in the first 40 rows, and each header is named:

   | Header examples | Field |
   | --- | --- |
   | Invoice Amount, Bill Amount, Gross Amount | Invoice amount (**required**) |
   | Payment, Amount Received, Receipt | Payment received (**required**) |
   | TDS, TDS 2% | TDS in the sheet |
   | Amount after, Net, Receivable | Amount after TDS in the sheet |
   | Remaining, Balance, Outstanding | Remaining |
   | Invoice No, Bill No | Invoice number |
   | First "Date"; second "Date", Received On, Payment Date | Invoice date; payment date |

2. **Proof against the sheet's own numbers**:
   - Amount after = Invoice − TDS on every row;
   - TDS is 2% or 10% of the amount before GST on every row;
   - each column adds up to the Total row.

   If all hold: **Proven**, and **no AI is used**.
3. **AI fallback (one request per file)**: only when the headers cannot be named or the proof fails. The AI sees
   the header and about 25 rows and answers which column letter is which field. Its reading must pass the same
   proof; the rules' reading is kept unless the AI's is better.
4. **Manual**: if neither reading is proven, the column picker is shown.

Data rows run from the header down to the Total row (or five blank rows). Rows without an invoice amount are
skipped.

5. **Ledger files** (Tally, Zoho...: invoices and receipts on separate rows, no "payment received" column): when the
   columns above cannot be read, the file is read with the two-party reader (`parser.py`, proven by its own
   balances and totals). Lines with the same invoice number and date are one invoice. First, across the whole
   year, each receipt that pays one invoice exactly (less 2% / 10% TDS, TDS rounded or exact, or in full, within
   Rs 2) is paired with it, nearest dates first, one receipt per invoice; so one receipt that over- or under-pays
   cannot shift every later receipt. Then each remaining receipt, oldest first: exactly what is left on a part-paid
   invoice; else several invoices it pays together (up to 4); else one invoice it pays up to 10% short (a part
   payment); else the oldest open invoices, any excess staying on the last one it reached. Credit notes reduce the invoice they name. TDS booked from
   26AS and refunds are listed in the notes, not applied. An opening credit (the customer's advance), less anything
   paid back, settles invoices paid short, oldest first, by the same rule as the two-party page ("Adjusted against
   advance"); an invoice with no payment stays "Not paid". Only Walkover's ledger is read here, so its full figure is
   used and a note asks to confirm it; the two-party page is limited to the smaller of the two books' advances, so
   the two pages can differ when the books disagree. The page lists every invoice, the paid ones too.

### 4.2 The check on each invoice (maths only)

- **TDS** = invoice ÷ 1.18 (amount before 18% GST) × rate, rounded to the rupee.
  Example: 1,18,000 ÷ 1.18 × 2% = 2,000, so the expected payment is 1,16,000.
- **Expected payment** = invoice − TDS.

The payment is compared, within ₹2 (payers round the payment and the TDS separately), in this order:

| Order | Payment equals | Result |
| --- | --- | --- |
| 1 | Invoice − 2% TDS | Remaining **0**, "matched at 2%" |
| 2 | Invoice − 10% TDS | Remaining **0**, "matched at 10%" |
| 3 | The full invoice | Remaining **0**, marked **"Customer paid the full amount, no TDS deducted"** |
| – | No payment | Remaining = invoice − TDS, "Not paid" |
| – | None of the above | Remaining = invoice − TDS − payment: "Short paid", or "Excess paid" if negative |

When nothing matches, the rate used for Remaining is the one the sheet's own TDS column shows for that row, or
2% if it shows none.

The 2% / 10% rule is used **only** in the payment check, never in the two-party reconciliation.

### 4.3 What the user sees

- **All matched**: one green **"All payments reconciled"** box with the download.
- **Otherwise**: tiles (invoices, matched at 2% / 10%, remaining total) and a table of only the rows with an
  amount remaining, each with its reason.
- Full-amount payments are listed in a note: "Customer paid the full amount, no TDS deducted".

### 4.4 The Excel output

The user's own sheet with formulas and formatting kept, the **Remaining** column filled in (added if missing),
and a **Payment check** column explaining each row. Open rows are highlighted yellow; full-amount-no-TDS rows
light blue. Rebuilt on every download.

---

## 5. Storage (viaSocket Table / DB Dash, database "Reconcile_app")

| Table | Holds |
| --- | --- |
| `users` | Login IDs, password hashes, roles |
| `runs` | Two-party reconciliations (small documents) |
| `files` | Uploads, extractions and results, stored in chunks |
| `profiles` | Learned formats and counterparty profiles |
| `reconciliations` | One readable row per reconciliation: Google Sheet links, report download link, app link (no reports stored) |
| `checks` | Payment checks (small documents) |
| `payment_checks` | One readable row per payment check: sheet link, result, invoices, matched, remaining total, links |

Embarko holds no data, only a cache that can be rebuilt.

## 6. Security

- Sign-in with login ID and password. Passwords are PBKDF2-SHA256 with 600,000 iterations; wrong passwords
  never lock an account (attempts are unlimited, by the owner's decision; each guess still costs one PBKDF2 hash, so
  passwords should be long); a reset or deactivation signs the user out everywhere.
- Administrators add users; the first administrator comes from settings.
- Secrets (database key, AI keys, session key) live only in the server settings, never in the code or browser.
- Page images for the PDF vision reader are published at random links that expire in 15 minutes.

## 7. Hosting and updates

- Hosted on Embarko as `ledger-recon` (`python main.py`). Deployed with `deploy/embarko_deploy.sh`.
- The home page tells browsers not to cache it and names the script by version, so every deploy reaches every
  browser without a hard refresh.
- Settings are environment variables; see the README.

## 8. Tests

Run: `.venv/bin/python -m pytest -q` (about 1,700 tests, 2 minutes). All data is synthetic; real customer files are
never committed (keep them in `private-samples/`, which git ignores).

- **Format matrix** (`tests/test_format_matrix.py`): 19 business scenarios (including a disputed amount, 0.1% TDS,
  a duplicate booking, a bounced cheque, last year's invoice, GST left out, an unbooked credit note, mixed TDS rates
  and a customer ledger covering only the last quarter) in 24 customer formats (including SAP with trailing minus,
  UTF-16 CSV, Excel date numbers, two-row headers, old .xls and a ruled portal PDF); Walkover's own ledger in every
  format too. Originally 8 business scenarios with a worked answer
  (`tests/scenario_truth.py`: net-of-TDS booking, 10% TDS journals, the customer's own numbering, opening
  difference, part and combined payments, cancel and re-bill, a year of volume, no references) written in 13
  customer formats and 3 Walkover formats (`tests/scenario_formats.py`: Tally Excel and PDF, Zoho, SAP, Busy,
  US newest-first, Dr/Cr suffix, brackets, multi-sheet, page breaks, hand-made sheet, GL dump, plain CSV;
  Walkover's own export). Each runs with the rule-based reader and with an oracle AI. A run passes only if both
  ledgers are read, balances match, every pair is paired, every bridge category holds the right amount, nothing
  is unexplained and no false warning is raised. `python tests/format_matrix.py` prints the matrix.
- **Swapped uploads and different companies**: every scenario in every customer format is also uploaded with the
  two files in each other's places and must give exactly the right answer; Walkover's ledger of one customer
  against another customer's ledger must be flagged; correct uploads must never be swapped or flagged.
- **Imperfect AI**: the AI answer is spoiled (invoice number dropped or misplaced, Debit/Credit swapped, header
  off by one, no balance, narration as the number, wrong sheet); the result must still be right.
- **Speed**: the one-to-many search (T5) drops any branch that can no longer reach the target. It returns exactly
  what the exhaustive search did (a test compares them), but two unrelated 2,000-entry ledgers take about 6 seconds
  instead of a minute.
- **Known limit**: a US-style (MM/DD) export whose every day is 12 or less reads equally well both ways; without
  the AI's answer the rule-based reader cannot tell (marked as an expected failure in the tests).
- **Payment check matrix** (`tests/paycheck_matrix.py`): invoice registers with different header wordings and
  ledgers in 8 formats; every outcome (2%, 10%, full, part payments, combined, short, unpaid, credit note).
- Unit tests for each tier, the payment check, sign-in and the reading regressions from real files.

## TDS Reconciliation (26AS against the books in Giddh)

Code: `recon/tdsbooks.py`, `app/tds_giddh.py`. The page has two required file fields and no other input.

1. **Why Giddh is read.** The Giddh working sheet repeats the 26AS amounts and adds usernames. Comparing the two uploads always gives zero and
   proves nothing. What is booked is only in Giddh, so without it there is no result, only the reason and a "Try again" button.
2. **Reading the books.** With GET requests only. When `GIDDH_AUTH_KEY_TDS` is set on the server (the Auth-Key of a Giddh user who may view
   the books), straight from Giddh's API and without Billing's connection. Otherwise through the connection made in Billing settings. The company is the one whose name is the
   "Name of Assessee" of the 26AS. The account is its "TDS RECEIVABLE" account of that financial year. If either is missing or not unique, the
   page says so instead of choosing. The entries must add up to the debit total, credit total and closing balance that Giddh gives separately.
3. **Comparing.** The ledger is written in the layout of its export and read by the engine described in the next section: matched, not booked,
   not reported, excess, short, timing, names to confirm. The working sheet only links deductors to usernames.
4. **The sheet.** "Ledger" has the layout of a Giddh ledger export: first the booked entries as they are, then the entries the
   reconciliation suggests, each marked "[Suggested: ...]" in Particulars. Uncertain items are not in it. "Reconciliation" shows the
   difference and every party that does not agree. Row numbers on the page are rows of "Ledger".
5. **Older results** that compared only the two uploads still open, with a note and a button to reconcile with the books.

## TDS records saved with a ledger as a third file (26AS against the TDS receivable ledger)

The page no longer makes these; they still open, run again and download.

Code: `recon/tdsreco_read.py`, `recon/tdsreco.py`, `recon/tdsreco_report.py`, `recon/tdsreco_excel.py`. Everything runs on this server in integer paise.

1. **Read.** Tables are found by their headings. An Annual Tax Statement has transaction rows nested under each deductor row;
   both levels are kept and must agree. TCS and default parts are left out. Hidden rows are included. Printed totals and the
   ledger's closing balance are checked against the rows read. A sheet with no recognisable heading asks the user for its columns.
2. **Copies or more data?** Two sheets where at least 60% of the TDS is the same deductor and amount are the same statement: one
   is used and the other is a cross-check. Otherwise (e.g. Q1 and Q2) they are added. **This guess is only for files sent without a
   field.** The page has three upload fields (roles `gov`, `giddh`, `books`): the Giddh sheet is then always compared with the
   Government 26AS and never added, however different it is. A deductor that is only in the Giddh sheet is shown as a difference
   and gives no credit. All three files are required. The same file twice, or the two swapped, is refused.
3. **Period covered.** The last quarter holding at least 10% of the busiest quarter's 26AS lines, or the user's date. Later ledger
   entries wait for the next 26AS; they are not errors.
4. **Who is who.** Certain: the TAN, or the same company name (Pvt / Private, Ltd / Limited, Engg / Engineering and similar are the
   same word). Everything else is only a **suggestion**: a username or name list that points to a deductor with a different name, a
   different legal form, a name at least 88% alike, or a proposal from the optional AI. The two sides stay on separate lines, no
   entry is proposed, and the suggested TAN is not shown on the ledger line until the user says "same party".
5. **Balance each deductor.** The smallest set of in-period entries equal to the credit is matched. What remains is named: possible
   duplicate, excess, short, an extra zero, swapped digits, or waiting for the next 26AS.
6. **Later entries are asked about, not assumed.** If a credit is not fully booked inside the covered period and there are later
   entries, even one of the same amount, it is a "Potential timing difference (to confirm)". The user answers "includes the earlier
   credit" (it is matched, the rest waits) or "later period only" (the credit is proposed for booking, the later entries wait).
7. **Decisions** are saved with the user and the time in the run's `rules` (`same_party`, `not_same`, `timing`, `decided`), can be
   taken back, and are applied by reconciling again. Changing the cutoff date clears the timing answers.
8. **Arithmetic validation.** Every ledger rupee and every 26AS rupee is in exactly one bucket, and the ledger balance plus the
   buckets equals the 26AS. This proves the sums and nothing else, so the page and the workbook show it apart from the
   **accounting review**: open confirmations, proposed entries, credits that are not final, and the cutoff.
9. **Expected TDS** (invoice value x rate) is never worked out. The page and workbook say that it was not determined, and why.

A run may take 120 seconds and may wait 120 seconds for its turn; then it fails with a reason. A run cut off by a restart shows as
interrupted instead of working for ever. AI is asked only when a sheet could not be read at all and a key is set: once, for at
most 30 seconds, and without names. If any of the three files gave no TDS amounts, the page names that file.

The page has three file fields and no other input. `recon/tdsreco_report.py` prepares every figure and list it shows, and the
workbook's "Party Mismatches" sheet uses the same rows. The column choices appear only when a sheet cannot be read. The API still
accepts a name, Google Sheets links and rules (cutoff, tolerance, parties to leave out); the page does not send them.

The workbook starts with "Final Reconciled Receivable": the ledger balance, proposed entries and final receivable, split into
supported by 26AS, waiting, to be confirmed and on hold, for every party. It is marked provisional while anything is unconfirmed.
