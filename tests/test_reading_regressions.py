"""Regressions from a real customer reconciliation (Dec 2026). Synthetic ledgers with the same patterns, no real data.

What went wrong:
  1. AI mapped every column of Walkover's ledger except 'Voucher Number', so no invoice carried its number: nothing
     paired by number, and the counterparty's invoices (booked net of TDS) were all left open on both sides.
  2. The ratio fallback (T6) also failed: a small add-on invoice raised the same day under the same number stayed a
     line of its own, and the learned ratio was a median pulled off by wrong pairs.
  3. The counterparty's Tally print starts "1-Apr-25 To Opening Balance": a dated row, read as an entry, so the
     ledger showed an opening balance of 0.00.
  4. The payment check could not read a ledger (receipts on their own rows): it found no payment column.
"""
import csv
import os
import warnings

from openpyxl import Workbook

from recon.ai import AIStats
from recon.classify import classify
from recon.health import warnings as health_warnings
from recon.match import reconcile
from recon.parser import parse_file
from recon import paycheck

from test_tiers import counterparty_csv, walkover_csv

warnings.filterwarnings("ignore")
R = 100


# ------------------------------------------------------------------------------------------------ fixtures
def walkover_tally_xlsx(path, opening_cr=50000.0):
    """Walkover's ledger as the accounts system exports it: each invoice is a base line + an IGST line, the invoice
    number in 'Voucher Number', an internal 'Entry No.', receipts on their own rows, balances written 'x Dr.'."""
    inv = [  # date, entry no, voucher no, base
        ("2025-04-05", 1001, "250405-11", 1000000.0),
        ("2025-05-05", 1002, "250505-12", 2000000.0),
        ("2025-05-05", 1003, "250505-12", 10.0),          # add-on raised the same day under the same number
        ("2025-06-05", 1004, "250605-13", 1500000.0),
        ("2025-07-05", 1005, "250705-14", 500000.0),
    ]
    rec = [  # date, entry no, receipt no, amount
        ("2025-05-02", 2001, "RCPT-250502-1", 1160000.0),     # 250405-11 less 2% TDS
        ("2025-06-01", 2002, "RCPT-250601-2", 2320012.0),     # 250505-12 + add-on less 2% TDS (rounded)
        ("2025-07-01", 2003, "RCPT-250701-3", 1600000.0),     # part payment of 250605-13 (owes 17,40,000)
    ]
    import datetime as dt
    events = [(d, 0, e, n, b) for d, e, n, b in inv] + [(d, 1, e, n, a) for d, e, n, a in rec]
    events.sort(key=lambda x: (x[0], x[1]))
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws.append(["WALKOVER WEB SOLUTIONS PRIVATE LIMITED - Ledger Account"])
    ws.append(["Date", "Particulars", "Vch Type", "Entry No.", "Voucher Number", "Voucher Amount", "Debit", "Credit",
               "Balance"])
    bal = -opening_cr
    fmt = lambda b: f"{abs(b):.2f} {'Dr.' if b >= 0 else 'Cr.'}"
    ws.append(["Opening Balance", None, None, None, None, None, f"{opening_cr:,.2f} Cr.", None, None])
    dr_tot = cr_tot = 0.0
    for d, is_rec, e, n, a in events:
        day = dt.date.fromisoformat(d)
        if is_rec:
            bal -= a
            cr_tot += a
            ws.append([day, "ICICI BANK LTD.", "receipt", e, n, a, None, a, fmt(bal)])
        else:
            gst = round(a * 0.18, 2)
            bal += a
            ws.append([day, "Messaging Wallet (wallet1)", "sales", e, n, round(a + gst, 2), a, None, fmt(bal)])
            bal += gst
            ws.append([None, "IGST (GST18) (igst)", None, None, None, None, gst, None, fmt(bal)])
            dr_tot += a + gst
    ws.append(["Total", None, None, None, None, None, round(dr_tot, 2), round(cr_tot, 2), None])
    ws.append(["Closing Balance", None, None, None, None, None, fmt(bal), None, None])
    wb.save(path)
    return str(path)


class FakeAI:
    """Answers the structure request the way production's AI did: every column except E (Voucher Number)."""

    def __init__(self):
        self.calls = 0

    def json(self, task, system, user, schema, effort="medium", max_tokens=0):
        self.calls += 1
        if task != "extract-structure":
            return None
        cols = {"date": "A", "narration": "B", "vtype": "C", "ref2": "D", "voucher_total": "F", "debit": "G",
                "credit": "H", "balance": "I"}
        return {"ledger_sheet": "Ledger", "party_account": "", "notes": "",
                "tables": [{"header_row": 2, "first_data_row": 3, "last_data_row": 0, "date_format": "unknown",
                            "columns": [{"field": f, "column": c} for f, c in cols.items()]}]}


# ------------------------------------------------------------------------------------------------ 1. AI mapping
def test_invoice_number_column_is_kept_when_ai_leaves_it_out(tmp_path, monkeypatch):
    from recon.pipeline import extract
    monkeypatch.setenv("EXTRACTION", "ai")
    stats = AIStats()
    led = extract(walkover_tally_xlsx(tmp_path / "w.xlsx"), "W", "Acme", None, FakeAI(), stats)
    invoices = [e for e in led.entries if e.kind == "invoice"]
    assert {e.ref for e in invoices} == {"250405-11", "250505-12", "250605-13", "250705-14"}
    assert led.confidence == "green"
    assert any("corrected to 'Voucher Number'" in line for line in stats.log)      # traceable in the run's log


def test_a_good_ai_mapping_is_left_alone(tmp_path):
    from recon.extract import tables_from_spec
    from recon.grid import load
    sheet = load(walkover_tally_xlsx(tmp_path / "w.xlsx"))[0]
    spec = FakeAI().json("extract-structure", "", "", {})
    spec["tables"][0]["columns"].append({"field": "ref", "column": "E"})
    t = tables_from_spec(sheet, spec)[0]
    assert t.roles["ref"] == 4 and t.roles["ref2"] == 3 and not t.meta.get("ref_fixed")


# ------------------------------------------------------------------------------------------------ 2. T6 add-ons
def test_ratio_fallback_pairs_invoices_with_same_day_add_ons_when_numbers_are_missing(tmp_path):
    # Walkover's invoice numbers were not read: only dates and amounts. One invoice has a same-day add-on.
    wp = walkover_csv(tmp_path / "w.csv", [
        ("05-04-2025", "sales", "", "SMS April", 1180000, 0),
        ("05-05-2025", "sales", "", "SMS May", 2360000, 0),
        ("05-05-2025", "sales", "", "Voice May add-on", 11.80, 0),
        ("05-06-2025", "sales", "", "SMS June", 1770000, 0),
        ("05-07-2025", "sales", "", "SMS July", 590000, 0),
    ])
    # the customer books each under its own number, net of 2% TDS on the taxable value; the add-on is in May's line
    cp = counterparty_csv(tmp_path / "c.csv", [
        ("06-04-2025", "Purchase", "PB/1", "Walkover subscription", 0, 1160000),
        ("06-05-2025", "Purchase", "PB/2", "Walkover subscription", 0, 2320011.60),
        ("06-06-2025", "Purchase", "PB/3", "Walkover subscription", 0, 1740000),
        ("06-07-2025", "Purchase", "PB/4", "Walkover subscription", 0, 580000),
    ])
    W, C = parse_file(wp, "W"), parse_file(cp, "C")
    classify(W.entries)
    classify(C.entries)
    res = reconcile(W, C)
    # each booking pairs with its invoice: T4b (unnumbered invoice less an exact TDS, within 45 days) takes them
    # before the ratio fallback T6 would; either way the pairs must be these
    paired = [m for m in res.matches if m.c and m.c[0].ref.startswith("PB/")]
    assert len(paired) == 4 and all(m.tier.startswith(("T4b", "T6")) for m in paired)
    may = next(m for m in paired if m.c[0].ref == "PB/2")
    assert sorted(e.dr for e in may.w) == [1180, 236000000]             # the add-on went with its invoice
    assert not [e for e in res.unmatched_w if e.kind == "invoice"]


# ------------------------------------------------------------------------------------------------ 3. dated opening
def tally_counterparty_csv(path):
    """The counterparty's Tally print: '1-Apr-25 To Opening Balance' is a dated row; the column totals include it."""
    rows = [("01-04-2025", "To Opening Balance", "", "", 234171.02, 0),
            ("05-04-2025", "By Walkover Web Solutions", "Journal", "250405-11", 0, 1160000),
            ("02-05-2025", "To ICICI Bank", "Payment", "1680", 1160000, 0)]
    dr = sum(r[4] for r in rows)
    cr = sum(r[5] for r in rows)
    closing = cr - dr
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"])
        for r in rows:
            w.writerow([r[0], r[1], r[2], r[3], f"{r[4]:.2f}" if r[4] else "", f"{r[5]:.2f}" if r[5] else ""])
        w.writerow(["", "", "", "", f"{dr:.2f}", f"{cr:.2f}"])
        w.writerow(["", "To Closing Balance", "", "", f"{closing:.2f}", ""])
        w.writerow(["", "", "", "", f"{dr + closing:.2f}", f"{cr:.2f}"])
    return str(path)


def test_dated_opening_balance_row_is_the_opening_balance(tmp_path):
    led = parse_file(tally_counterparty_csv(tmp_path / "c.csv"), "C")
    assert led.opening == 23417102
    assert led.confidence == "green"
    assert [e.kind for e in led.entries if e.kind == "opening"] == []
    assert led.first_date.isoformat() == "2025-04-05"


# ------------------------------------------------------------------------------------------------ 4. payment check
def test_payment_check_reads_a_ledger_and_applies_each_receipt(tmp_path):
    chk = paycheck.analyse(walkover_tally_xlsx(tmp_path / "w.xlsx"))
    assert chk.mapped_by == "ledger" and chk.confidence == "green"
    by = {x.invoice_no: x for x in chk.rows}
    assert by["250405-11"].status == "matched" and by["250405-11"].rate == "2%"
    two = [x for x in chk.rows if x.invoice_no == "250505-12"]         # main invoice + add-on: two rows, one receipt
    assert [(x.invoice, x.status) for x in two] == [(236000000, "matched"), (1180, "matched")]
    assert {x.of_payment for x in two} == {sum(x.payment for x in two)}
    # paid 1,40,000 short; the 50,000 opening advance covers part of it
    x = by["250605-13"]
    assert (x.status, x.from_advance, x.remaining) == ("short", 5000000, 9000000)
    assert by["250705-14"].status == "unpaid"
    assert any("credit of 50,000.00" in n for n in chk.notes)          # the opening advance is reported, not lost


def test_payment_check_ledger_output_file(tmp_path):
    src = walkover_tally_xlsx(tmp_path / "w.xlsx")
    d = paycheck.as_dict(paycheck.analyse(src))
    out = tmp_path / "out.xlsx"
    paycheck.write_output(src, ".xlsx", d, str(out))
    from openpyxl import load_workbook
    ws = load_workbook(out).active
    texts = [str(c.value) for row in ws.iter_rows() for c in row if c.value]
    assert "Payment check" in texts and any(t.startswith("Short paid") for t in texts)


# ------------------------------------------------------------------------------------------------ warnings
def test_warning_when_the_same_invoices_are_open_on_both_sides(tmp_path):
    # two invoices only, booked about 3.4% lower (not a TDS deduction): too few for the ratio fallback and no exact
    # TDS for T4b, so they stay open on both sides
    wp = walkover_csv(tmp_path / "w.csv", [("05-04-2025", "sales", "", "SMS", 1180000, 0),
                                           ("05-05-2025", "sales", "", "SMS", 2360000, 0)])
    cp = counterparty_csv(tmp_path / "c.csv", [("06-04-2025", "Purchase", "PB/1", "Walkover", 0, 1140000),
                                               ("06-05-2025", "Purchase", "PB/2", "Walkover", 0, 2280000)])
    W, C = parse_file(wp, "W"), parse_file(cp, "C")
    classify(W.entries)
    classify(C.entries)
    found = health_warnings(reconcile(W, C))
    assert any("probably the same invoice" in w for w in found)


def test_no_warning_on_a_clean_reconciliation(tmp_path):
    from typical_ledgers import build
    from recon.pipeline import extract, reconcile_ledgers
    w, c = build(tmp_path)
    out = reconcile_ledgers(extract(w, "W", "B"), extract(c, "C", "B"), "B")
    assert health_warnings(out.res) == []


# ------------------------------------------------------------------------------------------------ 5. payment check
def test_payment_check_pairs_exact_receipts_first(tmp_path):
    """An early receipt pays Rs 380 more than the opening dues. Before the fix that 380 was pushed onto the next
    invoice and every later receipt shifted. Each later receipt pays one invoice exactly less 2% TDS (one of them
    a rupee short of the paise-exact figure), so each must be matched, and the excess stay on the opening."""
    import datetime as dt
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws.append(["Date", "Particulars", "Vch Type", "Voucher Number", "Debit", "Credit", "Balance"])
    bal = 1721300
    ws.append(["Opening Balance", None, None, None, "17,213.00 Dr.", None, None])
    rows = [(dt.date(2025, 4, 4), "sales", "250404-113", 2241500, 0), (dt.date(2025, 4, 4), "receipt", "RCPT-1", 0, 1759300),
            (dt.date(2025, 5, 2), "sales", "250502-125", 2880700, 0), (dt.date(2025, 5, 17), "receipt", "RCPT-2", 0, 2203500),
            (dt.date(2025, 6, 3), "receipt", "RCPT-3", 0, 2831900), (dt.date(2026, 1, 7), "sales", "260107-211", 60151930, 0),
            (dt.date(2026, 2, 5), "receipt", "RCPT-4", 0, 59132300)]
    for d, vt, no, dr, cr in rows:
        bal += dr - cr
        ws.append([d, "Messaging Wallet" if vt == "sales" else "ICICI Bank", vt, no, dr / 100 or None, cr / 100 or None,
                   f"{abs(bal) / 100:.2f} {'Dr.' if bal >= 0 else 'Cr.'}"])
    p = tmp_path / "w.xlsx"
    wb.save(p)
    chk = paycheck.analyse(str(p))
    by = {x.invoice_no: x for x in chk.rows}
    assert chk.mapped_by == "ledger"
    assert [by[k].status for k in ("250404-113", "250502-125", "260107-211")] == ["matched"] * 3
    assert by["Opening balance"].status == "excess" and by["Opening balance"].remaining == -38000


def test_tally_prime_dr_cr_prefixes_on_opening_and_closing_rows(tmp_path):
    """Tally Prime prints 'Dr Opening Balance' / 'Cr Closing Balance' where older Tally printed 'To' / 'By'. The
    opening was read as an ordinary entry (opening 0.00 and a warning) until the prefix was recognised."""
    rows = [("01-04-2025", "Dr Opening Balance", "", "", 0, 125000.00),
            ("21-04-2025", "Cr Bank Account", "Payment", "1001", 125000.00, 0),
            ("19-05-2025", "Dr (as per details)", "Purchase", "PB/25-26/07", 0, 2500.00)]
    dr = sum(r[4] for r in rows)
    cr = sum(r[5] for r in rows)
    closing = cr - dr
    path = tmp_path / "c.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"])
        for r in rows:
            w.writerow([r[0], r[1], r[2], r[3], f"{r[4]:.2f}" if r[4] else "", f"{r[5]:.2f}" if r[5] else ""])
        w.writerow(["", "", "", "", f"{dr:.2f}", f"{cr:.2f}"])
        w.writerow(["", "Dr Closing Balance", "", "", f"{closing:.2f}", ""])
        w.writerow(["", "", "", "", f"{dr + closing:.2f}", f"{cr:.2f}"])
    led = parse_file(str(path), "C")
    assert led.opening == -12500000                     # a credit: the customer owes Walkover
    assert led.confidence == "green"
    assert not [e for e in led.entries if e.kind == "opening"]
    assert led.first_date.isoformat() == "2025-04-21"
