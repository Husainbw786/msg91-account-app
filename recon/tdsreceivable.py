"""The TDS receivable sheet in the layout of a Giddh ledger export, cell for cell, and what it needs from the two uploads.

ledger_sheet() writes one sheet. recon/tdsbooks.py uses it for the reconciliation with the books. report() and workbook() are for
results saved earlier, when only the two uploads were compared."""
from __future__ import annotations

import datetime as dt
import io
import re
from typing import Any, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.page import PageMargins

from .tdsreco import SLOTS, name_key, same_company

FIELDS = ("gov", "giddh")
AGREE, DIFFER, ONLY_GOV, ONLY_GIDDH = "agree", "differ", "only_gov", "only_giddh"
LABELS = {AGREE: ("Agree in both sheets", "In the receivable sheet."),
          DIFFER: ("Amount differs", "The Government amount is used."),
          ONLY_GOV: ("Only in the Government sheet", "In the receivable sheet: the deductor has reported it."),
          ONLY_GIDDH: ("Only in the Giddh sheet", "Left out: the Government sheet has no credit for it.")}


# ------------------------------------------------------------------------------------------------ the heading of the ledger
def _company(sheets: list[dict]) -> str:
    """'Name of Assessee' in the statement: the cell below the label, or the next one in the same row. '' when it is not there."""
    for s in sheets:
        rows = s["rows"]
        for i, (_, cells) in enumerate(rows[:60]):
            for j, (c, v) in enumerate(cells):
                if isinstance(v, str) and re.match(r"name of (the )?(assessee|tax ?payer)\b", v.strip(), re.I):
                    near = [x for x in cells[j + 1:j + 2]] + [x for x in (rows[i + 1][1] if i + 1 < len(rows) else []) if x[0] == c]
                    got = next((x for _, x in near if isinstance(x, str) and len(x) > 2 and not re.search(r"\b(name|address|pan|status) of\b", x, re.I)), "")
                    if got:
                        return re.sub(r"\s+", " ", got).strip()
    return ""


def _years(first: str, last: str) -> tuple[str, str]:
    """First and last quarter end -> the start of the first financial year, and '2026-27' (or '2025-26 to 2026-27')."""
    start = [int(d[:4]) - (int(d[5:7]) < 4) for d in (first, last)]
    names = list(dict.fromkeys(f"{y}-{(y + 1) % 100:02d}" for y in start))
    return f"{start[0]}-04-01", " to ".join(names)


def _day(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%b %d %Y")


# ------------------------------------------------------------------------------------------------ usernames
def _username(rec: dict):
    """A function: deductor -> username. The rows of the Giddh sheet come first, then any list of usernames in the workbook.
    A row with a TAN counts for that TAN only: another TAN of the same company may be another account."""
    steps = []
    for rows in ([x for x in rec["tax"] if x["slot"] == "giddh"], rec["map"]):
        tans: dict = {}
        names: dict = {}
        for x in rows:
            if x["user"] and x["tan"]:
                tans.setdefault(x["tan"], x["user"])
            elif x["user"]:
                names.setdefault(name_key(x["party"]), []).append((x["party"], x["user"]))
        steps.append((tans, names))

    def find(p: dict) -> str:
        for tans, names in steps:
            got = tans.get(p["tan"]) or next((u for n, u in names.get(name_key(p["name"]), []) if same_company(n, p["name"])), "")
            if got:
                return got
        return ""
    return find


# ------------------------------------------------------------------------------------------------ results saved before
def report(R: dict) -> dict:
    """What the page shows for a result saved when the page compared only the two uploads. New ones come from recon/tdsbooks.py."""
    rows: dict = {}
    for q in R["tables"]:
        if q["role"] == "tax_statement":
            f = rows.setdefault(q["slot"], {"label": SLOTS.get(q["slot"], "File"), "file": q["file"], "rows": 0, "lines": 0})
            f["rows"] += q["records"]
            f["lines"] += q["lines"]
    kinds: dict = {}                                               # the same remark about many deductors is one line
    for f in R["flags"]:
        k = kinds.setdefault((f["kind"], f["detail"] if f["kind"] == "Credit not final" else ""), {"kind": f["kind"], "count": 0, "amount": 0, "parties": [], "detail": f["detail"]})
        k["count"], k["amount"] = k["count"] + 1, k["amount"] + f["amount"]
        k["parties"].append(f["party"])
    for k in kinds.values():
        if k["kind"] == "Reversed by deductor":                    # the engine's wording is about one deductor
            k["detail"] = "The 26AS has reversal lines for them. The net amount is used."
    notes = [{**k, "parties": k["parties"][:5]} for k in kinds.values() if k["kind"] != "Check the upload fields"]
    bad = [c for c in R["checks"] if not c["ok"]]
    return {"head": R["head"], "totals": R["totals"], "groups": [{"key": k, "label": LABELS[k][0], "note": LABELS[k][1], **R["groups"][k]} for k in LABELS],
            "differences": R["differences"], "labels": {k: v[0] for k, v in LABELS.items()}, "read": [rows[k] for k in FIELDS if k in rows], "ai": bool(R.get("ai")),
            "entries": [{**{k: e[k] for k in ("date", "particulars", "debit", "credit")}, "balance": side(e["balance"])} for e in R["entries"]],
            "no_user": R["no_user"], "nil": R["nil"], "notes": notes, "undated": any(not e["date"] for e in R["entries"]),
            "warnings": [f["detail"] for f in R["flags"] if f["kind"] == "Check the upload fields"],
            "checks": {"ok": not bad, "passed": len(R["checks"]) - len(bad), "total": len(R["checks"]), "failed": bad}}


# ------------------------------------------------------------------------------------------------ the workbook
def side(p: int, commas: bool = False) -> str:
    """A balance as Giddh writes it: '12334.00 Dr.', and '2,937,984.98 Dr.' for the closing balance."""
    v = f"{abs(p) // 100:,}" if commas else str(abs(p) // 100)
    return f"{v}.{abs(p) % 100:02d} {'Cr.' if p < 0 else 'Dr.'}"


def title(head: dict) -> str:
    period = f"{_day(head['from'])} to {_day(head['to'])}" if head["to"] else ""
    return f"\n{head['company']}\n\n\nTDS RECEIVABLE {head['year']}".rstrip() + f"\nLedger Account\n\n{period}"


def filename(R: dict) -> str:
    return "_".join(filter(None, ["TDS_Receivable", re.sub(r"[^0-9A-Za-z-]+", "_", R["head"]["year"])])) + ".xlsx"


def to_bytes(wb: Workbook) -> bytes:
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def workbook(R: dict) -> bytes:
    wb = Workbook()
    ledger_sheet(wb.active, R["head"], R["entries"])
    return to_bytes(wb)


def ledger_sheet(ws, head: dict, rows: list[dict], opening: int = 0) -> int:
    """The layout of a Giddh ledger export: headings, order, widths, fonts, number formats and merged cells.
    rows: [{date, particulars, debit, credit}] in paise. Returns the closing balance, worked out from the rows."""
    ws.title = "Ledger"
    plain, bold = Font(name="Calibri", size=11), Font(name="Calibri", size=11, bold=True)
    right, wrap, date, money = Alignment(horizontal="right"), Alignment(wrap_text=True), "dd-mm-yyyy", "[>=10000000]##\\,##\\,##\\,##0.00;[>=100000] ##\\,##\\,##0.00;##,##0.00"
    ws.sheet_format.defaultRowHeight = 15
    ws.page_margins = PageMargins(left=0.7, right=0.7, top=0.75, bottom=0.75, header=0.3, footer=0.3)
    for c, w in zip("ABCDE", (11.71875, 29.296875, 15.625, 15.625, 15.625)):
        d = ws.column_dimensions[c]
        d.width = w
        if c == "A":
            d.number_format = date
        elif c != "B":
            d.number_format, d.alignment, d.font = money, right, plain

    def put(ref: str, v: Any = None, font: Font = plain, align: Optional[Alignment] = None, fmt: str = "General"):
        c = ws[ref]
        c.value = v
        if isinstance(v, str):
            c.data_type = "s"                                      # a name that starts with "=" is text, not a formula
        c.font, c.number_format = font, fmt
        if align:
            c.alignment = align

    put("A1", title(head), align=wrap, fmt="@")
    for c, v in zip("ABCDE", ("Date", "Particulars", "Debit", "Credit", "Balance")):
        put(f"{c}11", v, bold)
    put("A12", "Opening Balance", bold, right)
    put("C12", side(opening), bold, right)
    n, balance = 13, opening
    for e in rows:
        balance += e["debit"] - e["credit"]
        put(f"A{n}", dt.datetime.fromisoformat(e["date"]) if e["date"] else None, fmt=date)
        put(f"B{n}", e["particulars"], align=wrap)
        put(f"C{n}", e["debit"] / 100 if e["debit"] else None)
        put(f"D{n}", e["credit"] / 100 if e["credit"] else None)
        put(f"E{n}", side(balance))
        n += 1
    debit, credit = sum(e["debit"] for e in rows), sum(e["credit"] for e in rows)

    def bare(ref: str, v: Any):                                    # the export gives these cells no style of their own
        ws[ref].value = v
        if isinstance(v, str):
            ws[ref].alignment = right

    bare(f"A{n}", "Total")
    bare(f"C{n}", debit / 100)
    bare(f"D{n}", credit / 100)
    put(f"A{n + 2}", "Closing Balance", bold, right)
    put(f"C{n + 2}", side(balance, True), bold, right)
    bare(f"A{n + 4}", "Reckoning")
    for c in "CD":                                                 # both sides show debits plus closing balance, as in the Giddh export
        bare(f"{c}{n + 4}", (debit + balance) / 100)
    for r in (12, n + 2):
        ws.row_dimensions[r].font, ws.row_dimensions[r].alignment = bold, right
    for ref in ("A1:E9", "A10:E10", "A12:B12", "C12:E12", f"A{n}:B{n}", f"A{n + 1}:E{n + 1}", f"A{n + 2}:B{n + 2}", f"C{n + 2}:E{n + 2}", f"A{n + 3}:E{n + 3}", f"A{n + 4}:B{n + 4}"):
        ws.merge_cells(ref)
    return balance
