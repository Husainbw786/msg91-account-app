"""Two typical ledgers for one customer, Q1 FY25-26, with a hand-worked answer (synthetic data, no real customer).

Walkover's ledger is a Tally-style export: company and period header rows, real Excel dates, Debit / Credit, an
Opening Balance row, the column totals, a Closing Balance row on the opposite side and the grand total.
The customer's ledger is an ERP-style export of their vendor account: their own document numbers, our invoice
number in a Reference column, dd.mm.yyyy text dates and a running balance written "1,77,000.00 Cr".

Run `python tests/typical_ledgers.py` to write both files to examples/typical/ for opening or uploading in the app.

What happened in the quarter (amounts in rupees, invoices include 18% GST):

  Opening      Invoice 250315-07 for 59,000 from March is unpaid on both sides.
  250405-11    1,18,000. Customer books it gross, then a TDS journal of 2,000 (2% of 1,00,000), pays 1,16,000 by NEFT.
  250412-14    2,36,000. Customer books it net of TDS: 2,32,000 (TDS 4,000), pays 2,32,000 by RTGS.
  250315-07    Customer pays the opening 59,000 by NEFT, quoting our invoice number.
  250502-21    59,000 and 250503-22 1,18,000; Walkover issues credit note 250515-2 for 11,800 (discount).
               Customer books both invoices and the credit note, then pays 1,65,200 in ONE payment with no UTR;
               Walkover's bank books it as two receipts (59,000 and 1,06,200).
  250620-35    35,400. Not booked by the customer yet.
  DN/25-26/011 Customer raises a 1,500 late-delivery penalty Walkover has not accepted.
  29-06        Customer pays a 50,000 advance; Walkover's books end on 20-06, so it is not there yet.

Expected bridge (Walkover's direction):
  Walkover closing                                  41,400 Dr
  - invoice 250620-35 not booked by customer       -35,400
  - TDS deducted by customer (2,000 + 4,000)        -6,000
  - customer's penalty debit note                   -1,500
  - customer's advance after Walkover's last entry -50,000
  = customer closing                               -51,500  (customer shows 51,500 Dr: they have overpaid)
  Unexplained                                            0
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

D = dt.date

# (date, particulars, vch type, vch no, debit, credit)
WALKOVER_ROWS = [
    (D(2025, 4, 5), "Brightline Retail Pvt Ltd - SMS credits Apr", "Sales", "250405-11", 118000, 0),
    (D(2025, 4, 11), "HDFC Bank - NEFT UTR HDFCN52025041098765", "Receipt", "RCPT/25-26/031", 0, 59000),
    (D(2025, 4, 12), "Brightline Retail Pvt Ltd - WhatsApp API Apr", "Sales", "250412-14", 236000, 0),
    (D(2025, 4, 23), "HDFC Bank - NEFT UTR HDFCN52025042212345", "Receipt", "RCPT/25-26/038", 0, 116000),
    (D(2025, 5, 2), "Brightline Retail Pvt Ltd - Voice minutes", "Sales", "250502-21", 59000, 0),
    (D(2025, 5, 3), "Brightline Retail Pvt Ltd - SMS credits May", "Sales", "250503-22", 118000, 0),
    (D(2025, 5, 15), "Discount on 250503-22", "Credit Note", "250515-2", 0, 11800),
    (D(2025, 5, 21), "ICICI Bank - RTGS UTR ICICR52025052000111", "Receipt", "RCPT/25-26/052", 0, 232000),
    (D(2025, 5, 31), "HDFC Bank - Bank receipt", "Receipt", "RCPT/25-26/060", 0, 59000),
    (D(2025, 5, 31), "HDFC Bank - Bank receipt", "Receipt", "RCPT/25-26/061", 0, 106200),
    (D(2025, 6, 20), "Brightline Retail Pvt Ltd - SMS credits Jun", "Sales", "250620-35", 35400, 0),
]
WALKOVER_OPENING = 59000          # Dr

# (posting date, doc no, doc type, reference, narration, debit, credit)  -- their books: credit = our invoice
CUSTOMER_ROWS = [
    (D(2025, 4, 7), "PB/25-26/101", "Purchase", "250405-11", "Walkover SMS credits Apr", 0, 118000),
    (D(2025, 4, 10), "BP/25-26/051", "Payment", "", "NEFT UTR HDFCN52025041098765 Agst Ref 250315-07", 59000, 0),
    (D(2025, 4, 14), "PB/25-26/108", "Purchase", "250412-14", "Walkover WhatsApp API Apr (net of TDS 4,000)", 0, 232000),
    (D(2025, 4, 15), "JV/25-26/012", "Journal", "250405-11", "TDS u/s 194J on 250405-11", 2000, 0),
    (D(2025, 4, 22), "BP/25-26/060", "Payment", "", "NEFT UTR HDFCN52025042212345", 116000, 0),
    (D(2025, 5, 5), "PB/25-26/131", "Purchase", "250502-21", "Walkover voice minutes", 0, 59000),
    (D(2025, 5, 5), "PB/25-26/132", "Purchase", "250503-22", "Walkover SMS credits May", 0, 118000),
    (D(2025, 5, 18), "DN/25-26/007", "Debit Note", "250515-2", "Walkover credit note 250515-2 discount", 11800, 0),
    (D(2025, 5, 20), "BP/25-26/071", "Payment", "", "RTGS UTR ICICR52025052000111", 232000, 0),
    (D(2025, 5, 30), "BP/25-26/079", "Payment", "", "Payment for May invoices", 165200, 0),
    (D(2025, 6, 10), "DN/25-26/011", "Debit Note", "", "Late delivery penalty", 1500, 0),
    (D(2025, 6, 29), "BP/25-26/090", "Payment", "", "NEFT UTR HDFCN52025062900333 advance", 50000, 0),
]
CUSTOMER_OPENING = 59000          # Cr (payable to Walkover)

EXPECTED = {
    "w_closing": 41400,                       # Dr
    "c_closing_w": -51500,                    # customer's closing in Walkover's direction
    "not_booked_by_customer": -35400,         # invoice 250620-35
    "tds": -6000,                             # 2,000 journal + 4,000 net booking
    "customer_debit_note": -1500,             # penalty
    "timing_payment": -50000,                 # advance after Walkover's last entry
    "residual": 0,
}


def _inr(v: float) -> str:
    """Indian grouping: 177000 -> '1,77,000.00'."""
    s = f"{abs(v):.2f}"
    whole, frac = s.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    return f"{whole}.{frac}"


def write_walkover(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    bold = Font(bold=True)
    ws.append(["Walkover Web Solutions Pvt Ltd"])
    ws.append(["Brightline Retail Pvt Ltd"])
    ws.append(["Ledger Account"])
    ws.append(["1-Apr-2025 to 30-Jun-2025"])
    ws.append([])
    ws.append(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"])
    for c in ws[6]:
        c.font = bold
    ws.append([D(2025, 4, 1), "Opening Balance", None, None, WALKOVER_OPENING, None])
    dr_total, cr_total = WALKOVER_OPENING, 0
    for d, part, vt, no, dr, cr in WALKOVER_ROWS:
        ws.append([d, part, vt, no, dr or None, cr or None])
        dr_total += dr
        cr_total += cr
    closing = dr_total - cr_total
    ws.append([None, None, None, None, dr_total, cr_total])                  # Tally's column totals
    ws.append([None, "Closing Balance", None, None, None, closing])          # printed on the other side
    ws.append([None, None, None, None, dr_total, cr_total + closing])
    for c in ws[ws.max_row]:
        c.font = bold
    for row in ws.iter_rows(min_row=7):
        row[0].number_format = "DD-MMM-YY"
        for c in row[4:6]:
            c.number_format = "#,##,##0.00"
    for col, w in zip("ABCDEF", (12, 46, 12, 16, 14, 14)):
        ws.column_dimensions[col].width = w
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def write_customer(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Vendor Ledger"
    ws.append(["Brightline Retail Pvt Ltd"])
    ws.append(["Vendor Ledger: Walkover Web Solutions Pvt Ltd (V-10482)"])
    ws.append(["Period 01.04.2025 - 30.06.2025"])
    ws.append([])
    ws.append(["Posting Date", "Document No", "Document Type", "Reference", "Narration", "Debit", "Credit",
               "Balance"])
    for c in ws[5]:
        c.font = Font(bold=True)
    bal = -CUSTOMER_OPENING          # negative = Cr (payable)

    def fmt(b):
        return f"{_inr(b)} {'Cr' if b < 0 else 'Dr'}"

    ws.append(["01.04.2025", "", "Opening Balance", "", "Balance brought forward", None, None, fmt(bal)])
    for d, no, dtype, ref, narr, dr, cr in CUSTOMER_ROWS:
        bal += dr - cr
        ws.append([d.strftime("%d.%m.%Y"), no, dtype, ref, narr, dr or None, cr or None, fmt(bal)])
    for row in ws.iter_rows(min_row=6):
        for c in row[5:7]:
            c.number_format = "#,##0.00"
        row[7].alignment = Alignment(horizontal="right")
    for col, w in zip("ABCDEFGH", (13, 15, 15, 12, 46, 13, 13, 17)):
        ws.column_dimensions[col].width = w
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def build(folder: Path) -> tuple[Path, Path]:
    return (write_walkover(folder / "Walkover - Brightline Retail ledger.xlsx"),
            write_customer(folder / "Brightline Retail - Walkover vendor ledger.xlsx"))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "examples" / "typical"
    for p in build(out):
        print(p)
