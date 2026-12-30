# Known issues in the two-party reconciliation and the payment check

Found on 28 December 2026 while testing the TDS Reconciliation feature; all three were already present before it (seen on commit
`41a554d`). Numbers 1 and 2 were fixed on 30 December 2026 and are kept fixed by `tests/test_known_issues.py`. Number 3 is open.

## 1. Fixed: an invoice showed "Short paid" when the TDS journal had the invoice number only in its own column

The column with Walkover's invoice numbers (e.g. "Vendor Invoice") was not read when the customer's ledger also had its own document
number. It is now found by its contents and used to tie bills and TDS entries to the invoice.

## 2. Fixed: the heading "Doc Date" was not recognised when AI reading was off

"Doc Date", "Document Date", "Invoice Date" or "Bill Date" is now read as the entry date when a sheet has no other date column.

## 3. Phone width: the Recent lists of both features are wider than the screen

**Effect.** In a 390 px window the page is about 800 px wide, so the list has to be scrolled sideways. Display only.

**Steps.** Run any payment check, then open the Payment check page on a phone-sized window.
