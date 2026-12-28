# Known issues in the two-party reconciliation and the payment check

Found on 28 December 2026 while testing the TDS Reconciliation feature. All three were already present before it (seen on commit
`41a554d`) and **none of them is fixed here**: the logic of both features was left unchanged on purpose. The test data is fictional.

## 1. Two-party: an invoice shows "Short paid" when the TDS journal has the invoice number only in its own column

**Effect.** The invoice is shown as short paid by exactly the TDS amount, with TDS 0. The balances and the total difference are not affected.

**When.** The customer's ledger has a TDS journal whose invoice number is in a reference column (e.g. "Vendor Invoice") and not in
the narration (e.g. "TDS 194J").

**Steps.** Reconcile these two ledgers:

| Walkover ledger | Debit | Credit |
|---|---|---|
| 05-07-2025, Sales, 250705-1 | 1,18,000 | |
| 20-08-2025, Receipt, UTR HDFCN52025082011111 | | 1,16,000 |

| Customer ledger: Date, Doc No, Type, Vendor Invoice, Text | Dr | Cr |
|---|---|---|
| 08/07/2025, PI-900, Purchase, 250705-1, SMS | | 1,18,000 |
| 08/07/2025, JV-31, Journal, 250705-1, TDS 194J | 2,000 | |
| 20/08/2025, PY-70, Payment, (blank), NEFT UTR HDFCN52025082011111 | 1,16,000 | |

**Expected:** 250705-1 has TDS 2,000 and nothing remaining. **Actual:** TDS 0, remaining 2,000, "Short paid".

**Until it is fixed:** before chasing a customer, check whether the short amount equals the TDS in the customer's ledger.

## 2. Two-party: the heading "Doc Date" is not recognised when AI reading is off

**Effect.** The file is refused with "No ledger table found". No wrong figure is produced.

**Steps.** Take the customer ledger above, rename the heading "Date" to "Doc Date" and upload it with AI reading off.

**Until it is fixed:** rename the heading to "Date", or use a server that has AI reading switched on.

## 3. Phone width: the Recent lists of both features are wider than the screen

**Effect.** In a 390 px window the page is about 800 px wide, so the list has to be scrolled sideways. Display only.

**Steps.** Run any payment check, then open the Payment check page on a phone-sized window.
