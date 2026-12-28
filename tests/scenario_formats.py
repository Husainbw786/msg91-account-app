"""Write one party's books (from scenario_truth) the way different accounting systems export a ledger.

Each format is a function (scenario, side, folder) -> path, plus LABELS: the header text of each field, which the
oracle AI uses to answer the structure request the way a correct AI would.
"""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from scenario_truth import Book, Scenario


# ---------------------------------------------------------------------------------------------- helpers
def rs(p: int) -> float:
    return round(p / 100, 2)


def indian(p: int) -> str:
    s = f"{abs(p) / 100:.2f}"
    whole, frac = s.split(".")
    if len(whole) > 3:
        head, tail, groups = whole[:-3], whole[-3:], []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(([head] if head else []) + groups) + "," + tail
    return f"{whole}.{frac}"


def western(p: int) -> str:
    return f"{abs(p) / 100:,.2f}"


def drcr(p: int, word=("Dr", "Cr")) -> str:
    return f"{indian(p)} {word[0] if p >= 0 else word[1]}"


def books(s: Scenario, side: str) -> list[Book]:
    return s.w_books() if side == "W" else s.c_books()


def opening(s: Scenario, side: str) -> int:
    return s.w_opening if side == "W" else s.c_opening


def party(s: Scenario, side: str) -> str:
    return s.customer if side == "W" else "Walkover Web Solutions Pvt Ltd"


def owner(s: Scenario, side: str) -> str:
    return "Walkover Web Solutions Pvt Ltd" if side == "W" else s.customer


def counter_account(b: Book, side: str) -> str:
    if b.vtype in ("Receipt", "Payment"):
        return "HDFC Bank"
    if b.vtype == "Journal":
        return "TDS Payable" if side == "C" else "TDS Receivable 2025-26"
    if side == "W":
        return "Messaging Wallet (wallet1)" if b.vtype == "Sales" else "Sales Returns"
    return "Other Subscription Expenses"


def narration(b: Book) -> str:
    """Tally's bill-wise wording: a bill is 'New Ref', a payment against a bill is 'Agst Ref'."""
    if not b.ref or b.ref in b.narration:
        return b.narration
    word = "Agst Ref" if b.vtype in ("Payment", "Receipt") else "Bill No." if b.vtype in ("Purchase", "Sales") else "Ref"
    return f"{b.narration} {word} {b.ref}"


def save(wb: Workbook, folder: Path, name: str) -> str:
    p = folder / name
    wb.save(p)
    return str(p)


# ---------------------------------------------------------------------------------------------- Walkover's system
def w_system_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """Walkover's accounts export (as in Walkover's real export): each invoice = base line + IGST line + narration
    line, 'Entry No.' and 'Voucher Number', 'Voucher Amount', balances '1234.56 Dr.', opening 'x Cr.' in Debit."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws["A1"] = f"\n{owner(s, side).upper()}\n\n{party(s, side).upper()}\nLedger Account\n\nApr 01 2025 to Mar 31 2026"
    ws.append([])
    ws.append([])
    ws.append([])
    ws.merge_cells("A1:I3")                       # title block over rows 1-3, header on row 5
    ws.append(["Date", "Particulars", "Vch Type", "Entry No.", "Voucher Number", "Voucher Amount", "Debit", "Credit", "Balance"])
    bal = opening(s, side)
    fmt = lambda b: f"{abs(b) / 100:.2f} {'Dr.' if b >= 0 else 'Cr.'}"
    if bal:
        ws.append(["Opening Balance", None, None, None, None, None, f"{western(bal)} {'Dr.' if bal > 0 else 'Cr.'}", None, None])
    entry = 80000
    dr_t = cr_t = 0
    for b in books(s, side):
        entry += 1
        vt = {"Sales": "sales", "Receipt": "receipt", "Credit Note": "credit note", "Journal": "journal"}.get(b.vtype, b.vtype.lower())
        if b.dr and b.base is not None:
            gst = b.dr - b.base
            bal += b.base
            ws.append([b.date, counter_account(b, side), vt, entry, b.no, rs(b.dr), rs(b.base), None, fmt(bal)])
            bal += gst
            ws.append([None, "IGST (GST18) (igst)", None, None, None, None, rs(gst), None, fmt(bal)])
            ws.append([None, b.narration])
        else:
            bal += b.dr - b.cr
            ws.append([b.date, counter_account(b, side), vt, entry, b.no, rs(b.dr or b.cr), rs(b.dr) if b.dr else None,
                       rs(b.cr) if b.cr else None, fmt(bal)])
            if b.narration:
                ws.append([None, narration(b)])
        dr_t += b.dr
        cr_t += b.cr
    ws.append(["Total", None, None, None, None, None, rs(dr_t), rs(cr_t), None])
    ws.append([])
    ws.append(["Closing Balance", None, None, None, None, None, fmt(bal), None, None])
    return save(wb, folder, f"{side}_system.xlsx")


# ---------------------------------------------------------------------------------------------- Tally
def _tally_rows(s: Scenario, side: str):
    """(date, particulars, vtype, vch no, debit, credit) rows of a Tally ledger print, with totals and closing."""
    rows = []
    ob = opening(s, side)
    dr_t = cr_t = 0
    if ob:
        rows.append((s.period[0], f"{'To' if ob > 0 else 'By'} Opening Balance", "", "", max(ob, 0), max(-ob, 0)))
        dr_t, cr_t = max(ob, 0), max(-ob, 0)
    for b in books(s, side):
        rows.append((b.date, f"{'To' if b.dr else 'By'} {counter_account(b, side)}", b.vtype, b.no, b.dr, b.cr))
        if b.narration or b.ref:
            rows.append((None, narration(b), "", "", 0, 0))
        dr_t += b.dr
        cr_t += b.cr
    closing = dr_t - cr_t
    tail = [(None, "", "", "", dr_t, cr_t),
            (None, f"{'By' if closing > 0 else 'To'} Closing Balance", "", "", max(-closing, 0), max(closing, 0)),
            (None, "", "", "", max(dr_t, cr_t), max(dr_t, cr_t))]
    return rows, tail


def tally_xlsx(s: Scenario, side: str, folder: Path) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    for line in (owner(s, side), party(s, side), "Ledger Account", "1-Apr-25 to 31-Mar-26", ""):
        ws.append([line])
    ws.append(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"])
    rows, tail = _tally_rows(s, side)
    for d, p, vt, no, dr, cr in rows + tail:
        ws.append([d, p, vt or None, no or None, rs(dr) if dr else None, rs(cr) if cr else None])
    return save(wb, folder, f"{side}_tally.xlsx")


def tally_pdf(s: Scenario, side: str, folder: Path) -> str:
    """The same Tally ledger printed to PDF (text layer, several pages, page header repeated)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    p = folder / f"{side}_tally.pdf"
    c = canvas.Canvas(str(p), pagesize=A4)
    W, H = A4
    rows, tail = _tally_rows(s, side)
    cols = [(25, "l"), (72, "l"), (245, "l"), (330, "l"), (480, "r"), (570, "r")]   # Tally's fixed columns

    def header(page):
        c.setFont("Helvetica-Bold", 10)
        c.drawString(30, H - 40, owner(s, side))
        c.setFont("Helvetica", 8)
        c.drawString(30, H - 54, party(s, side))
        c.drawString(30, H - 66, "Ledger Account    1-Apr-25 to 31-Mar-26")
        c.drawRightString(575, H - 66, f"Page {page}")
        c.setFont("Helvetica-Bold", 8)
        for (x, a), t in zip(cols, ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"]):
            (c.drawRightString if a == "r" else c.drawString)(x, H - 86, t)
        c.setFont("Helvetica", 7.5)

    page, y = 1, H - 102
    header(page)
    for d, part, vt, no, dr, cr in rows + tail:
        if y < 50:
            c.drawString(90, y, "continued ...")
            c.showPage()
            page += 1
            header(page)
            y = H - 102
        vals = [d.strftime("%-d-%b-%y") if d else "", part[:40], vt, no, indian(dr) if dr else "", indian(cr) if cr else ""]
        for (x, a), t in zip(cols, vals):
            if t:
                (c.drawRightString if a == "r" else c.drawString)(x, y, t)
        y -= 12
    c.save()
    return str(p)


# ---------------------------------------------------------------------------------------------- other systems
def zoho_csv(s: Scenario, side: str, folder: Path) -> str:
    """Zoho Books vendor statement: ISO dates, Transaction# and Reference#, balance as a positive payable."""
    p = folder / f"{side}_zoho.csv"
    bal = opening(s, side)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Transaction Type", "Transaction#", "Reference#", "Description", "Debit", "Credit", "Balance"])
        w.writerow([s.period[0].isoformat(), "Opening Balance", "", "", "***Opening Balance***", "", "", f"{-bal / 100:.2f}"])
        for b in books(s, side):
            bal += b.dr - b.cr
            tt = {"Purchase": "Bill", "Payment": "Bill Payment", "Debit Note": "Vendor Credits", "Journal": "Journal"}.get(b.vtype, b.vtype)
            w.writerow([b.date.isoformat(), tt, b.no, b.ref, b.narration, western(b.dr) if b.dr else "",
                        western(b.cr) if b.cr else "", f"{-bal / 100:.2f}"])
    return str(p)


def sap_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """SAP FBL1N-style line items: one signed 'Amount in LC' (credits negative), dd.mm.yyyy text dates, document
    type codes, a balance carryforward line and a total line, no running balance."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Line items"
    ws.append(["Vendor", "V-10482 Walkover Web Solutions Pvt Ltd"])
    ws.append([])
    ws.append(["Posting Date", "Document Number", "Document Type", "Reference", "Text", "Amount in LC", "Currency"])
    code = {"Purchase": "RE", "Payment": "KZ", "Debit Note": "KG", "Journal": "SA",     # vendor account (customer)
            "Sales": "DR", "Receipt": "DZ", "Credit Note": "DG"}                         # customer account (Walkover)
    ob = opening(s, side)
    total = ob
    if ob:
        ws.append([s.period[0].strftime("%d.%m.%Y"), "", "", "", "Balance carryforward", rs(ob), "INR"])
    for b in books(s, side):
        ws.append([b.date.strftime("%d.%m.%Y"), b.no or None, code.get(b.vtype, "SA"), b.ref or None, b.narration,
                   rs(b.dr - b.cr), "INR"])
        total += b.dr - b.cr
    ws.append([None, None, None, None, "Total", rs(total), "INR"])
    return save(wb, folder, f"{side}_sap.xlsx")


def busy_flag_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """Busy-style: one Amount column with a separate Dr/Cr column, text dates dd-mm-yyyy, balance '1,234.00 Cr'."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Account Ledger"
    ws.append([f"{owner(s, side)} - Account Ledger of {party(s, side)}"])
    ws.append(["Date", "Vch No.", "Particulars", "Vch Type", "Amount", "Dr/Cr", "Balance"])
    bal = opening(s, side)
    if bal:
        ws.append([None, None, "Opening Balance", None, indian(bal), "Dr" if bal > 0 else "Cr", drcr(bal)])
    for b in books(s, side):
        bal += b.dr - b.cr
        ws.append([b.date.strftime("%d-%m-%Y"), b.no or None, narration(b), b.vtype, indian(b.dr or b.cr),
                   "Dr" if b.dr else "Cr", drcr(bal)])
    return save(wb, folder, f"{side}_busy.xlsx")


def us_newest_csv(s: Scenario, side: str, folder: Path) -> str:
    """A US-style export (Oracle / Dynamics): MM/DD/YYYY dates, newest entry first, signed running balance."""
    p = folder / f"{side}_us_newest.csv"
    bal = opening(s, side)
    rows = []
    for b in books(s, side):
        bal += b.dr - b.cr
        rows.append([b.date.strftime("%m/%d/%Y"), b.no, narration(b), western(b.dr) if b.dr else "",
                     western(b.cr) if b.cr else "", f"{bal / 100:.2f}"])
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Txn Date", "Doc No", "Description", "Debit", "Credit", "Running Balance"])
        w.writerows(reversed(rows))
        w.writerow([s.period[0].strftime("%m/%d/%Y"), "", "Opening Balance", "", "", f"{opening(s, side) / 100:.2f}"])
    return str(p)


def suffix_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """One Amount column written '1,18,000.00 Cr' / 'Dr', balance the same way; real Excel dates."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append(["Date", "Voucher", "Narration", "Amount", "Balance"])
    bal = opening(s, side)
    if bal:
        ws.append([None, None, "Opening Balance", drcr(bal), drcr(bal)])
    for b in books(s, side):
        bal += b.dr - b.cr
        ws.append([b.date, b.no or None, narration(b), drcr(b.dr - b.cr), drcr(bal)])
    return save(wb, folder, f"{side}_suffix.xlsx")


def brackets_csv(s: Scenario, side: str, folder: Path) -> str:
    """Signed amounts with brackets for credits: '(1,18,000.00)', dates '05-Apr-2025'."""
    p = folder / f"{side}_brackets.csv"
    bal = opening(s, side)
    br = lambda v: f"({indian(v)})" if v < 0 else indian(v)
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Ref", "Details", "Amount", "Balance"])
        if bal:
            w.writerow(["", "", "Opening Balance", br(bal), br(bal)])
        for b in books(s, side):
            bal += b.dr - b.cr
            w.writerow([b.date.strftime("%d-%b-%Y"), b.no, narration(b), br(b.dr - b.cr), br(bal)])
    return str(p)


def multisheet_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """A workbook whose first sheet is a summary; the ledger is on the second sheet, notes on the third."""
    wb = Workbook()
    sm = wb.active
    sm.title = "Summary"
    bk = books(s, side)
    sm.append(["Vendor", "Total invoiced", "Total paid", "Outstanding"])
    sm.append([party(s, side), rs(sum(b.cr for b in bk)), rs(sum(b.dr for b in bk)), rs(-s.c_closing() if side == "C" else s.w_closing())])
    ws = wb.create_sheet("Ledger")
    ws.append(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit", "Balance"])
    bal = opening(s, side)
    if bal:
        ws.append([None, "Opening Balance", None, None, rs(bal) if bal > 0 else None, rs(-bal) if bal < 0 else None, drcr(bal)])
    for b in bk:
        bal += b.dr - b.cr
        ws.append([b.date, narration(b), b.vtype, b.no or None, rs(b.dr) if b.dr else None, rs(b.cr) if b.cr else None, drcr(bal)])
    nt = wb.create_sheet("Notes")
    nt.append(["Prepared by accounts team for half-yearly confirmation."])
    return save(wb, folder, f"{side}_multisheet.xlsx")


def pagebreaks_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """A printed report saved as Excel: every 12 rows a 'Carried Forward' line, the page header and column header
    again, then 'Brought Forward'."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    hdr = ["Date", "Particulars", "Vch No.", "Debit", "Credit", "Balance"]
    bal = opening(s, side)
    ws.append([owner(s, side), None, None, None, None, None])
    ws.append(hdr)
    ws.append([None, "Opening Balance", None, None, None, drcr(bal)])
    dr_t = cr_t = 0
    for i, b in enumerate(books(s, side)):
        if i and i % 12 == 0:
            ws.append([None, "Carried Forward", None, rs(dr_t), rs(cr_t), drcr(bal)])
            ws.append([owner(s, side), None, None, None, None, None])
            ws.append([f"Page {i // 12 + 1}"])
            ws.append(hdr)
            ws.append([None, "Brought Forward", None, rs(dr_t), rs(cr_t), drcr(bal)])
        bal += b.dr - b.cr
        dr_t += b.dr
        cr_t += b.cr
        ws.append([b.date, narration(b), b.no or None, rs(b.dr) if b.dr else None, rs(b.cr) if b.cr else None, drcr(bal)])
    ws.append([None, "Grand Total", None, rs(dr_t), rs(cr_t), drcr(bal)])
    return save(wb, folder, f"{side}_pagebreaks.xlsx")


def manual_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """A hand-made sheet: merged title, notes above the header, serial numbers, text dates, blank rows between
    months, a helper column, no balance and no totals."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Walkover Ac"
    ws["A1"] = f"Walkover account - FY 2025-26 ({s.customer})"
    ws.merge_cells("A1:G1")
    ws["A1"].font = Font(bold=True)
    ws.append([])
    ws.append(["Prepared by: accounts team"])
    ws.append(["S.No", "Date", "Bill No", "Description", "Bill Amount", "Paid", "Check"])
    ob = opening(s, side)
    if ob:
        ws.append([None, None, None, "Opening Balance", rs(-ob) if ob < 0 else None, rs(ob) if ob > 0 else None, None])
    month = None
    for i, b in enumerate(books(s, side), 1):
        if month is not None and b.date.month != month:
            ws.append([])
        month = b.date.month
        ws.append([i, b.date.strftime("%-d-%b-%Y"), b.ref or b.no or None, narration(b), rs(b.cr) if b.cr else None,
                   rs(b.dr) if b.dr else None, True])
    return save(wb, folder, f"{side}_manual.xlsx")


def gl_dump_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """A general-ledger dump of all vendors: the party's rows mixed with other vendors' rows."""
    wb = Workbook()
    ws = wb.active
    ws.title = "GL"
    ws.append(["Account", "Date", "Voucher No", "Narration", "Debit", "Credit"])
    me = party(s, side)                      # the party account: Walkover in the customer's books, the customer in Walkover's
    rows = []
    ob = opening(s, side)
    if ob:
        rows.append((s.period[0], me, "", "Opening Balance", max(ob, 0), max(-ob, 0)))
    for b in books(s, side):
        rows.append((b.date, me, b.no, narration(b), b.dr, b.cr))
    for i, b in enumerate(books(s, side)[::2]):
        rows.append((b.date, "Amazon Web Services", f"AWS-{i}", "Cloud hosting", 0, 123400 + i * 1000))
        rows.append((b.date + dt.timedelta(days=1), "Airtel Business", f"AIR-{i}", "Leased line", 56700, 0))
    rows.sort(key=lambda r: (r[0], r[1]))
    for d, acc, no, n, dr, cr in rows:
        ws.append([acc, d, no or None, n, rs(dr) if dr else None, rs(cr) if cr else None])
    return save(wb, folder, f"{side}_gl_dump.xlsx")


def simple_csv(s: Scenario, side: str, folder: Path) -> str:
    """The plainest export: Date, Vch Type, Voucher No, Particulars, Debit, Credit, Balance 'x Dr'."""
    p = folder / f"{side}_simple.csv"
    bal = opening(s, side)
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Vch Type", "Voucher No", "Particulars", "Debit", "Credit", "Balance"])
        if bal:
            w.writerow(["", "", "", "Opening Balance", f"{bal / 100:.2f}" if bal > 0 else "", f"{-bal / 100:.2f}" if bal < 0 else "", drcr(bal)])
        for b in books(s, side):
            bal += b.dr - b.cr
            w.writerow([b.date.strftime("%d-%m-%Y"), b.vtype, b.no, narration(b), f"{b.dr / 100:.2f}" if b.dr else "",
                        f"{b.cr / 100:.2f}" if b.cr else "", drcr(bal)])
    return str(p)


def erp_subledger_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """An ERP 'Sub Ledger Detail' export (seen in a real file): one row per entry with the balance before ('Opening')
    and after ('Closing'), signed (payable negative); types 'Purchase Service', 'TDS Journal', 'Voucher (AR/AP)',
    'Debit Journal'; a first 'OP' row; a TDS journal quotes the customer's OWN entry number of the bill."""
    wb = Workbook()
    ws = wb.active
    ws.title = "#Sub Ledger Detail#"
    ws.append(["Owner Site", "Sub Ledger", "Ledger", "Type", "Entry No", "Entry Date", "Ref No", "Ref Date",
               "Narration", "Opening", "Debit", "Credit", "Closing"])
    sub, led = f"{party(s, side).upper()}|N/OTH/CRS/001353", "Sundry Creditors -Others"
    bal = opening(s, side)
    ws.append([None, sub, led, "OP", None, s.period[0], None, None, None, rs(bal), 0, 0, rs(bal)])
    own_of = {b.ref: b.no for b in books(s, side) if b.vtype in ("Purchase", "Purchase Service") and b.ref}
    typ = {"Purchase": "Purchase Service", "Payment": "Voucher (AR/AP)", "Debit Note": "Debit Journal",
           "Journal": "TDS Journal"}
    for b in books(s, side):
        t = b.vtype if b.vtype in ("Purchase Service", "TDS Journal", "Debit Journal") else typ.get(b.vtype, b.vtype)
        ref = own_of.get(b.ref, b.ref) if t == "TDS Journal" else (b.ref or f"PA{1234000 + len(ws['A'])}")
        before = bal
        bal += b.dr - b.cr
        ws.append(["Head Office", sub, led, t, b.no, b.date, ref, None, b.narration, rs(before),
                   rs(b.dr), rs(b.cr), rs(bal)])
    return save(wb, folder, f"{side}_erp_subledger.xlsx")


# ---------------------------------------------------------------------------------------------- registry
# name -> (writer, header label of each field, for the oracle AI)
FORMATS = {
    "system_xlsx": (w_system_xlsx, {"date": "Date", "narration": "Particulars", "vtype": "Vch Type", "ref2": "Entry No.",
                                    "ref": "Voucher Number", "voucher_total": "Voucher Amount", "debit": "Debit",
                                    "credit": "Credit", "balance": "Balance"}),
    "tally_xlsx": (tally_xlsx, {"date": "Date", "narration": "Particulars", "vtype": "Vch Type", "ref": "Vch No.",
                                "debit": "Debit", "credit": "Credit"}),
    "tally_pdf": (tally_pdf, {"date": "Date", "narration": "Particulars", "vtype": "Vch Type", "ref": "Vch No.",
                              "debit": "Debit", "credit": "Credit"}),
    "erp_subledger_xlsx": (erp_subledger_xlsx, {"account": "Ledger", "vtype": "Type", "ref2": "Entry No",
                                                "date": "Entry Date", "ref": "Ref No", "narration": "Narration",
                                                "debit": "Debit", "credit": "Credit", "balance": "Closing"}),
    "simple_csv": (simple_csv, {"date": "Date", "vtype": "Vch Type", "ref": "Voucher No", "narration": "Particulars",
                                "debit": "Debit", "credit": "Credit", "balance": "Balance"}),
    "zoho_csv": (zoho_csv, {"date": "Date", "vtype": "Transaction Type", "ref2": "Transaction#", "ref": "Reference#",
                            "narration": "Description", "debit": "Debit", "credit": "Credit", "balance": "Balance"}),
    "sap_xlsx": (sap_xlsx, {"date": "Posting Date", "ref2": "Document Number", "vtype": "Document Type",
                            "ref": "Reference", "narration": "Text", "amount": "Amount in LC"}),
    "busy_flag_xlsx": (busy_flag_xlsx, {"date": "Date", "ref": "Vch No.", "narration": "Particulars", "vtype": "Vch Type",
                                        "amount": "Amount", "drcr": "Dr/Cr", "balance": "Balance"}),
    "us_newest_csv": (us_newest_csv, {"date": "Txn Date", "ref": "Doc No", "narration": "Description", "debit": "Debit",
                                      "credit": "Credit", "balance": "Running Balance"}),
    "suffix_xlsx": (suffix_xlsx, {"date": "Date", "ref": "Voucher", "narration": "Narration", "amount": "Amount",
                                  "balance": "Balance"}),
    "brackets_csv": (brackets_csv, {"date": "Date", "ref": "Ref", "narration": "Details", "amount": "Amount",
                                    "balance": "Balance"}),
    "multisheet_xlsx": (multisheet_xlsx, {"date": "Date", "narration": "Particulars", "vtype": "Vch Type", "ref": "Vch No.",
                                          "debit": "Debit", "credit": "Credit", "balance": "Balance"}),
    "pagebreaks_xlsx": (pagebreaks_xlsx, {"date": "Date", "narration": "Particulars", "ref": "Vch No.", "debit": "Debit",
                                          "credit": "Credit", "balance": "Balance"}),
    "manual_xlsx": (manual_xlsx, {"date": "Date", "ref": "Bill No", "narration": "Description", "credit": "Bill Amount",
                                  "debit": "Paid"}),
    "gl_dump_xlsx": (gl_dump_xlsx, {"account": "Account", "date": "Date", "ref": "Voucher No", "narration": "Narration",
                                    "debit": "Debit", "credit": "Credit"}),
}
W_FORMATS = ["system_xlsx", "tally_xlsx", "simple_csv"]
C_FORMATS = ["tally_xlsx", "tally_pdf", "zoho_csv", "sap_xlsx", "busy_flag_xlsx", "us_newest_csv", "suffix_xlsx",
             "brackets_csv", "multisheet_xlsx", "pagebreaks_xlsx", "manual_xlsx", "gl_dump_xlsx", "simple_csv",
             "erp_subledger_xlsx"]


# ---------------------------------------------------------------------------------------------- more formats (Dec 2026)
# Found by a stress test: each of these was refused, crashed or read wrongly before the fixes that came with them.
def tally_two_row_header_xlsx(s, side, folder):
    """Tally Excel export with a two-row header: 'Transactions' merged over Debit | Credit."""
    wb = Workbook(); ws = wb.active; ws.title = "Ledger"
    for line in (owner(s, side), party(s, side), "Ledger Account", "1-Apr-25 to 31-Mar-26", ""):
        ws.append([line])
    ws.append(["Date", "Particulars", "Vch Type", "Vch No.", "Transactions", None])
    ws.merge_cells(start_row=ws.max_row, start_column=5, end_row=ws.max_row, end_column=6)
    ws.append([None, None, None, None, "Debit", "Credit"])
    rows, tail = _tally_rows(s, side)
    for d, p, vt, no, dr, cr in rows + tail:
        ws.append([d, p, vt or None, no or None, rs(dr) if dr else None, rs(cr) if cr else None])
    p = folder / f"{side}_tally2.xlsx"; wb.save(p); return str(p)


def sap_trailing_minus_csv(s, side, folder):
    """SAP list output: credits written with a trailing minus '1,18,000.00-', dd.mm.yyyy dates."""
    p = folder / f"{side}_sap_minus.csv"
    code = {"Purchase": "RE", "Payment": "KZ", "Debit Note": "KG", "Journal": "SA", "Sales": "DR", "Receipt": "DZ",
            "Credit Note": "DG"}
    fmt = lambda v: f"{indian(abs(v))}{'-' if v < 0 else ''}"
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Posting Date", "Document Number", "Document Type", "Reference", "Text", "Amount in LC"])
        ob = opening(s, side)
        if ob:
            w.writerow([s.period[0].strftime("%d.%m.%Y"), "", "", "", "Balance carryforward", fmt(ob)])
        for b in books(s, side):
            w.writerow([b.date.strftime("%d.%m.%Y"), b.no, code.get(b.vtype, "SA"), b.ref, b.narration, fmt(b.dr - b.cr)])
    return str(p)


def _delim_csv(s, side, folder, name, delim, encoding="utf-8", serial_dates=False):
    p = folder / f"{side}_{name}.csv"
    bal = opening(s, side)
    base = dt.date(1899, 12, 30)
    with open(p, "w", newline="", encoding=encoding) as f:
        w = csv.writer(f, delimiter=delim)
        w.writerow(["Date", "Vch Type", "Voucher No", "Particulars", "Debit", "Credit", "Balance"])
        if bal:
            w.writerow(["", "", "", "Opening Balance", f"{bal / 100:.2f}" if bal > 0 else "", f"{-bal / 100:.2f}" if bal < 0 else "", drcr(bal)])
        for b in books(s, side):
            bal += b.dr - b.cr
            d = str((b.date - base).days) if serial_dates else b.date.strftime("%d-%m-%Y")
            w.writerow([d, b.vtype, b.no, narration(b), f"{b.dr / 100:.2f}" if b.dr else "", f"{b.cr / 100:.2f}" if b.cr else "", drcr(bal)])
    return str(p)


def semicolon_csv(s, side, folder): return _delim_csv(s, side, folder, "semicolon", ";")
def tab_csv(s, side, folder): return _delim_csv(s, side, folder, "tab", "\t")
def utf16_tab_csv(s, side, folder): return _delim_csv(s, side, folder, "utf16", "\t", "utf-16")
def serial_dates_csv(s, side, folder): return _delim_csv(s, side, folder, "serial", ",", serial_dates=True)


def rupee_symbol_csv(s, side, folder):
    """Amounts with ₹ / Rs. prefixes, balance '₹ 51,500.00 Cr'."""
    p = folder / f"{side}_rupee.csv"
    bal = opening(s, side)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Voucher No", "Particulars", "Debit", "Credit", "Balance"])
        for i, b in enumerate(books(s, side)):
            bal += b.dr - b.cr
            cur = "₹" if i % 2 else "Rs. "
            w.writerow([b.date.strftime("%d/%m/%Y"), b.no, narration(b), f"{cur}{indian(b.dr)}" if b.dr else "",
                        f"{cur}{indian(b.cr)}" if b.cr else "", f"₹ {indian(abs(bal))} {'Dr' if bal >= 0 else 'Cr'}"])
    return str(p)


def suffix_nospace_xlsx(s, side, folder):
    """One amount column '118000.00CR' / 'DR' (upper case, no space), balance the same."""
    wb = Workbook(); ws = wb.active; ws.title = "Stmt"
    ws.append(["Txn Date", "Doc No", "Narration", "Amount", "Balance"])
    bal = opening(s, side)
    f2 = lambda v: f"{abs(v) / 100:.2f}{'DR' if v >= 0 else 'CR'}"
    if bal:
        ws.append([None, None, "Opening Balance", f2(bal), f2(bal)])
    for b in books(s, side):
        bal += b.dr - b.cr
        ws.append([b.date, b.no or None, narration(b), f2(b.dr - b.cr), f2(bal)])
    p = folder / f"{side}_suffix_nospace.xlsx"; wb.save(p); return str(p)


def old_xls(s, side, folder):
    """Old Excel (.xls, BIFF8) Tally-style export with real date cells."""
    import xlwt
    wb = xlwt.Workbook(); ws = wb.add_sheet("Ledger")
    datefmt = xlwt.easyxf(num_format_str="DD-MMM-YY")
    r = 0
    for line in (owner(s, side), party(s, side), "Ledger Account", ""):
        ws.write(r, 0, line); r += 1
    for c, h in enumerate(["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"]):
        ws.write(r, c, h)
    r += 1
    rows, tail = _tally_rows(s, side)
    for d, p, vt, no, dr, cr in rows + tail:
        if d: ws.write(r, 0, dt.datetime(d.year, d.month, d.day), datefmt)
        if p: ws.write(r, 1, p)
        if vt: ws.write(r, 2, vt)
        if no: ws.write(r, 3, no)
        if dr: ws.write(r, 4, rs(dr))
        if cr: ws.write(r, 5, rs(cr))
        r += 1
    path = folder / f"{side}_old.xls"; wb.save(str(path)); return str(path)


def bordered_landscape_pdf(s, side, folder):
    """A portal / ERP PDF: landscape, ruled grid, Date | Voucher No | Particulars | Debit | Credit | Balance (x Dr/Cr),
    western digit grouping, repeated header on each page."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas
    p = folder / f"{side}_bordered.pdf"
    c = canvas.Canvas(str(p), pagesize=landscape(A4)); W, H = landscape(A4)
    xs = [30, 100, 220, 560, 650, 740, 812]          # column edges
    heads = ["Date", "Voucher No", "Particulars", "Debit", "Credit", "Balance"]
    bal = opening(s, side)
    rows = [(None, "", "Opening Balance", "", "", f"{western(bal)} {'Dr' if bal >= 0 else 'Cr'}")] if bal else []
    for b in books(s, side):
        bal += b.dr - b.cr
        rows.append((b.date, b.no, narration(b)[:60], western(b.dr) if b.dr else "", western(b.cr) if b.cr else "",
                     f"{western(bal)} {'Dr' if bal >= 0 else 'Cr'}"))
    y = 0
    def head():
        nonlocal y
        c.setFont("Helvetica-Bold", 11); c.drawString(30, H - 35, f"Statement of account: {party(s, side)}")
        c.setFont("Helvetica-Bold", 8); y = H - 60
        for i, t in enumerate(heads):
            c.drawString(xs[i] + 3, y, t)
        c.line(xs[0], y - 4, xs[-1], y - 4); c.setFont("Helvetica", 8); y -= 16
    head()
    for d, no, part, dr, cr, b in rows:
        if y < 40:
            c.showPage(); head()
        vals = [d.strftime("%d/%m/%Y") if d else "", no, part, dr, cr, b]
        for i, t in enumerate(vals):
            if not t: continue
            if i >= 3: c.drawRightString(xs[i + 1] - 4, y, t)
            else: c.drawString(xs[i] + 3, y, t)
        c.line(xs[0], y - 4, xs[-1], y - 4)
        for x in xs: c.line(x, y - 4, x, y + 10)
        y -= 14
    c.save(); return str(p)


def scanned_pdf(s, side, folder):
    """A scan: the Tally PDF rendered to an image and put back as an image-only PDF."""
    import pdfplumber
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    src = tally_pdf(s, side, folder)
    img = folder / f"{side}_page.png"
    with pdfplumber.open(src) as pdf:
        pdf.pages[0].to_image(resolution=110).save(str(img))
    p = folder / f"{side}_scanned.pdf"
    c = canvas.Canvas(str(p), pagesize=A4); c.drawImage(str(img), 0, 0, *A4); c.save()
    return str(p)


NEW_FORMATS = {
    "tally_2row_header_xlsx": (tally_two_row_header_xlsx, {"date": "Date", "narration": "Particulars", "vtype": "Vch Type", "ref": "Vch No.", "debit": "Debit", "credit": "Credit"}),
    "sap_trailing_minus_csv": (sap_trailing_minus_csv, {"date": "Posting Date", "ref2": "Document Number", "vtype": "Document Type",
                                                        "ref": "Reference", "narration": "Text", "amount": "Amount in LC"}),
    "semicolon_csv": (semicolon_csv, FORMATS["simple_csv"][1]),
    "tab_csv": (tab_csv, FORMATS["simple_csv"][1]),
    "utf16_tab_csv": (utf16_tab_csv, FORMATS["simple_csv"][1]),
    "serial_dates_csv": (serial_dates_csv, FORMATS["simple_csv"][1]),
    "rupee_symbol_csv": (rupee_symbol_csv, {"date": "Date", "ref": "Voucher No", "narration": "Particulars", "debit": "Debit",
                                            "credit": "Credit", "balance": "Balance"}),
    "suffix_nospace_xlsx": (suffix_nospace_xlsx, {"date": "Txn Date", "ref": "Doc No", "narration": "Narration", "amount": "Amount",
                                                  "balance": "Balance"}),
    "old_xls": (old_xls, FORMATS["tally_xlsx"][1]),
    "bordered_landscape_pdf": (bordered_landscape_pdf, {"date": "Date", "ref": "Voucher No", "narration": "Particulars",
                                                        "debit": "Debit", "credit": "Credit", "balance": "Balance"}),
}

FORMATS.update(NEW_FORMATS)
C_FORMATS += list(NEW_FORMATS)


# ---------------------------------------------------------------------------------------------- Walkover short export
def w_short_xlsx(s: Scenario, side: str, folder: Path) -> str:
    """Walkover's export WITHOUT the Vch Type, Entry No., Voucher Number and Voucher Amount columns (only Date,
    Particulars, Debit, Credit, Balance), as the accounts team sometimes downloads it: each sale is a dated
    'Messaging Wallet (wallet1)' line plus an undated 'IGST (GST18) (igst)' line; receipts are the bank's name;
    no invoice numbers anywhere. (Bug F1 in docs/IDEAS.md: its sales were read as journals.)"""
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws["A1"] = f"\n{owner(s, side).upper()}\n\n{party(s, side).upper()}\nLedger Account\n\nApr 01 2025 to Mar 31 2026"
    ws.append([])
    ws.append([])
    ws.merge_cells("A1:E3")
    ws.append(["Date", "Particulars", "Debit", "Credit", "Balance"])
    bal = opening(s, side)
    fmt = lambda b: f"{abs(b) / 100:.2f} {'Dr.' if b >= 0 else 'Cr.'}"
    if bal:
        ws.append(["Opening Balance", None, f"{western(bal)} {'Dr.' if bal > 0 else 'Cr.'}", None, None])
    dr_t = cr_t = 0
    for b in books(s, side):
        acct = {"Receipt": "ICICI BANK LTD. (icici_bank_ltd.)", "Payment": "ICICI BANK LTD. (icici_bank_ltd.)",
                "Journal": "Walkover Tds Receivable 2025-26 (tdsreceivable2025-26)"}.get(b.vtype, counter_account(b, side))
        if b.vtype in ("Sales", "Credit Note"):
            amt = b.dr or b.cr
            base = b.base if b.base is not None else round(amt / 1.18)
            gst = amt - base
            sign = 1 if b.dr else -1
            bal += sign * base
            ws.append([b.date, acct, rs(base) if b.dr else None, None if b.dr else rs(base), fmt(bal)])
            bal += sign * gst
            ws.append([None, "IGST (GST18) (igst)", rs(gst) if b.dr else None, None if b.dr else rs(gst), fmt(bal)])
        else:
            bal += b.dr - b.cr
            ws.append([b.date, acct, rs(b.dr) if b.dr else None, rs(b.cr) if b.cr else None, fmt(bal)])
        dr_t += b.dr
        cr_t += b.cr
    ws.append(["Total", None, rs(dr_t), rs(cr_t), None])
    ws.append([])
    ws.append(["Closing Balance", None, fmt(bal), None, None])
    return save(wb, folder, f"{side}_short.xlsx")


FORMATS["w_short_xlsx"] = (w_short_xlsx, {"date": "Date", "narration": "Particulars", "debit": "Debit",
                                          "credit": "Credit", "balance": "Balance"})
