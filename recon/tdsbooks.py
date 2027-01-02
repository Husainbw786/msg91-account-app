"""TDS reconciliation with the books: the Government 26AS against what is booked in Giddh, and the TDS receivable sheet from it.

Two files are uploaded. Neither has a booked entry: the Giddh working sheet repeats the 26AS amounts and adds usernames, so the two
always agree and that proves nothing. The booked entries are read from Giddh itself (fetch, see app/tds_giddh.py):

  26AS  <- compared, party by party ->  TDS receivable ledger in Giddh        the working sheet only links names and usernames

The ledger from Giddh is written in the layout of its export and read by the same engine as an uploaded one (recon/tdsreco.py), so
row numbers in the result are rows of the sheet that is downloaded. Without the books there is no result."""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.properties import PageSetupProperties

from . import tdsreco
from .tdsreceivable import _company, _username, _years, ledger_sheet, side, to_bytes
from .tdsreco import _quarter_end, load, match_parties
from .tdsreco_read import UnreadableFile
from .tdsreco_report import report as base_report

KIND = "books"
LEDGER = "TDS receivable ledger from Giddh.xlsx"
NOT_BOOKED, REVERSE = "[Suggested: not booked, as per 26AS]", "[Suggested: reverse the excess, as per 26AS]"


def _year(read: list[dict], m: dict) -> str:
    """The financial year of the statement: of the period it covers, or else the year printed in its heading."""
    if m["covered_to"]:
        return _years(m["covered_to"], m["covered_to"])[1]
    for r in read:
        for s in r["sheets"] if r["role"] == "gov" else []:
            for _, cells in s["rows"][:20]:
                for _, v in cells:
                    y = re.search(r"\b(20\d\d)-(\d\d)\b", v) if isinstance(v, str) else None
                    if y and int(y[2]) == (int(y[1]) + 1) % 100:
                        return y[0]
    raise UnreadableFile("The Government sheet has no transaction dates and no tax year, so the booked entries to compare it with are not known.")


def reconcile(files: list[dict], rules: Optional[dict], setup: Optional[dict], assist: Any, fetch: Callable[[str, str], dict]) -> dict:
    """files: the two uploads (role 'gov' and 'giddh'). fetch(company, year) returns the booked entries, or raises with the reason."""
    read, rec = load(files, setup, assist)
    got = {x["slot"] for x in rec["tax"]}
    missing = [f"any TDS amounts in the {tdsreco.SLOTS[f['role']]} ({f['name']})" for f in files if f["role"] not in got]
    if missing:
        return {"kind": KIND, "tables": rec["tables"], "status": "needs_columns", "missing": missing}
    gov = [x for x in rec["tax"] if x["slot"] == "gov"]
    if any(x["user"] for x in gov) and not any(x["user"] for x in rec["tax"] if x["slot"] == "giddh") and any(x["txns"] for x in rec["tax"] if x["slot"] == "giddh"):
        raise UnreadableFile("The two files look swapped: usernames are in the first and the 26AS transactions are in the second. Put each file in its own field and try again.")
    m = match_parties({**rec, "books": []}, {"tolerance": 0})
    company, year = _company([s for r in read if r["role"] == "gov" for s in r["sheets"]]), _year(read, m)

    books = fetch(company, year)
    if not books["entries"]:
        raise UnreadableFile(f"The account {books['account']} of {books['company']} in Giddh has no entries from {books['from']} to {books['to']}, so there is nothing to reconcile the 26AS with.")
    booked = [{"date": e["date"], "particulars": f"{e['name']} ({e['user']})" if e["user"] else e["name"], "debit": e["debit"], "credit": e["credit"]} for e in books["entries"]]
    head = {"company": company or books["company"], "year": year, "from": books["from"], "to": books["to"]}
    wb = Workbook()
    ledger_sheet(wb.active, head, booked, books["opening"])
    R = tdsreco.reconcile([*files, {"name": LEDGER, "data": to_bytes(wb), "role": "books"}], rules, setup, assist)
    if R["status"] != "done":
        return {**R, "kind": KIND}

    # the entries the engine proposes, as rows of the same sheet. Nothing is posted in Giddh.
    username, rows = _username(rec), []
    for a in R["adjustments"]:
        if a["type"] not in ("Book", "Reverse"):
            continue
        p = m["parties"].get(a["tan"]) or next((p for p in m["parties"].values() if p["name"] == a["party"]), None)
        per_q: dict = {}
        for t in (p or {}).get("txns", []):
            q = _quarter_end(t["date"])
            per_q[q] = per_q.get(q, 0) + t["tax"]
        per_q = {q: v for q, v in per_q.items() if v}
        if a["type"] == "Reverse" or sum(per_q.values()) != a["amount"]:      # part of a credit: one row, at the end of the covered period
            per_q = {max(per_q, default=_quarter_end(R["covered_to"]) if R["covered_to"] else head["to"]): a["amount"]}
        user = username(p) if p else ""
        for q, v in sorted(per_q.items()):
            v = -v if a["type"] == "Reverse" else v
            rows.append({"date": q, "particulars": f"{a['party']}{f' ({user})' if user else ''} {REVERSE if a['type'] == 'Reverse' else NOT_BOOKED}", "debit": max(v, 0), "credit": max(-v, 0)})
    rows.sort(key=lambda r: r["date"])
    total = lambda x: sum(e["debit"] - e["credit"] for e in x)     # noqa: E731
    checks = [{"check": "Entries used are the closing balance in Giddh", "where": "Giddh", "a": R["totals"]["books"], "b": books["closing"]},
              {"check": "Booked and suggested entries add up to the reconciled receivable", "where": "Receivable sheet", "a": books["opening"] + total(booked) + total(rows), "b": R["totals"]["adjusted"]}]
    for c in checks:
        c["ok"] = c["a"] == c["b"]
    return {**R, "kind": KIND, "head": head, "booked": booked, "suggested": rows, "checks": R["checks"] + checks,
            "giddh": {k: books[k] for k in ("company", "account", "from", "to", "opening", "debit", "credit", "closing", "read_at")}}


def report(R: dict) -> dict:
    """What the page shows: the report of the engine, and the sheet that is downloaded."""
    P, g, t = base_report(R), R["giddh"], R["totals"]
    for x in P["items"]:
        if x["key"] == "sheets":
            x["label"] = "Giddh working sheet differs from the 26AS"
    balance, rows = g["opening"], []
    for k in ("booked", "suggested"):
        for e in R[k]:
            balance += e["debit"] - e["credit"]
            rows.append({**e, "balance": side(balance), "suggested": k == "suggested"})
    return {**P, "books": {**g, "entries": len(R["booked"])}, "difference": P["totals"]["gov"] - t["books"], "sheet": rows, "suggested": len(R["suggested"]),
            "closing": balance, "year": R["head"]["year"]}


def filename(R: dict) -> str:
    return f"TDS_Receivable_{R['head']['year']}.xlsx"


def workbook(R: dict) -> bytes:
    """Sheet 1, "Ledger": the layout of the Giddh export, with the booked entries first and the suggested ones after them, each marked.
    Sheet 2, "Reconciliation": why the balance changes, and every party that does not agree."""
    wb, P = Workbook(), report(R)
    ledger_sheet(wb.active, R["head"], R["booked"] + R["suggested"], R["giddh"]["opening"])
    ws, g, t = wb.create_sheet("Reconciliation"), R["giddh"], P["totals"]
    bold, wrap, money = Font(name="Calibri", size=11, bold=True), Alignment(wrap_text=True, vertical="top"), '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00'
    for c, w in zip("ABCDEFG", (44, 15, 27, 17, 17, 17, 70)):
        ws.column_dimensions[c].width = w
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, ws.sheet_properties.pageSetUpPr = "landscape", 1, 0, PageSetupProperties(fitToPage=True)

    def row(*cells, strong=False):
        ws.append([None] * len(cells))
        for i, v in enumerate(cells, 1):
            c = ws.cell(ws.max_row, i)
            if isinstance(v, str):
                c.value, c.data_type, c.alignment = v, "s", wrap
            elif isinstance(v, float):
                c.value, c.number_format, c.alignment = v, money if v >= 0 else "#,##0.00", Alignment(vertical="top")
            elif v is not None:
                c.value, c.alignment = v, Alignment(vertical="top")
            c.font = bold if strong else Font(name="Calibri", size=11)

    row(f"TDS RECEIVABLE {R['head']['year']}: reconciliation of the Government 26AS with the books", strong=True)
    row(f"Books: {g['company']}, account {g['account']}, {len(R['booked'])} entries, read from Giddh on {g['read_at']}")
    row("Suggested entries are not in the books. Check each one before it is posted.")
    ws.append([])
    row("Summary", "", "", "Amount", strong=True)
    row("TDS as per Government 26AS", "", "", t["gov"] / 100)
    row("TDS booked in Giddh", "", "", t["ledger"] / 100)
    row("Difference", "", "", P["difference"] / 100, strong=True)
    ws.append([])
    row("TDS booked in Giddh", "", "", t["ledger"] / 100)
    row("Add: suggested, not booked", "", "", t["book"] / 100)
    row("Less: suggested, excess to reverse", "", "", t["reverse"] / 100)
    row("Reconciled TDS receivable" + (f" (provisional: {t['to_confirm']} items to confirm)" if t["provisional"] else ""), "", "", t["final"] / 100, strong=True)
    ws.append([])
    row("What makes up the difference", "Count", "", "Amount", "", "", "Meaning", strong=True)
    for x in P["items"]:
        row(x["label"], x["count"], "", x["amount"] / 100, "", "", x["note"])
    ws.append([])
    row(f"Parties that do not agree ({len(P['mismatches'])})", "TAN", "Reason", "Government", "Booked in Giddh", "Booked less Govt", "Remark", strong=True)
    for x in P["mismatches"]:
        row(x["party"], x["tan"], P["groups"][x["group"]], x["gov"] / 100, x["booked"] / 100, x["diff"] / 100, x["note"])
    return to_bytes(wb)
