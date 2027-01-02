# Ledger Reconciliation (Walkover finance team)

A web app for Walkover's accounts team. It answers three questions and handles billing requests (the left sidebar has one entry for each):

- **Two-party reconciliation.** Do Walkover's books agree with a customer's (or vendor's) books? Upload Walkover's
  ledger and the counterparty's ledger (Excel, CSV, PDF or a Google Sheets link). The app shows, in plain words:
  1. **Balances**: both books on the same date, and the difference.
  2. **Why they differ**: a few plain reasons (TDS not yet in 26AS, an invoice the customer has not booked, an
     opening balance that differs...), each with what to do, adding up to the difference.
  3. **Still to be received**: every Walkover invoice with its TDS cut, amount after TDS, amount received, amount
     remaining and a status (Paid / Adjusted against advance / Short paid / Excess paid / Not paid). "All invoices" lists every one of them.
  
  The main Excel download has the same three parts. A detailed workbook (every pair, every bridge line, TDS by
  year) is available for checking.
- **Payment check.** Walkover's ledger only: each invoice against the payment received for it, at 2% or 10% TDS
  or in full, with Remaining filled in.
- **TDS Reconciliation.** Upload two files (Government Form 26AS and the Giddh TDS working sheet) and click Reconcile. The booked
  TDS is read from Giddh, which is connected in Billing settings, and compared with the 26AS party by party. The download is the
  reconciled TDS receivable ledger in the layout of a Giddh export. Nothing is posted in Giddh. Older records still open.
- **Billing.** Payment link and invoice requests that the sales team sends by email. See [Billing](#billing).

**How it works, in one line.** The file is read by rules first (AI only when the reading is in doubt). Every amount
is copied from the cells by code; AI never types a number. The reconciliation itself is pure maths.
**Every step in detail: [docs/APPROACH.md](docs/APPROACH.md).** Parked features and known bugs to fix:
**[docs/IDEAS.md](docs/IDEAS.md).**

## Where the app runs (read this first)

There are two apps, and **they run different code**. Day-to-day work and testing happen on **staging**.

| | Staging (what we work on) | Production |
| --- | --- | --- |
| URL | https://ledger-recon-staging.embarko.app | https://ledger-recon.embarko.app |
| Code | branch `feature/ai-reading-when-needed` (commit `4c7e1d0`, 10-Dec-2026) | older code from 26-Nov – 2-Dec-2026 (around commit `6e3b9ba`) |
| Has | everything below: swapped-upload check, "Check before relying" warnings, the 11 reading fixes, the simple result page, rules-first reading | none of PRs 1–4 |
| Reading files | rules first, AI only when in doubt (`EXTRACTION=auto`) | AI reads every file |

There is **no branch named `staging`**: staging is deployed from a local checkout of
`feature/ai-reading-when-needed`.

**How to check which code an app is running.** The home page names its script as `app.js?v=<12 characters>`, a
fingerprint of `app/static/app.js` + `app/static/billing.js` + `app/static/styles.css`. Compare it with a commit:

```bash
curl -s https://ledger-recon-staging.embarko.app/ | grep -o 'app.js?v=[0-9a-f]*'
# commits before the billing dashboard have no billing.js: leave it out for those
(git show main:app/static/app.js; git show main:app/static/billing.js; git show main:app/static/styles.css) | shasum -a 256 | cut -c1-12
```

Same 12 characters = that commit's frontend is live.

### Branches and pull requests (as of 11-Dec-2026)

| Branch | What it holds | State |
| --- | --- | --- |
| `main` | first version + PR 1 (reading fixes, health warnings, format test matrix) + PR 2 (swapped uploads, ledgers of different companies) | merged |
| `fix/eleven-reconciliation-issues` | PR 3: 11 fixes found by stress-testing formats and situations | open |
| `feature/ai-reading-when-needed` | PR 4: PR 3 + the simple result page and Excel + rules-first reading (`recon/autoread.py`) + `docs/IDEAS.md` | open; **this is staging** |

Merge PR 3 before PR 4 (PR 4 contains PR 3's commit). Production gets these changes only when it is deployed again.

### Files the app needs from the accounts team

- **Walkover's ledger must be exported with the `Vch Type` and `Voucher Number` columns** (Date, Particulars, Vch
  Type, Entry No., Voucher Number, Voucher Amount, Debit, Credit, Balance). A short export with only Date,
  Particulars, Debit, Credit and Balance has no invoice numbers: the invoices cannot be listed or paired by number,
  and today the app does not warn about it (bug F1 in [docs/IDEAS.md](docs/IDEAS.md)).
- **Quick check that every invoice is listed**: "Invoice amount" total in "All invoices", minus the opening balance
  row, should equal the Walkover file's Debit total minus any journal / TDS debits.
- Real customer files are never committed: keep them in `private-samples/` (git ignores it). All test data is
  synthetic.

## Run locally

Python 3.11 or newer.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m recon parse "path/to/ledger.xlsx"
.venv/bin/python -m recon reconcile walkover.xlsx counterparty.xlsx --name "Acme" -o out/report.xlsx
.venv/bin/python -m pytest -q
```

`reconcile` writes the simple report (`report.xlsx`) and the detailed one (`report_details.xlsx`). A sheet can be
picked with `file.xlsx#SheetName`; without it, the engine picks the sheet whose numbers it can prove.

The web app:

```bash
AUTH_DISABLED=1 EXTRACTION=auto STORAGE=sqlite DATA_DIR=data-dev HTTPS_ONLY=0 .venv/bin/uvicorn app.main:app --port 8765
```

(`.claude/launch.json` has the same as `ledger-recon-local`.) Server secrets are read from `.env`, which is never
committed.

Sign-in is by login ID and password. The first administrator comes from `ADMIN_USERNAME` / `ADMIN_PASSWORD` (used
only while no user exists); administrators add users on the Users page, which shows a temporary password once;
users must replace it at first sign-in. Passwords are PBKDF2-SHA256 (600,000 iterations); wrong passwords never
lock an account (attempts are unlimited, by the owner's decision); deactivating a user or resetting a password
signs them out everywhere.

Ledgers come in as Excel/CSV/PDF uploads or Google Sheets links (the sheet must be shared "Anyone with the link can
view"; the whole workbook is fetched, so tab selection works).

### Settings (environment variables)

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Signs the session cookie. Required in production: a long random value |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | First administrator (only while the users table is empty) |
| `EXTRACTION` | `auto` (default): rules read every file, AI only files whose reading is in doubt; `ai`: AI reads every file; `rules`: rules only, nothing is sent to AI |
| `VIASOCKET_ORG_ID`, `VIASOCKET_PROJECT_ID`, `VIASOCKET_EMBED_SECRET` | viaSocket AI for reading files (Claude Sonnet 5.5 for structure, GPT-6 Luna for row types; override with `RECON_AI_STRUCTURE_MODEL` / `RECON_AI_TYPES_MODEL` as `service:model`). `ANTHROPIC_API_KEY` works instead when viaSocket is not set. Without either, `auto` reads with rules only and says when AI would have been asked |
| `RECON_AI_MODEL` | Model for the Anthropic backend, default `claude-opus-5-5` |
| `RECON_AI=off` | Switch AI off even when keys are set |
| `STORAGE`, `DBDASH_DB_ID`, `DBDASH_AUTH_KEY`, `DBDASH_TABLE_USERS/RUNS/FILES/PROFILES/CHECKS`, `DBDASH_TABLE_RECONCILIATIONS`, `DBDASH_TABLE_PAYMENT_CHECKS` | `dbdash` keeps users, runs, files and learned formats in viaSocket Table (DB Dash) database Reconcile_app; `sqlite` keeps them in a local file. Staging and production do not share their run history |
| `BILLING_STORAGE=dbdash` | With `STORAGE=sqlite`: only the billing data goes to DB Dash (`DBDASH_DB_ID`, `DBDASH_AUTH_KEY`, `DBDASH_TABLE_BILLING`). Existing billing data is copied once |
| `DBDASH_TABLE_BILLING` | Billing tickets, settings and mailboxes (fields `name` and `data`). Until it is set they live in the runs table |
| `DBDASH_TABLE_BILLING_CLIENTS`, `DBDASH_TABLE_BILLING_LINKS` | Clients with their KYC; payment links. Until they are set these live in the billing table |
| `GIDDH_MCP_URL` | Giddh's MCP server, default `https://mcp.giddh.com/mcp` |
| `GIDDH_AUTH_KEY` | Not needed with "Connect Giddh". An API key used for companies without a sign-in. `GIDDH_AUTH_KEY_IN`, `_UK`, `_UAE`, `_INTL` set another key for one company |
| `CRON_SECRET` | Made by Embarko for an app with timers. Without it the billing email check on the timer is refused |
| `DATA_DIR` / `RECON_DATA_DIR` | Where the SQLite database, uploads, reports and learned profiles live |
| `APP_URL` | The app's public https address (links in the readable tables; page images for the PDF vision reader) |
| `HTTPS_ONLY=0` | Allow the session cookie over plain HTTP (local testing only) |

### Billing

`app/billing/` (one module per job, listed in its `__init__.py`), page in `app/static/billing.js`, tests in `tests/test_billing.py`.

1. **Email to request.** Every 15 minutes (`embarko.json`), or on "Check email now", the connected Gmail mailboxes are read through viaSocket. An
   email from the sales team that asks for a payment link or an invoice becomes a request; replies join it. The same email in two mailboxes is one request.
   A request can also be pasted in.
2. **Reading.** AI when it is configured, labelled lines ("Country: Germany") otherwise. An amount, name or address that is not in the email's own text
   is dropped; a country worked out from an address, "1.5 lakh" or "1.500,00" has to be confirmed. An email about several customers
   becomes one request for each.
3. **Company.** By rule, never by AI: India, UK and UAE have their own company, every other known country is billed in USD, an unknown country stops the
   request. When a UK or UAE client pays in another currency than the company's books, a person chooses who bills (own company, at an
   exchange rate that is typed in, or the USD company) before anything goes out. Every client needs KYC, in every country: once for the client (a person marks the documents as
   received; attachments that arrive after asking are pointed out), or a person's decision to continue without it for one request.
4. **Emails.** Drafted, then checked and sent by a person. Only reminders can go out by themselves, once an administrator turns that on (5 days after an unpaid
   invoice, then every 3, at most 5, in office hours, to the customer with the salesperson in copy). When it is off they are only suggested.
   An email whose sending got no clear answer is never sent again until a person has looked in the Sent folder.
5. **Payment and Giddh.** A person confirms the payment. The app then makes the invoice (unless it was made earlier for a customer who wanted it first) and the
   receipt in the company's Giddh, checks that Giddh shows nothing left to pay, and drafts the email with the invoice. The amount of a request includes tax.
   A step without a clear answer is never repeated: "Check in Giddh" looks what became of it. Short or excess payments, other currencies and invoices made by hand
   stay with a person. A company that is not linked to Giddh works by hand: the invoice number is typed in.

**What holds a request back** (`rules.problems`): missing or unconfirmed details, KYC, the same client and amount within 30 days (maybe the same request
again), an unread reply (it may correct the amount), and an email older than 14 days on arrival (already billed, or not?).

**Setting up:** set `VIASOCKET_*` and `APP_URL`; sign in as an administrator; Billing → Settings: connect each mailbox, then add the sales team's addresses, the
companies and the reusable payment links. For Giddh, every company has a card with three steps (account, company, accounts to use) and is saved on its own. "Connect its Giddh account" gives a
link for a private window, because Giddh's page skips the question in a browser that is signed in to Giddh already; the link works once, for 30 minutes, also
for somebody without access here. The app then works through Giddh's MCP server
(`app/billing/giddh_mcp.py`) and keeps the sign-in alive. Then link each company: its unique name, income account, tax and the account each gateway's
money goes to. Moving from test to real companies is only that: another sign-in and other names. The sign-in is stored encrypted with `SECRET_KEY`;
after changing that key, connect again. Users → "Allow billing" gives a person access; administrators always have it.

### Deploying to Embarko

Embarko runs `python main.py` (binds `0.0.0.0:$PORT`) with dependencies from `requirements.txt`. Memory is capped at
256 MB; the two largest sample reconciliations peak at about 146 MB.

1. Get a deploy token for the workspace that owns the app: `POST https://ship.embarko.ai/api/public/deploy-tokens/request`
   with your email; put the key from the email in `DEPLOY_TOKEN`.
2. Set the secrets once in Embarko → App setup: `SECRET_KEY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, and the AI keys
   (`VIASOCKET_*`, or `ANTHROPIC_API_KEY`). Values are write-only in Embarko; a change reaches the app after a
   redeploy.
3. Check out the branch you mean to deploy, then: `APP_NAME=ledger-recon-staging DEPLOY_TOKEN=... deploy/embarko_deploy.sh`
   (`APP_NAME` defaults to `ledger-recon`, which is **production**). The script uploads the working copy as it is
   (`main.py`, `requirements.txt`, `app/`, `recon/`, and the timers of `embarko.json`; about 300 KB), so commit first and deploy a clean checkout.

## Reading, then reconciling

1. **Read (rules first, AI when in doubt; `recon/autoread.py`).** For each file:
   1. A layout AI read and proved before is reused, with no AI call.
   2. The rules read the file. If its own totals and balances prove the reading and nothing looks doubtful, no AI
      is used.
   3. AI reads the whole file only when the reading is not proven, no table is found, an opening balance row sits
      among the entries, Walkover's invoices have no numbers, or the dates could be day- or month-first. If only the
      row labels are unclear, AI labels the rows and the rules' reading stays.
   4. The AI's reading is kept only if the file's own numbers support it better; its layout is then saved.

   AI says which sheet, row and column hold what, and what type each row is. Code copies every amount and date;
   an invoice number from AI is kept only if it occurs in that row's own text. Step 1 of the web app shows how each
   ledger was read ("Read by rules", "Read with AI"...) and why AI was asked.
2. **Reconcile (maths only).** Runs on the saved reading (exactly what was shown in step 1): matching tiers, the
   bridge, the TDS analysis and the simple summary. No AI is called.
3. **Checks before trusting a result.** Files uploaded in each other's places are detected and put right; ledgers
   that do not belong together, invoices open on both sides, invoices without numbers and an opening balance among
   the entries show a red "Check before relying on this result" instead of the green tick.

| Module | Role |
| --- | --- |
| `app/main.py` | FastAPI routes: sign-in, users, runs, uploads / Google Sheets links, column mapping, reconcile, downloads (simple and detailed), payment checks, frontend |
| `app/auth.py` | Login ID + password, admin bootstrap |
| `app/gsheets.py` | Google Sheets link → workbook (docs.google.com only) |
| `app/store.py`, `app/runs.py`, `app/checks.py`, `app/readable.py` | Document store (DB Dash REST API or SQLite); runs, payment checks, readable summary tables |
| `app/jobs.py` | Background reading / reconciling; exchanges swapped uploads |
| `app/serialize.py` | Engine results to JSON |
| `app/static/` | Single-page frontend (HTML, CSS, vanilla JS; no build step) |
| `recon/autoread.py` | Rules first, AI only when in doubt; saved AI layouts |
| `recon/extract.py`, `recon/ai.py`, `recon/vision.py` | AI reading (structure, row types, PDF page images) and the AI backends |
| `recon/pipeline.py`, `recon/ledger_io.py` | Read-then-reconcile pipeline, swapped-upload check, saved readings |
| `recon/simple.py` | The simple result: balances, reasons, still to be received; the two-sheet Excel |
| `recon/health.py` | Warnings that a balanced result may still be wrong |
| `recon/paycheck.py` | Payment check (registers and ledgers) |
| `app/tds.py` | TDS reconciliations: stored like payment checks (kind `tds` in the checks collection), so no new table or setting is needed |
| `recon/tdsreco_read.py`, `recon/tdsreco.py`, `recon/tdsreco_excel.py` | TDS reconciliation: read sheets and find tables; match and balance; the workbook |
| `recon/tdsbooks.py` | The two uploads against the books: reconciles and writes the TDS receivable sheet |
| `app/tds_giddh.py` | Reads the TDS receivable ledger from Giddh (read only) and checks it against its closing balance |
| `recon/tdsreceivable.py` | The layout of a Giddh ledger export; also opens results of the earlier two-file version |
| `recon/tdsreco_ai.py` | Optional AI for TDS (unfamiliar headings, brand names), direct to Anthropic with `ANTHROPIC_API_KEY`; never viaSocket. Without the key the user picks columns and names |
| `main.py`, `deploy/embarko_deploy.sh` | Hosting entry point and deploy script |

## Pipeline (one module per stage)

| Stage | Module | What it does |
| --- | --- | --- |
| 1.1–1.2 Read | `grid.py`, `pdf.py`, `glyphs.py` | Loads xlsx / xls / csv (UTF-8 or UTF-16) / text PDFs with values and formulas, handles merged cells, types every cell (date, amount, ref, text, status). Amounts are integer paise; SAP trailing minus and Dr/Cr suffixes are understood. |
| 1.3–1.5 Understand layout | `detect.py` | Finds header rows (including two-row headers) and tables (several per sheet), aligns shifted headers to data columns, assigns column roles from header name + content + formulas with the Hungarian algorithm, ignores helper/VLOOKUP columns. |
| 1.6–1.7 Entries | `rows.py` | Groups multi-line vouchers, narration rows, round-off journals; reads opening / closing rows (Tally To/By and Dr/Cr, SAP carryforward); keeps only the party account in GL dumps. |
| 2 Prove | `validate.py`, `parser.py` | Tests readings (balance sign, TDS-reduces-balance, which column is the balance) against running balances, printed totals, closing balance, base + GST = gross; repairs dd/mm swaps; rates the read Proven / Partly proven / Not proven. |
| 3 Classify | `classify.py` | Votes between voucher type (incl. SAP codes), keywords, account, direction and learned document prefixes; normalises invoice keys (YYYYMMDD-N and YYMMDD-N), links TDS journals to invoices, extracts UTRs. |
| 4 Match | `match.py` | T1 exact reference, T2 reference + TDS/GST arithmetic, T3 UTR, T4 amount + date, T5 one-to-many, T6 invoices booked under the counterparty's own number (learned ratio), T7 revision chains, self-cancelling sets, T9 period totals. Direction and net/gross TDS basis are chosen from the data and double-checked. |
| 5 Bridge | `bridge.py`, `details.py` | Every difference goes into a named bucket with the entries behind it ("where to find it": file, tab, row); Walkover closing + buckets must equal the counterparty closing. |
| 5 TDS | `tds.py` | Infers the TDS rate/base from the data, expected vs actual per invoice, excess withholding; FY comparison with Walkover's TDS entries and a timing test. |
| Memory | `profiles.py` | Format fingerprints, saved AI layouts and counterparty profiles. |
| Output | `simple.py`, `report.py` | Simple two-sheet Excel (main download); detailed workbook (bridge with live formulas, bridge details, TDS by year, matches, unmatched, parse report, both ledgers' entries). |

## Tests

`.venv/bin/python -m pytest -q` (about 2,170 tests, a few minutes; 2 marked expected failures: US-style MM/DD files
whose days are all 12 or less, which rules alone cannot settle). The format matrix (`tests/test_format_matrix.py`)
runs 19 business situations with a hand-worked answer in 24 customer formats and Walkover's own export, with
rules, a simulated AI and auto reading, swapped uploads and ledgers of different companies.

## Next

Bugs found in the two older features (two fixed, one open): [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md). See [docs/IDEAS.md](docs/IDEAS.md): parked features (TDS caught up on a later invoice, not
keeping customer data) and bugs to fix (F1: a short Walkover export lists no invoices).
