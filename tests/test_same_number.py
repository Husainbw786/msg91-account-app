"""Vouchers with the same invoice number are matched as one invoice and listed one row each, the payment filling them
in ledger order (recon/paycheck.py split_invoice), on both pages and in both Excel files. Fictional data."""
import json

import pytest
from openpyxl import load_workbook

from recon import paycheck
from recon.classify import classify
from recon.ledger_io import ledger_from_dict, ledger_to_dict
from recon.parser import parse_file
from recon.simple import ADJUSTED, summary, write_excel

HEAD = "Date,Particulars,Vch Type,Entry No.,Voucher Number,Voucher Amount,Debit,Credit,Balance\n"
A, B, C = ("9101", 100000, 18000), ("9102", 500, 90), ("9104", 1000, 180)     # entry no., taxable, GST
GROSS, NET = 119770, 117740                                                   # all three; less 2% TDS (2,030)


def _ledger(tmp_path, paid, advance=0, extra=()):
    bal, out = -advance, [HEAD, f"2025-04-01,Opening Balance,,,,,,{advance or ''},{abs(advance)} {'Cr' if advance else 'Dr'}.\n"]
    def line(date, who, typ, no, ref, total, dr, cr):
        nonlocal bal
        bal += (dr or 0) - (cr or 0)
        out.append(f"{date},{who},{typ},{no},{ref},{total},{dr or ''},{cr or ''},{abs(bal):.2f} {'Dr' if bal >= 0 else 'Cr'}.\n")
    for no, base, gst in (A, B, C):
        line("2025-05-05", "Messaging Wallet", "sales", no, "250505-7", GROSS, base, None)
        line("", "IGST (GST18)", "", "", "", "", gst, None)
    line("2025-06-05", "Messaging Wallet", "sales", "9201", "250605-8", 59000, 50000, None)
    line("", "IGST (GST18)", "", "", "", "", 9000, None)
    for x in extra:
        line(*x)
    if paid:
        line("2025-06-20", "Bank", "receipt", "9300", "RC-1", paid, None, paid)
    line("2025-07-05", "Bank", "receipt", "9301", "RC-2", 58000, None, 58000)
    p = tmp_path / "w.csv"
    p.write_text("".join(out))
    return str(p)


def _customer(tmp_path, paid, advance=0):
    rows = [("2025-05-06", "Walkover", "Purchase", "250505-7", "", NET), ("2025-06-06", "Walkover", "Purchase", "250605-8", "", 58000)]
    rows += [("2025-06-20", "Bank", "Payment", "P1", paid, "")] if paid else []
    rows += [("2025-07-05", "Bank", "Payment", "P2", 58000, "")]
    p = tmp_path / "c.csv"
    p.write_text("Date,Particulars,Vch Type,Vch No.,Debit,Credit\n" + f"2025-04-01,Opening Balance,,,{advance or ''},\n"
                 + "".join(",".join(map(str, r)) + "\n" for r in rows))
    return str(p)


def _both(tmp_path, paid, advance=0):
    """The rows of 250505-7 on both pages; they must agree, and add up to the invoice."""
    w = _ledger(tmp_path, paid, advance)
    W, cust = parse_file(w, "W"), parse_file(_customer(tmp_path, paid, advance), "C")
    classify(W.entries), classify(cust.entries)
    W = ledger_from_dict(json.loads(json.dumps(ledger_to_dict(W))))            # as the web app stores it
    s, chk = summary(W, cust, "Acme"), paycheck.analyse(w)
    assert s["unexplained"] == 0 and chk.mapped_by == "ledger"
    two = [i for i in s["invoices"] if i["invoice"] == "250505-7"]
    one = [x for x in chk.rows if x.invoice_no == "250505-7"]
    r = lambda i: (i["entry_no"], i["amount"], i["received"], i["from_advance"], i["remaining"])
    assert [r(i) for i in two] == [(x.entry_no, x.invoice / 100, (x.payment or 0) / 100, x.from_advance / 100,
                                    x.remaining / 100) for x in one]
    assert round(sum(i["amount"] for i in two), 2) == GROSS and round(sum(i["after_tds"] for i in two), 2) == NET
    assert round(sum(i["received"] for i in two), 2) == paid
    assert s["counts"]["all"] == chk.summary["invoices"] == 2 and len(s["invoices"]) == len(chk.rows) == 4
    assert chk.summary["remaining_total"] == sum(x.remaining for x in chk.rows)
    return s, chk, two


def test_each_entry_is_its_own_row_and_the_payment_is_split(tmp_path):
    s, chk, rows = _both(tmp_path, NET)
    assert [(i["entry_no"], i["amount"], i["received"], i["remaining"], i["status"]) for i in rows] == [
        ("9101", 118000, 116000, 0, "Paid"), ("9102", 590, 580, 0, "Paid"), ("9104", 1180, 1160, 0, "Paid")]
    assert {i["of_payment"] for i in rows} == {NET} and not s["pending"] and chk.summary["all_clear"]
    single = next(i for i in s["invoices"] if i["invoice"] == "250605-8")
    assert (single["entry_no"], single["of_payment"]) == ("9201", 0)


def test_a_short_payment_fills_the_entries_in_ledger_order(tmp_path):
    s, chk, rows = _both(tmp_path, NET - 1500)
    assert [(i["received"], i["remaining"], i["status"]) for i in rows] == [
        (116000, 0, "Paid"), (240, 340, "Short paid"), (0, 1160, "Not paid")]
    assert rows[2]["received_on"] is None and [i["entry_no"] for i in s["pending"]] == ["9102", "9104"]
    assert s["counts"]["pending"] == chk.summary["open"] == 1 and s["totals"]["remaining"] == 1500


def test_nothing_paid_leaves_every_entry_not_paid(tmp_path):
    _, _, rows = _both(tmp_path, 0)
    assert {i["status"] for i in rows} == {"Not paid"} and sum(i["remaining"] for i in rows) == NET


def test_the_advance_fills_what_the_payment_left(tmp_path):
    _, _, rows = _both(tmp_path, NET - 1500, advance=1400)
    assert [(i["received"], i["from_advance"], i["remaining"], i["status"]) for i in rows] == [
        (116000, 0, 0, "Paid"), (240, 340, 0, ADJUSTED), (0, 1060, 100, "Short paid")]


@pytest.mark.parametrize("credit,amounts", [(590, [118000, 0, 1180]), (1000, [117000, 590, 1180])])
def test_a_credit_note_comes_off_the_entry_it_equals_else_the_largest(credit, amounts):
    parts = [[2, "1", 11800000], [4, "2", 59000], [6, "3", 118000]]
    inv = 11977000 - credit * 100
    got = paycheck.split_invoice(parts, inv, inv, inv, 0, 0)
    assert [p["amount"] // 100 for p in got] == amounts and sum(p["received"] for p in got) == inv


def test_an_excess_stays_on_the_last_entry():
    got = paycheck.split_invoice([[2, "1", 1000], [4, "2", 500]], 1500, 1500, 1900, 0, -400)
    assert [(p["received"], p["remaining"]) for p in got] == [(1000, 0), (900, -400)]


def test_a_round_off_line_is_not_an_entry(tmp_path):
    w = _ledger(tmp_path, 0, extra=[("2025-06-05", "Round Off", "journal", "9202", "250605-8", 59000, 0.40, None)])
    rows = [x for x in paycheck.analyse(w).rows if x.invoice_no == "250605-8"]
    assert [(x.entry_no, x.invoice) for x in rows] == [("9201", 5900040)]


def test_both_excel_files_have_a_line_per_entry(tmp_path):
    s, chk, _ = _both(tmp_path, NET - 1500)
    write_excel(s, str(tmp_path / "s.xlsx"))
    ws = load_workbook(tmp_path / "s.xlsx")["All invoices"]
    table = [[c.value for c in r] for r in ws.iter_rows(min_row=3)]
    assert table[0] == ["Invoice date", "Invoice no.", "Entry no.", "Invoice amount", "TDS %", "TDS cut", "Amount after TDS",
                        "Received on", "Received", "Part of payment", "Remaining", "Status"]
    assert table[2][2:4] == ["9102", 590] and table[2][8:] == [240, NET - 1500, 340, "Short paid"]
    assert table[-1][0] == "Total" and table[-1][3] == GROSS + 59000 and table[-1][10] == 1500
    d = paycheck.as_dict(chk)
    paycheck.write_output(str(tmp_path / "w.csv"), ".csv", d, str(tmp_path / "p.xlsx"))
    ws = load_workbook(tmp_path / "p.xlsx").active
    left = {str(r[3].value): r[9].value for r in ws.iter_rows() if r[3].value}
    assert (left["9101"], left["9102"], left["9104"]) == (0, 340, 1160)
