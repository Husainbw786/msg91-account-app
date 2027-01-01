"""The bugs once listed in docs/KNOWN_ISSUES.md, kept fixed. All data is fictional."""
import csv

import pytest

from recon.parser import parse_file
from recon.pipeline import extract, reconcile_ledgers
from recon.profiles import ProfileStore
from recon.simple import summary

HEAD = ["Date", "Doc No", "Type", "Vendor Invoice", "Text", "Dr", "Cr"]
BILL = ["08/07/2025", "PI-900", "Purchase", "250705-1", "SMS", "", "118000"]
TDS = ["08/07/2025", "JV-31", "Journal", "250705-1", "TDS 194J", "2000", ""]
PAID = ["20/08/2025", "PY-70", "Payment", "", "NEFT UTR HDFCN52025082011111", "116000", ""]


def _csv(path, rows):
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)
    return str(path)


def _walkover(tmp_path):
    return _csv(tmp_path / "w.csv", [
        ["Date", "Vch Type", "Voucher Number", "Particulars", "Debit", "Credit"],
        ["05-07-2025", "Sales", "250705-1", "SMS", "118000", ""],
        ["20-08-2025", "Receipt", "", "UTR HDFCN52025082011111", "", "116000"]])


def _invoice(tmp_path, customer_rows, store=None):
    W = extract(_walkover(tmp_path), "W", "Acme")
    C = extract(_csv(tmp_path / "c.csv", customer_rows), "C", "Acme", store)
    s = summary(W, C, "Acme")
    assert s["unexplained"] == 0
    return next(i for i in s["invoices"] if i["invoice"] == "250705-1"), C, reconcile_ledgers(W, C, "Acme")


def _paid_with_tds(inv):
    assert (inv["tds"], inv["remaining"], inv["status"]) == (2000, 0, "Paid")


# ------------------------------------------------------------------ 1. false "Short paid"
def test_tds_entry_with_our_invoice_number_only_in_its_own_column(tmp_path):
    inv, C, out = _invoice(tmp_path, [HEAD, BILL, TDS, PAID])
    _paid_with_tds(inv)
    assert [e.ref for e in C.entries] == ["PI-900", "JV-31", "PY-70"]         # the customer's own numbers are kept
    assert any(m.tier.startswith("T1") for m in out.res.matches)              # the bill pairs by number too


def test_our_invoice_number_beside_two_other_number_columns(tmp_path):
    head = HEAD[:3] + ["Cheque No"] + HEAD[3:]
    rows = [r[:3] + [chq] + r[3:] for r, chq in ((BILL, ""), (TDS, ""), (PAID, "000451"))]
    inv, C, _ = _invoice(tmp_path, [head] + rows)
    _paid_with_tds(inv)
    assert C.entries[2].ref2 == "000451"                                      # the cheque number is not lost


def test_a_layout_saved_before_the_fix_also_reads_the_invoice_column(tmp_path):
    store = ProfileStore(tmp_path / "p.json")
    _invoice(tmp_path, [HEAD, BILL, TDS, PAID], store)
    saved = next(iter(store.data["formats"].values()))
    assert saved["roles"].pop("ref2") == "Vendor Invoice"                     # as it was saved before the fix
    inv, C, _ = _invoice(tmp_path, [HEAD, BILL, TDS, PAID], store)
    assert C.tables[0].meta["known_format"]
    _paid_with_tds(inv)


def test_an_invoice_really_short_paid_is_still_shown(tmp_path):
    inv, *_ = _invoice(tmp_path, [HEAD, BILL, PAID])                          # no TDS entry at all
    assert (inv["remaining"], inv["status"]) == (2000, "Short paid")


# ------------------------------------------------------------------ 2. "Doc Date" as the only date column
@pytest.mark.parametrize("heading", ["Doc Date", "Document Date", "Invoice Date", "Bill Date"])
def test_a_document_date_is_the_entry_date_when_it_is_the_only_one(tmp_path, heading):
    inv, C, _ = _invoice(tmp_path, [[heading] + HEAD[1:], BILL, TDS, PAID])
    assert [e.date.isoformat() for e in C.entries] == ["2025-07-08", "2025-07-08", "2025-08-20"]
    _paid_with_tds(inv)


def test_the_posting_date_still_wins_when_both_are_there(tmp_path):
    rows = [["Doc Date", "Posting Date"] + HEAD[1:]] + [["01/07/2025"] + r for r in (BILL, TDS, PAID)]
    C = parse_file(_csv(tmp_path / "c.csv", rows), "C")
    assert C.entries[0].date.isoformat() == "2025-07-08" and C.entries[0].doc_date.isoformat() == "2025-07-01"


def test_an_invoice_list_never_replaces_or_joins_the_ledger(tmp_path):
    """An invoice list has only "Invoice Date". On its own sheet, or below the ledger, it is not ledger entries."""
    from openpyxl import Workbook
    num = lambda r: [float(x) if i > 4 and x else x or None for i, x in enumerate(r)]
    ledger = [HEAD] + [num(r) for r in (BILL, TDS, PAID)]
    bills = [["Invoice Date", "Invoice No", "Amount"]] + [[f"{d:02d}/09/2025", f"2509{d:02d}-1", 1000.0 * d] for d in range(1, 13)]
    wb = Workbook()
    wb.active.title = "Bills"
    for r in bills:
        wb.active.append(r)
    ws = wb.create_sheet("Ledger")
    for r in ledger:
        ws.append(r)
    wb.save(tmp_path / "two.xlsx")
    two = parse_file(str(tmp_path / "two.xlsx"), "C")
    assert two.sheet == "Ledger" and len(two.entries) == 3
    wb = Workbook()
    for r in ledger + [[], []] + bills:
        wb.active.append(r)
    wb.save(tmp_path / "one.xlsx")
    assert not [e for e in parse_file(str(tmp_path / "one.xlsx"), "C").entries if e.date.month == 9]
