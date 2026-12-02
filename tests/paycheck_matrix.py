"""Payment check across file layouts: invoice registers (one row per invoice, payment on the row) with different
header wordings, and ledgers (receipts on their own rows) in several export formats. Synthetic data.

The truth: each invoice's expected result (matched at 2% / 10%, paid in full, short by X, unpaid).
Run `python tests/paycheck_matrix.py` for the table; tests/test_format_matrix.py asserts it.
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import sys
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore")

from openpyxl import Workbook  # noqa: E402

from scenario_truth import Book, Event, Scenario, gross, R  # noqa: E402

D = dt.date


def tds(base, pct):
    return round(gross(base) / 1.18 * pct / 100 / 100) * 100       # as the payment check computes it


@dataclass
class Inv:
    no: str
    date: dt.date
    base: int
    receipts: list            # [(date, amount)] that pay this invoice
    status: str               # matched | paid_full | short | unpaid
    rate: str = ""
    remaining: int = 0
    credit_note: int = 0      # credit note issued against it (gross)


def truth() -> list[Inv]:
    a, b, c, d, e, f, g, h, i = (R(100000), R(200000), R(50000), R(300000), R(40000), R(25000), R(80000), R(60000),
                                 R(150000))
    net2 = lambda x: gross(x) - tds(x, 2)
    out = [
        Inv("250405-1", D(2025, 4, 5), a, [(D(2025, 5, 2), net2(a))], "matched", "2%"),
        Inv("250410-2", D(2025, 4, 10), b, [(D(2025, 5, 8), gross(b) - tds(b, 10))], "matched", "10%"),
        Inv("250415-3", D(2025, 4, 15), c, [(D(2025, 5, 12), gross(c))], "paid_full", "0%"),
        Inv("250501-4", D(2025, 5, 1), d, [(D(2025, 5, 25), R(200000)), (D(2025, 6, 10), net2(d) - R(200000))], "matched", "2%"),
        Inv("250505-5", D(2025, 5, 5), e, [], "matched", "2%"),       # paid together with 250506-6
        Inv("250506-6", D(2025, 5, 6), f, [(D(2025, 6, 3), net2(e) + net2(f))], "matched", "2%"),
        Inv("250601-7", D(2025, 6, 1), g, [(D(2025, 6, 28), net2(g) - R(5000))], "short", "2%", R(5000)),
        Inv("250615-8", D(2025, 6, 15), h, [], "unpaid", "2%", net2(h)),
    ]
    # an invoice reduced by a credit note: 1,77,000 billed, 17,700 credited -> 1,59,300, paid less 2% of that
    cn = gross(R(15000))
    left = gross(i) - cn
    out.append(Inv("250610-9", D(2025, 6, 10), i, [(D(2025, 7, 5), left - round(left / 1.18 * 0.02 / 100) * 100)],
                   "matched", "2%", 0, cn))
    return out


# ---------------------------------------------------------------------------------------------- ledger files
def as_scenario(invs: list[Inv]) -> Scenario:
    s = Scenario("paycheck", "Payment check", "Delta Retail Pvt Ltd", 0, 0)
    k = 0
    for x in invs:
        s.events.append(Event(x.no, Book(x.date, x.no, "Sales", "Messaging services", dr=gross(x.base), base=x.base), None, "x"))
        if x.credit_note:
            s.events.append(Event("cn", Book(x.date + dt.timedelta(days=2), f"CN-{x.no}", "Credit Note",
                                             f"Discount against {x.no}", cr=x.credit_note, ref=x.no), None, "x"))
        for d, amt in x.receipts:
            k += 1
            s.events.append(Event("r", Book(d, f"RCPT-{k:03d}", "Receipt", "NEFT from customer", cr=amt), None, "x"))
    return s


LEDGER_FORMATS = ["system_xlsx", "tally_xlsx", "simple_csv", "busy_flag_xlsx", "suffix_xlsx", "brackets_csv",
                  "us_newest_csv", "multisheet_xlsx"]


# ---------------------------------------------------------------------------------------------- registers
def register_rows(invs):
    """(invoice no, date, gross, tds in sheet, net in sheet, received on, payment) per invoice, register style."""
    rows = []
    for x in invs:
        g = gross(x.base) - x.credit_note
        pct = 10 if x.rate == "10%" else 2
        t = round(g / 1.18 * pct / 100 / 100) * 100
        paid = sum(a for _, a in x.receipts)
        if x.no == "250505-5":                                     # its share of the combined receipt
            paid = g - t
        if x.no == "250506-6":
            paid = g - t
        last = x.receipts[-1][0] if x.receipts else None
        rows.append((x.no, x.date, g, t, g - t, last, paid))
    return rows


REGISTERS = {
    # name: headers for (no, date, invoice amount, tds, net, received on, payment, remaining)
    "classic": ["Invoice No", "Invoice Date", "Invoice Amount", "TDS", "Amount after TDS", "Received On",
                "Payment Received", "Balance"],
    "bill_words": ["Bill No", "Date", "Bill Amount", "TDS 2%", "Net Receivable", "Date", "Receipt", "Outstanding"],
    "minimal": ["Inv #", "Inv Date", "Gross Amount", None, None, None, "Amount Received", "Remaining"],
    "with_receipt_no": ["Invoice Number", "Invoice Date", "Invoice Value", "TDS Deducted", "Net of TDS",
                        "Payment Date", "Amount Received", "Pending"],
}


def write_register(name: str, invs, folder: Path) -> str:
    heads = REGISTERS[name]
    keep = [i for i, h in enumerate(heads) if h]
    wb = Workbook()
    ws = wb.active
    ws.title = "AR"
    ws.append([f"Receivables - Delta Retail Pvt Ltd ({name})"])
    hdr = [heads[i] for i in keep]
    if name == "with_receipt_no":
        hdr.insert(1, "Receipt No")                          # a number column whose name says 'receipt'
    ws.append(hdr)
    tot = [0] * 8
    for n, (no, d, g, t, net, on, paid) in enumerate(register_rows(invs)):
        vals = [no, d, g / 100, t / 100, net / 100, on, paid / 100 if paid else None, None]
        row = [vals[i] for i in keep]
        if name == "with_receipt_no":
            row.insert(1, f"RC-{n + 1:04d}" if paid else None)
        ws.append(row)
        for i, v in enumerate(vals):
            if isinstance(v, (int, float)):
                tot[i] += v
    total = [("Total" if i == keep[0] else (round(tot[i], 2) if i in (2, 3, 4, 6) else None)) for i in keep]
    if name == "with_receipt_no":
        total.insert(1, None)
    ws.append(total)
    p = folder / f"register_{name}.xlsx"
    wb.save(p)
    return str(p)


# ---------------------------------------------------------------------------------------------- run
def check(rows, invs) -> list[str]:
    by = {x.invoice_no: x for x in rows}
    bad = []
    for t in invs:
        x = by.get(t.no)
        if x is None:
            bad.append(f"{t.no}: not read")
            continue
        if x.status != t.status:
            bad.append(f"{t.no}: {x.status}, expected {t.status} ({x.note[:60]})")
        elif t.status in ("short", "unpaid") and abs(x.remaining - t.remaining) > 100:
            bad.append(f"{t.no}: remaining {x.remaining / 100:,.2f}, expected {t.remaining / 100:,.2f}")
    return bad


def run_all():
    from recon import paycheck
    from scenario_formats import FORMATS
    invs = truth()
    out = []
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for name in REGISTERS:
            p = write_register(name, invs, d)
            chk = paycheck.analyse(p)
            out.append((f"register: {name}", chk.mapped_by, chk.confidence, check(chk.rows, invs)))
        s = as_scenario(invs)
        for fmt in LEDGER_FORMATS:
            p = FORMATS[fmt][0](s, "W", d)
            if p.endswith(".pdf"):
                continue
            chk = paycheck.analyse(p)
            out.append((f"ledger: {fmt}", chk.mapped_by, chk.confidence, check(chk.rows, invs)))
    return out


if __name__ == "__main__":
    os.environ.setdefault("RECON_LOAD_DOTENV", "0")
    os.environ["EXTRACTION"] = "rules"
    for name, mode, conf, bad in run_all():
        print(f"{'ok ' if not bad else 'BAD'} {name:<28} read as {mode:<7} {conf:<6} {'; '.join(bad)[:200]}")
